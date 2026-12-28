"""Portal logic against an in-memory store, plus the HTTP guards on a real local server."""
import http.client
import io
import json
import os
import tempfile
import threading
import unittest
from unittest import mock
from socketserver import TCPServer

import api
import custom_cards
import deck_links
import portal


class FakeStore:
    def __init__(self):
        self.users_ = {}   # name -> [hash, admin, active]
        self.links = {}    # authentik user -> cockatrice name
        self.admins = set()  # seen_admins
        self.settings = {}  # (authentik user, key) -> value
        self.decks_ = {}   # cockatrice name -> [(id, name, uploaded, .cod, from Moxfield)]

    def see_admin(self, who, is_admin): (self.admins.add if is_admin else self.admins.discard)(who)
    def ban_of(self, name): return None
    def decks(self, who): return self.decks_.get(self.links.get(who), [])
    def brackets(self, who): return {}
    def _q(self, db, sql, args=()): return 0, []  # plugin.py's ai_seats: none here

    def settings_of(self, who): return {k: v for (w, k), v in self.settings.items() if w == who}

    def set_setting(self, who, k, v):
        if v: self.settings[(who, k)] = v
        else: self.settings.pop((who, k), None)

    def link_of(self, who): return self.links.get(who)
    def owner_of(self, name): return next((w for w, n in self.links.items() if n == name), None)
    def link(self, who, name): self.links[who] = name
    def user_hash(self, name): return self.users_[name][0] if name in self.users_ else None
    def create_user(self, name, h, email): self.users_[name] = [h, 0, 1]

    def set_hash(self, name, h):
        if name not in self.users_: return 0
        self.users_[name][0] = h; return 1

    def set_flag(self, name, col, val):
        if name not in self.users_: return 0
        self.users_[name][1 if col == "admin" else 2] = val; return 1

    def delete_user(self, name):
        self.links = {w: n for w, n in self.links.items() if n != name}
        return 1 if self.users_.pop(name, None) else 0

    def users(self):
        return [(n, a, act, "2026-12-21", self.owner_of(n)) for n, (h, a, act) in self.users_.items()]


FEED, WEB = tempfile.mkdtemp(), tempfile.mkdtemp()
os.makedirs(os.path.join(WEB, "assets"))
for _name in ("index.html", "assets/app-1.js"):
    with open(os.path.join(WEB, _name), "w") as _f:
        _f.write("x")
CFG = {"feedDir": FEED, "webDir": WEB, "host": "portal.example", "title": "ultra-mtg", "playHost": "play.example", "lanHost": "10.0.0.1", "logoutUrl": "/logout",
       "adminGroups": ["platform-admins"], "ticketUrl": "https://t.example/",
       "apps": [{"name": "Forge", "url": "https://forge.example", "description": "vs AI", "status": "live", "ticket": "LAB-11"},
                {"name": "Proxies", "url": None, "description": "print", "status": "planned", "ticket": "LAB-13"}]}


