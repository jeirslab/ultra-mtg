"""Card art: the real SQL against sqlite, a canned Scryfall, and the routes on a real local server."""
import http.client
import io
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from socketserver import TCPServer

import art
import portal
from test_portal import CFG, FakeStore

OLD, NEW = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"


def printing(i):
    face = lambda n, s: {"name": n, "image_uris": {k: f"https://cards.scryfall.io/{k}/{s}/{i}.jpg?1" for k in ("small", "large")}}
    return {"id": i, "name": "Delver of Secrets // Insectile Aberration", "layout": "transform",
            "set_name": "Set", "collector_number": "1", "border_color": "borderless",
            "card_faces": [face("Delver of Secrets", "front"), face("Insectile Aberration", "back")],
            "prints_search_uri": "https://api.scryfall.com/cards/search?q=x"}


class Answer(io.BytesIO):
    def __init__(self, body, ctype="application/json"):
        super().__init__(body)
        self.headers = {"Content-Type": ctype}


def scryfall(req, timeout):
    url = req.full_url
    if url.startswith("https://cards.scryfall.io/"):
        return Answer(b"JPEG " + url.encode(), "image/jpeg")
    if "/cards/search" in url:
        return Answer(json.dumps({"data": [printing(NEW), printing(OLD)], "has_more": False}).encode())
    return Answer(json.dumps(printing(OLD)).encode())


class Store(FakeStore):
    def __init__(self):
        super().__init__()
        self.db = sqlite3.connect(":memory:", check_same_thread=False, isolation_level=None)
        art.migrate(self._q)

    def _q(self, _db, sql, args=()):
        cur = self.db.execute(sql.replace("%s", "?"), args)
        return cur.rowcount, cur.fetchall()


class Art(unittest.TestCase):
    def setUp(self):
        self.real = art.SOURCES["scryfall"]
        art.SOURCES["scryfall"] = art.Scryfall(scryfall, gap=0)
        self.s = Store()
        web = tempfile.mkdtemp()
        with open(os.path.join(web, "index.html"), "w") as f:
            f.write("<html><head></head></html>")
        cfg = dict(CFG, webDir=web)
        TCPServer.allow_reuse_address = True
        self.srv = TCPServer(("127.0.0.1", 0), portal.make_handler(portal.Portal(self.s, cfg)))
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        art.SOURCES["scryfall"] = self.real

    def req(self, path, who="alice", body=None, origin=None):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_address[1])
        h = {"X-Authentik-Username": who} if who else {}
        if body is not None:
            h["Content-Type"] = "application/x-www-form-urlencoded"
        if origin:
            h["Origin"] = origin
        c.request("POST" if body is not None else "GET", path, body, h)
        r = c.getresponse()
        return r.status, r.read().decode()

    def test_pick_serve_and_forget(self):
        token = art.token_of(self.s._q, "alice")
        self.assertEqual(token, art.token_of(self.s._q, "alice"))
        url = f"/feed/art/{token}?card=Delver%20of%20Secrets"
        self.assertEqual(self.req(url, who="")[0], 404)  # no pick yet: Cockatrice moves on
        self.assertIn("borderless", self.req("/art?card=delver")[1])
        self.assertIn("Saved your art", self.req("/art", body=f"source=scryfall&id={OLD}")[1])
        self.assertEqual(self.req(url, who=""), (200, f"JPEG https://cards.scryfall.io/large/front/{OLD}.jpg?1"))
        back = self.req(f"/feed/art/{token}?card=Insectile%20Aberration", who="")[1]
        self.assertIn("/large/back/", back)
        self.assertEqual(self.req("/feed/art/wrong?card=Delver%20of%20Secrets", who="")[0], 404)
        got = json.loads(self.req("/web/art-choices.json")[1])
        self.assertEqual(sorted(got["ids"]), [OLD, NEW])
        self.assertIn("/large/back/", got["ids"][NEW]["back"])
        self.assertEqual(json.loads(self.req("/web/art-choices.json", who="bob")[1])["names"], {})
        self.assertIn("/png/front/", art.image_url(self.s._q, "alice", "delver of secrets", "png"))
        self.assertTrue(art.image_url(self.s._q, "bob", "Delver of Secrets").startswith("https://api.scryfall.com/cards/named?"))
        self.req("/art", body="forget=Delver+of+Secrets+%2F%2F+Insectile+Aberration")
        self.assertEqual(self.req(url, who="")[0], 404)

    def test_guards(self):
        self.assertEqual(self.req("/art", who="")[0], 403)
        self.assertEqual(self.req("/art", body=f"source=scryfall&id={OLD}", origin="https://evil.example")[0], 403)
        self.assertIn("Unknown printing", self.req("/art", body="source=scryfall&id=../../x")[1])
        self.assertIn("Unknown source", self.req("/art", body=f"source=local&id={OLD}")[1])
        real = art.Scryfall(scryfall, gap=0)
        self.assertRaises(ValueError, real.fetch, "http://127.0.0.1/x")
        self.assertRaises(ValueError, real._json, "https://evil.example/")

    def test_webatrice_hooks(self):
        self.assertIn("art-sw.js", self.req("/web/")[1])
        self.assertIn("api.scryfall.com", self.req("/web/art-sw.js")[1])
        self.assertIn("/feed/art/", self.req("/")[1])


if __name__ == "__main__":
    unittest.main()
