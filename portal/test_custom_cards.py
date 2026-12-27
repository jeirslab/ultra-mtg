"""Custom cards against sqlite standing in for MariaDB, plus the upload and feed routes on a real local server."""
import http.client
import io
import json
import os
import sqlite3
import struct
import tempfile
import threading
import unittest
import xml.etree.ElementTree as ET
import zipfile
from socketserver import TCPServer

import cards_api
import custom_cards as cc
import portal


class SqliteStore:
    def __init__(self):
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        cc.migrate(self)
        self.db.execute("CREATE TABLE ai_seats (authentik_user TEXT, cockatrice_name TEXT)")  # the portal's ban check

    def link_of(self, who): return None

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


SYMBOL = {"symbol": "{W}", "svg_uri": "https://svgs.scryfall.io/card-symbols/W.svg", "english": "one white mana",
          "colors": ["W"], "mana_value": 1, "appears_in_mana_costs": True}
ELVES = {"name": "Llanowar Elves", "mana_cost": "{G}", "type_line": "Creature \u2014 Elf Druid", "oracle_text": "{T}: Add {G}.",
         "power": "1", "toughness": "1", "colors": ["G"], "artist": "K",
         "image_uris": {"art_crop": "https://cards.scryfall.io/art_crop/front/6/a/x.jpg?1"}}


def scryfall(url):
    if "cards/named" in url:
        if "Llanowar" not in url:
            raise OSError("404")
        return ELVES
    if url.endswith("/sets"):
        return {"data": [{"code": "dsk", "name": "Duskmourn"}]}
    if url.endswith("/symbology"):
        return {"data": [SYMBOL]}
    return {"data": [url.rsplit("/", 1)[1]]}


