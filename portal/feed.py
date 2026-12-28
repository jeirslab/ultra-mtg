"""ultra-mtg card feed: a mirror of the card data Cockatrice's Oracle imports, refreshed by a daily timer.

A player points Oracle at <portal>/feed/AllPrintings.json.xz once (Cockatrice: Help > Check for Card
Updates..., "Download URL"). Oracle keeps a custom URL, and the client's own update check reruns it with
that URL, so new sets reach every player without them doing anything again. The mirror is also where
custom cards and sets will be merged in (LAB-6), so they reach clients the same way.

  AllPrintings.json.xz   MTGJSON's card data; downloaded again only when MTGJSON's version changes
  tokens.xml             Cockatrice's token list; downloaded on every run (it is small)
  commanders.txt         names of the cards that can be a commander, from Scryfall; servatrice reads it at game start
  brackets.json          what the portal estimates a Commander deck's bracket from (brackets.py): Scryfall's Game Changers,
                         mass land denial and extra turns, and Commander Spellbook's two-card combos
  meta.json              {"version": MTGJSON version, "updated": unix time this mirror last changed}

Usage: feed.py <directory>
"""
import json
import lzma
import os
import sys
import time
import urllib.parse
import urllib.request

MTGJSON = "https://mtgjson.com/api/v5/"
TOKENS_URL = "https://raw.githubusercontent.com/Cockatrice/Magic-Token/master/tokens.xml"
CARDS = "AllPrintings.json.xz"
COMMANDERS_URL = "https://api.scryfall.com/cards/search?q=is%3Acommander+or+t%3Abackground"

SCRYFALL_CARDS = "https://api.scryfall.com/cards/search?q="
# A planeswalker's ultimate is no plan to deny lands.
BRACKET_CARDS = {"game_changers": "is:gamechanger", "land_denial": "otag:mass-land-denial -t:planeswalker", "extra_turns": "otag:extra-turn"}
# About 30 pages of 2 seconds each. Its bracket 4 combos ("ruthless") are the early ones.
COMBOS_URL = "https://backend.commanderspellbook.com/variants/?" + urllib.parse.urlencode(
    {"q": "cards=2 bracket>=3 legal:commander", "limit": 100, "ordering": "id"})


def download(url: str, dest: str) -> None:
    """Download url to dest whole, or raise. A short body counts as a failure."""
    req = urllib.request.Request(url, headers={"User-Agent": "ultra-mtg-feed", "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=120) as r, open(dest, "wb") as f:
        expected, n = r.headers.get("Content-Length"), 0
        while chunk := r.read(1 << 20):
            f.write(chunk)
            n += len(chunk)
    if expected is not None and n != int(expected):
        raise OSError(f"{url}: got {n} of {expected} bytes")


def _cards_ok(path: str) -> bool:
    try:
        with lzma.open(path) as f:
            return f.read(1) == b"{"
    except (lzma.LZMAError, EOFError, OSError):
        return False


def _tokens_ok(path: str) -> bool:
    with open(path, "rb") as f:
        return f.read(256).removeprefix(b"\xef\xbb\xbf").lstrip().startswith(b"<")


def _replace(d: str, name: str, url: str, ok, get) -> None:
    part = os.path.join(d, name + ".part")
    try:
        get(url, part)
        if not ok(part):
            raise OSError(f"{url}: not the expected format")
        os.replace(part, os.path.join(d, name))  # readers see the old file or the new one, never half of one
    finally:
        if os.path.exists(part):
            os.remove(part)


def _pages(get, url: str, dest: str) -> list:
    """Every entry of a paged Scryfall or Commander Spellbook answer; dest holds a page at a time."""
    out = []
    while url:
        get(url, dest)
        with open(dest, encoding="utf-8") as f:
            page = json.load(f)
        out += page["data"] if "data" in page else page["results"]
        url = page.get("next_page") or page.get("next")
        time.sleep(0.1)  # Scryfall asks for 50-100 ms between requests
    return out


def _get_commanders(get):
    """A `get` for _replace that writes one card name per line."""
    def names(url, dest):
        found = [c["name"] for c in _pages(get, url, dest)]
        with open(dest, "w", encoding="utf-8") as f:
            f.write("\n".join(found) + "\n")
    return names


def _get_brackets(get):
    """A `get` for _replace that writes brackets.json: front faces in lower case, combos as [card, card, early]."""
    def write(url, dest):
        front = lambda name: name.split(" // ")[0].lower()  # noqa: E731
        out = {k: [front(c["name"]) for c in _pages(get, SCRYFALL_CARDS + urllib.parse.quote(q), dest)] for k, q in BRACKET_CARDS.items()}
        combos = [(sorted({front(u["card"]["name"]) for u in v["uses"]}), v["bracketTag"] == "R") for v in _pages(get, url, dest)]
        out["combos"] = [[*cards, early] for cards, early in combos if len(cards) == 2]  # not two copies of one card
        with open(dest, "w", encoding="utf-8") as f:
            json.dump(out, f)
    return write


def _brackets_ok(path: str) -> bool:
    with open(path, encoding="utf-8") as f:
        return all(json.load(f).values())


def sync(d: str, get=download, now=time.time) -> str:
    """Bring directory d up to date. Returns what happened, for the log."""
    meta_path = os.path.join(d, "meta.json")
    try:
        with open(meta_path, encoding="utf-8") as f:
            meta = json.load(f)
    except (OSError, ValueError):
        meta = {}
    get(MTGJSON + "Meta.json", meta_path + ".part")
    try:
        with open(meta_path + ".part", encoding="utf-8") as f:
            version = json.load(f)["data"]["version"]
    finally:
        os.remove(meta_path + ".part")

    _replace(d, "tokens.xml", TOKENS_URL, _tokens_ok, get)
    _replace(d, "commanders.txt", COMMANDERS_URL, os.path.getsize, _get_commanders(get))
    try:
        _replace(d, "brackets.json", COMBOS_URL, _brackets_ok, _get_brackets(get))
    except (OSError, ValueError, KeyError, TypeError) as ex:  # the old lists still serve, and the cards must not wait for these
        print(f"feed: brackets: {ex!r}", file=sys.stderr, flush=True)
    if meta.get("version") == version and os.path.exists(os.path.join(d, CARDS)):
        return f"cards current at MTGJSON {version}; tokens refreshed"
    _replace(d, CARDS, MTGJSON + CARDS, _cards_ok, get)
    with open(meta_path + ".part", "w", encoding="utf-8") as f:
        json.dump({"version": version, "updated": int(now())}, f)
    os.replace(meta_path + ".part", meta_path)
    return f"cards updated {meta.get('version', 'none')} -> {version}; tokens refreshed"


if __name__ == "__main__":
    print("feed:", sync(sys.argv[1]), flush=True)
