# Bring your own AI opponent (LAB-17): can Cockatrice be driven by a program?

Yes. Every game action is a protobuf message on the websocket (4748) or TCP (4747) protocol, and our Webatrice fork
already ships a TypeScript client for it that runs under Node. No browser is needed. Checked against Servatrice 3.0.0
source and Webatrice fork `57ec0a3`, 2026-12-22.

## The protocol

A client sends a `CommandContainer` (session, room or game commands, with a `cmd_id`) and receives `Response`s and
events. Definitions: `libcockatrice_protocol/libcockatrice/protocol/pb/*.proto`.

| Need | Command |
|---|---|
| Deck, ready, mulligan | `DeckSelect`, `ReadyStart`, `Mulligan` |
| Cards | `DrawCards`, `MoveCard` (any zone to any zone), `FlipCard`, `AttachCard`, `CreateToken`, `Shuffle`, `RevealCards` |
| Card state | `SetCardAttr` (tapped, attacking, face down, P/T, annotation, doesn't untap), `SetCardCounter`, `IncCardCounter` |
| Targets and combat | `CreateArrow`, `DeleteArrow` |
| Life and counters | `IncCounter`, `SetCounter`, `CreateCounter`, `DelCounter` |
| Turn | `SetActivePhase`, `NextTurn`, `ReverseTurn` |
| Other | `GameSay`, `RollDie`, `Concede`, `LeaveGame`, `DumpZone` (look in a zone) |

The server sends `Event_GameStateChanged` (all players and zones, at start and on join) and then one event per change
(`Event_MoveCard`, `Event_DrawCards`, `Event_SetCardAttr`, `Event_CreateArrow`, `Event_SetActivePhase`,
`Event_GameSay` and so on).

## The client library

`sockatrice` (in the Webatrice repository) wraps all the game commands above. `datatrice` beside it keeps the game
state (a Redux store) and a readable game log, so we would not write a state tracker.

- Runs headless on Node 22 (global `WebSocket`): proven below.
- `WebClient` is a singleton: one account per process or worker thread.
- Login takes a password or a `hashedPassword`. The portal's `compute_hash` uses the same salted SHA-512 scheme, so a
  service on the same host could log a bot in from the stored hash (read in the code, not tested: the prototype used
  authentication `none`).
- Plain `ws://` only to `localhost`/`127.0.0.1`, `wss://` otherwise.
- After a dropped socket it does not log in again by itself. The server puts a registered user back in their games at
  the next login.
- Build it from the same `libcockatrice_protocol` as the deployed server, patches included (the Commander command
  zone work patches it).

## Server side and existing bots

- Servatrice has no scripting, plugin or webhook hook. Its admin and moderator commands are about users, bans, logs and
  shutdown, not play. `Command_Judge` lets a judge act for another player; a bot must not be one.
- Found on GitHub: [CockatriceTournamentBot](https://github.com/djpiper28/CockatriceTournamentBot) (C, creates games and
  collects replays, does not play), [jendagroovy/mtgbot](https://github.com/jendagroovy/mtgbot) (small Python
  experiment), [ebbit1q/crow](https://github.com/ebbit1q/crow) (Python protocol implementation). None is a base worth
  taking over `sockatrice`.

## What a player's client can see

Filtered by the server, not by the client (`Server_CardZone::getInfo`):

- Own hand, sideboard, and own deck list. Every player's table, graveyard, exile and stack; life, counters, arrows,
  phase, active player, chat and log.
- Opponent's hand, and both libraries: card counts only. `DumpZone` on the opponent's hand or deck is refused
  (response code 11).
- A player may `DumpZone` their **own** library. The bot must only do that for a card that searches or looks.

The reverse direction is not protected: the player runs the AI, so the tool results in their chat show the AI's hand.
That cannot be fixed with bring-your-own AI. Treat it as casual play, and say so on the page.

## Prototype

`~/claude/scratchpad/ultra-mtg-headless/` on dumpy (`./run.sh`), against its own throwaway servatrice. Two headless
players logged in, joined the room, created and joined a game, loaded decks, readied and drew 7. One moved a card to
the battlefield, tapped it, marked it attacking, drew an arrow at the opponent and chatted. The other received all of
it, saw the opponent's hand as a count of 6 with no names, and was refused when it asked for the hand and deck.

Not tried: password login, phase and turn commands, life changes, tokens, reconnect, a human on the other seat.

## Recommendation: an MCP server on the portal host

```
player's AI (Claude, ChatGPT, ...) --MCP over HTTPS--> ultra-mtg-mcp (CT 218) --ws 127.0.0.1:4748--> servatrice
```

One Node service in this repository, using `sockatrice` + `datatrice`, with a worker thread per seated bot. The human
keeps playing in Webatrice or desktop Cockatrice. No player API keys are stored: the player's own app runs the model.

**Accounts.** One bot account per player (`<name>-ai`), made and removed by the portal, so the bot can only be that
player's bot. It never shares the player's own login.

**Authentication.** First version: a secret per-player MCP URL shown on the portal, revocable. Then OAuth through
Authentik. To check before building: which of these each target app accepts for a remote MCP server.

**Tools.**

| Tool | Does |
|---|---|
| `join_game(name)`, `create_game(name)`, `choose_deck(deck)`, `mulligan()`, `leave()` | get seated; decks from the player's server deck storage |
| `get_state()` | the view above, with card names, ids and oracle text |
| `wait(seconds)` | block until something happens (their action, chat, my turn); return the new log lines |
| `draw(n)`, `move(card, zone)`, `play(card, face_down)` | cards; `play` picks stack or battlefield by type |
| `tap(cards, on)`, `untap_all()`, `set_counter(card or player, value)`, `create_token(...)`, `attach(card, host)` | board |
| `attack(cards)`, `target(source, target)`, `clear_arrows()` | tapped + attacking + arrow |
| `next_phase()`, `pass_turn()` | turn |
| `say(text)` | announce; the human can only follow what the bot says and does |

**Easy:** login, game setup, moving cards, state, hidden information, chat. The server does the work.

**Hard:**

- **No rules.** Nothing stops an illegal move, and nothing asks for a response. The AI needs oracle text (from our
  MTGJSON feed) and instructions to announce casts and attacks, then wait for the human.
- **Priority, triggers, blocks.** These are agreements made in chat. `wait` shows them; the AI has to read them.
- **Staying awake.** A chat app acts only during its own turn of tool calls. `wait` has to return before the app's tool
  timeout and be called again, and the app may stop after many calls, so the player types "continue". This is the
  largest risk: try it with a thin version in the real apps first.
- **Flood limit.** Servatrice allows 20 game commands per 10 s by default, and we do not change it. Pace in the service.
- **Arrows** are cleared by a phase change, and card ids change when a card changes zone, so `get_state` after moves.

**Size.** Roughly 600 to 900 lines of TypeScript (tools, sessions, state view), about 100 lines in the portal (bot
account, secret URL, a page), a package and a systemd unit in `nix/`, and a Caddy route. A first slice for the
wake-up question (secret URL, one fixed account; `get_state`, `wait`, `draw`, `move`, `say`) is about a third of it.

`sockatrice` is GPL-2.0-or-later, so the service is too.

For an opponent that enforces rules and needs no player AI, see LAB-11 (Forge); it is a different feature.
