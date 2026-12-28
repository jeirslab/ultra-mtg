"""Deck search, copying, following and editing, and players' pictures for real cards. No network."""
import base64
import io
import json
import os
import types
import unittest
import urllib.parse
import xml.etree.ElementTree as ET
from unittest import mock

from PIL import Image

import ai
import ai_cards
import api
import custom_cards as cc
import deck_tools
import moxfield
import deck_links
import proxies
from test_custom_cards import FIELDS, TOKENS, Base, png
from test_moxfield import FakeDB, moxfield_answers, nap


def real(name, set_="neo", number="1", **more):
    return {"id": f"id-{set_}-{number}", "oracle_id": "o-" + name, "name": name, "set": set_, "collector_number": number, "type_line": "Artifact",
            "mana_cost": "{1}", "oracle_text": "{T}: Add {C}{C}.", "image_uris": {"normal": f"https://cards.scryfall.io/{set_}{number}.jpg"}, **more}


CARDS = [real("Sol Ring"), real("Sol Ring", "cmm", "703"), real("Island", "dmu", "278"), real("Krenko, Mob Boss", "ddt", "52"),
         real("Fire // Ice", "apc", "128", layout="split", card_faces=[{"name": "Fire"}, {"name": "Ice"}]), real("Counterspell", "plst", "MMQ-69"),
         real("Delver of Secrets // Insectile Aberration", "isd", "51", layout="transform", image_uris=None,
              card_faces=[{"name": "Delver of Secrets"}, {"name": "Insectile Aberration"}])]


def lookup(ids):
    out = []
    for i in ids:
        out += [c for c in CARDS if (c["set"], c["collector_number"].lower()) == (i.get("set"), i.get("collector_number", "").lower())
                or i.get("name", "").lower() == c["name"].split(" // ")[0].lower()][:1]
    return out


class Store(FakeDB):
    """The portal's store and moxfield.DB over the same files."""
    def decks(self, who):
        source = {row[0]: row[3] for row in self.rows.values()}
        return [(i, n, "2026-12-27 00:00:00", c, source.get(i)) for i, (n, c) in self.files.items()] if who == "ann" else []

    def brackets(self, who): return self.given
    def _q(self, _db, _sql, _args=()): return 0, []  # no owned cards

    def save_deck(self, i, name, content, old):
        if self.files[i][1] != old:
            return False
        self.files[i] = (name, content)
        return True


def cards(content):
    return {(c["name"], c["side"]): (c["qty"], c["set"], c["number"], c["commander"]) for c in api.cod_cards(content)}


