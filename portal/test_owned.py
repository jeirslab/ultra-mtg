"""Owned cards over HTTP against SQLite standing in for MariaDB, with answers in the shape the sites gave. No network."""
import unittest
import urllib.error
import urllib.parse
from unittest import mock

import moxfield
import owned
import test_friends

BINDER = "https://moxfield.com/binders/BinderBinderBinder"
SID = "{}0000000-0000-4000-8000-000000000000"


def card(name, n, type_line="Artifact", identity="", text="", mv=1, **more):
    return {"scryfall_id": SID.format(n), "name": name, "set": "neo", "cn": str(n), "type_line": type_line, "mana_cost": "{1}", "cmc": mv,
            "color_identity": list(identity), "oracle_text": text, "layout": "normal", "card_faces": [], **more}


def row(i, qty, c, finish="nonFoil", **more):
    return {"id": f"r{i}", "quantity": qty, "finish": finish, "game": "paper", "isProxy": False, "tradeBinder": {"name": "Box"}, "card": c, **more}


RING = card("Sol Ring", 1, text="{T}: Add {C}{C}.")
ROWS = [row(1, 1, RING), row(2, 2, RING), row(3, 1, RING, "foil"), row(4, 1, card("Sol Ring", 2, text=RING["oracle_text"])),
        row(5, 1, card("Zur, Eternal Schemer", 3, "Legendary Creature", "WUB", "Flying", 3)),
        row(6, 1, card("Wax // Wane", 4, "Instant // Instant", "GW", None, 1, card_faces=[{"name": "Wax", "oracle_text": "100% wax"}, {"name": "Wane", "oracle_text": "Destroy"}])),
        row(7, 1, card("Mox Pearl", 5), isProxy=True), row(8, 1, card("Goblin", 6, layout="token")), row(9, 1, {**card("Odd", 7), "scryfall_id": None})]