class Api(Http):
    def setUp(self):
        real, cards_api.fetch_json = cards_api.fetch_json, scryfall
        self.addCleanup(setattr, cards_api, "fetch_json", real)
        cards_api._official.clear()
        super().setUp()

    def api(self, method, path, who="a", body=None, files=None, admin=False, headers=None):
        h = {"X-Authentik-Username": who, **({"X-Authentik-Groups": "platform-admins"} if admin else {}), **(headers or {})}
        data = None
        if files is not None:
            data = b""
            for k, v in files.items():
                extra = '; filename="f"' if isinstance(v, bytes) else ""
                data += f'--B\r\nContent-Disposition: form-data; name="{k}"{extra}\r\n\r\n'.encode()
                data += (v if isinstance(v, bytes) else v.encode()) + b"\r\n"
            data, h["Content-Type"] = data + b"--B--\r\n", "multipart/form-data; boundary=B"
        elif body is not None:
            data, h["Content-Type"] = json.dumps(body), "application/json"
        status, out = self.req(method, "/api/" + path, data, h)
        return status, json.loads(out) if out[:1] == b"{" else out

    def save(self, card, who="a", card_id="", **kw):
        return self.api("POST", "cards" + ("/" + card_id if card_id else ""), who,
                        files={"card": json.dumps(card), "image": kw.pop("image", png())}, **kw)

    CARD = {"name": "Grandma\nMoss", "cost": "{2}{W}{G/U}", "types": ["Legendary", "Creature"], "subs": ["Elf"],
            "keywords": ["Vigilance"], "text": "Draw a card.", "flavor": "Sit.", "pt": "2/3", "set": "cmg",
            "zoom": 99, "border": "plaid", "owner": "mallory", "hidden": True}

    def test_create_update_delete_and_feed(self):
        status, out = self.save(self.CARD)
        self.assertEqual(status, 200, out)
        card = out["card"]
        self.assertEqual((card["creator"], card["hidden"], card["zoom"], card["border"], card["set"], card["mv"]),
                         ("a", False, 3, "black", "CMG", 4))
        self.assertEqual((card["types"], card["supertypes"], card["name"]), (["Legendary", "Creature"], ["Legendary"], "Grandma\nMoss"))
        xml = ET.fromstring(self.req("GET", "/feed/custom/cards.xml")[1]).find("cards")[0]
        self.assertEqual((xml.findtext("name"), xml.findtext("text"), xml.findtext("prop/manacost"), xml.findtext("prop/type")),
                         ("Grandma Moss", "Vigilance\nDraw a card.", "2W{G/U}", "Legendary Creature \u2014 Elf"))
        url = xml.find("set").get("picURL")
        self.assertIn(".png?v=", url)
        self.assertEqual(self.req("GET", url.removeprefix("https://h.example")), (200, png()))
        cid = card["id"]
        self.assertEqual(self.save(self.CARD, "b", cid)[0], 403)
        self.assertEqual(self.save(self.CARD, "b")[0], 400)  # the name is taken
        status, out = self.save({**self.CARD, "name": "Moss"}, card_id=cid, image=JPG)
        self.assertEqual((status, out["card"]["name"], out["card"]["id"]), (200, "Moss", cid))
        self.assertEqual([n for n in os.listdir(self.dir) if n.startswith(cid)], [cid + ".jpg"])
        self.assertEqual(self.api("DELETE", "cards/" + cid, "b")[0], 403)
        self.assertEqual(self.api("DELETE", "cards/" + cid, "z", admin=True)[0], 200)
        self.assertEqual(self.api("GET", "cards/" + cid)[0], 404)
        self.assertEqual([n for n in os.listdir(self.dir) if n.startswith(cid)], [])

    def test_refusals(self):
        for bad in ({"name": ""}, {"cost": "<img>"}, {"set": "../x"}, {"set": "M21"},
                    {"art": "https://evil.example/a.jpg"}, {"art": "https://cards.scryfall.io/a.jpg');x:url('"},
                    {"text": "x" * 601}, {"types": "Creature"}):
            self.assertEqual(self.save({**self.CARD, **bad})[0], 400, bad)
        self.assertEqual(self.save(self.CARD, image=b"<svg/>")[0], 400)
        self.assertEqual(self.save(self.CARD, headers={"Origin": "https://evil.example"})[0], 403)
        self.assertEqual(self.api("POST", "cards", files={"card": "[]", "image": png()})[0], 400)
        self.assertEqual(os.listdir(self.dir).count("catalog.json"), 0)

    def test_variant_keeps_the_real_card(self):
        sent = {"name": "Auntie Fern", "variantOf": "Llanowar Elves", "flavor": "Hi.", "cost": "{9}", "text": "Win.", "set": "CMG"}
        status, out = self.save(sent)
        self.assertEqual(status, 200, out)
        card = out["card"]
        self.assertEqual((card["cost"], card["text"], card["pt"], card["flavor"], card["colorKey"], card["variantOf"]),
                         ("{G}", "{T}: Add {G}.", "1/1", "Hi.", ["G"], "Llanowar Elves"))
        self.assertEqual(self.save({**sent, "name": "llanowar elves"})[0], 400)
        self.assertEqual(self.save({**sent, "variantOf": "Nope"})[0], 400)

    def test_community_filters_and_moderation(self):
        self.save({"name": "Bolt", "cost": "{R}", "types": ["Instant"], "text": "Zap.", "set": "CMG"})
        self.save(self.CARD, "b")
        self.c.create_card("old", {"name": "Upload", "type_line": "Artifact", "mana_cost": "3"}, png())
        names = lambda q, **kw: [c["name"] for c in self.api("GET", "cards?" + q, **kw)[1]["cards"]]
        self.assertEqual(names("sort=name"), ["Bolt", "Grandma\nMoss", "Upload"])
        self.assertEqual(names("colors=R"), ["Bolt"])
        self.assertEqual(names("colors=WG&mode=all"), ["Grandma\nMoss"])
        self.assertEqual(names("colors=W&mode=exact"), [])
        self.assertEqual(names("mv=3&op=%3E%3D&sort=mv"), ["Upload", "Grandma\nMoss"])
        self.assertEqual(names("type=Instant&text=zap&creator=a&set=CMG&q=bol"), ["Bolt"])
        self.assertEqual(names("text=vigil"), ["Grandma\nMoss"])
        old = self.api("GET", "cards?q=upload")[1]["cards"][0]
        self.assertEqual((old["uploaded"], old["cost"], old["types"]), (True, "{3}", ["Artifact"]))
        self.assertEqual(self.api("POST", f"cards/{old['id']}/hidden", "a", {"hidden": True})[0], 403)
        self.assertEqual(self.api("POST", f"cards/{old['id']}/hidden", "z", {"hidden": True}, admin=True)[0], 200)
        self.assertEqual(names("q=upload"), [])
        self.assertEqual(names("q=upload", admin=True), ["Upload"])
        self.assertEqual(self.api("GET", "cards/" + old["id"], "b")[0], 404)
        self.assertEqual([c["name"] for c in self.api("GET", "cards/mine", "old")[1]["cards"]], ["Upload"])

    def test_named_set_reaches_the_feed(self):
        ok = self.api("POST", "catalog/sets", body={"code": "jnk", "name": "Junkie & Friends"})
        self.assertEqual((ok[0], ok[1]["code"], ok[1]["name"]), (200, "JNK", "Junkie & Friends"))
        cat = self.api("GET", "catalog")[1]
        self.assertEqual((cat["setNames"], cat["mine"]["sets"]), ({"JNK": "Junkie & Friends"}, ["JNK"]))
        self.assertEqual(self.api("POST", "catalog/sets", "b", body={"code": "JNK", "name": "Mine"})[0], 403)
        self.assertEqual(self.api("POST", "catalog/sets", "b", body={"code": "JNK"})[1]["name"], "Junkie & Friends")
        self.assertEqual(self.api("POST", "catalog/sets", "b", body={"code": "JNK", "name": "Fixed"}, admin=True)[0], 200)
        self.assertEqual(self.api("POST", "catalog/sets", body={"code": "JNK", "name": "Mine again"})[0], 200)
        self.assertEqual(self.api("POST", "catalog/sets", body={"code": "CSTM", "name": "No"})[0], 403)
        self.assertEqual(self.api("POST", "catalog/sets", body={"code": "toolong"})[0], 400)
        self.assertEqual(self.save({**self.CARD, "set": "JNK"})[1]["card"]["set"], "JNK")
        feed = ET.fromstring(self.req("GET", "/feed/custom/cards.xml")[1])
        self.assertEqual((feed.findtext("sets/set/name"), feed.findtext("sets/set/longname")), ("JNK", "Mine again"))

    def test_art_catalog_and_entries(self):
        status, out = self.api("POST", "cards/art", files={"image": JPG})
        self.assertEqual(status, 200, out)
        self.assertEqual(self.api("GET", out["url"].removeprefix("/api/"), "b")[1], JPG)
        self.assertEqual(self.api("GET", "cards/art/../../etc/passwd")[0], 404)
        self.assertEqual(self.api("POST", "cards/art", files={"image": b"GIF89a"})[0], 400)
        for _ in range(5):
            self.api("POST", "cards/art", files={"image": JPG})
        self.assertEqual(self.api("POST", "cards/art", files={"image": JPG})[0], 400)  # cap: 2 per allowed card
        self.assertEqual(self.api("POST", "catalog/custom", body={"kind": "types", "value": "Potluck"})[0], 200)
        self.assertEqual(self.api("POST", "catalog/custom", body={"kind": "sets", "value": "dsk"})[0], 200)  # no catalog yet
        cat = self.api("GET", "catalog")[1]
        self.assertEqual((cat["keywords"], cat["sets"][0]["code"], cat["symbols"][0]["s"], cat["mine"]["types"]),
                         (["keyword-abilities", "keyword-actions"], "DSK", "W", ["Potluck"]))
        self.assertEqual(cat["subtypes"]["Creature"], ["creature-types"])
        self.assertEqual(self.api("GET", "catalog", "b")[1]["mine"]["types"], [])
        self.assertEqual(self.api("POST", "catalog/custom", body={"kind": "sets", "value": "DSK"})[0], 400)
        self.assertEqual(self.save({**self.CARD, "set": "DSK"})[0], 400)  # a real set, now that the list is in
        self.assertEqual(self.api("DELETE", "catalog/custom", "b", body={"kind": "types", "value": "Potluck"})[0], 200)
        self.assertIn("Potluck", self.api("GET", "catalog")[1]["mine"]["types"])         # only your own list
        self.assertEqual(self.api("DELETE", "catalog/custom", body={"kind": "types", "value": "Potluck"})[0], 200)
        self.assertEqual(self.api("GET", "catalog")[1]["mine"]["types"], [])
        self.assertEqual(self.api("GET", "cards/chat")[1], {"available": False})
        self.assertEqual(self.api("POST", "cards/chat", body={"log": [{"you": True, "text": "hi"}]})[0], 503)
        self.assertEqual(self.api("GET", "cards/maker")[1], {"available": False})
        self.assertEqual(self.api("POST", "cards/maker", body={"prompt": "x"})[0], 503)