class Logic(unittest.TestCase):
    def setUp(self):
        self.s = FakeStore()
        self.p = portal.Portal(self.s, CFG)

    def test_hash_roundtrip_and_salt(self):
        h = portal.compute_hash("hunter22", "A" * 16)
        self.assertTrue(h.startswith("A" * 16))
        self.assertTrue(portal.check_password("hunter22", h))
        self.assertFalse(portal.check_password("hunter23", h))
        self.assertFalse(portal.check_password("x", ""))

    def test_names(self):
        self.assertTrue(portal.valid_name("jeir"))
        self.assertFalse(portal.valid_name("ab"))
        self.assertFalse(portal.valid_name("_jeir"))
        self.assertFalse(portal.valid_name("je ir"))

    def test_create_then_change_password(self):
        kind, _ = self.p.account_post("/account/create", "alice", "a@x", {"name": "alice", "password": "password1", "confirm": "password1"})
        self.assertEqual(kind, "ok")
        self.assertEqual(self.s.link_of("alice"), "alice")
        self.assertEqual(self.p.account_post("/account/create", "alice", "", {"name": "other", "password": "password1", "confirm": "password1"})[0], "err")
        self.assertEqual(self.p.account_post("/account/password", "alice", "", {"password": "newpass99", "confirm": "newpass99"})[0], "ok")
        self.assertTrue(portal.check_password("newpass99", self.s.user_hash("alice")))

    def test_create_refuses_taken_and_mismatch(self):
        self.s.create_user("bobby", portal.compute_hash("pw123456", portal.gen_salt()), "")
        self.assertEqual(self.p.account_post("/account/create", "bob", "", {"name": "bobby", "password": "password1", "confirm": "password1"})[0], "err")
        self.assertEqual(self.p.account_post("/account/create", "bob", "", {"name": "bob2x", "password": "password1", "confirm": "password2"})[0], "err")

    def test_link_needs_the_password_and_one_owner(self):
        self.s.create_user("carol", portal.compute_hash("pw123456", portal.gen_salt()), "")
        self.assertEqual(self.p.account_post("/account/link", "carol", "", {"name": "carol", "password": "wrong"})[0], "err")
        self.assertEqual(self.p.account_post("/account/link", "carol", "", {"name": "carol", "password": "pw123456"})[0], "ok")
        self.assertEqual(self.p.account_post("/account/link", "mallory", "", {"name": "carol", "password": "pw123456"})[0], "err")

    def test_admin_actions(self):
        self.s.create_user("dave1", "x", "")
        self.assertEqual(self.p.admin_post({"action": "setpw", "name": "dave1", "password": "brandnew1"})[0], "ok")
        self.assertTrue(portal.check_password("brandnew1", self.s.user_hash("dave1")))
        self.assertEqual(self.p.admin_post({"action": "setpw", "name": "nobody", "password": "brandnew1"})[0], "err")
        self.assertEqual(self.p.admin_post({"action": "promote", "name": "dave1"})[0], "ok")
        self.assertEqual(self.s.users_["dave1"][1], 1)
        self.assertEqual(self.p.admin_post({"action": "ban", "name": "dave1"})[0], "ok")
        self.assertEqual(self.s.users_["dave1"][2], 0)
        self.assertEqual(self.p.admin_post({"action": "delete", "name": "dave1"})[0], "ok")
        self.assertNotIn("dave1", self.s.users_)

    def test_web_session(self):
        base = {"name": "ultra-mtg", "host": "play.example", "port": "443"}
        self.assertEqual(self.p.web_session("eve"), base)                                   # no account: server only
        self.s.create_user("eve1", "SALTSALTSALTSALThash", ""); self.s.link("eve", "eve1")
        self.assertEqual(self.p.web_session("eve"), {**base, "userName": "eve1", "hashedPassword": "SALTSALTSALTSALThash"})

    def test_settings(self):
        self.assertEqual(self.p.settings_post("eve", {"moxfield_user": "eve<script>"})[0], "err")
        self.assertEqual(self.s.settings, {})
        self.assertEqual(self.p.settings_post("eve", {"moxfield_user": " Eve_Decks "})[0], "ok")
        self.assertEqual(self.s.settings_of("eve"), {"moxfield_user": "Eve_Decks"})
        self.p.settings_post("eve", {"moxfield_user": ""})
        self.assertEqual(self.s.settings, {})                                               # empty clears it

    def test_pages_escape(self):
        self.s.create_user("<b>x", "h", "")
        self.assertNotIn("<b>x", self.p.admin("root"))

    def test_feed_status(self):
        self.assertIn("Not downloaded", portal.Portal(FakeStore(), {**CFG, "feedDir": "/nonexistent"}).feed_status())
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "meta.json"), "w") as f:
            json.dump({"version": "5.3.0+20261221", "updated": 0}, f)
        self.assertEqual(portal.Portal(FakeStore(), {**CFG, "feedDir": d}).feed_status(), "MTGJSON 5.3.0+20261221, updated 1970-01-01.")


