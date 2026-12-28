"""Moxfield sync against recorded answers (fixtures/, trimmed, names replaced) and an in-memory deck storage."""
import io
import json
import os
import unittest
import urllib.error
import xml.etree.ElementTree as ET

import moxfield
import deck_links

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def fixture(name) -> bytes:
    with open(os.path.join(FIXTURES, name), "rb") as f:
        return f.read()


def moxfield_answers(req, timeout):
    site = "archidekt" if "archidekt.com/" in req.full_url else "moxfield"
    return io.BytesIO(fixture(f"{site}_{'search' if '?' in req.full_url else 'deck'}.json"))


def nap(_seconds):
    pass


class FakeDB:
    def __init__(self):
        self.files, self.rows, self.statuses, self.next_id, self.given = {}, {}, {}, 1, {}
        self.own, self.subs, self.user_id, self.folders = [("moxfield", "someplayer")], [], 7, {}

    def lock(self, who, wait=0): return True
    def uid(self, who): return self.user_id
    def profiles(self, who): return self.own + [(s, s.split(":")[1]) for s in self.subs]
    def subscriptions(self, who): return list(self.subs)
    def subscribe(self, who, source): self.subs.append(source)
    def unsubscribe(self, who, source): self.subs.remove(source)
    def folder(self, uid, name): return self.folders.setdefault(name, 3 + len(self.folders))
    def drop_folder(self, uid, name): self.folders.pop(name, None)
    def content(self, uid, i): return self.files[i][1] if i in self.files else None

    def insert(self, uid, folder, name, content):
        i, self.next_id = self.next_id, self.next_id + 1
        self.files[i] = (name, content)
        return i

    def update(self, uid, i, name, content): self.files[i] = (name, content)
    def delete(self, uid, i): del self.files[i]
    def tracked(self, who): return dict(self.rows)
    def track(self, who, pid, *row): self.rows[pid] = row
    def forget(self, who, pid): del self.rows[pid]
    def set_bracket(self, i, content, bracket): self.given[i] = (moxfield.sha(content), bracket)
    def set_status(self, who, m): self.statuses[who] = m


class Listing(unittest.TestCase):
    def test_recorded_listing(self):
        decks, complete = moxfield.list_decks("moxfield", "SomePlayer", 3, moxfield_answers, nap)
        self.assertTrue(complete)
        self.assertEqual([d["id"] for d in decks], ["enGiAbCCJnCV9g6hfC0RGQ", "8hyiARC_Q3iKctlvMYnZ3A"])

    def test_recorded_archidekt_listing(self):
        decks, complete = moxfield.list_decks("archidekt", "somecreator", 1, moxfield_answers, nap)
        self.assertTrue(complete)
        self.assertEqual([d["id"] for d in decks], ["archidekt:24997544", "archidekt:23128730"])
        nobody = lambda req, timeout: io.BytesIO(b'{"count": -1, "next": null, "results": []}')
        self.assertEqual(moxfield.list_decks("archidekt", "nobody", 3, nobody, nap), ([], True))

    def test_other_authors_are_dropped(self):
        self.assertEqual(moxfield.list_decks("moxfield", "another", 3, moxfield_answers, nap), ([], False))

    def test_errors(self):
        def refuse(req, timeout):
            raise urllib.error.HTTPError(req.full_url, 429, "slow down", {}, None)
        for open_ in (refuse, lambda req, timeout: io.BytesIO(b"<html>"), lambda req, timeout: io.BytesIO(b"{}")):
            with self.assertRaises(ValueError):
                moxfield.list_decks("moxfield", "someplayer", 3, open_, nap)


