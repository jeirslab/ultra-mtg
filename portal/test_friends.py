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
import owned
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
            "CREATE TABLE cockatrice_replays (id INTEGER, id_game INTEGER, replay BLOB);"
            "CREATE TABLE custom_cards (id TEXT, owner TEXT, name TEXT, set_code TEXT DEFAULT 'CSTM', mana_cost TEXT DEFAULT '2W',"
            " type_line TEXT DEFAULT 'Creature', pt TEXT DEFAULT '', text TEXT DEFAULT '', ext TEXT DEFAULT 'png',"
            " hidden INTEGER DEFAULT 0, created_at TEXT DEFAULT CURRENT_TIMESTAMP, data TEXT, updated_at INTEGER DEFAULT 0);")
        self.db.executescript("ATTACH ':memory:' AS ultra_mtg; CREATE TABLE ultra_mtg.moxfield_decks (file_id INTEGER, source TEXT);"
                              " CREATE TABLE ultra_mtg.accounts (authentik_user TEXT, cockatrice_name TEXT);")
        friends.migrate(self)
        owned.migrate(self)
        proxies.migrate(self)

    def _q(self, db, sql, args=()):
        with self.lock:
            cur = self.db.execute(sql.replace("%s", "?"), args)
            return cur.rowcount, cur.fetchall()

    def add_player(self, who, name, decks=()):
        self.create_user(name, "h", "")
        self.link(who, name)
        self.db.execute("INSERT INTO accounts VALUES (?,?)", (who, name))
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
        self.matches = tempfile.mkdtemp()
        self.p = portal.Portal(self.s, {**test_portal.CFG, "customDir": tempfile.mkdtemp(), "matchDir": self.matches})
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
        self.assertEqual(self.call("GET", "/api/groups", who="bob")[1]["share"],
                         {"results": True, "replays": True, "cards": True, "decks": True})  # public by default
        self.call("PUT", "/api/groups/share", {"results": True, "replays": False, "cards": True, "decks": False}, who="bob")
        self.call("PUT", "/api/groups/share", {"results": False, "replays": False, "cards": False, "decks": False})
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
        self.assertEqual(got[1]["detail"], "friday")  # no match log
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
        self.call("PUT", "/api/groups/share", {"results": False, "replays": False, "cards": True, "decks": False})
        self.card("d" * 16, "eve", "Mine")
        self.assertEqual([e["who"] for e in feed()], ["Eve1"])  # your own activity is in the group's feed too

    def test_the_decks_page_shows_friends_decks_as_tiles(self):
        gid, token = self.group()
        self.call("POST", "/api/groups/join", {"token": token}, who="bob")
        cod = ('<cockatrice_deck><format>commander</format><zone name="main"><card number="99" name="Mountain"/></zone>'
               '<zone name="commander"><card number="1" name="Krenko, Mob Boss"/></zone></cockatrice_deck>')
        self.s.decks_["Bob1"] = [(5, "Goblins", "2026-12-27 10:00:00", cod, None), (6, "Followed", "2026-12-27 10:00:00", cod, "moxfield:Someone")]
        self.call("PUT", "/api/groups/share", {"results": False, "replays": False, "cards": False, "decks": True}, who="bob")
        tiles = self.call("GET", "/api/groups/decks")[1]["decks"]
        self.assertEqual([(d["name"], d["who"], d["group"], d["cards"], d["format"]) for d in tiles], [("Goblins", "Bob1", gid, 100, "Commander")])
        covers = self.call("GET", "/api/decks/covers")[1]["covers"]
        self.assertEqual(covers["5"], {"art": "a", "colors": "R"})
        self.assertNotIn("6", covers)
        deck = self.call("GET", f"/api/groups/{gid}/decks/5")[1]
        self.assertEqual((deck["who"], deck["count"], [c["name"] for c in deck["cards"] if c["commander"]]), ("Bob1", 100, ["Krenko, Mob Boss"]))
        self.assertEqual(self.call("GET", "/api/decks/5")[0], 404)  # still not one of yours
        self.assertEqual(self.call("GET", "/api/decks/covers", who="sam")[1]["covers"], {})
        self.call("PUT", "/api/groups/share", {"results": False, "replays": False, "cards": False, "decks": False}, who="bob")
        self.assertNotIn("5", self.call("GET", "/api/decks/covers")[1]["covers"])

    def log(self, gid, lines):
        with open(os.path.join(self.matches, f"{gid}.jsonl"), "w", encoding="utf-8") as f:
            f.write("".join(json.dumps({"t": 1, "game_id": gid, "events": events}) + "\n" for events in lines))

    def test_game_result_decks_and_replay(self):
        gid, token = self.group()
        self.call("POST", "/api/groups/join", {"token": token}, who="bob")
        self.s.game(7, ["Eve1", "Bob1", "stranger"])
        self.s.db.execute("INSERT INTO cockatrice_replays VALUES (1, 7, ?)", (b"\x08\x01replay",))
        self.log(7, [[join(0, "Eve1"), join(1, "Bob1"), join(2, "stranger"), join(3, "carol", spectator=True)],
                     [props(1, deck_hash=friends.deck_hash(COD))],
                     [state({2: ["Atraxa, Praetors' Voice"], 0: ["The Ur-Dragon"]})],
                     [say(2, "gg I concede")], [props(0, conceded=True)]])
        game = self.call("GET", f"/api/groups/{gid}/feed")[1]["events"][0]
        self.assertEqual(game["detail"], "friday · you with The Ur-Dragon, Bob1 with Goblins · Bob1 won")
        self.assertEqual(game["replay"], 7)
        self.assertEqual(self.call("GET", f"/api/groups/{gid}/replays/7")[1], b"\x08\x01replay")
        self.assertEqual(self.call("GET", f"/api/groups/{gid}/replays/7", who="sam")[0], 404)  # not a member
        self.call("PUT", "/api/groups/share", {"results": True, "replays": False, "cards": True, "decks": True}, who="bob")
        self.call("PUT", "/api/groups/share", {"results": True, "replays": False, "cards": True, "decks": True})
        self.assertEqual(self.call("GET", f"/api/groups/{gid}/replays/7")[0], 404)
        self.assertNotIn("replay", self.call("GET", f"/api/groups/{gid}/feed")[1]["events"][0])

    def test_feed_pages_and_kinds(self):
        gid, token = self.group()
        self.call("POST", "/api/groups/join", {"token": token}, who="bob")
        for i in range(5):
            self.s.game(10 + i, ["Eve1", "Bob1"])
            self.card(f"{i:016d}", "bob", f"Card {i}")
        url = f"/api/groups/{gid}/feed"
        games = self.call("GET", url + "?kind=games&per=2")[1]
        self.assertEqual(([e["kind"] for e in games["events"]], games["more"]), (["games", "games"], True))
        pages = [self.call("GET", url + f"?per=4&page={p}")[1] for p in range(3)]
        self.assertEqual([(len(p["events"]), p["more"]) for p in pages], [(4, True), (4, True), (3, False)])  # 5 + 5 + 1 deck
        cards = [e["card"] for p in pages for e in p["events"] if e["kind"] == "cards"]
        self.assertEqual(sorted(cards), [f"Card {i}" for i in range(5)])  # each card on one page only
        self.assertEqual([e["kind"] for p in pages for e in p["events"]].count("games"), 5)
        self.assertEqual(len(self.call("GET", url)[1]["events"]), 11)  # the default: 40, every kind
        for bad in ("?kind=nope", "?per=0", "?per=101", "?page=-1", "?page=x", "?page=100&per=100"):
            self.assertEqual(self.call("GET", url + bad)[0], 400, bad)

    def test_first_group_once(self):
        self.s.add_player("jeirmeister", "jeirmeister")
        self.s.add_player("ultra-bot", "ultra-bot")
        friends.bootstrap(self.s, ["ultra-bot"])
        friends.bootstrap(self.s, ["ultra-bot"])
        mine = self.call("GET", "/api/groups", who="bob")[1]["groups"]
        self.assertEqual([(g["name"], [m["name"] for m in g["members"]]) for g in mine],
                         [("Closeted Magical Gays", ["Bob1", "Eve1", "jeirmeister", "Sam1"])])
        self.assertTrue(self.call("GET", "/api/groups", who="jeirmeister")[1]["groups"][0]["owner"])
        self.call("POST", f"/api/groups/{mine[0]['id']}/leave", {}, who="bob")
        friends.bootstrap(self.s, ["ultra-bot"])
        self.assertEqual(self.call("GET", "/api/groups", who="bob")[1]["groups"], [])  # leaving sticks


