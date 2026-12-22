import io
import os
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile

import art
import proxies

SCRY = "https://cards.scryfall.io/png/front/"


class Store:
    def __init__(self, choices=(), decks=()):
        self.choices, self.decks, self.asked = list(choices), list(decks), []

    def link_of(self, who):
        return "Bob" if who == "bob" else None

    def _q(self, db, sql, args=()):
        self.asked.append(args)
        if "cockatrice_decklist_files" in sql:
            return 0, self.decks
        if sql.startswith("SELECT name, url"):
            return 0, [(n, u, b, "") for _, n, u, b in self.choices]
        if sql.startswith("SELECT source, url"):
            return 0, [(s, u) for s, n, u, _ in self.choices if n == args[1]]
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

    def test_resolve_picks_choice_then_custom_then_printing(self):
        store = Store(choices=[("scryfall", "opt", art.IMAGE_HOST + "large/front/opt.jpg?1", "")])
        deck = proxies.resolve(store, Custom("/x"), "bob",
                               proxies.parse_list("1 Opt\n1 My Dragon\n1 Front (ABC) 5\n2 Sol Ring (ZZZ) 9"), lookup)
        self.assertEqual(deck[0][2], ("scryfall", art.IMAGE_HOST + "png/front/opt.png?1"))
        self.assertEqual(deck[1][2], ("file", "/x/d.png"))
        self.assertEqual(deck[2][3], ("scryfall", SCRY + "b.png"))
        self.assertEqual(deck[3][2], ("scryfall", SCRY + "sol.png"))  # unknown printing: by name
        with self.assertRaisesRegex(ValueError, "Nope"):
            proxies.resolve(store, None, "bob", proxies.parse_list("1 Nope"), lookup)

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


if __name__ == "__main__":
    unittest.main()
