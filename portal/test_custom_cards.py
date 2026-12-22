"""Custom cards against sqlite standing in for MariaDB, plus the upload and feed routes on a real local server."""
import http.client
import io
import os
import sqlite3
import struct
import tempfile
import threading
import unittest
import xml.etree.ElementTree as ET
import zipfile
from socketserver import TCPServer

import custom_cards as cc
import portal


class SqliteStore:
    def __init__(self):
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        cc.migrate(self)

    def _q(self, _db, sql, args=()):
        cur = self.db.execute(sql.replace("%s", "?"), args)
        return cur.rowcount, cur.fetchall()


def png(w=10, h=14, extra=b"\r\n--x\n\r\x00\xff"):
    return b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + struct.pack(">II", w, h) + extra


JPG = b"\xff\xd8\xff\xe0\x00\x04ab\xff\xc0\x00\x0b\x08\x00\x0e\x00\x0a\x01\x01\x11\x00\xff\xd9"
TOKENS = ('<?xml version="1.0"?><cockatrice_carddatabase version="4"><cards>\n<card><name>Soldier</name>'
          '<set>M21</set><token>1</token></card>\n</cards></cockatrice_carddatabase>\n')
FIELDS = {"name": "Owl <&> Sage", "mana_cost": "{2}{W}{G/U}", "type_line": "Creature \u2014 Bird", "pt": "2/3",
          "text": "Flying\nDraw a card & smile.", "set_code": "owl"}


class Base(unittest.TestCase):
    def setUp(self):
        self.dir, self.feed = tempfile.mkdtemp(), tempfile.mkdtemp()
        with open(os.path.join(self.feed, "tokens.xml"), "w") as f:
            f.write(TOKENS)
        self.cfg = {"customDir": self.dir, "feedDir": self.feed, "host": "h.example", "customMaxPerUser": 3,
                    "adminGroups": ["platform-admins"], "title": "t", "logoutUrl": "/x"}
        self.c = cc.CustomCards(SqliteStore(), self.cfg)


class Logic(Base):
    def test_images(self):
        self.assertEqual(cc.image_type(png()), "png")
        self.assertEqual(cc.image_type(JPG), "jpg")
        for bad in (b"", b"<svg/>", b"GIF89a....", png(9000, 1), png() + b"0" * cc.MAX_IMAGE, b"\xff\xd8\xff"):
            self.assertRaises(cc.CardError, cc.image_type, bad)

    def test_create_validates(self):
        for bad in ({"name": ""}, {"name": "x" * 101}, {"mana_cost": "<b>"}, {"set_code": "../a"}, {"set_code": "m21"}):
            self.assertRaises(cc.CardError, self.c.create_card, "a", {**FIELDS, **bad}, png())
        self.c.create_card("a", FIELDS, png())
        self.assertRaises(cc.CardError, self.c.create_card, "b", {"name": "owl <&> sage"}, png())
        self.c.create_card("a", {"name": "B"}, JPG)
        self.c.create_card("a", {"name": "C"}, JPG)
        self.assertRaises(cc.CardError, self.c.create_card, "a", {"name": "D"}, JPG)
        self.assertEqual(len(os.listdir(self.dir)), 3)

    def test_feed_xml_and_moderation(self):
        self.assertEqual(self.c.merged_tokens(TOKENS), TOKENS)
        card = self.c.create_card("a", FIELDS, png())
        root = ET.fromstring(self.c.merged_tokens(TOKENS))
        self.assertEqual([e.findtext("name") for e in root.find("cards")], ["Soldier", "Owl <&> Sage"])
        got = root.find("cards")[1]
        self.assertEqual((got.findtext("prop/manacost"), got.findtext("prop/cmc"), got.findtext("prop/colors"),
                          got.findtext("prop/maintype"), got.findtext("tablerow")), ("2W{G/U}", "4", "WUG", "Creature", "2"))
        self.assertEqual(got.find("set").get("picURL"), f"https://h.example/feed/custom/pics/{card['id']}.png")
        self.assertEqual(root.findtext("sets/set/name"), "OWL")
        ET.fromstring(self.c.cards_xml())
        self.assertEqual(self.c.post("b", False, {"action": "delete", "id": card["id"]})[0], "err")
        self.assertEqual(self.c.post("a", False, {"action": "hide", "id": card["id"]})[0], "err")
        self.assertEqual(self.c.post("z", True, {"action": "hide", "id": card["id"]})[0], "ok")
        self.assertNotIn("Owl", self.c.cards_xml())
        self.assertNotIn("Owl", self.c.page("b", False))
        self.assertIn("Owl", self.c.page("a", False))
        self.assertEqual(self.c.post("a", False, {"action": "delete", "id": card["id"]})[0], "ok")
        self.assertEqual(os.listdir(self.dir), [])

    def test_zip_set(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("s/set.xml", "<cockatrice_carddatabase><cards><card><name>Ab</name><set>ZZZ</set>"
                       "<manacost>1R</manacost><type>Instant</type></card><card><name>No Image</name></card>"
                       "</cards></cockatrice_carddatabase>")
            z.writestr("s/pics/Ab.full.jpg", JPG)
        added, errors = self.c.import_zip("a", buf.getvalue())
        self.assertEqual((added, len(errors)), (1, 1))
        self.assertEqual(self.c.list_cards()[0]["set_code"], "ZZZ")
        bomb = io.BytesIO()
        with zipfile.ZipFile(bomb, "w") as z:
            z.writestr("a.xml", '<!DOCTYPE a [<!ENTITY b "c">]><a/>')
        for bad in (b"not a zip", bomb.getvalue()):
            self.assertRaises(cc.CardError, self.c.import_zip, "a", bad)


class Http(Base):
    def setUp(self):
        super().setUp()
        p = portal.Portal(self.c.store, self.cfg)
        TCPServer.allow_reuse_address = True
        self.srv = TCPServer(("127.0.0.1", 0), portal.make_handler(p))
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def req(self, method, path, body=None, headers=None):
        h = http.client.HTTPConnection("127.0.0.1", self.srv.server_address[1], timeout=10)
        h.request(method, path, body, headers or {})
        r = h.getresponse()
        return r.status, r.read()

    def test_upload_then_public_feed(self):
        body = b""
        for k, v in {**FIELDS, "action": "add"}.items():
            body += f'--B\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
        body += (b'--B\r\nContent-Disposition: form-data; name="image"; filename="a.png"\r\n'
                 b"Content-Type: image/png\r\n\r\n" + png() + b"\r\n--B--\r\n")
        ctype = {"Content-Type": "multipart/form-data; boundary=B"}
        self.assertEqual(self.req("POST", "/custom", body, ctype)[0], 403)
        status, out = self.req("POST", "/custom", body, {**ctype, "X-Authentik-Username": "a"})
        self.assertEqual(status, 200)
        self.assertIn(b"added.", out)
        card = self.c.list_cards()[0]
        self.assertEqual(self.req("GET", f"/feed/custom/pics/{card['id']}.png"), (200, png()))
        self.assertIn(b"Sage", self.req("GET", "/feed/tokens.xml")[1])
        self.assertIn(b"Sage", self.req("GET", "/feed/custom/cards.xml")[1])
        self.c.set_hidden(card["id"], True)
        self.assertEqual(self.req("GET", f"/feed/custom/pics/{card['id']}.png")[0], 404)
        self.assertEqual(self.req("GET", "/feed/custom/pics/../../etc/passwd")[0], 404)


if __name__ == "__main__":
    unittest.main()