class DeckImport(unittest.TestCase):
    def test_only_the_deck_sites(self):
        self.assertEqual(deck_links.deck_api_url(" https://www.moxfield.com/decks/aB_c-1 "),
                         ("moxfield.com", "https://api2.moxfield.com/v3/decks/all/aB_c-1"))
        self.assertEqual(deck_links.deck_api_url("https://archidekt.com/decks/42/my_deck?x=1")[1],
                         "https://archidekt.com/api/decks/42/")
        for bad in ("", "moxfield.com/decks/a", "http://moxfield.com/decks/a", "file:///etc/passwd",
                    "https://evil.example/decks/1", "https://moxfield.com.evil.example/decks/a",
                    "https://moxfield.com@evil.example/decks/a", "https://evil.example@moxfield.com/decks/a",
                    "https://moxfield.com:8080/decks/a", "https://moxfield.com/decks/../users",
                    "https://archidekt.com/decks/abc"):
            with self.assertRaises(ValueError, msg=bad):
                deck_links.deck_api_url(bad)

    def test_moxfield_text(self):
        def card(name, layout="normal", s="tmp", cn="1"):
            return {"quantity": 1, "card": {"name": name, "layout": layout, "set": s, "cn": cn}}
        deck = {"commanders": {"a": card("Atraxa")},
                "mainboard": {"b": card("Ral // Ral, Leyline Prodigy", "transform"),
                              "c": card("Fire // Ice", "split", cn="12†")},
                "sideboard": {"d": card("Duress")}, "maybeboard": {"e": card("Nope")}}
        self.assertEqual(deck_links.deck_text("moxfield.com", deck),
                         "Commander\n1 Atraxa (TMP) 1\n\nDeck\n1 Ral (TMP) 1\n1 Fire // Ice\n\nSideboard\n1 Duress (TMP) 1\n")

    def test_archidekt_text(self):
        def card(name, cats):
            return {"quantity": 2, "categories": cats, "card": {"oracleCard": {"name": name}, "edition": {}}}
        deck = {"categories": [{"name": "Maybeboard", "includedInDeck": False},
                               {"name": "Sideboard", "includedInDeck": False}],
                "cards": [card("Boss", ["Commander"]), card("Elf", ["Ramp"]), card("Side", ["Sideboard"]),
                          card("Nope", ["Maybeboard"]), card("Loose", None)]}
        self.assertEqual(deck_links.deck_text("archidekt.com", deck),
                         "Commander\n2 Boss\n\nDeck\n2 Elf\n2 Loose\n\nSideboard\n2 Side\n")
        # A renamed commander category is still the premier one.
        deck = {"deckFormat": 3, "categories": [{"name": "Dog", "isPremier": True, "includedInDeck": True}],
                "cards": [card("Boss", ["Dog"]), card("Elf", ["Ramp"])]}
        self.assertEqual(deck_links.deck_text("archidekt.com", deck), "Commander\n2 Boss\n\nDeck\n2 Elf\n")

    def test_fetch_caps_and_errors(self):
        link = "https://moxfield.com/decks/a"
        for body in (b"x" * (deck_links.DECK_MAX_BYTES + 1), b"<html>", b"[]", b"{}"):
            with self.assertRaises(ValueError):
                deck_links.fetch_deck(link, lambda req, timeout: io.BytesIO(body))
        uid = "a624d656-207d-4e73-b615-59e7cf64ad64"
        self.assertEqual(deck_links.deck_ids("moxfield.com", {"mainboard": {"x": {"card": {"set": "otj", "cn": "273", "scryfall_id": uid}}, "y": {"card": {}}}}), {"OTJ 273": uid})
        self.assertEqual(deck_links.deck_ids("archidekt.com", {"cards": [{"card": {"uid": uid, "collectorNumber": "9", "edition": {"editioncode": "ddt"}}}]}), {"DDT 9": uid})
        self.assertIsNone(deck_links._NoRedirect().redirect_request(None, None, 302, "", {}, "https://evil.example"))