def join(pid, name, spectator=False):
    return {"type": "Event_Join", "v": {"player_properties": {"player_id": pid, "user_info": {"name": name},
                                                              "spectator": spectator, "conceded": False}}}


def props(pid, **p):
    return {"player_id": pid, "type": "Event_PlayerPropertiesChanged", "v": {"player_properties": p}}


def say(pid, message):
    return {"player_id": pid, "type": "Event_GameSay", "v": {"message": message}}


def state(commanders):
    return {"type": "Event_GameStateChanged", "v": {"player_list": [
        {"properties": {"player_id": pid}, "zone_list": [{"name": "command", "card_list": [{"name": n} for n in names]},
                                                         {"name": "hand", "card_count": 7}]}
        for pid, names in commanders.items()]}}


class Outcome(unittest.TestCase):
    def result(self, *events):
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as f:
            f.write(json.dumps({"events": [join(0, "a"), join(1, "b")]}) + "\n")
            for e in events:
                f.write(json.dumps({"events": [e]}) + "\n")
            f.write('{"events": [{"type": "Event_Ga')  # the line being written
        self.addCleanup(os.remove, f.name)
        return friends.outcome(f.name)["winner"]

    def test_concede(self):
        self.assertIsNone(self.result())                                         # no result
        self.assertEqual(self.result(props(0, conceded=True)), "b")              # the button
        self.assertIsNone(self.result(props(0, conceded=True), props(0, conceded=False)))  # took it back
        for said in ("concede", "I concede", "gg I concede", "GG, i concede!", " Concede. "):
            self.assertEqual(self.result(say(1, said)), "a", said)
        for said in ("don't concede yet", "should I concede?", "I concede nothing", "concede?"):
            self.assertIsNone(self.result(say(1, said)), said)

    def test_deck_hash(self):
        # order, case and zones other than main and side do not change it (tests/match_log.py checks the value)
        self.assertEqual(friends.deck_hash('<cockatrice_deck><zone name="main"><card number="1" name="Sol Ring"/>'
                                           '</zone><zone name="side"><card number="1" name="Island"/></zone>'
                                           '<zone name="tokens"><card number="9" name="Goblin"/></zone></cockatrice_deck>'),
                         friends.deck_hash('<cockatrice_deck><zone name="side"><card name="island"/></zone>'
                                           '<zone name="main"><card name="SOL RING"/></zone></cockatrice_deck>'))
        self.assertEqual(len(friends.deck_hash(COD)), 8)


if __name__ == "__main__":
    unittest.main()
