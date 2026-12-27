"""Cards from the player's own AI: the picture's download, the drawing, saving. No network."""
import base64
import io
import socket
import types
import urllib.error
import unittest
from unittest import mock

from PIL import Image

import ai_cards
import cards_api
import custom_cards as cc
from test_custom_cards import Base

CARD = {"name": "Late Goblin", "type_line": "Legendary Creature - Goblin Wizard", "mana_cost": "1R", "pt": "2/1",
        "keywords": ["Haste"], "text": "{T}: Late Goblin arrives.", "flavor": "Sorry!"}


class REAL:
    """Scryfall, knowing one card."""
    STUDY = ("Whenever an opponent casts a spell, you may draw a card unless that player pays {1}.")
    cards = [{"name": "Rhystic Study", "oracle_text": STUDY}]

    @staticmethod
    def lookup(ids):
        if REAL.cards is None:
            raise ValueError("Could not reach Scryfall.")
        return [c for c in REAL.cards if c["name"].lower() == ids[0]["name"].lower()]

    @staticmethod
    def ask(url):
        import urllib.parse
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["q"][0][3:-1].lower()
        hits = [c for c in REAL.cards if q in c["oracle_text"].lower()]
        if not hits:
            raise urllib.error.HTTPError(url, 404, "no cards", {}, None)
        return {"data": hits}


def picture(size=(2000, 1200), kind="PNG"):
    out = io.BytesIO()
    Image.new("RGB", size, (20, 200, 50)).save(out, kind)
    return out.getvalue()


class Site:
    """A web server answering from `pages`: path -> (status, headers, body)."""
    pages, asked = {}, []

    def __init__(self, host, ip): self.host = host

    def request(self, _method, path, headers): Site.asked.append((self.host, path)); self.path = path

    def getresponse(self):
        status, headers, body = self.pages[self.path]
        return types.SimpleNamespace(status=status, headers=headers, read1=io.BytesIO(body).read)

    def close(self): pass


def dns(ips):
    return mock.patch.object(socket, "getaddrinfo", lambda host, *a: [(2, 1, 6, "", (ip, 443)) for ip in ips[host]])


class Download(unittest.TestCase):
    def test_only_public_addresses(self):
        for ips in (["10.1.1.1"], ["127.0.0.1"], ["169.254.169.254"], ["100.100.1.1"], ["93.184.216.34", "10.1.1.1"], ["0.0.0.0"]):
            with dns({"x.example": ips}), self.assertRaises(cc.CardError, msg=ips):
                ai_cards.public_ip("x.example")
        with dns({"x.example": ["93.184.216.34"]}):
            self.assertEqual(ai_cards.public_ip("x.example"), "93.184.216.34")
        with dns({"x.example": ["93.184.216.34"], "us.example": ["93.184.216.34"]}), self.assertRaises(cc.CardError):
            ai_cards.public_ip("x.example", "us.example")

    def test_redirects_are_checked_too(self):
        Site.pages = {"/a": (302, {"Location": "https://inside.example/b"}, b""), "/b": (200, {}, b"hi"), "/loop": (302, {"Location": "/loop"}, b"")}
        with dns({"x.example": ["93.184.216.34"], "inside.example": ["10.1.1.1"]}), self.assertRaises(cc.CardError):
            ai_cards.download("https://x.example/a", connect=Site)
        with dns({"x.example": ["93.184.216.34"], "inside.example": ["93.184.216.35"]}):
            self.assertEqual(ai_cards.download("https://x.example/a", connect=Site), b"hi")
            for bad in ("http://x.example/b", "https://x.example:8443/b", "file:///etc/passwd", "https://a@x.example/b", "https://x.example/loop"):
                with self.assertRaises(cc.CardError, msg=bad):
                    ai_cards.download(bad, connect=Site)


class Cards(Base):
    def post(self, who="ann", **body):
        r = types.SimpleNamespace(who=who, is_admin=False, body=body, portal=types.SimpleNamespace(custom=self.c, cfg={}, lookup=REAL.lookup))
        with mock.patch("deck_tools.ask", REAL.ask):
            return ai_cards.post_ai_card(r)

    def test_a_copy_of_a_real_card_is_refused(self):
        study = {"name": "Rhystic Muthafuckin Study", "type_line": "Enchantment", "mana_cost": "2U", "text": REAL.STUDY}
        seen = self.post(**study)
        self.assertEqual(seen["real_card"], "Rhystic Study")
        self.assertRaisesRegex(cc.CardError, "own_card_art", lambda: self.post(**study, save=True))
        self.assertRaises(cc.CardError, self.post, **{**CARD, "name": "rhystic study"}, save=True)
        self.assertEqual(self.post(**CARD)["real_card"], "")
        self.assertEqual(self.c.list_cards(), [])
        with mock.patch.object(REAL, "cards", None):  # Scryfall down: not checked, not refused
            self.assertIsNone(self.post(**CARD, save=True)["real_card"])

    def test_preview_then_save_then_change(self):
        with mock.patch.object(ai_cards, "download", lambda _url, _own: picture()):
            seen = self.post(**CARD, art_url="https://x.example/a.png")
        self.assertEqual(Image.open(io.BytesIO(base64.b64decode(seen["image"]))).size, (745, 1040))
        self.assertEqual(self.c.list_cards(), [])  # a preview saves nothing
        card = self.post(**CARD, art=seen["art"], save=True)["card"]
        self.assertEqual((card["cost"], card["types"], card["subs"], card["art"], card["creator"]),
                         ("{1}{R}", ["Legendary", "Creature"], ["Goblin", "Wizard"], seen["art"], "ann"))
        self.post(**{**CARD, "mana_cost": "{R}"}, id=card["id"], save=True)  # keeps its art
        row = cards_api.rows(self.c)[0]
        self.assertEqual((row["mana_cost"], cards_api.view(row, "ann")["art"]), ("R", seen["art"]))
        with self.assertRaises(cc.CardError):
            self.post(who="bob", **CARD, id=card["id"], save=True)

    def test_without_art_and_bad_input(self):
        self.assertEqual(self.post(**CARD)["art"], "")
        for bad in ({"type_line": ""}, {"name": ""}, {"mana_cost": "<b>"}, {"art": "/etc/passwd"}, {"art": "http://x/y.png"}):
            with self.assertRaises(cc.CardError, msg=bad):
                self.post(**{**CARD, **bad})
        for bad in (b"<svg/>", b"", picture()[:200]):
            with self.assertRaises(cc.CardError):
                ai_cards.jpeg(bad)

    def test_large_upload_is_made_smaller(self):
        r = types.SimpleNamespace(who="ann", body={"image": picture()}, portal=types.SimpleNamespace(custom=self.c))
        art = ai_cards.post_ai_art(r)["art"]
        self.assertTrue(cards_api.ART.fullmatch(art))
        self.assertEqual(Image.open(io.BytesIO(cards_api.get_art(r, art.rsplit("/", 1)[1]).body)).size, (1600, 960))


if __name__ == "__main__":
    unittest.main()
