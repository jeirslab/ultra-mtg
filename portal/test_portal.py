"""Portal logic against an in-memory store, plus the HTTP guards on a real local server."""
import http.client
import io
import json
import os
import tempfile
import threading
import unittest
from socketserver import TCPServer

import portal


class FakeStore:
    def __init__(self):
        self.users_ = {}   # name -> [hash, admin, active]
        self.links = {}    # authentik user -> cockatrice name
        self.settings = {}  # (authentik user, key) -> value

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
        self.assertIn("href='https://moxfield.com/users/Eve_Decks'", self.p.hub("eve", "", False))
        self.p.settings_post("eve", {"moxfield_user": ""})
        self.assertEqual(self.s.settings, {})                                               # empty clears it

    def test_pages_escape(self):
        self.s.create_user("<b>x", "h", "")
        self.assertNotIn("<b>x", self.p.admin("root"))
        hub = self.p.hub("eve", "Eve", False)
        self.assertIn("<a href='https://forge.example'>Forge</a>", hub)                   # live app linked
        self.assertIn("<td>Proxies</td>", hub)                                             # planned app: no link yet
        self.assertIn("<a href='https://t.example/LAB-13'>LAB-13</a>", hub)


class DeckImport(unittest.TestCase):
    def test_only_the_deck_sites(self):
        self.assertEqual(portal.deck_api_url(" https://www.moxfield.com/decks/aB_c-1 "),
                         ("moxfield.com", "https://api.moxfield.com/v2/decks/all/aB_c-1"))
        self.assertEqual(portal.deck_api_url("https://archidekt.com/decks/42/my_deck?x=1")[1],
                         "https://archidekt.com/api/decks/42/")
        for bad in ("", "moxfield.com/decks/a", "http://moxfield.com/decks/a", "file:///etc/passwd",
                    "https://evil.example/decks/1", "https://moxfield.com.evil.example/decks/a",
                    "https://moxfield.com@evil.example/decks/a", "https://evil.example@moxfield.com/decks/a",
                    "https://moxfield.com:8080/decks/a", "https://moxfield.com/decks/../users",
                    "https://archidekt.com/decks/abc"):
            with self.assertRaises(ValueError, msg=bad):
                portal.deck_api_url(bad)

    def test_moxfield_text(self):
        def card(name, layout="normal", s="tmp", cn="1"):
            return {"quantity": 1, "card": {"name": name, "layout": layout, "set": s, "cn": cn}}
        deck = {"commanders": {"a": card("Atraxa")},
                "mainboard": {"b": card("Ral // Ral, Leyline Prodigy", "transform"),
                              "c": card("Fire // Ice", "split", cn="12†")},
                "sideboard": {"d": card("Duress")}, "maybeboard": {"e": card("Nope")}}
        self.assertEqual(portal.deck_text("moxfield.com", deck),
                         "Commander\n1 Atraxa (TMP) 1\n\nDeck\n1 Ral (TMP) 1\n1 Fire // Ice\n\nSideboard\n1 Duress (TMP) 1\n")

    def test_archidekt_text(self):
        def card(name, cats):
            return {"quantity": 2, "categories": cats, "card": {"oracleCard": {"name": name}, "edition": {}}}
        deck = {"categories": [{"name": "Maybeboard", "includedInDeck": False},
                               {"name": "Sideboard", "includedInDeck": False}],
                "cards": [card("Boss", ["Commander"]), card("Elf", ["Ramp"]), card("Side", ["Sideboard"]),
                          card("Nope", ["Maybeboard"]), card("Loose", None)]}
        self.assertEqual(portal.deck_text("archidekt.com", deck),
                         "Commander\n2 Boss\n\nDeck\n2 Elf\n2 Loose\n\nSideboard\n2 Side\n")

    def test_fetch_caps_and_errors(self):
        link = "https://moxfield.com/decks/a"
        for body in (b"x" * (portal.DECK_MAX_BYTES + 1), b"<html>", b"[]", b"{}"):
            with self.assertRaises(ValueError):
                portal.fetch_deck(link, lambda req, timeout: io.BytesIO(body))
        self.assertIsNone(portal._NoRedirect().redirect_request(None, None, 302, "", {}, "https://evil.example"))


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

    def test_hub_shows_feed(self):
        p = portal.Portal(FakeStore(), CFG)
        self.assertIn("https://portal.example/feed/AllPrintings.json.xz", p.hub("eve", "", False))
        with open(os.path.join(FEED, "meta.json"), "w") as f:
            json.dump({"version": "5.3.0+20261221", "updated": 0}, f)
        self.assertIn("MTGJSON 5.3.0+20261221, updated 1970-01-01", p.hub("eve", "", False))


if __name__ == "__main__":
    unittest.main()
