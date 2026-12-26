# Bots: test players driven through Webatrice

`ultra-bot`, `ultra-bot-2` and `ultra-bot-3` are declared accounts (`services.ultra-mtg.bots`, `portal/bots.py`).
The harness is one long-lived headless browser per bot, driven by an agent; there is no autonomous player. It signs
in with `X-Authentik-Username: <bot>` through an SSH tunnel to the portal on CT 218 (port 28417, 28418, 28419), so no
password is needed.

## Run

    BOT=ultra-bot ./start.sh            # and again with BOT=ultra-bot-2, BOT=ultra-bot-3
    BOT=ultra-bot-2 ./s 'login()'       # ./s runs Python inside that bot's browser; a single expression prints
    BOT=ultra-bot-2 ./s < turn.py
    BOT=ultra-bot-2 ./s quit            # closes that browser and tunnel

A running bot also takes orders: on the portal's Bots page (`/#/bots`, admins only) pick a bot, any player's deck
and a game name, and the bot joins that game with the deck and readies up (it looks every 5 s while not at a
table; the outcome is in `<bot>.log`). Host the game with a seat for each bot first.

Three bots by hand: one runs `create_game("bots", 3)`, the others `join_game("bots")`, then each
`choose_deck(name); ready()`. Leave with `leave()` before `quit`.

`page` (Playwright) is there for anything the helpers miss. Actions time out after 10 s. If a right-click menu or
dialog is still open, `page.keyboard.press("Escape")`.

## Helpers (helpers.py)

`login`, `games`, `create_game`, `join_game`, `wait_for_opponent`, `import_url`, `import_deck`, `choose_deck`,
`ready`, `leave`, `snapshot_state`, `screenshot`, `draw`, `mulligan`, `play_card`, `resolve`, `tap`, `card_menu`,
`life`, `next_phase`, `pass_turn`, `untap_all`, `say`. Not written: attacking, targeting arrows, blocking.