class Http(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = TCPServer(("127.0.0.1", 0), portal.make_handler(portal.Portal(FakeStore(), CFG)))
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown(); cls.srv.server_close()

    def req(self, method, path, headers, body=""):
        c = http.client.HTTPConnection(*self.srv.server_address)
        c.request(method, path, body, headers)
        r = c.getresponse(); r.read(); c.close()
        return r.status

    def test_guards(self):
        self.assertEqual(self.req("GET", "/", {}), 403)                                        # no Authentik headers
        self.assertEqual(self.req("GET", "/", {"X-Authentik-Username": "eve"}), 200)
        self.assertEqual(self.req("GET", "/admin", {"X-Authentik-Username": "eve"}), 403)      # not an admin
        self.assertEqual(self.req("GET", "/admin", {"X-Authentik-Username": "root", "X-Authentik-Groups": "users|platform-admins"}), 200)
        h = {"X-Authentik-Username": "eve", "Host": "portal.example", "Origin": "https://evil.example",
             "Content-Type": "application/x-www-form-urlencoded"}
        self.assertEqual(self.req("POST", "/account/password", h, "password=x"), 403)           # cross-site
        self.assertEqual(self.req("GET", "/healthz", {}), 200)
        me = {"X-Authentik-Username": "eve"}
        for name in portal.STATIC:
            self.assertEqual(self.req("GET", "/static/" + name, me), 200)
        self.assertEqual(self.req("GET", "/static/../portal.py", me), 404)                       # only the look's files
        self.assertEqual(self.req("GET", "/static/portal.css", {}), 403)
        for name in ("", "logo", "mock.js", "data.js", "theme.js", "mock.css", "mark-b.svg", "fonts/card-name.woff2", "fonts/inter.woff2"):
            self.assertEqual(self.req("GET", "/mockup/" + name, me), 200, name)
        self.assertEqual(self.req("GET", "/mockup", me), 302)
        for name in ("nope.js", "fonts", "../portal.css", "../../portal.py"):
            self.assertEqual(self.req("GET", "/mockup/" + name, me), 404, name)
        self.assertEqual(self.req("GET", "/mockup/", {}), 403)

    def test_web(self):
        me = {"X-Authentik-Username": "eve"}
        self.assertEqual(self.req("GET", "/web/", {}), 403)                                    # needs sign-in
        self.assertEqual(self.req("GET", "/web/session.json", {}), 403)
        self.assertEqual(self.req("GET", "/web/", me), 200)
        self.assertEqual(self.req("GET", "/web/assets/app-1.js", me), 200)
        self.assertEqual(self.req("GET", "/web/session.json", me), 200)
        self.assertEqual(self.req("GET", "/web/../" + os.path.basename(FEED) + "/x", me), 404)  # stays in webDir
        self.assertEqual(self.req("GET", "/web/nope.js", me), 404)

    def test_deck_import_guards(self):
        me = {"X-Authentik-Username": "eve"}
        self.assertEqual(self.req("GET", "/web/deck-import?url=https://moxfield.com/decks/a", {}), 403)
        self.assertEqual(self.req("GET", "/web/deck-import?url=http://127.0.0.1/", me), 400)

    def test_feed_needs_no_sign_in(self):
        self.assertEqual(self.req("GET", "/feed/tokens.xml", {}), 503)                         # not downloaded yet
        with open(os.path.join(FEED, "tokens.xml"), "w") as f:
            f.write("<cockatrice_carddatabase/>")
        self.assertEqual(self.req("GET", "/feed/tokens.xml", {}), 200)
        self.assertEqual(self.req("GET", "/feed/../portal.py", {}), 404)                       # only the feed files
        self.assertEqual(self.req("POST", "/feed/tokens.xml", {}), 403)                        # POST still needs sign-in

COD = ('<?xml version="1.0"?><cockatrice_deck version="1"><deckname>Goblins</deckname><format>commander</format>'
       '<zone name="main"><card number="1" name="Krenko, Mob Boss" commander="1" setShortName="FDN" collectorNumber="1"/>'
       '<card number="30" name="Mountain"/><card number="1" name="My Goose"/></zone>'
       '<zone name="side"><card number="2" name="Duress"/></zone></cockatrice_deck>')


class Moxfield:
    def last(self, who): return "Last sync: fine"
    def post(self, who): return ("ok", "Sync started.") if who == "eve" else ("err", "A sync was just started; give it a minute.")
    def post_one(self, who, file_id):
        if (who, file_id) != ("eve", 8):
            raise ValueError("That deck is not synced from Moxfield.")
        return 9, "Updated from Moxfield."
    def subscriptions(self, who): return [{"site": "archidekt", "name": who, "decks": 2}]
    def subscribe(self, who, site, name): return f"{who} {site} {name}"
    def unsubscribe(self, who, site, name): raise ValueError("You do not subscribe to that creator.")


def lookup(identifiers):
    out = []
    for i in identifiers:
        if i.get("name") == "Krenko, Mob Boss" or i.get("set") == "fdn":
            out.append({"name": "Krenko, Mob Boss", "set": "fdn", "collector_number": "1", "cmc": 4.0, "mana_cost": "{2}{R}{R}",
                        "type_line": "Legendary Creature", "color_identity": ["R"], "image_uris": {"normal": "n", "art_crop": "a"}})
        if i.get("name") == "Mountain":
            out.append({"name": "Mountain", "type_line": "Basic Land", "color_identity": ["R"], "image_uris": {"normal": "m"}})
    return out


class Api(unittest.TestCase):
    def setUp(self):
        self.s = FakeStore()
        self.p = portal.Portal(self.s, {**CFG, "avatarDir": tempfile.mkdtemp()})
        self.p.moxfield, self.p.lookup = Moxfield(), lookup
        self.p.custom.dir = ""  # FakeStore has no custom cards table
        self.srv = TCPServer(("127.0.0.1", 0), portal.make_handler(self.p))
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def call(self, method, path, body=None, who="eve", headers=None):
        h = {"X-Authentik-Username": who} if who else {}
        if isinstance(body, dict):
            body, h["Content-Type"] = json.dumps(body), "application/json"
        h.update(headers or {})
        c = http.client.HTTPConnection(*self.srv.server_address)
        c.request(method, path, body, h)
        r = c.getresponse()
        data = r.read()
        c.close()
        if r.getheader("Content-Type") == "application/json":
            data = json.loads(data)
        return r.status, data

    def account(self):
        self.s.create_user("eve1", portal.compute_hash("pw123456", portal.gen_salt()), "")
        self.s.link("eve", "eve1")

    def test_me(self):
        code, me = self.call("GET", "/api/me", headers={"X-Authentik-Name": "Eve", "X-Authentik-Groups": "platform-admins"})
        self.assertEqual(code, 200)
        self.assertEqual((me["user"], me["name"], me["isAdmin"], me["cockatrice"], me["avatar"], me["moxfield"]),
                         ("eve", "Eve", True, None, None, "Last sync: fine"))
        self.assertEqual(me["feedUrl"], "https://portal.example/feed/AllPrintings.json.xz")

    def test_latest_release(self):
        class Res:
            def __init__(self, url): self.url = url
            def __enter__(self): return self
            def __exit__(self, *a): pass
            def geturl(self): return self.url
        answers, asked = [Res("https://github.com/o/r/releases/tag/v2026.12.27.2"), OSError("down"), Res("https://github.com/o/r/releases")], []
        def open_(req, timeout):
            asked.append((req.get_method(), req.full_url))
            a = answers.pop(0)
            if isinstance(a, Exception): raise a
            return a
        go = lambda: api.latest_release("https://github.com/o/r", open_, start=lambda f: f())
        with mock.patch.dict(api._release, {"tag": "", "at": float("-inf"), "busy": False}):
            self.assertEqual(api.latest_release(""), "")                    # no repository: nothing asked
            self.assertEqual((go(), go()), ("v2026.12.27.2", "v2026.12.27.2"))  # the second is cached
            self.assertEqual(asked, [("HEAD", "https://github.com/o/r/releases/latest")])
            for _ in range(2):                                                  # a failure, then no release: the last tag stays
                api._release["at"] = float("-inf")
                self.assertEqual(go(), "v2026.12.27.2")
            self.assertEqual(len(asked), 3)
        self.assertEqual(self.call("GET", "/api/me")[1]["release"], "")     # the test config has no repoUrl

    def test_only_a_request_with_groups_changes_seen_admins(self):
        for headers, is_admin, seen in (({"X-Authentik-Groups": "platform-admins"}, True, {"eve"}), ({}, False, {"eve"}),
                                        ({"X-Authentik-Groups": "users"}, False, set()), ({}, False, set()),
                                        ({"X-Authentik-Groups": "users|platform-admins"}, True, {"eve"}), ({"X-Authentik-Groups": ""}, False, set())):
            code, me = self.call("GET", "/api/me", headers=headers)
            self.assertEqual((code, me["isAdmin"], self.s.admins), (200, is_admin, seen), headers)
        self.assertEqual(self.call("GET", "/api/bans")[0], 403)  # and without groups there are no admin rights

    def test_auth_and_origin(self):
        for method, path, _limit in [("GET", "/api/me", 0), ("GET", "/api/decks", 0), ("PUT", "/api/settings", 0), ("POST", "/api/avatar", 0)]:
            self.assertEqual(self.call(method, path, {} if method != "GET" else None, who="")[0], 403, path)
        for headers in ({"Origin": "https://evil.example", "Host": "portal.example"}, {"Sec-Fetch-Site": "cross-site"},
                        {"Sec-Fetch-Site": "same-site"}, {"Origin": "null", "Host": "portal.example"}):
            for method, path in (("PUT", "/api/settings"), ("POST", "/api/account/create"), ("DELETE", "/api/settings"),
                                 ("POST", "/api/avatar"), ("POST", "/api/moxfield/sync")):
                self.assertEqual(self.call(method, path, {"moxfield_user": "x"}, headers=headers)[0], 403, (method, path, headers))
        self.assertEqual(self.s.settings, {})
        ok = {"Origin": "https://portal.example", "Host": "portal.example", "Sec-Fetch-Site": "same-origin"}
        self.assertEqual(self.call("PUT", "/api/settings", {"moxfield_user": "x"}, headers=ok)[0], 200)
        # a cross-site form cannot send these types, and other bodies are refused
        self.assertEqual(self.call("PUT", "/api/settings", "moxfield_user=y", headers={"Content-Type": "application/x-www-form-urlencoded"})[0], 415)
        self.assertEqual(self.call("GET", "/api/nope")[0], 404)
        self.assertEqual(self.call("DELETE", "/api/settings")[0], 404)
        self.assertEqual(self.call("DELETE", "/custom")[0], 405)

    def test_settings(self):
        self.assertEqual(self.call("PUT", "/api/settings", {"moxfield_user": "Eve_Decks"}), (200, {"message": "Settings saved."}))
        self.assertEqual(self.call("PUT", "/api/settings", {"moxfield_user": "<x>"})[0], 400)
        self.assertEqual(self.call("PUT", "/api/settings", "[1]", headers={"Content-Type": "application/json"})[0], 400)
        self.assertEqual(self.call("PUT", "/api/settings", "{", headers={"Content-Type": "application/json"})[0], 400)
        self.assertEqual(self.s.settings_of("eve"), {"moxfield_user": "Eve_Decks"})

    def test_sync(self):
        self.assertEqual(self.call("POST", "/api/moxfield/sync", {}), (200, {"message": "Sync started."}))
        self.assertEqual(self.call("POST", "/api/moxfield/sync", {}, who="bob")[0], 400)

    def test_subscriptions(self):
        self.assertEqual(self.call("GET", "/api/subscriptions")[1], {"subscriptions": [{"site": "archidekt", "name": "eve", "decks": 2}]})
        body = {"site": "archidekt", "name": "Creator"}
        self.assertEqual(self.call("POST", "/api/subscriptions", body), (200, {"message": "eve archidekt Creator"}))
        self.assertEqual(self.call("DELETE", "/api/subscriptions", body)[0], 400)
        self.assertEqual(self.call("POST", "/api/subscriptions", body, headers={"Sec-Fetch-Site": "cross-site"})[0], 403)

    def test_sync_one_deck(self):
        self.assertEqual(self.call("POST", "/api/moxfield/sync/8", {}), (200, {"message": "Updated from Moxfield.", "id": 9}))
        self.assertEqual(self.call("POST", "/api/moxfield/sync/8", {}, who="bob"),
                         (400, {"error": "That deck is not synced from Moxfield."}))

    def test_account_create(self):
        body = {"name": "eve1", "password": "password1", "confirm": "password1"}
        self.assertEqual(self.call("POST", "/api/account/create", body)[0], 200)
        self.assertEqual(self.s.link_of("eve"), "eve1")
        self.assertEqual(self.call("POST", "/api/account/create", body)[0], 400)
        self.assertEqual(self.call("POST", "/api/account/create", {"name": 5, "password": []}, who="bob")[0], 400)

    def test_account_link(self):
        self.s.create_user("carol", portal.compute_hash("pw123456", portal.gen_salt()), "")
        self.assertEqual(self.call("POST", "/api/account/link", {"name": "carol", "password": "nope"})[0], 400)
        self.assertEqual(self.call("POST", "/api/account/link", {"name": "carol", "password": "pw123456"})[0], 200)

    def test_account_password(self):
        self.account()
        self.assertEqual(self.call("POST", "/api/account/password", {"password": "newpass99", "confirm": "newpass99"})[0], 200)
        self.assertTrue(portal.check_password("newpass99", self.s.user_hash("eve1")))

    def test_decks(self):
        self.assertEqual(self.call("GET", "/api/decks")[1], {"cockatrice": [], "synced": []})
        self.account()
        self.s.decks_["eve1"] = [(7, "Goblins", "2026-12-20 10:00:00", COD, None), (8, "Synced", "2026-12-21 10:00:00", COD, "moxfield"),
                                (9, "Theirs", "2026-12-21 10:00:00", COD, "archidekt:Creator")]
        got = self.call("GET", "/api/decks")[1]
        self.assertEqual([(d["id"], d["cards"], d["format"]) for d in got["cockatrice"]], [(7, 32, "Commander")])
        self.assertEqual([(d["id"], d["source"], d["creator"]) for d in got["synced"]], [(8, "moxfield", ""), (9, "archidekt", "Creator")])

    def test_deck(self):
        self.account()
        self.s.decks_["eve1"] = [(7, "Goblins", "2026-12-20 10:00:00", COD, None)]
        code, deck = self.call("GET", "/api/decks/7")
        self.assertEqual(code, 200)
        cards = {c["name"]: c for c in deck["cards"]}
        self.assertEqual((cards["Krenko, Mob Boss"]["commander"], cards["Krenko, Mob Boss"]["mv"], cards["Krenko, Mob Boss"]["art"]), (True, 4, "a"))
        self.assertEqual((cards["Mountain"]["qty"], cards["Mountain"]["type"]), (30, "Basic Land"))
        self.assertEqual((cards["Duress"]["side"], cards["Duress"]["img"], deck["count"], deck["note"]), (True, "", 32, ""))
        self.assertEqual(self.call("GET", "/api/decks/7", who="bob")[0], 404)  # not theirs
        self.assertEqual(self.call("GET", "/api/decks/99")[0], 404)

        def down(_ids):
            raise ValueError("Could not reach Scryfall.")
        api._cards.clear()
        self.p.lookup = down
        self.assertIn("Scryfall", self.call("GET", "/api/decks/7")[1]["note"])
        self.assertEqual(api.cod_cards("<!DOCTYPE x><a/>"), [])

    def test_brewers(self):
        self.account()
        self.s.create_user("unlinked", "h", "")
        self.assertEqual(self.call("GET", "/api/brewers?q=EV")[1], {"brewers": [{"name": "eve1", "avatar": None}]})
        self.assertEqual(self.call("GET", "/api/brewers?q=unl")[1], {"brewers": []})

    def upload(self, data, who="eve"):
        body = (b'--B\r\nContent-Disposition: form-data; name="image"; filename="../x.png"\r\nContent-Type: image/png\r\n\r\n'
                + data + b"\r\n--B--\r\n")
        return self.call("POST", "/api/avatar", body, who, {"Content-Type": "multipart/form-data; boundary=B"})

    def test_avatar(self):
        png = b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + (64).to_bytes(4, "big") * 2 + b"\x08\x06\0\0\0"
        self.assertEqual(self.upload(b"<svg onload=alert(1)>")[0], 400)
        self.assertEqual(self.upload(png + b"\0" * (custom_cards.MAX_IMAGE + 1))[0], 400)
        too_long = str(custom_cards.MAX_IMAGE + api.MAX_BODY + 1)  # refused on the header, before the body
        self.assertEqual(self.call("POST", "/api/avatar", None, headers={"Content-Length": too_long})[0], 413)
        code, out = self.upload(png)
        self.assertEqual(code, 200)
        self.assertEqual(self.call("GET", out["avatar"], who="bob"), (200, png))   # any signed-in player
        self.assertEqual(self.call("GET", out["avatar"], who="")[0], 403)
        self.assertEqual(self.call("GET", "/api/avatar/" + "0" * 20)[0], 404)
        self.assertEqual(self.call("POST", "/api/avatar", {"image": "x"})[0], 400)

    def test_old_routes_and_app(self):
        for path, to in (("/settings", "/#/settings"), ("/account/password", "/#/settings"), ("/moxfield/sync", "/#/settings"), ("/art", "/#/art")):
            c = http.client.HTTPConnection(*self.srv.server_address)
            c.request("GET", path, headers={"X-Authentik-Username": "eve"})
            r = c.getresponse()
            self.assertEqual((r.status, r.getheader("Location")), (302, to), path)
            c.close()
        form = {"Content-Type": "application/x-www-form-urlencoded"}
        self.assertEqual(self.call("POST", "/settings", "moxfield_user=old", headers=form)[0], 303)
        self.assertEqual(self.s.settings_of("eve"), {"moxfield_user": "old"})
        self.assertIn(b"/app/views.js", self.call("GET", "/")[1])
        for name in os.listdir(os.path.join(portal.STATIC_DIR, "app")):
            if name not in ("fonts", "vendor", "img"):
                self.assertEqual(self.call("GET", "/app/" + name)[0], 200, name)
        self.assertEqual(self.call("GET", "/app/vendor/html-to-image.js")[0], 200)
        self.assertEqual(self.call("GET", "/app/img/forge.webp")[0], 200)
        self.assertEqual(self.call("GET", "/app/../portal.css")[0], 404)
        self.assertEqual(self.call("GET", "/app/app.js", who="")[0], 403)
        self.assertIn(b"unregister", self.call("GET", "/web/art-sw.js")[1])


if __name__ == "__main__":
    unittest.main()
