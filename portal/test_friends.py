"""Friend groups and the home feed, over HTTP, against SQLite standing in for MariaDB."""
import datetime
import http.client
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from socketserver import TCPServer

import portal
import test_portal
import friends
import proxies

COD = ('<cockatrice_deck><zone name="main"><card number="2" name="Sol Ring"/><card number="30" name="Mountain"/>'
       '</zone></cockatrice_deck>')


class SqlStore(test_portal.FakeStore):
    """FakeStore plus _q for the tables proxies.py and friends.py own, and servatrice's they read."""
    def __init__(self):
        super().__init__()
        self.db = sqlite3.connect(":memory:", check_same_thread=False, isolation_level=None)
        self.lock = threading.Lock()  # one connection, many request threads
        self.db.executescript(
            "CREATE TABLE cockatrice_users (id INTEGER PRIMARY KEY, name TEXT);"
            "CREATE TABLE cockatrice_decklist_files (id INTEGER, id_user INTEGER, name TEXT, upload_time TEXT, content TEXT);"
            "CREATE TABLE ai_seats (authentik_user TEXT, cockatrice_name TEXT);"  # the portal's ban check
            "CREATE TABLE cockatrice_games (id INTEGER, descr TEXT, game_types TEXT, time_started TEXT, time_finished TEXT);"
            "CREATE TABLE cockatrice_games_players (id_game INTEGER, player_name TEXT);"
            "CREATE TABLE custom_cards (id TEXT, owner TEXT, name TEXT, set_code TEXT DEFAULT 'CSTM', mana_cost TEXT DEFAULT '2W',"
            " type_line TEXT DEFAULT 'Creature', pt TEXT DEFAULT '', text TEXT DEFAULT '', ext TEXT DEFAULT 'png',"
            " hidden INTEGER DEFAULT 0, created_at TEXT DEFAULT CURRENT_TIMESTAMP, data TEXT, updated_at INTEGER DEFAULT 0);")
        self.db.executescript("ATTACH ':memory:' AS ultra_mtg; CREATE TABLE ultra_mtg.moxfield_decks (file_id INTEGER, source TEXT);")
        friends.migrate(self)
        proxies.migrate(self)

    def _q(self, db, sql, args=()):
        with self.lock:
            cur = self.db.execute(sql.replace("%s", "?"), args)
            return cur.rowcount, cur.fetchall()

    def add_player(self, who, name, decks=()):
        self.create_user(name, "h", "")
        self.link(who, name)
        uid = self.db.execute("INSERT INTO cockatrice_users (name) VALUES (?)", (name,)).lastrowid
        now = str(datetime.datetime.now())[:19]
        for deck_id, title in decks:
            self.db.execute("INSERT INTO cockatrice_decklist_files VALUES (?,?,?,?,?)", (deck_id, uid, title, now, COD))
        self.decks_[name] = [(d, t, now, COD, None) for d, t in decks]

    def game(self, gid, players, finished=True):
        now = str(datetime.datetime.now())[:19]
        self.db.execute("INSERT INTO cockatrice_games VALUES (?,?,?,?,?)",
                        (gid, "friday", "Commander", now, now if finished else None))
        self.db.executemany("INSERT INTO cockatrice_games_players VALUES (?,?)", [(gid, p) for p in players])