class Sync(unittest.TestCase):
    def setUp(self):
        self.db = FakeDB()
        self.decks, _ = moxfield.list_decks("moxfield", "someplayer", 3, moxfield_answers, nap)
        self.complete, self.fetched, self.live = True, [], {}
        self.mine = self.db.insert(7, 3, "my own deck", "<own/>")

    def fetch(self, link):
        """The recorded cards under the listed deck's name and date, unless self.live says the deck itself is newer."""
        self.fetched.append(link)
        pid = link.rsplit("/", 1)[1]
        d = next((d for d in self.decks if d["id"] == pid), {"name": "Gone", "updated": ""})
        deck = {**deck_links.fetch_deck(link, moxfield_answers), "updated": d["updated"], **({"name": d["name"]} if "name" in d else {})}
        return {**deck, **self.live.get(pid, {})}

    def newer(self, n, text="Deck\n99 Swamp\n"):
        """Deck n was edited on Moxfield, but the search still lists its old date."""
        self.live[self.decks[n]["id"]] = {"text": text, "updated": "2027-01-01T00:00:00Z"}
        return self.db.rows[self.decks[n]["id"]][0]

    def sync_one(self, file_id):
        return moxfield.sync_one(self.db, "eve", file_id, self.fetch)

    def run_sync(self):
        return moxfield.sync(self.db, "eve", None, lambda site, user, pages: (self.decks, self.complete), self.fetch, nap)

    def synced(self, n):
        return self.db.files[self.db.rows[self.decks[n]["id"]][0]]

    def test_brackets_come_from_the_deck_and_then_the_listing(self):
        pid = self.decks[0]["id"]
        self.live[pid] = {"bracket": 3}
        self.run_sync()
        file_id = self.db.rows[pid][0]
        digest = moxfield.sha(self.db.files[file_id][1])
        self.assertEqual(self.db.given[file_id], (digest, 3))
        self.decks[0]["bracket"] = 4  # changed on the site without a new version of the deck
        self.run_sync()
        self.assertEqual(self.db.given[file_id], (digest, 4))
        self.db.files[file_id] = ("x", "<edited/>")
        self.decks[0]["bracket"] = 5
        self.run_sync()
        self.assertEqual(self.db.given[file_id], (digest, 4))

    def test_moxfield_v3_answer(self):
        old = json.loads(fixture("moxfield_deck.json"))
        zones = [k for k in ("commanders", "mainboard", "sideboard") if k in old]
        new = {**{k: v for k, v in old.items() if k not in zones}, "boards": {k: {"count": 1, "cards": old[k]} for k in zones}, "bracket": 3}
        read = lambda deck: deck_links.fetch_deck("https://moxfield.com/decks/x", lambda *_a, **_k: io.BytesIO(json.dumps(deck).encode()))  # noqa: E731
        self.assertEqual(read(new), {**read(old), "bracket": 3})
        self.assertEqual([deck_links.bracket(d) for d in ({"edhBracket": 2}, {"bracket": None}, {"bracket": 9}, {"bracket": "3"})], [2, None, None, None])

    def test_first_run_then_nothing_to_do(self):
        self.assertEqual(self.run_sync(), "2 decks: 2 added, 0 updated, 0 removed.")
        name, content = self.synced(0)
        self.assertEqual(name, "(Massimo, the Magician) Sleight of Hand, Slight of")    # VARCHAR(50)
        root = ET.fromstring(content.encode())
        main = {c.get("name"): c.attrib for c in root.find("zone[@name='main']")}
        self.assertEqual(main["Island"], {"number": "8", "name": "Island", "setShortName": "DFT", "collectorNumber": "282"})
        self.assertEqual(main["Massimo, the Magician"]["commander"], "1")
        self.assertEqual(root.findtext("bannerCard"), "Massimo, the Magician")
        self.assertEqual(json.loads(root.findtext("comments"))["commanders"], ["Massimo, the Magician"])
        self.assertEqual([c.get("name") for c in root.find("zone[@name='side']")], ["Swan Song", "Anger"])
        self.assertNotIn("Curiosity", content)                                           # maybeboard
        self.fetched.clear()
        self.assertEqual(self.run_sync(), "2 decks: 0 added, 0 updated, 0 removed.")
        self.assertEqual(self.fetched, [])                                               # unchanged: not downloaded

    def test_changed_deck_is_updated_in_place(self):
        self.run_sync()
        ids = set(self.db.files)
        self.decks[0] = {**self.decks[0], "updated": "2027-01-01", "name": "Renamed"}
        self.assertIn("1 updated", self.run_sync())
        self.assertEqual(set(self.db.files), ids)
        self.assertEqual(self.synced(0)[0], "Renamed")

    def test_players_edit_is_kept(self):
        self.run_sync()
        old = self.db.rows[self.decks[0]["id"]][0]
        self.db.files[old] = ("edited", "<edited/>")
        self.decks[0] = {**self.decks[0], "updated": "2027-01-01"}
        self.assertIn("1 added", self.run_sync())
        self.assertEqual(self.db.files[old], ("edited", "<edited/>"))
        self.assertNotEqual(self.db.rows[self.decks[0]["id"]][0], old)

    def test_deleted_copy_comes_back(self):
        self.run_sync()
        del self.db.files[self.db.rows[self.decks[1]["id"]][0]]
        self.assertIn("1 added", self.run_sync())

    def test_removal_only_touches_untouched_synced_decks(self):
        self.run_sync()
        second = self.db.rows[self.decks[1]["id"]][0]
        kept_listing, self.decks = self.decks, []
        self.run_sync()                                                                  # empty listing: nothing goes
        self.assertEqual(len(self.db.files), 3)
        self.decks, self.complete = kept_listing[:1], False
        self.run_sync()                                                                  # partial listing: nothing goes
        self.assertIn(second, self.db.files)
        self.complete = True
        self.assertIn("1 removed", self.run_sync())
        self.assertNotIn(second, self.db.files)
        self.assertEqual(self.db.files[self.mine], ("my own deck", "<own/>"))

    def test_one_deck_does_not_wait_for_the_search(self):
        self.run_sync()
        file_id = self.newer(0)
        self.assertIn("0 updated", self.run_sync())                                      # the search is behind
        self.fetched.clear()
        self.assertEqual(self.sync_one(file_id), (file_id, "Updated from Moxfield."))
        self.assertEqual(len(self.fetched), 1)                                           # and only that deck
        self.assertIn("Swamp", self.synced(0)[1])
        self.assertIn("0 updated", self.run_sync())                                      # the old date undoes nothing
        self.assertIn("Swamp", self.synced(0)[1])
        self.assertEqual(self.sync_one(file_id), (file_id, "Already up to date with Moxfield."))

    def test_one_edited_deck_is_kept(self):
        self.run_sync()
        file_id = self.newer(0)
        self.db.files[file_id] = ("edited", "<edited/>")
        now, message = self.sync_one(file_id)
        self.assertNotEqual(now, file_id)
        self.assertIn("kept", message)
        self.assertEqual(self.db.files[file_id], ("edited", "<edited/>"))
        self.assertIn("Swamp", self.db.files[now][1])

    def test_same_edit_on_both_sides_adds_no_copy(self):
        self.run_sync()
        file_id = self.newer(0)
        mine = '<cockatrice_deck><zone name="main"><card number="98" name="Swamp"/><card number="1" name="Swamp"/></zone></cockatrice_deck>'
        self.db.files[file_id] = ("edited", mine)
        self.assertEqual(self.sync_one(file_id), (file_id, "Already up to date with Moxfield."))
        self.assertEqual(self.db.files[file_id], ("edited", mine))
        self.newer(0, "Deck\n1 Island\n")                                               # still counts as edited
        self.assertNotEqual(self.sync_one(file_id)[0], file_id)

    def test_one_deck_must_be_a_synced_one(self):
        self.run_sync()
        for file_id in (self.mine, 999):
            with self.assertRaises(ValueError):
                self.sync_one(file_id)

    def test_dates(self):
        self.assertTrue(moxfield.is_newer("2026-12-21T17:37:10.853Z", "2026-12-21T17:37:10.85Z"))
        self.assertTrue(moxfield.is_newer("2026-12-21T17:37:10.5Z", "2026-12-21T17:37:10Z"))
        self.assertFalse(moxfield.is_newer("2026-12-21T17:37:10.85Z", "2026-12-24T06:27:28.747Z"))

    def test_gives_up_after_failures(self):
        def fail(link):
            raise ValueError("moxfield.com: it answered 429.")
        self.decks = [{**self.decks[0], "id": str(i)} for i in range(10)]
        message = moxfield.sync(self.db, "eve", None, lambda site, user, pages: (self.decks, True), fail, nap)
        self.assertIn("after 3 failures", message)

    def test_needs_username_and_account(self):
        self.db.own = []
        self.assertIn("username", self.run_sync())
        self.db.own, self.db.user_id = [("moxfield", "someplayer")], None
        self.assertIn("account", self.run_sync())


