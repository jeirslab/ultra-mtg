import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import http.server
from unittest import mock

import api
import forge
import forge_table as ft
import now
import portal
from test_ai import COD
from test_portal import CFG, FakeStore

DECK = {"owner": "eve/..", "name": "A\n[Main]", "commanders": ["Front // Back"], "main": {"Fire // Ice": 1, "Forest": 98}, "side": {}}
KNOWN = {"Front", "Fire // Ice", "Forest"}
# Stands in for Forge: prints what the real one does. "web" waits like a server, "sim" plays its -n games.
FAKE = r'''
import os, sys, time
if "sim" in sys.argv:
    for i in range(int(sys.argv[sys.argv.index("-n") + 1])):
        print(f"Game Outcome: Turn {8 + i}")
        print(["Game Result: Game 1 ended in 8728 ms. Ai(1)-A: has won!", "Game Result: Game 2 ended in a Draw! Took 5000 ms.",
               "Game Result: Game 3 ended in 5204 ms. Ai(2)-Land has won!"][i % 3], flush=True)
else:
    os.makedirs(sys.argv[1] + "/.forge/preferences", exist_ok=True)
    open(sys.argv[1] + "/.forge/preferences/server.preferences", "w").write("A=1\nWEB_JOIN_TOKEN=tok\n")
    print("21:02 [INFO ] WebHub: #1 unnamed arrived from another machine.")
    print("21:02 [INFO ] ServerControl: The web server has started on port 1.", flush=True)
    print("21:03 [INFO ] WebHub: #1 Ann left.", flush=True)
    time.sleep(60)
'''


def until(test, what):
    end = time.monotonic() + 10
    while not what():
        test.assertLess(time.monotonic(), end, "timed out")
        time.sleep(.02)