class Maker(unittest.TestCase):
    def test_house_card_fills_the_editor(self):
        c = cc.CustomCards(SqliteStore(), {"customDir": tempfile.mkdtemp()})
        card = {"name": "Goose", "mana_cost": "1W", "type_line": "Creature \u2014 Bird", "pt": "2/2", "text": "Flying", "art": "a goose"}

        class Fake:
            custom, cfg = c, {"x": 1}

            def generate(self, who, prompt):
                return {"card": card, "art": JPG}
        r = type("R", (), {"portal": type("P", (), {"custom": c, "maker": Fake()}), "who": "a", "body": {"prompt": "goose"}})
        got = cards_api.post_maker(r)["card"]
        self.assertEqual((got["cost"], got["types"], got["subs"]), ("{1}{W}", ["Creature"], ["Bird"]))
        self.assertTrue(cards_api.ART.fullmatch(got["art"]))


class Migration(unittest.TestCase):
    def test_existing_rows_gain_the_columns(self):
        s = SqliteStore.__new__(SqliteStore)
        s.db = sqlite3.connect(":memory:")
        s.db.execute("CREATE TABLE custom_cards (id, owner, name, set_code, mana_cost, type_line, pt, text, ext,"
                     " hidden DEFAULT 0, created_at DEFAULT CURRENT_TIMESTAMP)")
        s.db.execute("INSERT INTO custom_cards (id, owner, name, set_code, mana_cost, type_line, pt, text, ext)"
                     " VALUES ('0123456789abcdef','a','Old','CSTM','1U','Creature \u2014 Owl','1/1','Flying','png')")
        cc.migrate(s)
        cc.migrate(s)
        card = cards_api.view(cards_api.rows(cc.CustomCards(s, {}))[0], "a")
        self.assertEqual((card["cost"], card["subs"], card["uploaded"], card["image"][-8:]), ("{1}{U}", ["Owl"], True, ".png?v=0"))


if __name__ == "__main__":
    unittest.main()
