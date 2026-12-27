"""plugin.py: the Claude Code plugin's token check and AI seat."""
import json
import unittest

import plugin
import portal
from test_portal import CFG, FakeStore


class SeatStore(FakeStore):
    """FakeStore plus the ai_seats table, by the three statements plugin.py runs."""

    def __init__(self):
        super().__init__()
        self.seats = {}

    def _q(self, db, sql, args=()):
        if sql.startswith("SELECT cockatrice_name FROM ai_seats"):
            return 0, [(self.seats[args[0]],)] if args[0] in self.seats else []
        if sql.startswith("SELECT 1 FROM ai_seats"):
            return 0, [(1,)] if args[0] in self.seats.values() else []
        if sql.startswith("INSERT INTO ai_seats"):
            self.seats[args[0]] = args[1]
            return 1, []
        if "cockatrice_decklist_files" in sql:
            return 0, [d[:2] + (d[3],) for d in self.decks_.get(args[0], [])]
        raise AssertionError(sql)


PCFG = {**CFG, "pluginUserinfoUrl": "https://auth.example/userinfo/", "pluginGroups": ["mtg"], "roomName": "Room"}


def fetch_as(user, groups):
    def fetch(url, token):
        assert url == PCFG["pluginUserinfoUrl"] and token == "tok"
        return {"preferred_username": user, "name": user.title(), "groups": groups}
    return fetch


class Player(unittest.TestCase):
    def test_needs_a_bearer(self):
        with self.assertRaises(plugin.PluginError) as e:
            plugin.player(PCFG, "", fetch_as("alice", ["mtg"]))
        self.assertEqual(e.exception.code, 401)

    def test_off_without_userinfo_url(self):
        with self.assertRaises(plugin.PluginError) as e:
            plugin.player(CFG, "Bearer tok", fetch_as("alice", ["mtg"]))
        self.assertEqual(e.exception.code, 503)

    def test_needs_an_allowed_group(self):
        with self.assertRaises(plugin.PluginError) as e:
            plugin.player(PCFG, "Bearer tok", fetch_as("mallory", ["lab-guests"]))
        self.assertEqual(e.exception.code, 403)

    def test_allowed(self):
        self.assertEqual(plugin.player(PCFG, "Bearer tok", fetch_as("alice", ["lab-guests", "mtg"])), ("alice", "Alice"))


class Seat(unittest.TestCase):
    def setUp(self):
        self.s = SeatStore()
        self.p = portal.Portal(self.s, PCFG)

    def test_first_call_makes_the_seat_from_the_players_cockatrice_name(self):
        self.s.links["alice"] = "Ally"
        out = plugin.post_seat(self.p, "alice", "Alice")
        self.assertEqual((out["seat"], out["cockatrice"]), ("Ally-ai", "Ally"))
        self.assertTrue(portal.check_password(out["password"], self.s.user_hash("Ally-ai")))
        self.assertEqual(out["server"], {"host": "play.example", "port": 443, "room": "Room"})

    def test_without_a_cockatrice_account_the_username_is_used(self):
        self.assertEqual(plugin.post_seat(self.p, "bob", "Bob")["seat"], "bob-ai")

    def test_each_call_sets_a_new_password(self):
        first = plugin.post_seat(self.p, "alice", "Alice")["password"]
        second = plugin.post_seat(self.p, "alice", "Alice")
        self.assertEqual(second["seat"], "alice-ai")
        self.assertTrue(portal.check_password(second["password"], self.s.user_hash("alice-ai")))
        self.assertFalse(portal.check_password(first, self.s.user_hash("alice-ai")))

    def test_a_deleted_seat_account_is_made_again(self):
        plugin.post_seat(self.p, "alice", "Alice")
        del self.s.users_["alice-ai"]
        out = plugin.post_seat(self.p, "alice", "Alice")
        self.assertTrue(portal.check_password(out["password"], self.s.user_hash("alice-ai")))

    def test_a_taken_name_is_refused(self):
        self.s.create_user("alice-ai", "x", "")
        with self.assertRaises(plugin.PluginError) as e:
            plugin.post_seat(self.p, "alice", "Alice")
        self.assertEqual(e.exception.code, 409)

    def test_long_names_fit(self):
        self.s.links["alice"] = "a" * portal.MAX_NAME
        self.assertEqual(len(plugin.post_seat(self.p, "alice", "Alice")["seat"]), portal.MAX_NAME)

    def test_a_seat_cannot_be_linked_as_someones_own_account(self):
        pw = plugin.post_seat(self.p, "alice", "Alice")["password"]
        kind, _ = self.p.account_post("/account/link", "alice", "", {"name": "alice-ai", "password": pw})
        self.assertEqual(kind, "err")


class Handle(unittest.TestCase):
    def setUp(self):
        self.p = portal.Portal(SeatStore(), PCFG)
        self.real, plugin.userinfo = plugin.userinfo, fetch_as("alice", ["mtg"])

    def tearDown(self):
        plugin.userinfo = self.real

    def test_whoami_has_no_password(self):
        code, body, _ = plugin.handle(self.p, "GET", "/plugin/whoami", "Bearer tok")
        out = json.loads(body)
        self.assertEqual((code, out["user"], out["seat"]), (200, "alice", None))
        self.assertNotIn("password", out)

    def test_seat_then_whoami(self):
        self.assertEqual(plugin.handle(self.p, "POST", "/plugin/seat", "Bearer tok")[0], 200)
        self.assertEqual(json.loads(plugin.handle(self.p, "GET", "/plugin/whoami", "Bearer tok")[1])["seat"], "alice-ai")

    def test_decks_are_the_players_own(self):
        cod = '<cockatrice_deck><deckname>%s</deckname><zone name="main"><card number="1" name="Bear"%s/></zone></cockatrice_deck>'
        mine, burn = cod % ("Bears", ' commander="1"'), cod % ("Burn", "")
        self.p.store.decks_ = {"Ally": [(1, "a", None, mine, None), (2, "b", None, burn, None), (3, "c", None, "junk", None)],
                               "Bob": [(4, "d", None, cod % ("Secret", ""), None)]}
        ask = lambda: json.loads(plugin.handle(self.p, "GET", "/plugin/decks", "Bearer tok")[1])["decks"]
        self.assertEqual(ask(), [])  # no Cockatrice account yet
        self.p.store.links["alice"] = "Ally"
        self.assertEqual(ask(), [{"name": "Bears", "commander": True, "cod": mine}, {"name": "Burn", "commander": False, "cod": burn}])

    def test_unknown(self):
        self.assertEqual(plugin.handle(self.p, "GET", "/plugin/seat", "Bearer tok")[0], 404)
        self.assertEqual(plugin.handle(self.p, "POST", "/plugin/seat", "")[0], 401)


if __name__ == "__main__":
    unittest.main()
