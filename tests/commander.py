"""Commanders start on the table, against a real servatrice (no database): python3 commander.py SERVATRICE PB2_DIR.

Players talk the websocket protocol, one deck each: a commander is found by its name in the deck comments (Webatrice,
Moxfield and Archidekt sync), as the banner card, or in the sideboard, and is an ordinary table card for everyone.
"""
import importlib
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
from xml.sax.saxutils import escape

from websockets.sync.client import connect

servatrice, pb2_dir = sys.argv[1], sys.argv[2]
sys.path.insert(0, pb2_dir)
# Every module up front: an extension is only decoded if its module was loaded before parsing.
for module in pathlib.Path(pb2_dir).glob("*_pb2.py"):
    importlib.import_module(module.stem)


def pb(module, cls):
    return getattr(importlib.import_module(f"{module}_pb2"), cls)


CommandContainer = pb("commands", "CommandContainer")
ServerMessage = pb("server_message", "ServerMessage")
PORT = 47481


MODULES = {c: c.replace("Event_", "event_").replace("GameStateChanged", "game_state_changed")
           .replace("MoveCard", "move_card")
           for c in ("Event_GameStateChanged", "Event_MoveCard")}


class Client:
    def __init__(self, name):
        for attempt in range(100):
            try:
                self.ws = connect(f"ws://127.0.0.1:{PORT}", max_size=None)
                break
            except OSError:
                if attempt == 99:
                    raise
                time.sleep(0.2)
        self.n, self.events, self.responses, self.game_id = 0, [], {}, None
        self.session("command_session_commands", "Command_Login", user_name=name)
        self.session("session_commands", "Command_JoinRoom", room_id=0)

    def read(self, seconds=0.5):
        end = time.time() + seconds
        while time.time() < end:
            try:
                msg = ServerMessage.FromString(self.ws.recv(timeout=max(end - time.time(), 0.01)))
            except TimeoutError:
                break
            if msg.message_type == ServerMessage.RESPONSE:
                self.responses[msg.response.cmd_id] = msg.response
            elif msg.message_type == ServerMessage.GAME_EVENT_CONTAINER:
                self.events.extend(msg.game_event_container.event_list)
            elif msg.message_type == ServerMessage.SESSION_EVENT:
                ext = pb("event_game_joined", "Event_GameJoined").ext
                if msg.session_event.HasExtension(ext):
                    self.game_id = msg.session_event.Extensions[ext].game_info.game_id

    def send(self, field, module, cls, fill):
        self.n += 1
        c = CommandContainer(cmd_id=self.n)
        if field == "game_command":
            c.game_id = self.game_id
        if field == "room_command":
            c.room_id = 0
        ext = pb(module, cls).ext
        msg = getattr(c, field).add().Extensions[ext]
        msg.SetInParent()
        fill(msg)
        self.ws.send(c.SerializeToString())
        for _ in range(50):
            self.read(0.1)
            if self.n in self.responses:
                code = self.responses[self.n].response_code
                assert code == 1, f"{cls}: response code {code}"  # RespOk
                self.read(0.3)
                return
        raise AssertionError(f"{cls}: no response")

    def session(self, module, cls, **kw):
        module = "session_commands"
        self.send("session_command", module, cls, lambda m: [setattr(m, k, v) for k, v in kw.items()])

    def room(self, cls, **kw):
        self.send("room_command", "room_commands", cls, lambda m: [setattr(m, k, v) for k, v in kw.items()])

    def game(self, module, cls, fill):
        self.send("game_command", module, cls, fill)

    def of(self, cls):
        ext = pb(MODULES[cls], cls).ext
        return [(e.player_id, e.Extensions[ext]) for e in self.events if e.HasExtension(ext)]


def cod(main, side, commanders=(), banner="", fmt=""):
    cards = lambda rows: "".join(f'<card number="{n}" name="{escape(c)}"/>' for n, c in rows)
    meta = escape(json.dumps({"commanders": list(commanders)}))
    return (f'<?xml version="1.0"?><cockatrice_deck version="1"><deckname>t</deckname><format>{fmt}</format>'
            f'<bannerCard providerId="">{escape(banner)}</bannerCard><comments>{meta}</comments>'
            f'<zone name="main">{cards(main)}</zone><zone name="side">{cards(side)}</zone></cockatrice_deck>')


def zones(state, player_id):
    player = next(p for p in state.player_list if p.properties.player_id == player_id)
    return {z.name: z for z in player.zone_list}, {c.name: c for c in player.counter_list}


