"""The card maker with the LLM and ComfyUI faked by one local HTTP server; the real renderer and custom cards."""
import http.client
import http.server
import io
import json
import threading
import unittest
from unittest import mock
import urllib.parse
from socketserver import TCPServer

from PIL import Image

import card_maker as cm
import custom_cards as cc
import portal
from test_custom_cards import Base, SqliteStore

CARD = {"name": "Tax Goose", "mana_cost": "{1}{w}{u}", "type_line": "Creature \u2014 Bird Advisor", "pt": "2/2",
        "text": "Flying\n{T}: Tax Goose honks. " + "Each opponent pays {1}. " * 20, "flavour": "HONK.", "art": "a goose",
        "set_code": "M21"}


SVG = b"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><circle fill='#00ff00' cx='50' cy='50' r='50'/></svg>"


class Symbols(unittest.TestCase):
    def test_real_symbols_and_letters_without_them(self):
        card = {"name": "A", "mana_cost": "{R}", "type_line": "Instant", "pt": "", "text": "{G/U}: Add {R}."}
        self.addCleanup(cm._symbols.clear)
        at = (W_PIP, 73)
        with mock.patch.object(cm.urllib.request, "urlopen", side_effect=OSError):
            plain = Image.open(io.BytesIO(cm.render(card, art())))
        with mock.patch.object(cm.urllib.request, "urlopen", side_effect=lambda *a, **k: io.BytesIO(SVG)) as get:
            real = Image.open(io.BytesIO(cm.render(card, art())))
        self.assertEqual([c.args[0].full_url.rsplit("/", 1)[1] for c in get.call_args_list], ["R.svg", "GU.svg"])
        self.assertGreater(real.getpixel(at)[1], 240)
        self.assertLess(real.getpixel(at)[0], 20)
        self.assertGreater(plain.getpixel((at[0] - 14, at[1]))[0], 200)


class Fit(unittest.TestCase):
    def test_a_long_name_is_cut_to_fit(self):
        from PIL import ImageDraw
        d = ImageDraw.Draw(Image.new("RGB", (10, 10)))
        self.assertEqual(cm._fit(d, "Tax Goose", "-Bold", 34, 500)[0], "Tax Goose")
        text, font = cm._fit(d, "Rhystic Muthafuckin Study " * 4, "-Bold", 34, 500)
        self.assertTrue(text.endswith("\u2026"))
        self.assertLessEqual(d.textlength(text, font=font), 500)


def art():
    out = io.BytesIO()
    Image.new("RGB", (64, 48), (200, 50, 50)).save(out, "PNG")
    return out.getvalue()


class Fake(http.server.BaseHTTPRequestHandler):
    reply = "Sure!\n```json\n" + json.dumps(CARD) + "\n```"
    seen = []

    def _out(self, body):
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        if self.path.startswith("/history/"):
            return self._out(json.dumps({"p1": {"outputs": {"7": {"images": [{"filename": "a.png"}]}}}}).encode())
        self._out(art() if self.path.startswith("/view?") else b"{}")

    def do_POST(self):  # noqa: N802
        Fake.seen.append(self.path)
        self.rfile.read(int(self.headers["Content-Length"]))
        if self.path == "/prompt":
            return self._out(b'{"prompt_id": "p1"}')
        self._out(json.dumps({"choices": [{"message": {"content": Fake.reply}}]}).encode())

    def log_message(self, *_a):
        pass


W_PIP = 745 - 52 - 40 + 18


def serve(test, handler):
    srv = TCPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    test.addCleanup(srv.server_close)
    test.addCleanup(srv.shutdown)
    return srv.server_address[1]


class Maker(Base):
    def setUp(self):
        super().setUp()
        url = f"http://127.0.0.1:{serve(self, Fake)}"
        self.cfg["cardMaker"] = {"llmUrl": url + "/v1", "llmModel": "m", "comfyUrl": url}
        self.m = cm.CardMaker(self.c, self.cfg)
        Fake.seen = []

    def test_parse(self):
        card = cm.parse_card(Fake.reply)
        self.assertEqual((card["mana_cost"], card["pt"], "set_code" in card), ("{1}{W}{U}", "2/2", False))
        self.assertEqual(cm.parse_card('{"name":"x","type_line":"Land","pt":"big","mana_cost":"<b>"}')["pt"], "")
        for bad in ("", "no json", "{broken", '{"name": ""}'):
            self.assertRaises(cm.MakerError, cm.parse_card, bad)

    def test_generate_and_save(self):
        draft = self.m.generate("a", "a goose that does taxes")
        self.assertEqual(Fake.seen, ["/v1/chat/completions", "/prompt"])
        self.assertEqual(Image.open(io.BytesIO(draft["image"])).size, (cm.W, cm.H))
        self.assertIn("data:image/jpeg;base64,", self.m.page("a"))
        self.assertNotIn("data:image", self.m.page("b"))
        self.assertEqual(self.m.post("b", {"action": "save", "draft": draft["id"]})[0], "err")
        self.assertEqual(self.m.post("a", {"action": "save", "draft": draft["id"], "name": "Audit Goose"})[0], "ok")
        (card,) = self.c.list_cards()
        self.assertEqual((card["name"], card["set_code"], card["mana_cost"], card["ext"], card["owner"]),
                         ("Audit Goose", "AICM", "1WU", "jpg", "a"))
        self.assertIn("Audit Goose honks", card["text"])
        self.assertEqual(self.m.drafts, {})

    def test_refusals(self):
        for prompt in ("", "x" * (cm.MAX_PROMPT + 1)):
            self.assertEqual(self.m.post("a", {"prompt": prompt})[0], "err")
        with self.m.busy:
            self.assertIn("Another card", self.m.post("a", {"prompt": "goose"})[1])
        self.m.cfg = {**self.m.cfg, "comfyUrl": "http://127.0.0.1:1"}
        self.assertIn("art machine is off", self.m.post("a", {"prompt": "goose"})[1])
        self.assertEqual(Fake.seen, [])  # the LLM is not woken for nothing

    def test_available(self):
        app = portal.Portal(SqliteStore(), self.cfg)
        self.assertIn(">available<", app.maker.page("a"))
        app.maker.cfg = {**app.maker.cfg, "comfyUrl": "http://127.0.0.1:1"}
        self.assertIn(">available<", app.maker.page("a"))  # cached
        app.maker._seen = (-60.0, True)
        self.assertIn(">unavailable<", app.maker.page("a"))

    def test_route(self):
        port = serve(self, portal.make_handler(portal.Portal(SqliteStore(), self.cfg)))

        def req(method, body=None, headers=None):
            h = http.client.HTTPConnection("127.0.0.1", port)
            h.request(method, "/card-maker", body, {"X-Authentik-Username": "a", **(headers or {})})
            r = h.getresponse()
            return r.status, r.read().decode()

        self.assertEqual(req("GET")[0], 200)
        status, page = req("POST", urllib.parse.urlencode({"prompt": "goose"}))
        self.assertEqual(status, 200)
        self.assertIn("Save to the shared set", page)
        self.assertEqual(req("POST", "prompt=x", {"Origin": "https://evil.example"})[0], 403)


del Base  # its own tests run from test_custom_cards

if __name__ == "__main__":
    unittest.main()
