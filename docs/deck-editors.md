# MTG deck editors for a private Cockatrice server

Researched 2026-12-22 from GitHub metadata, READMEs and shallow source reads. Nothing was run. "Not found" means a source search found nothing, not proof of absence.

## Comparison

| Candidate | License | Last push / stars | Stack | Web self-host | Card data | Custom cards | Export | Commander | Auth | Effort |
|---|---|---|---|---|---|---|---|---|---|---|
| [Webatrice](https://github.com/Cockatrice/Webatrice) | GPL-2.0 | 2026-08 / 5 | React, TS | Static SPA + Servatrice WebSocket | Your `cards.xml`; Scryfall fallback | Yes, via XML | text, Arena, .cod | Format only, no command zone | Servatrice login | Low-medium |
| [Aetherhub](https://github.com/DorkSoul/Aetherhub) | GPL-3.0 | 2026-12 / 1 | TS + Rust engine | Docker | Scryfall bulk | Yes, in UI | Moxfield and other text | Yes | Own accounts | Medium |
| [Deck Lotus](https://github.com/madeofpendletonwool/deck-lotus) | MIT (stated, no LICENSE file) | 2026-12 / 37 | Node, SQLite | Docker | MTGJSON | Not found | Moxfield, Arena, MTGO, text, CSV | Yes, full | Own (JWT, API key) | Medium-high |
| [Manafolio](https://github.com/batman-2099/manafolio) | MIT | 2026-12 / 3 | React, Express | Docker | Scryfall | Not found | decklists | Yes | Own or **OIDC** | Medium-high |
| [OpenMTG](https://github.com/DredBaron/OpenMTG) | AGPL-3.0 | 2026-12 / 15 | FastAPI, React | Docker | Scryfall | Not mentioned | several | Commander zone | Own accounts | Medium-high |
| [CubeCobra](https://github.com/dekkerglen/CubeCobra) | Apache-2.0 (README says ISC) | 2026-12 / 272 | TS, DynamoDB, S3 | Needs AWS or LocalStack | Scryfall | Per-card name and image overrides | .cod and others | Cubes, not decks | Own accounts | High |
| [Cockatrice desktop](https://github.com/Cockatrice/Cockatrice) | GPL-2.0 | 2026-12 / 1852 | C++/Qt | Desktop | Local XML | **Yes, native** | .cod, text | Yes | n/a | None |
| [Forge](https://github.com/Card-Forge/forge) | GPL-3.0 | 2026-12 / 2998 | Java | Desktop | Own scripts | Yes, script files | Forge formats | Yes | n/a | Not useful |
| [XMage](https://github.com/magefree/mage) / [Playmat](https://github.com/arcanite24/playmat) | MIT | 2026-12 / 2439, 144 | Java | Playmat: Docker | Engine; Scryfall images | Only engine-implemented cards | .dck | Yes | Own | Not useful |

## Candidates

**Webatrice** is the official Cockatrice web client and has a [deck editor](https://github.com/Cockatrice/Webatrice/tree/HEAD/packages/webatrice/src/features/decks). Decks are saved to Servatrice's own deck storage, so they appear in desktop Cockatrice with no sync work. Each browser imports card data once. The importer accepts only files named `cards.xml`, `tokens.xml` or `spoiler.xml` and skips others, so separate custom-set XML files must be merged into one of these (`spoiler.xml` is the obvious slot). It needs Servatrice's WebSocket listener. A header-auth proxy can gate the page, but users still log in to Servatrice. Compatibility with your 3.0 server is untested. It has few stars because the repo is young.

**Aetherhub** is a friends-group deckbuilder and tabletop with [custom cards](https://github.com/DorkSoul/Aetherhub/blob/HEAD/packages/server/src/db/migrations.ts) entered by hand (name, cost, type, text, image). Custom cards all sit in one "custom" set. No MTGJSON import, `.cod` export or header auth found. It is a young one-star project.

**Deck Lotus** is the most polished pure builder and reads MTGJSON's SQLite file. Custom sets would mean injecting rows into its database and surviving its auto-refresh, which in practice means a fork.

**Manafolio** and **OpenMTG** are collection managers with deck building. Manafolio's OIDC support works with Authentik directly. Neither shows custom card support.

**CubeCobra** is mature but cube-focused and AWS-shaped. Its overrides restyle existing entries. [CubeArtisan](https://github.com/CubeArtisan/cubeartisan) (AGPL) has been idle since 2024-12.

**Cockatrice desktop** already does the job: [custom card and set XML](https://github.com/Cockatrice/Cockatrice/wiki/Custom-Cards-&-Sets), plus [deck import](https://cockatrice.github.io/docs/db/d91/importing_decks.html) from Moxfield, Archidekt and others.

**Forge** supports [custom cards](https://github.com/Card-Forge/forge/blob/master/docs/Creating-a-custom-Card.md) and [sets](https://github.com/Card-Forge/forge/blob/master/docs/Creating-a-custom-Set.md), but it is a desktop rules engine that needs card scripts. **XMage/Playmat** can only play cards the engine implements.

## Dropped

- [Grimório](https://github.com/hubertdungen/grimorio): the best auth fit found (reads `Remote-User`, Docker, multi-user), but it is PolyForm Noncommercial, so source-available rather than open source. No custom card support found. Reconsider only if that license is acceptable and custom cards don't matter.
- [ManaWorks Vault](https://github.com/Shwhat/mana-vault): custom cards and custom sets with a card maker, the closest feature match, but **no license file or statement found**. Ask the author before using it.
- Frogtown: no open-source web editor found ([frogtownstatic](https://github.com/ToyDragon/frogtownstatic) has no license).
- [mtgatool](https://github.com/mtgatool/mtgatool-desktop): desktop Arena tracker.
- Also seen, very small and not examined for custom cards: [Bindarr](https://github.com/thenotoriousJeremy/bindarr) (collection), [MagicAIBuilder](https://github.com/KaelSensei/MagicAIBuilder), [skelhammer/mtg-deck-builder](https://github.com/skelhammer/mtg-deck-builder), [the-ninety-nine](https://github.com/ghostfrogcherry/the-ninety-nine).

## Making the custom cards

- [Magic Set Editor](https://github.com/twanvl/MagicSetEditor2) (desktop) plus the [Full Magic Pack](https://github.com/MagicSetEditorPacks/Full-Magic-Pack), which ships a `magic-cockatrice-v2` export template. This is the shortest route from design to Cockatrice XML.
- [Card Conjurer fork](https://github.com/joshbirnholz/cardconjurer) (web, Docker) makes images only, and GitHub shows no license.

## Keeping decks on Moxfield instead

I found no Moxfield custom-card or placeholder feature. There is a [feedback request, "Allow Custom Cards"](https://moxfield.nolt.io/1432); the page returned 403, so its status is unverified.

A workable substitute is an **overlay in the portal**: the deck stays on Moxfield, the portal stores "add these custom cards, cut these" per deck URL, and applies it when building the `.cod`. It is explicit and does not depend on Moxfield tags or notes (I did not check whether the public deck data exposes them). The limit is that Moxfield's stats and card count won't include the custom cards.

## Recommendation

**1. Portal overlay plus desktop Cockatrice (start here).** Publish the custom sets as Cockatrice XML from the portal and add the overlay above. Players with fully custom decks use the desktop editor. This is the least code, and no new service or second account.

**2. Webatrice, if people want to edit in a browser.** Host the static build behind Authentik, expose the Servatrice WebSocket, and have the portal serve one merged `spoiler.xml` with the custom cards. Trial first: 3.0 compatibility, a custom card importing and saving, and whether the lack of a command zone matters to your Commander players.

**Alternative: a small editor in the portal.** Worth it only if one-time card import and a second login prove annoying. Scope:

- search over MTGJSON plus custom sets (SQLite);
- deck list with quantities, main, side and commander;
- paste plain text, or import a Moxfield URL with the existing fetch;
- download `.cod` and plain text;
- decks keyed on `X-Authentik-Username`.

Leave out playtesting, prices, collection and recommendations. Roughly 500-900 lines with tests. Its gap against Webatrice: decks do not land in Servatrice deck storage unless you add that too.
