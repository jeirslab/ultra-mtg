"""Moxfield sync against recorded answers (fixtures/, trimmed, names replaced) and an in-memory deck storage."""
import io
import json
import os
import unittest
import urllib.error
import xml.etree.ElementTree as ET

import moxfield
import portal

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def fixture(name) -> bytes:
    with open(os.path.join(FIXTURES, name), "rb") as f:
        return f.read()


def moxfield_answers(req, timeout):
    return io.BytesIO(fixture("moxfield_search.json" if "/search?" in req.full_url else "moxfield_deck.json"))


def nap(_seconds):
    pass


class FakeDB:
    def __init__(self):
        self.files, self.rows, self.statuses, self.next_id = {}, {}, {}, 1
        self.username, self.uid = "someplayer", 7

    def lock(self, who): return True
    def player(self, who): return self.username, self.uid
    def folder(self, uid): return 3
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
    def set_status(self, who, m): self.statuses[who] = m


class Listing(unittest.TestCase):
    def test_recorded_listing(self):
        decks, complete = moxfield.list_decks("SomePlayer", moxfield_answers, nap)
        self.assertTrue(complete)
        self.assertEqual([d["id"] for d in decks], ["enGiAbCCJnCV9g6hfC0RGQ", "8hyiARC_Q3iKctlvMYnZ3A"])
        self.assertEqual(decks[0]["format"], "commander")

    def test_other_authors_are_dropped(self):
        self.assertEqual(moxfield.list_decks("another", moxfield_answers, nap), ([], False))

    def test_errors(self):
        def refuse(req, timeout):
            raise urllib.error.HTTPError(req.full_url, 429, "slow down", {}, None)
        for open_ in (refuse, lambda req, timeout: io.BytesIO(b"<html>"), lambda req, timeout: io.BytesIO(b"{}")):
            with self.assertRaises(ValueError):
                moxfield.list_decks("someplayer", open_, nap)


class Sync(unittest.TestCase):
    def setUp(self):
        self.db = FakeDB()
        self.decks, _ = moxfield.list_decks("someplayer", moxfield_answers, nap)
        self.complete, self.fetched, self.live = True, [], {}
        self.mine = self.db.insert(7, 3, "my own deck", "<own/>")

    def fetch(self, link):
        """The recorded cards under the listed deck's name and date, unless self.live says the deck itself is newer."""
        self.fetched.append(link)
        pid = link.rsplit("/", 1)[1]
        d = next((d for d in self.decks if d["id"] == pid), {"name": "Gone", "format": "", "updated": ""})
        deck = {**portal.fetch_deck(link, moxfield_answers), **{k: d[k] for k in ("name", "format", "updated")}}
        return {**deck, **self.live.get(pid, {})}

    def newer(self, n, text="Deck\n99 Swamp\n"):
        """Deck n was edited on Moxfield, but the search still lists its old date."""
        self.live[self.decks[n]["id"]] = {"text": text, "updated": "2027-01-01T00:00:00Z"}
        return self.db.rows[self.decks[n]["id"]][0]

    def sync_one(self, file_id):
        return moxfield.sync_one(self.db, "eve", file_id, self.fetch)

    def run_sync(self):
        return moxfield.sync(self.db, "eve", lambda u: (self.decks, self.complete), self.fetch, nap)

    def synced(self, n):
        return self.db.files[self.db.rows[self.decks[n]["id"]][0]]

    def test_first_run_then_nothing_to_do(self):
        self.assertEqual(self.run_sync(), "2 decks on Moxfield: 2 added, 0 updated, 0 removed.")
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
        self.assertEqual(self.run_sync(), "2 decks on Moxfield: 0 added, 0 updated, 0 removed.")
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
        message = moxfield.sync(self.db, "eve", lambda u: (self.decks, True), fail, nap)
        self.assertIn("Stopped after 3 failures", message)

    def test_needs_username_and_account(self):
        self.db.username = None
        self.assertIn("username", self.run_sync())
        self.db.username, self.db.uid = "someplayer", None
        self.assertIn("account", self.run_sync())


class Button(unittest.TestCase):
    def test_cooldown(self):
        ran = []
        hub = moxfield.Hub("store", lambda store, who: ran.append(who))
        self.assertEqual(hub.post("eve")[0], "ok")
        self.assertEqual(hub.post("eve")[0], "err")
        self.assertEqual(hub.post("bob")[0], "ok")

    def test_deck_cooldown(self):
        hub = moxfield.Hub("store", run_one_=lambda store, who, i: (i, "ok"))
        self.assertEqual(hub.post_one("eve", 1), (1, "ok"))
        self.assertEqual(hub.post_one("eve", 2), (2, "ok"))
        with self.assertRaises(ValueError):
            hub.post_one("eve", 1)


if __name__ == "__main__":
    unittest.main()