class Decks(Base):
    def setUp(self):
        super().setUp()
        self.db = Store()
        self.db.own = []
        hub = moxfield.Hub(self.db, lambda db, who, fn, *a: fn(db, who, *a))
        self.p = types.SimpleNamespace(store=self.db, moxfield=hub, custom=self.c, lookup=lookup, cfg={},
                                       deck_link=lambda link: deck_links.fetch_deck(link, moxfield_answers))

    def r(self, body=None, who="ann", **query):
        return types.SimpleNamespace(portal=self.p, who=who, body=body or {}, query=query, is_admin=False)

    def make(self, *cards_, fmt="commander"):
        return deck_tools.post_deck(self.r({"name": "D", "format": fmt, "cards": list(cards_)}))["id"]

    def edit(self, i, *changes, **more):
        return deck_tools.post_edit(self.r({"cards": list(changes), **more}), str(i))

    def test_new_deck_then_edits(self):
        i = self.make({"name": "sol ring", "qty": 1}, {"name": "Krenko, Mob Boss", "qty": 1, "zone": "commander"}, {"name": "Island", "qty": 98},
                      {"name": "delver of secrets", "qty": 2, "zone": "side"}, {"name": "fire", "qty": 1})
        text = self.db.files[i][1]
        self.assertEqual(cards(text), {("Sol Ring", False): (1, "", "", False), ("Krenko, Mob Boss", False): (1, "", "", True),
                                       ("Island", False): (98, "", "", False), ("Delver of Secrets", True): (2, "", "", False), ("Fire // Ice", False): (1, "", "", False)})
        self.assertEqual(ET.fromstring(text).findtext("bannerCard"), "Krenko, Mob Boss")
        self.assertEqual(json.loads(ET.fromstring(text).findtext("comments"))["commanders"], ["Krenko, Mob Boss"])
        self.edit(i, {"name": "Island", "qty": 90}, {"name": "Sol Ring", "printing": "cmm:703"}, {"name": "Delver of Secrets", "zone": "main"},
                  {"name": "Fire // Ice", "qty": 0}, {"name": "Counterspell", "qty": 1, "printing": "PLST:MMQ-69"}, name="New name")
        name, text = self.db.files[i]
        self.assertEqual(name, "New name")
        self.assertEqual(cards(text), {("Sol Ring", False): (1, "cmm", "703", False), ("Krenko, Mob Boss", False): (1, "", "", True),
                                       ("Island", False): (90, "", "", False), ("Delver of Secrets", False): (2, "", "", False),
                                       ("Counterspell", False): (1, "plst", "MMQ-69", False)})
        self.assertIn('uuid="id-cmm-703"', text)
        self.edit(i, {"name": "Krenko, Mob Boss", "zone": "main"}, {"name": "Sol Ring", "zone": "commander"})
        self.assertEqual(ai.cod_to_deck(self.db.files[i][1], "", {})["commanders"], ["Sol Ring"])

    def test_a_refused_change_saves_nothing(self):
        i = self.make({"name": "Island", "qty": 60})
        before = dict(self.db.files)
        for bad in ({"name": "Not A Card", "qty": 1}, {"name": "Island", "qty": 251}, {"name": "Island", "qty": True}, {"name": "Island", "zone": "tokens"},
                    {"name": "Krenko, Mob Boss"}, {"name": "Island", "printing": "cmm:703"}, {"name": "Island", "printing": "../x"}, {"name": ""}, "Island",
                    {"name": "Island", "printing": cc.ART_PREFIX + "0" * 12}):
            with self.assertRaises(api.ApiError, msg=bad):
                self.edit(i, {"name": "Sol Ring", "qty": 1}, bad)
        self.assertRaises(api.ApiError, self.edit, i)
        with self.assertRaises(api.ApiError) as ex:
            deck_tools.post_edit(self.r({"name": "Mine now"}, who="eve"), str(i))
        self.assertEqual(ex.exception.code, 404)
        self.assertEqual(self.db.files, before)
        with mock.patch.object(deck_tools, "edit", lambda *a: self.db.files.update({i: ("x", "changed in Webatrice")}) or "new"), self.assertRaises(api.ApiError) as ex:
            self.edit(i, {"name": "Island", "qty": 1})
        self.assertEqual((ex.exception.code, self.db.files[i][1]), (409, "changed in Webatrice"))

    def test_the_rest_of_a_file_stays(self):
        old = ('<cockatrice_deck version="1"><deckname>D</deckname><comments>my notes</comments><tags><tag>x</tag></tags><zone name="main">'
               '<card number="3" name="Island" setShortName="DMU" collectorNumber="278"/><card number="2" name="Island" setShortName="NEO" collectorNumber="9"/>'
               '</zone><zone name="commander"><card number="1" name="Sol Ring"/></zone><zone name="tokens"><card number="1" name="Goblin"/></zone></cockatrice_deck>')
        root = ET.fromstring(deck_tools.edit(old, None, None, [("Island", 4, None, None)], "now").encode())
        self.assertEqual(root.findtext("comments"), "my notes")
        self.assertEqual(root.find("tags/tag").text, "x")
        self.assertEqual([(c.get("name"), c.get("number")) for c in root.iter("card")], [("Island", "3"), ("Island", "1"), ("Sol Ring", "1"), ("Goblin", "1")])
        root = ET.fromstring(deck_tools.edit(old, None, None, [("Island", 9, None, None)], "now").encode())
        self.assertEqual([c.get("number") for c in root.iter("card")][:2], ["7", "2"])
        self.assertRaises(api.ApiError, deck_tools.edit, "<!DOCTYPE x>" + old, None, None, [], "now")

    def test_copy_follow_and_stop(self):
        link = "https://moxfield.com/decks/enGiAbCCJnCV9g6hfC0RGQ"
        copy = deck_tools.post_deck(self.r({"link": link}))["id"]
        self.assertEqual(self.db.rows, {})
        kept = deck_tools.post_deck(self.r({"link": link, "sync": True}))["id"]
        self.assertNotEqual(copy, kept)
        self.assertEqual(deck_tools.post_deck(self.r({"link": link + "/", "sync": True})), {"message": "That deck is already kept in sync here.", "id": kept})
        self.assertEqual([(d["id"], d["source"], d["followed"]) for d in api.get_decks(self.r())["synced"]], [(kept, "moxfield", True)])
        sync = lambda: moxfield.sync(self.db, "ann", None, None, self.fetch, nap)  # noqa: E731
        self.fetch = lambda link: {**deck_links.fetch_deck(link, moxfield_answers), "text": "Deck\n99 Swamp\n"}
        self.assertEqual(sync(), "1 decks: 0 added, 1 updated, 0 removed.")
        self.assertIn("Swamp", self.db.files[kept][1])
        self.assertNotIn("Swamp", self.db.files[copy][1])

        def gone(link): raise ValueError("private")
        self.fetch = gone
        self.assertIn("1 could not be read", sync())
        self.assertIn(kept, self.db.files)
        self.assertRaises(api.ApiError, deck_tools.post_unfollow, self.r(), str(copy))
        deck_tools.post_unfollow(self.r(), str(kept))
        self.assertIn(kept, self.db.files)
        self.assertEqual(self.db.rows, {})
        self.assertRaises(api.ApiError, deck_tools.post_deck, self.r({"link": "https://evil.example/decks/1"}))

    def test_a_deleted_followed_deck_is_not_brought_back(self):
        kept = deck_tools.post_deck(self.r({"link": "https://moxfield.com/decks/enGiAbCCJnCV9g6hfC0RGQ", "sync": True}))["id"]
        del self.db.files[kept]
        self.assertEqual(moxfield.sync(self.db, "ann", None, None, None, nap), "0 decks: 0 added, 0 updated, 0 removed.")
        self.assertEqual((self.db.files, self.db.rows), ({}, {}))

    def test_a_profile_leaves_a_followed_deck_alone(self):
        kept = deck_tools.post_deck(self.r({"link": "https://moxfield.com/decks/enGiAbCCJnCV9g6hfC0RGQ", "sync": True}))["id"]
        self.db.own = [("moxfield", "someplayer")]
        listed = moxfield.list_decks("moxfield", "someplayer", 3, moxfield_answers, nap)
        moxfield.sync(self.db, "ann", None, lambda *a: listed, self.p.deck_link, nap)
        self.assertEqual((len(self.db.files), self.db.rows["enGiAbCCJnCV9g6hfC0RGQ"][0], self.db.rows["enGiAbCCJnCV9g6hfC0RGQ"][3]), (2, kept, "moxfield:"))

    def test_search(self):
        asked = []

        def ask(url):
            asked.append(urllib.parse.parse_qs(urllib.parse.urlsplit(url).query))
            if "/cards/search" in url:
                return {"data": [{"id": "zz", "name": "Krenko, Mob Boss Emblem"}, {"id": "k1", "name": "Krenko, Mob Boss"}]}
            if "moxfield" in url:
                return {"data": [{"publicId": "abc", "name": "M", "colorIdentity": ["R"], "createdByUser": {"userName": "u"}, "bracket": 3}]}
            raise OSError("down")
        got = deck_tools.get_search(self.r(q="goblins", commander="krenko, mob boss", format="commander", bracket="3"), ask)
        self.assertEqual([(d["link"], d["by"], d["colors"]) for d in got["decks"]], [("https://moxfield.com/decks/abc", "u", "R")])
        self.assertEqual(got["note"], "Archidekt did not answer.")
        self.assertEqual({k: asked[1][k] for k in ("filter", "fmt", "minBracket", "maxBracket", "commanderCardId")},
                         {"filter": ["goblins"], "fmt": ["commander"], "minBracket": ["3"], "maxBracket": ["3"], "commanderCardId": ["k1"]})
        self.assertEqual({k: asked[2][k] for k in ("name", "deckFormat", "edhBracket", "commanderName")},
                         {"name": ["goblins"], "deckFormat": ["3"], "edhBracket": ["3"], "commanderName": ["Krenko, Mob Boss"]})
        many = lambda url: asked.append(url) or {"results": [{"id": i, "name": str(i)} for i in range(60)]}  # noqa: E731
        self.assertEqual([d["name"] for d in deck_tools.get_search(self.r(site="archidekt", page="5"), many)["decks"]], [str(i) for i in range(20, 40)])
        self.assertIn("page=2&", asked[-1])
        for bad in ({"site": "x"}, {"format": "x"}, {"bracket": "9"}, {"sort": "x"}, {"page": "0"}, {"commander": "Nobody"}, {"site": "archidekt"}):
            with self.assertRaises(api.ApiError, msg=bad):
                deck_tools.get_search(self.r(**bad), ask)

    def test_search_keeps_only_decks_that_show_the_bracket(self):
        def ask(url):
            if "moxfield" in url:  # found by its automatic bracket, shown with the author's
                return {"data": [{"publicId": "a", "name": "A", "bracket": 4, "autoBracket": 3}, {"publicId": "b", "name": "B", "bracket": 3}]}
            return {"results": [{"id": 1, "name": "C", "edhBracket": 3}, {"id": 2, "name": "D", "edhBracket": None}]}
        self.assertEqual([d["name"] for d in deck_tools.get_search(self.r(bracket="3"), ask)["decks"]], ["B", "C"])
        self.assertEqual([d["name"] for d in deck_tools.get_search(self.r(), ask)["decks"]], ["A", "B", "C", "D"])

    def test_bracket_of_card_names(self):
        known = {"game_changers": ["rhystic study"], "land_denial": [], "extra_turns": [], "combos": []}
        with mock.patch.object(deck_tools.brackets, "lists", lambda _dir: known):
            self.assertEqual(deck_tools.post_bracket(self.r({"cards": ["Island", "Rhystic  Study"]})),
                             {"bracket": 3, "bracketEstimated": True, "bracketWhy": "1 Game Changer (Rhystic Study)"})
            for bad in (None, [], [1], ["Island"] * 301):
                self.assertRaises(api.ApiError, deck_tools.post_bracket, self.r({"cards": bad}))
        self.assertRaises(api.ApiError, deck_tools.post_bracket, self.r({"cards": ["Island"]}))  # no lists yet

    def test_own_picture_on_a_real_card(self):
        def post(**body):
            with mock.patch.object(ai_cards, "download", lambda *_a: picture):
                return deck_tools.post_printing(self.r({"name": "Sol Ring", "art_url": "https://x.example/a.png", **body}))
        out = io.BytesIO()
        Image.new("RGB", (900, 700), (10, 200, 30)).save(out, "PNG")
        picture = out.getvalue()
        seen = post()
        self.assertNotIn("printing", seen)
        self.assertEqual(self.c.arts(), [])
        self.assertEqual(Image.open(io.BytesIO(base64.b64decode(seen["image"]))).size, (745, 1040))
        printing = deck_tools.post_printing(self.r({"name": "Sol Ring", "art": seen["art"], "save": True}))["printing"]
        whole = post(full_card=True, save=True)["printing"]
        self.assertRaises(api.ApiError, post, name="Delver of Secrets", full_card=True)
        self.assertRaises(api.ApiError, post, name="Fire // Ice")
        self.assertRaises(api.ApiError, deck_tools.post_printing, self.r({"name": "Sol Ring", "art": "/api/cards/art/../../x"}))

        got = deck_tools.get_printings(self.r(name="sol ring"), lambda url: {"data": [CARDS[0], CARDS[1]]})
        self.assertCountEqual([p["printing"] for p in got["own"]], [printing, whole])
        self.assertEqual([p["printing"] for p in got["real"]], ["neo:1", "cmm:703"])

        i = self.make({"name": "Sol Ring", "qty": 1, "printing": printing}, {"name": "Island", "qty": 9, "printing": "dmu:278"})
        self.assertRaises(api.ApiError, self.edit, i, {"name": "Island", "printing": printing})
        art = printing[-12:]
        shown = {c["name"]: c for c in api.get_deck(self.r(), str(i))["cards"]}
        self.assertEqual((shown["Sol Ring"]["img"], shown["Sol Ring"]["type"]), (f"/feed/custom/art/{art}.jpg", "Artifact"))
        row = api.cod_cards(self.db.files[i][1])[0]
        self.assertEqual(proxies.resolve(self.c, [(1, "Sol Ring", row["set"], row["number"])], lookup), [(1, "Sol Ring", ("file", self.c.art_path(art)), None)])
        feed = ET.fromstring(self.c.merged_tokens(TOKENS))
        sets = {c.find("set").get("uuid"): (c.findtext("name"), c.find("set").get("picURL")) for c in feed.find("cards")}
        self.assertEqual(set(sets), {None, printing, whole})
        self.assertEqual(sets[printing], ("Sol Ring", f"https://h.example/feed/custom/art/{art}.jpg"))
        self.assertNotIn("Sol Ring", self.c.cards_xml())  # Webatrice has the real card
        self.assertTrue(os.path.isfile(self.c.art_path(art)))
        reskin = post(shown_name="Sol Muthafuckin Ring", flavor="Enough is enough.", save=True)
        self.assertEqual(reskin["shown_name"], "Sol Muthafuckin Ring // Sol Ring")
        got = deck_tools.get_printings(self.r(name="sol ring"), lambda url: {"data": []})
        self.assertCountEqual([p.get("shown_name") for p in got["own"]], [None, None, "Sol Muthafuckin Ring"])  # same second: any order
        feed = ET.fromstring(self.c.merged_tokens(TOKENS))
        self.assertIn(("Sol Ring", reskin["printing"]), {(c.findtext("name"), c.find("set").get("uuid")) for c in feed.find("cards")})
        self.assertNotIn("shown_name", post(shown_name="sol ring"))  # its own name is no reskin
        self.assertRaises(api.ApiError, post, shown_name="x" * 101)
        self.assertRaises(cc.CardError, post, save=True)  # customMaxPerUser is 3 here

    def test_custom_cards_go_in_decks_without_a_printing(self):
        self.c.create_card("ann", FIELDS, png())
        i = self.make({"name": FIELDS["name"].lower(), "qty": 1})
        self.assertTrue(api.get_deck(self.r(), str(i))["cards"][0]["custom"])
        self.assertRaises(api.ApiError, self.edit, i, {"name": FIELDS["name"], "printing": "neo:1"})


if __name__ == "__main__":
    unittest.main()
