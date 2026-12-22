import io
import os
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile

import proxies
import test_friends

SCRY = "https://cards.scryfall.io/png/front/"


class Store:
    def __init__(self, decks=()):
        self.decks, self.asked = list(decks), []

    def link_of(self, who):
        return "Bob" if who == "bob" else None

    def _q(self, db, sql, args=()):
        self.asked.append(args)
        if "cockatrice_decklist_files" in sql:
            return 0, self.decks
        raise AssertionError(sql)


class Custom:
    def __init__(self, folder):
        self.dir = folder

    def list_cards(self):
        return [{"name": "My Dragon", "id": "d"}]

    def image_path(self, card):
        return os.path.join(self.dir, "d.png")


def lookup(identifiers):
    out = []
    for i in identifiers:
        if i.get("name") == "Sol Ring":
            out.append({"name": "Sol Ring", "set": "cmm", "collector_number": "1", "image_uris": {"png": SCRY + "sol.png"}})
        if i.get("collector_number") == "5" or i.get("name") == "Front":
            out.append({"name": "Front // Back", "set": "abc", "collector_number": "5", "card_faces": [
                {"name": "Front", "image_uris": {"png": SCRY + "f.png"}},
                {"name": "Back", "image_uris": {"png": SCRY + "b.png"}}]})
    return out


def png(size=(100, 140)):
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGBA", size, (200, 0, 0, 255)).save(b, "PNG")
    return b.getvalue()


class ProxiesTest(unittest.TestCase):
    def test_parse_list(self):
        got = proxies.parse_list("Commander\n1 Front (ABC) 5\n\nDeck\n4x Lightning Bolt\nSol Ring\nSB: 2 Duress *F*\n// no\n")
        self.assertEqual(got, [(1, "Front", "abc", "5"), (4, "Lightning Bolt", "", ""), (1, "Sol Ring", "", ""),
                               (2, "Duress", "", "")])
        for bad in ("", "999 Forest", "Deck\n"):
            with self.assertRaises(ValueError):
                proxies.parse_list(bad)

    def test_cod(self):
        self.assertEqual(proxies.cod_text('<cockatrice_deck><zone name="main"><card number="2" name="Opt" '
                                          'setShortName="XLN" collectorNumber="65"/></zone></cockatrice_deck>'),
                         "2 Opt (XLN) 65\n")
        with self.assertRaises(ValueError):
            proxies.cod_text('<!DOCTYPE x><a/>')

    def test_resolve_picks_custom_then_printing(self):
        deck = proxies.resolve(Custom("/x"),
                               proxies.parse_list("1 My Dragon\n1 Front (ABC) 5\n2 Sol Ring (ZZZ) 9"), lookup)
        self.assertEqual(deck[0][2], ("file", "/x/d.png"))
        self.assertEqual(deck[1][3], ("scryfall", SCRY + "b.png"))
        self.assertEqual(deck[2][2], ("scryfall", SCRY + "sol.png"))  # unknown printing: by name
        with self.assertRaisesRegex(ValueError, "Nope"):
            proxies.resolve(None, proxies.parse_list("1 Nope"), lookup)

    def test_only_scryfall_images_are_fetched(self):
        with self.assertRaises(ValueError):
            proxies.fetch(("scryfall", "http://127.0.0.1/x.png"))

    def test_pdf_and_mpc(self):
        form = {"list": "9 Sol Ring\n1 Front", "bleed": "1", "paper": "a4"}
        with tempfile.TemporaryDirectory() as d:
            out, ctype, _ = proxies.build(Store(), None, "bob", form, d, lookup, lambda f: png())
            with open(out, "rb") as f:
                data = f.read()
            self.assertEqual(ctype, "application/pdf")
            self.assertEqual(data.count(b"/Type /Page\n"), 2)  # 9 + front + back = 11 cards
            self.assertIn(b"595.2756 841.8898", data)  # A4
            from PIL import Image
            with Image.open(os.path.join(d, "000.jpg")) as im:
                self.assertEqual(im.size, (744 + 24, 1039 + 24))
                self.assertGreater(im.getpixel((0, 0))[0], 180)  # bleed and corners carry the card's edge
        with tempfile.TemporaryDirectory() as d:
            out, _, _ = proxies.build(Store(), None, "bob", dict(form, format="mpc"), d, lookup, lambda f: png())
            with zipfile.ZipFile(out) as z:
                order = ET.fromstring(z.read("order.xml"))
                ids = [c.findtext("id") for c in order.iter("card")]
                self.assertTrue(set(ids + [order.findtext("cardback")]) <= set(z.namelist()))
        self.assertEqual(order.findtext("details/quantity"), "10")
        self.assertEqual(order.findtext("details/bracket"), "18")
        self.assertEqual([c.findtext("slots") for c in order.find("backs")], ["9"])

    def test_server_decks_are_the_players_own(self):
        store = Store(decks=[(1, "d", "")])
        self.assertEqual(proxies.server_decks(store, "eve"), [])
        proxies.server_decks(store, "bob", 1)
        self.assertEqual(store.asked[-1], ("Bob", 1))


