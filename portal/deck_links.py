"""Public decks on Moxfield and Archidekt, read from their links.

The browser cannot call the deck sites (CORS), so the portal does. The sites and endpoints are the ones
Cockatrice's "load deck from website" uses. Only the deck id is taken from the player's link; the URL fetched
is built here, so no link can point the portal anywhere else.
"""
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

USERNAME = {"moxfield": r"[A-Za-z0-9_.-]{1,40}", "archidekt": r"[A-Za-z0-9_.@+ -]{1,40}"}
DECK_SITES = {
    "moxfield.com": (r"/decks/([A-Za-z0-9_-]+)/?", "https://api2.moxfield.com/v3/decks/all/{}"),
    "archidekt.com": (r"/decks/(\d+)(?:/[^/]*)?/?", "https://archidekt.com/api/decks/{}/"),
}
# The formats the portal and Webatrice tell apart; Archidekt numbers them.
ARCHIDEKT_FORMATS = {1: "standard", 2: "modern", 3: "commander", 4: "legacy", 5: "vintage", 6: "pauper"}
DECK_MAX_BYTES = 8 << 20  # a 250-card Moxfield answer is 1.3 MB
# Cockatrice names these cards by their front face; split and adventure cards keep "A // B".
FRONT_FACE_ONLY = {"transform", "modal_dfc", "flip", "double_faced_token", "reversible_card"}


def deck_api_url(link: str) -> tuple:
    """(site, API URL) for a supported deck link; ValueError for anything else."""
    u = urllib.parse.urlsplit(link.strip())
    host = u.netloc.lower().removeprefix("www.")
    if u.scheme == "https" and host in DECK_SITES:
        pattern, api = DECK_SITES[host]
        m = re.fullmatch(pattern, u.path)
        if m:
            return host, api.format(m.group(1))
    raise ValueError("Paste a deck link like https://moxfield.com/decks/... or https://archidekt.com/decks/...")


def card_line(qty, name, layout, set_code, number) -> str:
    name = " ".join(str(name).split())
    if layout in FRONT_FACE_ONLY:
        name = name.split(" // ")[0]
    line = f"{int(qty)} {name}"
    # The printing only when Webatrice's line format can hold it, else the whole line would be dropped.
    set_code, number = str(set_code or "").upper(), str(number or "")
    if re.fullmatch(r"[A-Z0-9]{2,5}", set_code) and re.fullmatch(r"[0-9A-Za-z\u2605-]+", number):
        line += f" ({set_code}) {number}"
    return line


def deck_text(site: str, deck: dict) -> str:
    zones = {"Commander": [], "Deck": [], "Sideboard": []}
    if site == "moxfield.com":
        for key, zone in (("commanders", "Commander"), ("mainboard", "Deck"), ("signatureSpells", "Deck"),
                          ("companions", "Sideboard"), ("sideboard", "Sideboard")):
            for e in (deck.get(key) or {}).values():
                c = e["card"]
                zones[zone].append(card_line(e["quantity"], c["name"], c.get("layout"), c.get("set"), c.get("cn")))
    else:
        # A category left out of the deck (Maybeboard, or the player's own) is not imported.
        out = {c["name"] for c in deck.get("categories") or [] if not c.get("includedInDeck", True)}
        # The commander's category is the "premier" one: players rename it.
        lead = {"Commander"}
        if deck.get("deckFormat") == 3:
            lead |= {c["name"] for c in deck.get("categories") or [] if c.get("isPremier")}
        for e in deck.get("cards") or []:
            first = (e.get("categories") or [""])[0]
            if e.get("deletedAt") or (first in out and first != "Sideboard"):
                continue
            c = e["card"]
            oracle = c["oracleCard"]
            zone = "Commander" if first in lead else "Sideboard" if first == "Sideboard" else "Deck"
            zones[zone].append(card_line(e["quantity"], oracle["name"], oracle.get("layout"),
                                         (c.get("edition") or {}).get("editioncode"), c.get("collectorNumber")))
    text = "\n\n".join("\n".join([zone, *lines]) for zone, lines in zones.items() if lines)
    if not text:
        raise ValueError("That deck has no cards.")
    return text + "\n"


def deck_ids(site: str, deck: dict) -> dict:
    """{"SET number": Scryfall's id} of a deck's cards, which the list's lines have no room for."""
    if site == "moxfield.com":
        cards = [(e["card"].get("set"), e["card"].get("cn"), e["card"].get("scryfall_id"))
                 for k in ("commanders", "mainboard", "signatureSpells", "companions", "sideboard") for e in (deck.get(k) or {}).values()]
    else:
        cards = [((e["card"].get("edition") or {}).get("editioncode"), e["card"].get("collectorNumber"), e["card"].get("uid")) for e in deck.get("cards") or []]
    return {f"{str(s).upper()} {n}": i for s, n, i in cards if s and n and re.fullmatch(r"[0-9a-f-]{36}", str(i))}


def bracket(deck: dict) -> int | None:
    """The Commander bracket a site gives a deck, in its listing or its own answer."""
    b = deck.get("bracket") or deck.get("edhBracket")
    return b if b in (1, 2, 3, 4, 5) else None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_a):
        return None  # a redirect would leave the URL built above; it becomes an HTTPError


_DECK_OPENER = urllib.request.build_opener(_NoRedirect)


def fetch_deck(link: str, open_=_DECK_OPENER.open) -> dict:
    site, url = deck_api_url(link)
    req = urllib.request.Request(url, headers={"User-Agent": "ultra-mtg/1.0", "Accept": "application/json"})
    try:
        with open_(req, timeout=15) as r:
            body = r.read(DECK_MAX_BYTES + 1)
        if len(body) > DECK_MAX_BYTES:
            raise ValueError("That deck is too large to import.")
        deck = json.loads(body)
        if "boards" in deck:  # Moxfield
            deck.update({zone: board["cards"] for zone, board in deck["boards"].items()})
        fmt = ARCHIDEKT_FORMATS.get(deck.get("deckFormat")) if site == "archidekt.com" else deck.get("format")
        return {"name": str(deck.get("name") or "")[:80], "text": deck_text(site, deck), "ids": deck_ids(site, deck), "format": str(fmt or ""),
                "bracket": bracket(deck),
                "updated": str(deck.get("lastUpdatedAtUtc") or deck.get("updatedAt") or "")[:40]}
    except urllib.error.HTTPError as ex:
        print(f"portal: deck import: {url}: HTTP {ex.code}", file=sys.stderr, flush=True)
        why = "no public deck at that link" if ex.code in (403, 404) else f"it answered {ex.code}"
        raise ValueError(f"{site}: {why}.") from ex
    except (OSError, KeyError, TypeError, AttributeError, json.JSONDecodeError) as ex:
        print(f"portal: deck import: {url}: {ex!r}", file=sys.stderr, flush=True)
        raise ValueError(f"Could not read that deck from {site}.") from ex
