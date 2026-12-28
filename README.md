# ultra-mtg

Cockatrice for friends: the dev server where the Linear initiative **Cockatrice for friends** (team LAB) is built and
tried before the stable jeirslab Cockatrice server gets it.

- **Portal**: https://mtg.jeirslab.xyz. Sign in (or sign up) with Authentik (auth.jeirslab.xyz). Admins also get
  `/admin`: make admin, disable, delete.
- **One account** (`services.ultra-mtg.portal.sync`, `portal/sync.py`): Authentik holds the accounts. It pushes
  every password, disable and delete to `/sync` (only servatrice's hash, never the password), so the Cockatrice
  name and password are the sign-in's. Passwords change in Authentik only; servatrice refuses a client's change.
- **Play**: in Cockatrice, connect to `ultra-mtg-play.jeirslab.xyz`, port `443` (websocket), or `10.1.1.218:4747`
  on the home LAN. Registered names need their password; any other name joins as a guest.

## Deck sync and subscriptions

Set your Moxfield and Archidekt usernames in the portal's settings, then press *Sync now*; it also runs daily
(`ultra-mtg-moxfield`). Your public decks appear in the *Moxfield* and *Archidekt* folders of your server decks
(Webatrice, or Cockatrice's *Online decks*). To follow a creator, subscribe to their profile in the same place: their
30 most recently updated public decks appear in a folder of their own, for at most 10 creators per player. One deck
can be added by its link on the Decks page, as a copy or kept in sync (at most 50 per player).

The sync only changes files it wrote: a synced deck you edited is kept, and a newer version is added next to it.
Unsubscribing removes that creator's decks except the ones you edited. Both sites' APIs are unofficial, so expect
breakage.

## Owned cards

In the *Collection* tab, add a public Moxfield collection, a single Moxfield binder or an Archidekt collection by
its link (`portal/owned.py`). It is a copy to read: change it on its site and press *Sync*; nothing is read on a
schedule. Mark it *Print owned* when you have the cards on paper: then your decks show how many of their cards you
have, pointing at that count shows them, and a card's page lists your printings. Any printing counts, basic lands
always do. Only you see your cards. Your AI searches them with `search_my_cards` and checks a deck with `check_owned`.

## Deck-building with an AI assistant

With `services.ultra-mtg.mcp` on, add `https://<mcp host>/mcp` to Claude, ChatGPT or another MCP client as a
remote connector and sign in with Authentik. It is [mtg-mcp-server](https://github.com/j4th/mtg-mcp-server) (MIT:
Scryfall, EDHREC, Moxfield, combos, rules) behind `portal/mtg_mcp.py`, which adds that sign-in, rate limits and a
`whoami` tool (the player's Cockatrice, Moxfield and Archidekt names). `checks.mtg-mcp` tests it. Its card
tools (LAB-24, `portal/ai_cards.py`) let the player's AI draw a custom card into the chat (`preview_card`), save it
(`save_card`) and hand over its own picture: a link, ChatGPT's file parameter, or a one-time upload address. The deck
tools (`portal/deck_tools.py`) search Moxfield and Archidekt, copy or follow a deck, build and edit the player's decks,
change their sync settings, and choose each card's artwork: a real printing, or the player's own picture on a real card.

A deck goes to Forge and Grimório with its artwork, own pictures included. A deck with a custom card, which has no rules
there, is not copied.

## Playing with your own Claude Code (LAB-17)

The Claude Code plugin lives in its own public repository,
[jeirslab/ultra-mtg-claude](https://git.jeirslab.xyz/jeirslab/ultra-mtg-claude), which is also its marketplace. It
signs the player in to Authentik with a device code (client `ultra-mtg-cli`) and asks the portal for their **AI
seat**: a second Cockatrice account, `<their name>-ai`, that their Claude Code plays as. The portal serves
`/plugin/*` with that bearer token instead of forward-auth (`portal/plugin.py`, `services.ultra-mtg.portal.plugin`).

## One identity, linked data

The Authentik username is the key every app links a player's data to. Today that is the `accounts` table
(Authentik user → Cockatrice name). Deck sync, Forge decks, custom cards add their own
columns or tables keyed the same way, so a deck synced from Moxfield shows up in Cockatrice and in Forge for the
same player.

## Licence

The project's own code is GPL-3.0-or-later (`LICENSE`). Cockatrice, Servatrice and Webatrice (GPL-2.0-or-later),
Forge (GPL-3.0) and Grimório (PolyForm Noncommercial, `nix/grimorio.patch`) stay their authors', under their own
licences; this project claims no ownership of them. `NOTICE` lists them and the other third-party files.

## Layout

| Path | What |
| --- | --- |
| `flake.nix` | `packages.servatrice`, `packages.portal`, `checks.portal`, `nixosModules.default` |
| `nix/servatrice.nix` | nixpkgs' Cockatrice rebuilt with the server on and the client off |
| `docs/protocol/` | Cockatrice protocol reference, generated (`tools/protocol_docs.py`, `nix build .#protocol-docs`; `checks.protocol-docs` fails on drift) (LAB-43) |
| `nix/match-log.patch` | servatrice appends each game's public events to `$ULTRA_MTG_MATCH_LOG_DIR/<game id>.jsonl` (LAB-17) |
| `nix/module.nix` | `services.ultra-mtg`: MariaDB (socket only), servatrice (`sql` auth), the portal |
| `portal/portal.py` | The portal: stdlib HTTP server plus pymysql, behind Authentik forward-auth |
| `portal/api.py` | The JSON API under `/api/` (endpoints listed in its docstring): one function and one `ROUTES` row each |
| `portal/static/app/` | The app at `/`: hash-routed plain JS. `sample.js` holds what is not wired up yet |
| `portal/custom_cards.py` | Players' own cards and sets: upload at `/custom`, published in `/feed/tokens.xml` and `/feed/custom/` |
| `portal/proxies.py` | `/proxies`: a deck as a print-ready PDF (3x3, 63x88 mm) or an MPC Autofill order (LAB-13) |
| `portal/card_chat.py` | The card editor's chat with Claude (`services.ultra-mtg.cardChat`): an OpenAI-compatible endpoint suggests cards |
| `portal/ai_cards.py` | Custom cards made in the player's own AI app, through the MCP (LAB-24) |
| `portal/deck_tools.py`, `portal/deck_links.py` | Deck search, copying, following, editing and artwork, for the app and the MCP |
| `portal/card_maker.py` | AI card maker at `/card-maker` (`services.ultra-mtg.cardMaker`): LLM text, ComfyUI art, our own frame; saved as set `AICM` |
| `portal/owned.py` | Owned cards: collections imported by link, what a deck lacks, a card's page |
| `portal/moxfield.py`, `nix/moxfield.nix` | Moxfield and Archidekt deck sync and subscriptions: the app's buttons and the daily unit |
| `portal/ai.py`, `nix/ai.nix`, `nix/grimorio.nix` | Play against the AI (LAB-11): Grimório + Forge (`services.ultra-mtg.ai`); Grimório is PolyForm Noncommercial |
| `portal/convoke.py` | Paper cards over webcam: players' open tables at convoke.games on the Play page |
| `portal/forge.py`, `portal/forge_table.py`, `nix/forge.nix` | Forge on the Play tab (LAB-47): one shared table that starts on demand, and AI-against-AI deck tests, for the portal and the MCP (`services.ultra-mtg.forge`) |
| `portal/plugin.py` | The Claude Code plugin's sign-in and AI seat (LAB-17) |
| `scripts/release.sh` | A GitHub release after a deploy, its notes the commit subjects since the last one (LAB-59) |
| `portal/test_portal.py` | Its tests (`nix flake check`, or `python3 -m unittest test_portal` in `portal/`) |

## How it is deployed

The fleet repository (`jeirslab/fleet`) declares the host: guest `ultra-mtg` (CT 218 on rippy, 10.1.1.218)
imports `nixosModules.default` through its flake input `ultra-mtg`. Caddy puts the portal behind Authentik
(application `ultra-mtg`, open to `platform-admins`, `users` and `lab-guests`) and proxies the websocket. A change
here reaches the host by moving that input's pin in fleet and deploying the guest.
After a deploy, `scripts/release.sh <rev>` tags it (`vYYYY.MM.DD`) and writes the GitHub release; with
`services.ultra-mtg.portal.repoUrl` set, the home page's NEW links the latest release and the footer the code.

## What comes next

Tracked in Linear (team LAB, initiative *Cockatrice for friends*): open self-registration, a card feed that
stays current (missing cards such as Gwen Stacy), custom artwork, players' custom cards and sets,
Webatrice in the browser, Forge or Grimorio against AI, a public MTG MCP, MPC
proxies, and an AI card maker.