class Sheets(test_friends.Server):
    """The app's per-deck sheets, over HTTP."""
    def setUp(self):
        super().setUp()
        self.s.add_player("eve", "Eve1", decks=[(7, "Goblins")])
        self.s.add_player("bob", "Bob1")
        self.card("a" * 16, "bob", "My Dragon")
        with open(os.path.join(self.p.custom.dir, "a" * 16 + ".png"), "wb") as f:
            f.write(png())
        self.p.lookup = lambda ids: [{"name": i["name"], "image_uris": {"png": SCRY + "x.png", "normal": "n"}}
                                     for i in ids if "name" in i]
        self.p.fetch_picture = lambda face: png()

    def sheet(self, key="7", who="eve"):
        code, s = self.call("GET", f"/api/proxies/{key}", who=who)
        self.assertEqual(code, 200, s)
        return {c["name"]: c["qty"] for c in s["cards"]}, s

    def test_setup_is_kept_per_player_and_never_duplicates(self):
        self.assertEqual(self.sheet()[0], {"Sol Ring": 2, "Mountain": 30})
        self.assertEqual(self.call("PUT", "/api/proxies/7", {"paper": "letter", "qty": {"mountain": 0}})[0], 200)
        for _ in range(2):  # adding again keeps one row, and the changed quantity
            self.assertEqual(self.call("POST", "/api/proxies/7/add", {"ids": ["a" * 16]})[0], 200)
        qty, s = self.sheet()
        self.assertEqual((qty, s["paper"]), ({"Sol Ring": 2, "Mountain": 0, "My Dragon": 1}, "letter"))
        got = self.call("GET", "/api/proxies")[1]
        self.assertEqual(got["sheets"], {"7": {"title": "Goblins", "total": 3}})
        self.assertEqual([(c["name"], c["by"], c["mv"]) for c in got["custom"]], [("My Dragon", "Bob1", 3)])
        self.assertEqual(self.call("GET", "/api/proxies", who="bob")[1]["sheets"], {})
        self.assertEqual(self.call("GET", "/api/proxies/7", who="bob")[0], 404)  # not bob's deck

    def test_refusals(self):
        for body in ({"paper": "a0", "qty": {}}, {"paper": "a4", "qty": {"x": -1}}, {"paper": "a4", "qty": {"x": True}},
                     {"paper": "a4"}):
            self.assertEqual(self.call("PUT", "/api/proxies/7", body)[0], 400)
        self.assertEqual(self.call("POST", "/api/proxies/7/add", {"ids": [0]})[0], 404)
        self.assertEqual(self.call("GET", "/api/proxies/paste")[0], 404)
        self.assertEqual(self.call("POST", "/api/proxies/custom/order", {"format": "pdf"})[0], 400)  # empty
        self.assertEqual(self.call("POST", "/api/proxies/7/order", {}, headers={"Sec-Fetch-Site": "cross-site"})[0], 403)

    def test_paste_and_order(self):
        for _ in range(2):
            self.assertEqual(self.call("POST", "/api/proxies/paste", {"text": "4 Lightning Bolt\nMy Dragon"})[0], 200)
        self.assertEqual(self.sheet("paste")[0], {"Lightning Bolt": 4, "My Dragon": 1})
        code, pdf = self.call("POST", "/api/proxies/paste/order", {"format": "pdf"})
        self.assertEqual((code, pdf[:5]), (200, b"%PDF-"))
        code, zipped = self.call("POST", "/api/proxies/paste/order", {"format": "mpc"})
        self.assertEqual((code, zipped[:2]), (200, b"PK"))


if __name__ == "__main__":
    unittest.main()
