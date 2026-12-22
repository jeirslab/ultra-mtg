# ultra-mtg

Cockatrice for friends: the dev server where the Linear initiative **Cockatrice for friends** (team LAB) is built and
tried before the stable jeirslab Cockatrice server gets it.

- **Portal**: https://ultra-mtg.jeirslab.xyz. Sign in with Authentik (auth.jeirslab.xyz). Create or link your
  Cockatrice account, change its password. Admins also get `/admin`: set any account's password, make admin, ban,
  delete.
- **Play**: in Cockatrice, connect to `ultra-mtg-play.jeirslab.xyz`, port `443` (websocket), or `10.1.1.218:4747`
  on the home LAN. Registered names need their password; any other name joins as a guest.

## Deck-building with an AI assistant

With `services.ultra-mtg.mcp` on, add `https://<mcp host>/mcp` to Claude, ChatGPT or another MCP client as a
remote connector and sign in with Authentik. It is [mtg-mcp-server](https://github.com/j4th/mtg-mcp-server) (MIT:
Scryfall, EDHREC, Moxfield, combos, rules) behind `portal/mtg_mcp.py`, which adds that sign-in, rate limits and a
`whoami` tool (the player's Cockatrice and Moxfield names). `checks.mtg-mcp` tests it.

## One identity, linked data

The Authentik username is the key every app links a player's data to. Today that is the `accounts` table
(Authentik user → Cockatrice name). Moxfield sync, Forge decks, artwork choices and custom cards add their own
columns or tables keyed the same way, so a deck synced from Moxfield shows up in Cockatrice and in Forge for the
same player.

## Layout

| Path | What |
| --- | --- |
| `flake.nix` | `packages.servatrice`, `packages.portal`, `checks.portal`, `nixosModules.default` |
| `nix/servatrice.nix` | nixpkgs' Cockatrice rebuilt with the server on and the client off |
| `nix/module.nix` | `services.ultra-mtg`: MariaDB (socket only), servatrice (`sql` auth), the portal |
| `portal/portal.py` | The portal: stdlib HTTP server plus pymysql, behind Authentik forward-auth |
| `portal/test_portal.py` | Its tests (`nix flake check`, or `python3 -m unittest test_portal` in `portal/`) |

## How it is deployed

The fleet repository (`jeirslab/fleet`) declares the host: guest `ultra-mtg` (CT 218 on rippy, 10.1.1.218)
imports `nixosModules.default` through its flake input `ultra-mtg`. Caddy puts the portal behind Authentik
(application `ultra-mtg`, open to `platform-admins`, `users` and `lab-guests`) and proxies the websocket. A change
here reaches the host by moving that input's pin in fleet and deploying the guest.

## What comes next

Tracked in Linear (team LAB, initiative *Cockatrice for friends*): open self-registration, a card feed that
stays current (missing cards such as Gwen Stacy), alternative and custom artwork, players' custom cards and sets,
a Commander zone, Webatrice in the browser, Moxfield sync, Forge or Grimorio against AI, a public MTG MCP, MPC
proxies, and an AI card maker.
