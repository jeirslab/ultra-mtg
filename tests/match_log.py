"""The match log against a real servatrice: python3 match_log.py SERVATRICE PB2_DIR.

A game with an omniscient spectator: chat, draws, a card played and an arrow land in <game id>.jsonl, and no card
that is only in a hand or a library ever does, even though the spectator is shown them. Then bob presses Concede:
the portal's reading of the log (portal/friends.py) names alice the winner, though she said "don't concede yet",
and finds each player's deck by the hash servatrice logged.
"""
import json
import os
import tempfile

import commander as cz
import friends  # portal/friends.py

cz.MODULES["Event_DrawCards"] = "event_draw_cards"
cz.PORT = 47491  # not commander's: the two checks may run at once on one builder


def main():
    logs = tempfile.mkdtemp()
    server, _ = cz.start(dict(os.environ, ULTRA_MTG_MATCH_LOG_DIR=logs))
    try:
        alice, bob = cz.Client("alice"), cz.Client("bob")
        alice.room("Command_CreateGame", description="g", max_players=2, spectators_allowed=True,
                   spectators_see_everything=True)
        bob.room("Command_JoinGame", game_id=alice.game_id)
        carol = cz.Client("carol")
        carol.room("Command_JoinGame", game_id=alice.game_id, spectator=True)
        decks = {alice: cz.cod([(1, f"Alice Card {i}") for i in range(40)], []),
                 bob: cz.cod([(1, f"Bob Card {i}") for i in range(40)], [(2, "Bob Side")])}
        for c, deck in decks.items():
            c.game("command_deck_select", "Command_DeckSelect", lambda m, d=deck: setattr(m, "deck", d))
        for c in decks:
            c.game("command_ready_start", "Command_ReadyStart", lambda m: setattr(m, "ready", True))
        for c in (alice, bob):
            c.game("command_draw_cards", "Command_DrawCards", lambda m: setattr(m, "number", 7))
        hand = [card for _, e in alice.of("Event_DrawCards") for card in e.cards]
        assert len(hand) == 7 and all(c.name for c in hand), hand
        carol.read(1)
        assert any(c.name for _, e in carol.of("Event_DrawCards") for c in e.cards), "spectator is not omniscient"

        played = hand[0]

        def move(m):
            m.start_zone, m.target_zone, m.target_player_id, m.x, m.y = "hand", "table", 0, 0, 0
            m.cards_to_move.card.add().card_id = played.id
        alice.game("command_move_card", "Command_MoveCard", move)

        def arrow(m):
            m.start_player_id, m.start_zone, m.start_card_id, m.target_player_id = 0, "table", played.id, 1
        alice.game("command_create_arrow", "Command_CreateArrow", arrow)
        bob.game("command_game_say", "Command_GameSay", lambda m: setattr(m, "message", "nice one"))
        alice.game("command_game_say", "Command_GameSay", lambda m: setattr(m, "message", "don't concede yet"))
        bob.game("command_concede", "Command_Concede", lambda m: None)
        bob.read(1)

        path = os.path.join(logs, f"{alice.game_id}.jsonl")
        lines = [json.loads(line) for line in open(path)]
        text = json.dumps(lines)
        assert all(line["game_id"] == alice.game_id and line["t"] > 0 for line in lines)
        types = {e["type"] for line in lines for e in line["events"]}
        for t in ("Event_Join", "Event_GameStateChanged", "Event_DrawCards", "Event_MoveCard", "Event_CreateArrow",
                  "Event_GameSay"):
            assert t in types, f"{t} missing from {types}"
        contexts = {line["context"]["type"] for line in lines if "context" in line}
        assert "Context_PingChanged" not in contexts, contexts
        draws = [e["v"] for line in lines for e in line["events"] if e["type"] == "Event_DrawCards"]
        assert all(d.get("number") == 7 and not d.get("cards") for d in draws), draws
        for needle in ("nice one", played.name, "card_count", "alice", "bob"):
            assert needle in text, f"{needle} missing from the log"
        hidden = {c.name for c in hand[1:]} | {f"Bob Card {i}" for i in range(40)} | {"Bob Side"} | (
            {f"Alice Card {i}" for i in range(40)} - {played.name})
        leaked = sorted(name for name in hidden if f'"{name}"' in text)
        assert not leaked, f"hidden cards in the log: {leaked}"
        game = friends.outcome(path)
        assert game["winner"] == "alice", game
        assert [p["deck"] for p in game["players"]] == [friends.deck_hash(decks[alice]), friends.deck_hash(decks[bob])], game
        print(f"match log: ok ({len(lines)} lines)")
    finally:
        server.terminate()
        server.wait(10)


main()
