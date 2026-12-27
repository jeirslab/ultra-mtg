import json
import unittest
from unittest import mock

import api
import bans
import plugin
import portal
from test_portal import CFG, FakeStore


class Store(FakeStore):
    def __init__(self):
        super().__init__()
        self.rows, self.seats, self.admins = {}, {}, set()

    def see_admin(self, who, is_admin): (self.admins.add if is_admin else self.admins.discard)(who)
    def is_seen_admin(self, who): return who in self.admins
    def bans(self): return list(self.rows.values())
    def ban_of(self, name): return self.rows.get(name.lower())
    def lift_ban(self, name): self.rows.pop(name.lower(), None)

    def _q(self, db, sql, args=()):  # plugin.py's ai_seats
        if "ai_seats" in sql and sql.startswith("SELECT cockatrice_name"):
            return 0, [(self.seats[args[0]],)] if args[0] in self.seats else []
        if "ai_seats" in sql:
            return 0, [(w,) for w, n in self.seats.items() if n == args[0]]
        return 0, []


class Server:
    def __init__(self, store): self.store = store
    def close(self): pass

    def ban(self, name, minutes, by, reason):
        self.store.rows[name.lower()] = {"name": name, "reason": reason, "by": by, "since": 0,
                                         "until": minutes * 60 or None}


class Bans(unittest.TestCase):
    def setUp(self):
        self.s = Store()
        self.p = portal.Portal(self.s, {**CFG, "bots": ["ultra-bot"]})
        for who, name in (("boss", "Boss"), ("eve", "Eve1"), ("second", "Second"), ("ultra-bot", "ultra-bot")):
            self.s.create_user(name, "h", "")
            self.s.link(who, name)
        self.s.create_user("cadm", "h", "")
        self.s.set_flag("cadm", "admin", 1)
        self.s.create_user("eve-ai", "h", "")
        self.s.seats["eve"] = "eve-ai"
        self.s.see_admin("second", True)
        patch = mock.patch.object(bans, "moderator", lambda p: Server(p.store))
        patch.start()
        self.addCleanup(patch.stop)

    def call(self, fn, who="boss", admin=True, **body):
        return fn(api.Req(self.p, who, "", "", admin, {}, body))

    def refused(self, code, fn, **kw):
        with self.assertRaises(api.ApiError) as e:
            self.call(fn, **kw)
        self.assertEqual(e.exception.code, code)

    def test_admin_only(self):
        for fn in (bans.get_bans, bans.post_ban, bans.delete_ban):
            self.refused(403, fn, who="eve", admin=False, name="Boss", minutes=0, reason="x")
        self.assertEqual(self.s.rows, {})

    def test_who_cannot_be_banned(self):
        for name in ("boss", "second", "cadm", "ultra-bot"):
            self.refused(400, bans.post_ban, name=name, minutes=0, reason="x")
        self.assertEqual(self.call(bans.get_bans)["players"], ["Eve1", "eve-ai"])

    def test_bad_input(self):
        for body in ({"minutes": -1}, {"minutes": "0"}, {"minutes": True}, {"reason": " "}, {"reason": "x" * 256}):
            self.refused(400, bans.post_ban, **{"name": "Eve1", "minutes": 0, "reason": "x", **body})
        self.refused(404, bans.post_ban, name="nobody", minutes=0, reason="x")
        self.assertEqual(self.s.rows, {})

    def test_ban_covers_the_seat_and_lifts(self):
        self.call(bans.post_ban, name="eve1", minutes=60, reason="cheating")
        self.assertEqual(sorted(r["name"] for r in self.s.bans()), ["Eve1", "eve-ai"])
        self.assertEqual(bans.of_player(self.p, "eve")["reason"], "cheating")
        self.assertIsNone(bans.of_player(self.p, "boss"))
        with mock.patch.object(plugin, "player", lambda cfg, auth: ("eve", "Eve")):
            self.assertEqual(plugin.handle(self.p, "POST", "/plugin/seat", "")[0], 403)
        self.call(bans.delete_ban, name="eve-ai")
        self.assertEqual(self.s.rows, {})
        self.refused(404, bans.delete_ban, name="Eve1")

    def test_server_down_is_said(self):
        with mock.patch.object(bans, "moderator", side_effect=OSError("down")):
            self.refused(503, bans.post_ban, name="Eve1", minutes=0, reason="x")

    def test_banned_page_escapes(self):
        body = portal.banned_page({"reason": "<script>", "until": None})
        self.assertIn("permanently", body)
        self.assertNotIn("<script>", body)


if __name__ == "__main__":
    unittest.main()