class Tables(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.home = d.name
        self.fake = os.path.join(self.home, "fake.py")
        with open(self.fake, "w") as f:
            f.write(FAKE)

    def test_dck(self):
        self.assertEqual(ft.dck(DECK, KNOWN), "[metadata]\nName=A [Main]\n[Commander]\n1 Front\n[Main]\n1 Fire // Ice\n98 Forest\n")

    def test_write_decks_replaces_only_players_folders(self):
        own = os.path.join(self.home, "commander", "made-in-forge.dck")
        os.makedirs(os.path.dirname(own))
        open(own, "w").close()
        ft.write_decks(self.home, [DECK, DECK], KNOWN)
        ft.write_decks(self.home, [DECK, {**DECK, "main": {"Forest": 98, "Late Goblin": 1}}], KNOWN)
        found = [os.path.relpath(os.path.join(p, f), self.home) for p, _, fs in os.walk(self.home) for f in fs if f.endswith(".dck")]
        self.assertEqual(sorted(found), ["commander/made-in-forge.dck", "commander/players/eve___/0.dck"])

    def test_artwork(self):
        res = os.path.join(self.home, "editions")
        os.makedirs(res)
        with open(os.path.join(res, "x.txt"), "w") as f:
            f.write("[metadata]\nCode=PMX\nScryfallCode=CMM\nDate=2020-01-01\n\n[cards]\n703 R Forest @Some One\n12\u2605 M Front | Flavour\n\n[tokens]\n1 c_1_1_x\n")
        prints = ft.editions(res)
        art = "00000000000a"
        deck = {**DECK, "printings": {"Forest": {"set": "cmm", "cn": "703"}, "Front // Back": {"set": "CMM", "cn": "999"}, "Fire // Ice": {"own": art}}}
        self.assertEqual(ft.dck(deck, KNOWN, prints),
                         f"[metadata]\nName=A [Main]\n[Commander]\n1 Front|PMX\n[Main]\n1 Fire // Ice|UM{art.upper()}|[1]\n98 Forest|PMX|[703]\n")
        self.assertNotIn("|", ft.dck({**deck, "printings": {"Forest": {"set": "zzz", "cn": "1"}}}, KNOWN, prints))
        self.assertNotIn("|", ft.dck(deck, KNOWN))  # deck tests show no pictures
        asked = []

        def fetch(url, timeout):
            asked.append(url)
            return io.BytesIO(b"jpg")
        for _ in range(2):
            ft.write_art(self.home, [deck], KNOWN, "http://p/", fetch)
        self.assertEqual(asked, [f"http://p/{art}.jpg"])
        edition = os.path.join(self.home, ".forge", "custom", "editions", f"um-{art}.txt")
        with open(edition) as f:
            self.assertIn("1 R Fire // Ice\n", f.read())
        self.assertTrue(os.path.isfile(os.path.join(self.home, ".cache", "forge", "pics", "cards", "UM" + art.upper(), "FireIce.fullborder.jpg")))
        ft.write_art(self.home, [{**DECK, "printings": {"Forest": {"own": "../../x"}}}], KNOWN, "http://p/", fetch)
        self.assertEqual((os.path.exists(edition), len(asked)), (False, 1))

    def test_table_starts_once_and_stops_when_idle(self):
        t = ft.Table([sys.executable, self.fake, self.home], self.home, self.home, KNOWN, idle=60, wait=10)
        self.addCleanup(t.stop)
        self.assertEqual(t.open([DECK]), "tok")
        first = t.proc
        until(self, lambda: not t.here)
        self.assertEqual((t.open([]), t.proc), ("tok", first))
        t.since -= 100
        t.open([])
        self.assertFalse(t.stop_if_idle(), "just opened")
        t.idle = 0
        t.here.add("#2")
        self.assertFalse(t.stop_if_idle(), "someone is connected")
        t.here.clear()
        self.assertTrue(t.stop_if_idle())
        self.assertFalse(t.running())

    def test_an_empty_table_restarts_for_changed_decks(self):
        t = ft.Table([sys.executable, self.fake, self.home], self.home, self.home, KNOWN, wait=10)
        self.addCleanup(t.stop)
        t.open([DECK])
        until(self, lambda: not t.here)
        for decks, age, here, run in (([], 0, (), 1), ([], 100, ("#2",), 1), ([DECK], 100, (), 1), ([], 100, (), 2)):
            t.since, t.here = time.monotonic() - age, set(here)
            t.open(decks)
            self.assertEqual(t.run, run, (age, here))

    def test_table_that_dies_is_an_error(self):
        t = ft.Table([sys.executable, "-c", "pass"], self.home, self.home, KNOWN, wait=10)
        with self.assertRaises(ft.Refused):
            t.open([])

    def test_deck_test(self):
        precon = os.path.join(self.home, "p.dck")
        with open(precon, "w") as f:
            f.write("[metadata]\nName=Some Precon\n")
        t = ft.Tests([sys.executable, self.fake], self.home, self.home, KNOWN, [precon])
        for deck, opponents, games in ((DECK, [None], 0), (DECK, [None], 21), (DECK, [None], True), (DECK, [], 1), (DECK, [None] * 4, 1),
                                       ({**DECK, "commanders": []}, [None], 1), ({**DECK, "side": {"Late Goblin": 1}}, [None], 1)):
            with self.assertRaises(ft.Refused):
                t.add("ann", deck, opponents, games)
        test = t.add("ann", DECK, [None, DECK], 3)
        with self.assertRaises(ft.Refused):
            t.add("ann", DECK, [None], 1)
        threading.Thread(target=t.work, daemon=True).start()
        until(self, lambda: test["state"] in ("done", "failed"))
        self.assertEqual((test["state"], test["opponents"]), ("done", ["Some Precon", "A [Main]"]))
        self.assertEqual(test["results"], [{"winner": 0, "turns": 8, "seconds": 9}, {"winner": None, "turns": 9, "seconds": 5},
                                           {"winner": 1, "turns": 10, "seconds": 5}])


class Store(FakeStore):
    def player_decks(self): return [("ann", "Elves", COD), ("ultra-bot", "Bot", COD), ("ann", "empty", "<cockatrice_deck/>")]
    def _q(self, db, sql, args=()): return 2, [(1, "Elves", COD), (2, "empty", "<cockatrice_deck/>")] if args[0] == "ann" else []


class Side(unittest.TestCase):
    def setUp(self):
        store = Store()
        store.link("a", "ann")
        store.link("a b/ü", "ann")
        self.p = portal.Portal(store, {**CFG, "bots": ["ultra-bot"], "forgeUrl": "https://f/", "forgeApi": "http://x"})

    def req(self, who="a", **body):
        return api.Req(self.p, who, "", "", False, {}, body)

    def test_open_sends_everyones_decks_but_the_bots(self):
        with mock.patch.object(forge, "call", return_value={"token": "t&k", "run": 1}) as call:
            self.assertEqual(forge.open_table(self.p, "a"), "https://f/?token=t%26k")
        self.assertEqual([(d["owner"], d["name"]) for d in call.call_args[0][2]["decks"]], [("ann", "Elves")])

    def test_forge_learns_the_name_on_its_own_hostname(self):
        self.p.store.link("x", "</script>")
        with mock.patch.object(forge, "call", return_value={"token": "t", "run": 1}):
            self.assertEqual(forge.enter(self.p, "a", "mtg"), ("https://f/", ""))
            to, page = forge.enter(self.p, "a", "f")
            self.assertEqual((to, "'forge.playerName', \"ann\"" in page, '"https://f/?token=t"' in page), ("", True, True))
            self.assertEqual(forge.enter(self.p, "x", "f")[1].count("</script>"), 1)

    def test_what_you_are_doing_now(self):
        def join(i, name): return {"type": "Event_Join", "v": {"player_properties": {"player_id": i, "user_info": {"name": name}}}}
        with tempfile.TemporaryDirectory() as d:
            self.p.cfg["matchDir"] = d
            log = os.path.join(d, "7.jsonl")

            def write(*events):
                with open(log, "a") as f:
                    f.write("".join(json.dumps({"events": [e]}) + "\n" for e in events) + '{"events":[{"type":"Event_Join')
                    f.write("\n")
            answer = {"running": True, "players": 2, "run": 3, "test": {"state": "running", "deck": "Elves", "games": 5, "results": [1, 2]}}

            def texts():
                with mock.patch.object(forge, "call", return_value=answer):
                    return [n["text"] for n in now.get_now(self.req())["now"]]
            self.assertEqual(texts(), ["Testing Elves: game 3 of 5"])
            self.p.forge_runs["a"] = 3
            answer["test"] = None
            self.assertEqual(texts(), ["At the Forge table, 2 connected"])
            answer["run"] = 4
            self.assertEqual(texts(), [], "that was an earlier table")
            write(join(0, "ann"))
            self.assertEqual(texts(), ["In a Cockatrice game, waiting for players"])
            write(join(1, "bob"))
            self.assertEqual(texts(), ["In a Cockatrice game with bob"])
            write({"type": "Event_Leave", "player_id": 1, "v": {}})
            self.assertEqual(texts(), ["In a Cockatrice game, waiting for players"])
            os.utime(log, (1, 1))
            self.assertEqual(texts(), [], "a log nobody wrote to for long")
            write({"type": "Event_GameClosed", "v": {}})
            self.assertEqual(texts(), [])

    def test_only_your_own_decks_are_tested(self):
        with mock.patch.object(forge, "call", return_value={}) as call:
            for who, body, code in (("a", {"deck": 9, "opponents": [None]}, 404), ("a", {"deck": 1, "opponents": [9]}, 404), ("b", {"deck": 1, "opponents": [None]}, 404),
                                    ("a", {"deck": "1", "opponents": [None]}, 400), ("a", {"deck": 1}, 400), ("a", {"deck": 2, "opponents": [None]}, 400)):
                with self.assertRaises(api.ApiError) as e:
                    forge.post_test(self.req(who, games=1, **body))
                self.assertEqual(e.exception.code, code, body)
            call.assert_not_called()
            forge.post_test(self.req(deck=1, opponents=[None, 1], games=5))
        sent = call.call_args[0][2]
        self.assertEqual((sent["who"], sent["deck"]["name"], sent["opponents"][0], sent["opponents"][1]["name"], sent["games"]), ("a", "Elves", None, "Elves", 5))

    def test_the_service_answers_over_http(self):
        with self.assertRaises(api.ApiError):
            forge.call({}, "/status")
        known = {"Forest", "Delver of Secrets", "Ezuri, Renegade Leader"}
        table = ft.Table([], "", "", known)
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), ft.handler(table, ft.Tests([], "", "", known, [])))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.p.cfg["forgeApi"] = f"http://127.0.0.1:{server.server_port}"
        self.assertEqual(forge.get_forge(self.req()), {"running": False, "players": 0, "run": 0, "test": None})
        with self.assertRaises(api.ApiError) as e:
            forge.post_test(self.req(deck=1, opponents=[None], games=99))
        self.assertEqual((e.exception.code, str(e.exception)), (400, "Choose 1 to 20 games."))
        self.assertEqual(forge.post_test(self.req(deck=1, opponents=[None], games=2))["test"]["state"], "waiting")
        self.assertEqual(forge.get_forge(self.req())["test"]["deck"], "Elves")
        self.assertIsNone(forge.get_forge(self.req("b"))["test"])
        forge.post_test(self.req("a b/ü", deck=1, opponents=[None], games=2))
        self.assertIsNotNone(forge.get_forge(self.req("a b/ü"))["test"])


if __name__ == "__main__":
    unittest.main()