class Subscriptions(unittest.TestCase):
    """Whole syncs over several profiles, against a made-up web of decks: {(site, user): [listed decks]}."""

    def setUp(self):
        self.db, self.fetched = FakeDB(), []
        self.web = {("moxfield", "someplayer"): self.made("m", 2), ("archidekt", "Creator"): self.made("archidekt:", 3)}

    def made(self, prefix, n, start=0):
        return [{"id": f"{prefix}{i}", "updated": f"2026-12-{27 - i:02}T00:00:00Z"} for i in range(start, start + n)]

    def list_(self, site, user, pages):
        found = self.web.get((site, user), [])
        if isinstance(found, Exception):
            raise found
        return found, True

    def fetch(self, link):
        self.fetched.append(link)
        i = link.rsplit("/", 1)[1]
        listed = next(d for decks in self.web.values() if isinstance(decks, list) for d in decks if d["id"].split(":")[-1] == i)
        return {"name": "Deck " + i, "text": f"Deck\n{len(i)} {i}\n", "format": "commander", "updated": listed["updated"]}

    def run_sync(self, only=None):
        return moxfield.sync(self.db, "eve", only, self.list_, self.fetch, nap)

    def subscribe(self, site="archidekt", name="Creator"):
        return moxfield.subscribe(self.db, "eve", site, name, self.list_)

    def sources(self):
        return sorted(row[3] for row in self.db.rows.values())

    def test_only_the_new_profile_is_read_then_all(self):
        source, _ = self.subscribe()
        self.assertEqual(self.run_sync(source), "3 decks: 3 added, 0 updated, 0 removed.")
        self.assertEqual(self.fetched[0], "https://archidekt.com/decks/0")
        self.assertEqual(list(self.db.folders), ["Creator (Archidekt)"])
        self.assertEqual(self.run_sync(), "5 decks: 2 added, 0 updated, 0 removed.")
        self.assertEqual(self.sources(), ["archidekt:Creator"] * 3 + ["moxfield"] * 2)
        self.assertEqual(list(self.db.folders), ["Creator (Archidekt)", "Moxfield"])

    def test_a_creators_newest_decks_only(self):
        self.web["archidekt", "Creator"] = [{"id": f"archidekt:{i}", "updated": f"2026-{i // 28 + 1:02}-{i % 28 + 1:02}"} for i in range(50)]
        source, _ = self.subscribe()
        self.run_sync(source)
        self.assertEqual(set(self.db.rows), {f"archidekt:{i}" for i in range(20, 50)})
        self.web["archidekt", "Creator"].append({"id": "archidekt:99", "updated": "2026-12-01"})
        self.assertIn("1 added, 0 updated, 1 removed", self.run_sync(source))
        self.assertNotIn("archidekt:20", self.db.rows)

    def test_one_site_down_touches_nothing_of_it(self):
        source, _ = self.subscribe()
        self.run_sync()
        self.web["archidekt", "Creator"] = ValueError("Could not list Creator's decks on Archidekt; try again later.")
        self.web["moxfield", "someplayer"] = self.made("m", 1)
        self.assertEqual(self.run_sync(), "1 decks: 0 added, 0 updated, 1 removed. Could not list Creator's decks on Archidekt; try again later.")
        self.assertEqual(self.sources(), ["archidekt:Creator"] * 3 + ["moxfield"])

    def test_unsubscribe_keeps_edited_and_own_decks(self):
        self.subscribe()
        self.run_sync()
        edited = self.db.rows["archidekt:1"][0]
        self.db.files[edited] = ("mine now", "<edited/>")
        self.assertIn("Unsubscribed", moxfield.unsubscribe(self.db, "eve", "archidekt", "creator"))
        self.assertEqual(self.sources(), ["moxfield"] * 2)
        self.assertEqual(len(self.db.files), 3)
        self.assertIn(edited, self.db.files)
        with self.assertRaises(ValueError):
            moxfield.unsubscribe(self.db, "eve", "archidekt", "creator")

    def test_a_deck_of_two_profiles_is_the_players_own(self):
        self.web["moxfield", "Friend"] = self.made("m", 4)
        source, _ = self.subscribe("moxfield", "Friend")
        self.run_sync(source)
        self.assertEqual(self.sources(), ["moxfield:Friend"] * 4)
        self.assertEqual(self.run_sync(), "4 decks: 0 added, 0 updated, 0 removed.")
        self.assertEqual(self.sources(), ["moxfield"] * 2 + ["moxfield:Friend"] * 2)
        self.assertEqual(self.run_sync(), "4 decks: 0 added, 0 updated, 0 removed.")
        self.assertEqual(len(self.db.files), 4)

    def test_who_can_be_subscribed_to(self):
        self.assertEqual(self.subscribe("moxfield", " https://archidekt.com/u/Creator ")[0], "archidekt:Creator")
        for site, name in (("archidekt", "creator"), ("archidekt", "Nobody"), ("moxfield", "a/b"), ("evil", "Creator"),
                           ("moxfield", ""), ("moxfield", "https://evil.example/users/a")):
            with self.assertRaises(ValueError, msg=name):
                self.subscribe(site, name)
        self.db.subs += [f"moxfield:{i}" for i in range(9)]
        self.web["moxfield", "Late"] = self.made("m", 1)
        with self.assertRaisesRegex(ValueError, "10 creators"):
            self.subscribe("moxfield", "Late")

    def test_recorded_archidekt_deck(self):
        d = deck_links.fetch_deck("https://archidekt.com/decks/24997544", moxfield_answers)
        self.assertEqual((d["format"], d["updated"]), ("commander", "2026-08-05T16:35:44.680595Z"))
        self.assertIn('collectorNumber="1" uuid="u"', moxfield.cod("Deck\n1 X (ABC) 1\n", "n", "", "", {"ABC 1": "u"}))
        self.assertIn('commander="1"', moxfield.cod(d["text"], d["name"], d["format"], d["updated"], {}))


class Button(unittest.TestCase):
    def test_cooldown(self):
        ran = []
        hub = moxfield.Hub("store", lambda store, who: ran.append(who))
        self.assertEqual(hub.post("eve")[0], "ok")
        self.assertEqual(hub.post("eve")[0], "err")
        self.assertEqual(hub.post("bob")[0], "ok")

    def test_deck_cooldown(self):
        hub = moxfield.Hub("store", lambda store, who, fn, i: (i, "ok"))
        self.assertEqual(hub.post_one("eve", 1), (1, "ok"))
        self.assertEqual(hub.post_one("eve", 2), (2, "ok"))
        with self.assertRaises(ValueError):
            hub.post_one("eve", 1)


if __name__ == "__main__":
    unittest.main()
