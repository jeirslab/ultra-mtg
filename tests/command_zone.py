"""The command zone against a real servatrice (no database): python3 command_zone.py SERVATRICE PB2_DIR.

Two players and a late spectator talk the websocket protocol: a commander named in the deck comments (Webatrice)
or in the sideboard of a 100-card deck (desktop) starts in zone "command", is re-announced with create-token
events (what desktop Cockatrice 3.0 reads), and can be cast and returned.
"""
import importlib
import json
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
           .replace("CreateToken", "create_token").replace("MoveCard", "move_card")
           for c in ("Event_GameStateChanged", "Event_CreateToken", "Event_MoveCard")}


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


def cod(main, side, commanders=()):
    cards = lambda rows: "".join(f'<card number="{n}" name="{escape(c)}"/>' for n, c in rows)
    meta = escape(json.dumps({"commanders": list(commanders)}))
    return (f'<?xml version="1.0"?><cockatrice_deck version="1"><deckname>t</deckname><comments>{meta}</comments>'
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


def main():
    server, _ = start()
    try:
        alice, bob = Client("alice"), Client("bob")
        alice.room("Command_CreateGame", description="g", max_players=2, spectators_allowed=True,
                   spectators_see_everything=False)
        assert alice.game_id is not None
        bob.room("Command_JoinGame", game_id=alice.game_id)
        decks = {alice: cod([(1, "Atraxa"), (59, "Island")], [], ["atraxa"]),  # Webatrice: named, in main
                 bob: cod([(99, "Swamp")], [(1, "Sheoldred")])}                # desktop: sideboard of 100
        for c, deck in decks.items():
            c.game("command_deck_select", "Command_DeckSelect", lambda m, d=deck: setattr(m, "deck", d))
        for c in decks:
            c.game("command_ready_start", "Command_ReadyStart", lambda m: setattr(m, "ready", True))
        for c in (alice, bob):
            c.read(1)

        ids = {}
        for c in (alice, bob):
            state = [s for _, s in c.of("Event_GameStateChanged") if s.game_started][-1]
            announced = {pid: e for pid, e in c.of("Event_CreateToken")}
            assert len(announced) == 2, announced
            for pid, name, library in ((0, "Atraxa", 59), (1, "Sheoldred", 99)):
                z, counters = zones(state, pid)
                assert [x.name for x in z["command"].card_list] == [name], z["command"]
                assert z["deck"].card_count == library and z["sb"].card_count == 0
                assert "tax" in counters and counters["life"].count == 40, counters["life"]
                assert announced[pid].card_name == name and announced[pid].zone_name == "command"
                assert announced[pid].card_id == z["command"].card_list[0].id
                ids[pid] = announced[pid].card_id

        watcher = Client("carol")
        watcher.room("Command_JoinGame", game_id=alice.game_id, spectator=True)
        watcher.read(1)
        assert sorted(e.card_name for _, e in watcher.of("Event_CreateToken")) == ["Atraxa", "Sheoldred"]

        def move(card_id, start, target):
            def fill(m):
                m.start_zone, m.target_zone, m.target_player_id = start, target, 0
                m.cards_to_move.card.add().card_id = card_id
                m.x = m.y = 0
            bob.events.clear()
            alice.game("command_move_card", "Command_MoveCard", fill)
            bob.read(1)
            return bob.of("Event_MoveCard")[-1][1]

        cast = move(ids[0], "command", "stack")
        assert cast.card_name == "Atraxa" and cast.start_zone == "command"
        back = move(cast.new_card_id, "stack", "command")
        assert back.target_zone == "command" and back.card_name == "Atraxa"
        print("command zone: ok")
    finally:
        server.terminate()
        server.wait(10)


if __name__ == "__main__":
    main()