def start(env=None):
    """servatrice on PORT with no database; returns the process and its folder."""
    tmp = pathlib.Path(tempfile.mkdtemp())
    (tmp / "s.ini").write_text(
        f"[server]\nname=t\nid=1\nhost=127.0.0.1\nport={PORT - 1}\nwebsocket_host=any\nwebsocket_port={PORT}\n"
        "number_pools=1\nwebsocket_number_pools=1\nwritelog=0\n[authentication]\nmethod=none\n[database]\ntype=none\n"
        "[rooms]\nmethod=config\nroomlist\\size=1\nroomlist\\1\\name=r\nroomlist\\1\\permissionlevel=none\n"
        "roomlist\\1\\privilegelevel=none\nroomlist\\1\\autojoin=true\n[security]\nmax_users_per_address=20\n")
    return subprocess.Popen([servatrice, "--config", str(tmp / "s.ini")], cwd=tmp, stdout=subprocess.DEVNULL,
                            env=env), tmp


# (deck, commanders on the table, cards left in the library, cards left in the sideboard, life)
CASES = [
    (cod([(1, "Atraxa"), (99, "Island")], [], ["atraxa"]), ["Atraxa"], 99, 0, 40),
    (cod([(1, "Tymna"), (98, "Island")], [(1, "Thrasios"), (3, "Duress")], ["Thrasios", "Tymna"]),
     ["Thrasios", "Tymna"], 98, 3, 40),
    (cod([(1, "Esika // Bridge"), (9, "Island")], [], ["Esika"]), ["Esika // Bridge"], 9, 0, 40),  # one face named
    (cod([(98, "Swamp")], [(5, "Duress"), (1, "Tymna"), (1, "Thrasios")]), ["Thrasios", "Tymna"], 98, 5, 40),
    (cod([(99, "Swamp")], [(1, "My Own Card")]), ["My Own Card"], 99, 0, 40),  # custom: not in the list
    (cod([(1, "Tymna"), (1, "Atraxa"), (98, "Swamp")], [(1, "Thrasios")], banner="Atraxa"), ["Atraxa"], 99, 1, 40),
    (cod([(96, "Swamp")], [(1, n) for n in ("Atraxa", "Tymna", "Thrasios", "Esika // Bridge")], banner="Tymna"),
     ["Tymna"], 96, 3, 40),
    (cod([(1, "Atraxa"), (30, "Swamp")], [], fmt="commander"), ["Atraxa"], 30, 0, 40),  # unfinished deck
    (cod([(1, "Tymna"), (1, "Atraxa"), (98, "Swamp")], []), [], 100, 0, 20),  # which one? the player's call
    (cod([(60, "Swamp")], [(1, "Atraxa"), (14, "Duress")], banner="Atraxa"), [], 60, 15, 20),  # not Commander
]


def main():
    names = pathlib.Path(tempfile.mkdtemp()) / "commanders.txt"
    names.write_text("Atraxa\nTymna\nThrasios\nEsika // Bridge\n")
    server, _ = start(dict(os.environ, ULTRA_MTG_COMMANDERS=str(names)))
    try:
        players = [Client(f"player{i}") for i in range(len(CASES))]
        first = players[0]
        first.room("Command_CreateGame", description="g", max_players=len(CASES), spectators_allowed=True)
        assert first.game_id is not None
        for p in players[1:]:
            p.room("Command_JoinGame", game_id=first.game_id)
        for p, case in zip(players, CASES):
            p.game("command_deck_select", "Command_DeckSelect", lambda m, d=case[0]: setattr(m, "deck", d))
        for p in players:
            p.game("command_ready_start", "Command_ReadyStart", lambda m: setattr(m, "ready", True))
        watcher = Client("watcher")
        watcher.room("Command_JoinGame", game_id=first.game_id, spectator=True)

        for c in (first, players[1], watcher):  # an owner, an opponent and a late spectator see the same
            c.read(1)
            state = [s for _, s in c.of("Event_GameStateChanged") if s.game_started][-1]
            for i, (_, commanders, library, side, life) in enumerate(CASES):
                z, counters = zones(state, i)
                table = z["table"].card_list
                assert sorted(x.name for x in table) == commanders, (i, table)
                assert [(x.x, x.y) for x in table] == [(3 * n, 1) for n in range(len(table))], (i, table)
                assert all(x.annotation == "Commander" for x in table), (i, table)
                assert (z["deck"].card_count, z["sb"].card_count) == (library, side), (i, z["deck"], z["sb"])
                assert counters["life"].count == life and ("tax" in counters) == bool(commanders), (i, counters)
                assert "command" not in z, z

        card = [s for _, s in first.of("Event_GameStateChanged") if s.game_started][-1]
        card = zones(card, 0)[0]["table"].card_list[0]

        def fill(m):
            m.start_zone, m.target_zone, m.target_player_id, m.x, m.y = "table", "grave", 0, 0, 0
            m.cards_to_move.card.add().card_id = card.id
        first.game("command_move_card", "Command_MoveCard", fill)
        players[1].read(1)
        moved = players[1].of("Event_MoveCard")[-1][1]
        assert (moved.card_name, moved.target_zone) == ("Atraxa", "grave"), moved
        print(f"commanders: ok ({len(CASES)} decks)")
    finally:
        server.terminate()
        server.wait(10)


if __name__ == "__main__":
    main()