class Server(unittest.TestCase):
    def setUp(self):
        self.s = SqlStore()
        self.p = portal.Portal(self.s, {**test_portal.CFG, "customDir": tempfile.mkdtemp()})
        self.p.lookup = test_portal.lookup
        self.srv = TCPServer(("127.0.0.1", 0), portal.make_handler(self.p))
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def call(self, method, path, body=None, who="eve", headers=None):
        h = {"X-Authentik-Username": who, "Content-Type": "application/json", **(headers or {})}
        c = http.client.HTTPConnection(*self.srv.server_address)
        c.request(method, path, None if body is None else json.dumps(body), h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, json.loads(data) if r.getheader("Content-Type") == "application/json" else data

    def card(self, card_id, owner, name, hidden=0):
        self.s.db.execute("INSERT INTO custom_cards (id, owner, name, hidden) VALUES (?,?,?,?)",
                          (card_id, owner, name, hidden))


class Groups(Server):
    def setUp(self):
        super().setUp()
        self.s.add_player("eve", "Eve1")
        self.s.add_player("bob", "Bob1", decks=[(5, "Goblins")])
        self.s.add_player("sam", "Sam1")

    def group(self):
        gid = self.call("POST", "/api/groups", {"name": " Friday  <b> "})[1]["id"]
        mine = self.call("GET", "/api/groups")[1]["groups"][0]
        self.assertEqual((mine["id"], mine["name"], mine["owner"], len(mine["invite"])), (gid, "Friday <b>", True, 32))
        return gid, mine["invite"]

    def test_join_revoke_leave(self):
        gid, token = self.group()
        self.assertEqual(self.call("POST", "/api/groups/join", {"token": token, "preview": True}, who="bob")[1]["joined"], False)
        self.assertEqual(self.call("GET", "/api/groups", who="bob")[1]["groups"], [])
        self.assertEqual(self.call("POST", "/api/groups/join", {"token": token.swapcase()}, who="bob")[0], 404)
        for bad in (None, "", "é" * 32, ["x"]):
            self.assertEqual(self.call("POST", "/api/groups/join", {"token": bad}, who="bob")[0], 404)
        self.assertEqual(self.call("POST", "/api/groups/join", {"token": token}, who="bob")[0], 200)
        self.call("POST", "/api/groups/join", {"token": token}, who="bob")
        self.assertEqual([m["name"] for m in self.call("GET", "/api/groups")[1]["groups"][0]["members"]].count("Bob1"), 1)
        self.assertEqual(self.call("POST", f"/api/groups/{gid}/revoke", {}, who="bob")[0], 403)
        self.assertEqual(self.call("POST", f"/api/groups/{gid}/revoke", {})[0], 200)
        self.assertEqual(self.call("POST", "/api/groups/join", {"token": token}, who="sam")[0], 404)
        self.call("POST", f"/api/groups/{gid}/leave", {})
        self.assertTrue(self.call("GET", "/api/groups", who="bob")[1]["groups"][0]["owner"])  # ownership passes on
        self.call("POST", f"/api/groups/{gid}/leave", {}, who="bob")
        self.assertEqual(self.s.db.execute("SELECT COUNT(*) FROM friend_groups").fetchone()[0], 0)

    def test_outsiders_and_cross_site(self):
        gid, _ = self.group()
        for method, path in (("GET", f"/api/groups/{gid}/feed"), ("GET", f"/api/groups/{gid}/decks/5"),
                             ("POST", f"/api/groups/{gid}/leave")):
            self.assertEqual(self.call(method, path, {} if method == "POST" else None, who="sam")[0], 404)
        self.assertEqual(self.call("POST", "/api/groups", {"name": "x"}, headers={"Origin": "https://evil.example"})[0], 403)
        self.assertEqual(self.call("POST", "/api/groups", {"name": ""})[0], 400)

    def test_feed_follows_share_settings(self):
        gid, token = self.group()
        self.call("POST", "/api/groups/join", {"token": token}, who="bob")
        self.card("a" * 16, "bob", "Snack")
        self.card("b" * 16, "bob", "Secret", hidden=1)
        self.card("c" * 16, "sam", "Outsider")
        self.s.game(1, ["Eve1", "Bob1", "stranger"])
        self.s.game(2, ["Bob1"])                              # alone: nobody played anybody
        self.s.game(3, ["Bob1", "Eve1"], finished=False)      # still running
        self.s.game(4, ["Sam1", "Eve1"])                      # not in the group
        feed = lambda: self.call("GET", f"/api/groups/{gid}/feed")[1]["events"]
        got = sorted(feed(), key=lambda e: e["kind"])
        self.assertEqual([(e["kind"], e["who"]) for e in got], [("cards", "Bob1"), ("games", "Bob1")])  # decks off
        self.assertEqual(got[1]["text"], "played a Commander game with you and someone else")
        self.assertEqual(got[1]["detail"], "friday, 3 players")
        self.assertNotIn("user", got[1])
        self.assertEqual(self.call("GET", f"/api/groups/{gid}/decks/5")[0], 404)
        share = {"results": False, "replays": False, "cards": False, "decks": True}
        self.assertEqual(self.call("PUT", "/api/groups/share", share, who="bob")[0], 200)
        self.assertEqual(self.call("GET", "/api/groups", who="bob")[1]["share"], share)
        self.assertEqual([(e["kind"], e["detail"]) for e in feed()], [("decks", "Goblins, 32 cards")])
        self.assertEqual(self.call("GET", f"/api/groups/{gid}/decks/5")[1]["name"], "Goblins")
        shared = lambda q, who="eve": [d["name"] for d in self.call("GET", "/api/groups/decks?q=" + q, who=who)[1]["decks"]]
        self.assertEqual(shared("gob"), ["Goblins"])
        self.assertEqual(shared("elves"), [])
        self.assertEqual(shared("gob", who="sam"), [])  # not in the group
        self.assertEqual(shared("", who="bob"), [])     # not your own
        self.s.db.execute("INSERT INTO moxfield_decks VALUES (5, 'moxfield')")
        self.assertEqual(len(feed()), 1)  # synced from their own profile
        self.s.db.execute("UPDATE moxfield_decks SET source='moxfield:SomeCreator'")
        self.assertEqual(feed(), [])  # someone else's deck, which they only follow
        self.assertEqual(self.call("PUT", "/api/groups/share", {"results": "no"})[0], 400)


if __name__ == "__main__":
    unittest.main()