class Owned(test_friends.Server):
    def setUp(self):
        super().setUp()
        owned.migrate(self.s)
        self.s.add_player("eve", "Eve1", decks=[(1, "zoo")])  # 2 Sol Ring, 30 Mountain
        self.s.add_player("bob", "Bob1", decks=[(2, "bobs")])
        self.rows, self.asked, self.broken = ROWS, [], None
        owned._pressed.clear()
        for p in (mock.patch.object(owned, "_spawn", lambda fn: fn()), mock.patch.object(owned.deck_tools, "ask", self.ask),
                  mock.patch.object(owned, "COOLDOWN", 0)):
            p.start()
            self.addCleanup(p.stop)

    def ask(self, url, body=None):
        self.asked.append(url)
        if self.broken:
            raise self.broken
        if body:
            part = self.rows[body["page"] - 1:body["page"]]
            return {"totalRows": len(self.rows), "moreContent": body["page"] < len(self.rows),
                    "content": ("Quantity,Name,Finish,Scryfall ID,Edition Code,Collector Number\r\n" if body["page"] == 1 else "") + "".join(part)}
        page = int(urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["pageNumber"][0])
        return {"totalResults": len(self.rows), "totalPages": -(-len(self.rows) // 4), "data": self.rows[4 * page - 4:4 * page], "user": {"userName": "eve"}}

    def add(self, link=BINDER, printed=True, who="eve"):
        code, out = self.call("POST", "/api/owned", {"link": link, "printed": printed}, who=who)
        self.assertEqual(code, 200, out)
        return out["id"]

    def listed(self, who="eve"):
        return self.call("GET", "/api/owned", who=who)[1]["collections"]

    def search(self, who="eve", **q):
        code, out = self.call("GET", "/api/owned/cards?" + urllib.parse.urlencode(q), who=who)
        self.assertEqual(code, 200, out)
        return {c["name"]: c["owned"] for c in out["cards"]}

    def test_a_binder_is_read_and_counted(self):
        self.add()
        c = self.listed()[0]
        self.assertEqual((c["name"], c["link"], c["cards"], c["printed"], c["running"]), ("Box", BINDER, 7, True, False))
        self.assertIn("1 entries without", c["message"])
        self.assertEqual(self.search(), {"Sol Ring": 5, "Zur, Eternal Schemer": 1, "Wax // Wane": 1})  # no proxy, no token
        page = self.call("GET", "/api/owned/cards?text=ring")[1]
        self.assertEqual((page["total"], page["copies"], page["cards"][0]["img"]), (1, 5, owned.image(SID.format(1))))
        deck = self.call("GET", "/api/decks")[1]["cockatrice"][0]
        self.assertEqual(deck["owned"], {"owned": 32, "of": 32})  # basic lands always
        shown = self.call("GET", "/api/decks/1/owned")[1]["cards"]
        self.assertEqual([(x["name"], x["qty"], x["owned"]) for x in shown], [("Sol Ring", 2, 5)])
        self.assertEqual(shown[0]["img"], f"https://cards.scryfall.io/normal/front/1/0/{SID.format(1)}.jpg")

    def test_progress_of_a_read(self):
        seen, ask = [], self.ask

        def look(url, body=None):  # the read runs inside the request here, so the server cannot be asked
            seen.append([owned.get_progress(mock.Mock(who=who))["progress"] for who in ("eve", "bob")])
            return ask(url, body)
        with mock.patch.object(owned.deck_tools, "ask", look):
            cid = self.add()
        self.assertEqual([[(s["done"], s["total"]) for s in mine[cid]["steps"]] for mine, _ in seen], [[(0, 0)], [(4, 9)], [(8, 9)]])
        self.assertEqual(seen[1][0][cid]["latest"][-1], {"name": "Sol Ring", "img": owned.image(SID.format(2))})
        self.assertEqual([other for _, other in seen], [{}, {}, {}])  # nobody else's
        self.assertEqual(self.call("GET", "/api/owned/progress")[1], {"progress": {}})

    def test_search_filters(self):
        self.add()
        self.assertEqual(self.search(colors="WUBR"), {"Sol Ring": 5, "Zur, Eternal Schemer": 1})
        self.assertEqual(self.search(colors="c"), {"Sol Ring": 5})
        self.assertEqual(self.search(type="legendary CREATURE"), {"Zur, Eternal Schemer": 1})
        self.assertEqual(self.search(text="100%"), {"Wax // Wane": 1})
        self.assertEqual(self.search(text="%"), {"Wax // Wane": 1})
        self.assertEqual(self.search(max_mv="1", text="add"), {"Sol Ring": 5})
        for bad in ("colors=X", "max_mv=-1", "page=0", "page=1;drop"):
            self.assertEqual(self.call("GET", "/api/owned/cards?" + bad)[0], 400, bad)

    def test_only_print_owned_counts(self):
        cid = self.add(printed=False)
        self.assertIsNone(self.call("GET", "/api/decks")[1]["cockatrice"][0]["owned"])
        self.assertEqual(self.call("POST", "/api/owned/check", {"deck": 1})[0], 400)
        self.assertEqual(self.search(), {})
        self.assertEqual(len(self.search(collection=cid)), 3)
        self.assertEqual(self.call("PUT", f"/api/owned/{cid}", {"printed": True})[0], 200)
        self.assertEqual(len(self.search()), 3)

    def test_check_a_planned_deck(self):
        self.add()
        cards = [{"name": "sol ring", "qty": 9}, {"name": "Wax", "qty": 1}, {"name": "Island", "qty": 5}, {"name": "Mox Pearl"}]
        self.assertEqual(self.call("POST", "/api/owned/check", {"cards": cards})[1],
                         {"owned": 11, "of": 16, "missing": [{"name": "sol ring", "qty": 9, "owned": 5}, {"name": "Mox Pearl", "qty": 1, "owned": 0}]})
        for bad in ({}, {"cards": []}, {"cards": ["x"]}, {"cards": [{"name": "x", "qty": 0}]}, {"deck": "1"}):
            self.assertEqual(self.call("POST", "/api/owned/check", bad)[0], 400, bad)

    def test_a_failed_sync_keeps_the_cards(self):
        cid = self.add()
        gone = urllib.error.HTTPError("u", 404, "no", {}, None)
        for self.broken, says in ((gone, "Make it public"), (urllib.error.HTTPError("u", 429, "slow", {}, None), "429"), (OSError("down"), "as expected")):
            self.assertEqual(self.call("POST", f"/api/owned/{cid}/sync", {})[0], 200)
            self.assertIn(says, self.listed()[0]["message"])
            self.assertEqual(self.listed()[0]["cards"], 7)
        self.broken, self.rows = None, ROWS[:1]
        self.call("POST", f"/api/owned/{cid}/sync", {})
        self.assertEqual(self.search(), {"Sol Ring": 1})
        self.assertEqual(self.s.db.execute("SELECT COUNT(*) FROM owned_cards").fetchone()[0], 1)  # nothing of the old read is left

    def test_a_player_sees_only_their_own(self):
        cid = self.add()
        self.assertEqual((self.listed("bob"), self.search("bob"), self.search("bob", collection=cid)), ([], {}, {}))
        for method, path, body in (("POST", f"/{cid}/sync", {}), ("PUT", f"/{cid}", {"printed": False}), ("DELETE", f"/{cid}", {})):
            self.assertEqual(self.call(method, "/api/owned" + path, body, who="bob")[0], 404)
        self.assertEqual(self.call("GET", "/api/decks/1/owned", who="bob")[0], 404)
        self.assertEqual(self.call("DELETE", f"/api/owned/{cid}", {})[0], 200)
        self.assertEqual(self.listed(), [])
        self.assertEqual(self.s.db.execute("SELECT COUNT(*) FROM owned_cards").fetchone()[0], 0)

    def test_links(self):
        for link, want in (("https://www.moxfield.com/collection/JMSl_Wyi6EW7?x=1", ("moxfield", "collection", "JMSl_Wyi6EW7")),
                           (" https://archidekt.com/collection/v2/42/ ", ("archidekt", "collection", "42"))):
            self.assertEqual(owned.parse_link(link), want)
        for bad in ("", "eve", "https://moxfield.com/users/eve", "https://moxfield.com/decks/abcdefgh", "http://moxfield.com/collection/abcdefgh",
                    "https://moxfield.com.evil.example/collection/abcdefgh", "https://archidekt.com/collection/v2/../42", "https://moxfield.com/collection/a/../b"):
            self.assertEqual(self.call("POST", "/api/owned", {"link": bad})[0], 400, bad)
        self.assertEqual(self.asked, [])
        self.add()
        self.assertEqual(self.call("POST", "/api/owned", {"link": BINDER + "/?a"})[0], 400)  # twice

    def test_archidekt_gets_its_text_from_scryfall(self):
        self.rows = [f'2,"Krenko, Mob Boss",Foil,{SID.format(1)},fdn,1\r\n', f'1,Unknown Card,Normal,{SID.format(2)},abc,9\r\n']
        self.p.lookup = lambda ids: [{**RING, "id": SID.format(1), "name": "Krenko, Mob Boss", "type_line": "Legendary Creature"}] if ids else []
        self.add("https://archidekt.com/collection/v2/42")
        self.assertEqual(len(self.asked), 2)
        self.assertEqual((self.search(), self.search(type="legendary")), ({"Krenko, Mob Boss": 2, "Unknown Card": 1}, {"Krenko, Mob Boss": 2}))

        def down(_ids):
            raise ValueError("Could not reach Scryfall.")
        self.p.lookup = down
        self.call("POST", f"/api/owned/{self.listed()[0]['id']}/sync", {})
        self.assertIn("Scryfall did not answer", self.listed()[0]["message"])

    def test_card_page(self):
        self.add()
        self.p.lookup = lambda ids: [{**RING, "scryfall_uri": "https://scryfall.com/x", "collector_number": "1", "image_uris": {"normal": "n"}}] \
            if ids[0].get("name", "").lower() == "sol ring" else []
        out = self.call("GET", "/api/card?name=sol%20ring")[1]
        self.assertEqual((out["name"], out["faces"][0]["img"], out["decks"]), ("Sol Ring", "n", [{"id": 1, "name": "zoo", "qty": 2}]))
        self.assertEqual([(p["number"], p["finish"], p["qty"]) for p in out["printings"]], [("1", "", 3), ("1", "foil", 1), ("2", "", 1)])
        self.assertEqual(self.call("GET", "/api/card?name=nope")[0], 400)

    def test_cooldown_and_limit(self):
        cid = self.add()
        with mock.patch.object(owned, "COOLDOWN", 60):
            self.assertEqual(self.call("POST", f"/api/owned/{cid}/sync", {})[0], 400)
        with mock.patch.object(owned, "MAX_COLLECTIONS", 1):
            self.assertEqual(self.call("POST", "/api/owned", {"link": "https://archidekt.com/collection/v2/42"})[0], 400)


if __name__ == "__main__":
    unittest.main()
