"""Commander brackets: the one Moxfield or Archidekt gives a deck, else an estimate from its cards.

A site's bracket (table ultra_mtg.deck_brackets) counts only while the deck's text is the one it was given for, so a deck
edited here is estimated instead. The estimate follows Wizards' rules with the lists feed.py refreshes daily
(brackets.json: Game Changers, mass land denial, extra turns, two-card combos). Checked against Moxfield's own on 65
decks (2026-12-27): 64 agree, counting its 5 as a 4. Cards cannot tell 1 from 2 or 4 from 5, which are about what the
players intend: an estimate is 2, 3 or 4.
"""
import json
import os

FILE = "brackets.json"
_lists = {}  # path -> (mtime, lists)


def migrate(store) -> None:
    store._q("ultra_mtg", "CREATE TABLE IF NOT EXISTS deck_brackets ("
                          " file_id INT UNSIGNED PRIMARY KEY, sha256 CHAR(64) NOT NULL, bracket TINYINT NULL)")


def front(name: str) -> str:
    return name.split(" // ")[0].lower()


def lists(feed_dir: str) -> dict | None:
    """feed.py's lists; None until it has written them."""
    path = os.path.join(feed_dir, FILE)
    try:
        mtime = os.stat(path).st_mtime
        if _lists.get(path, (None,))[0] != mtime:
            with open(path, encoding="utf-8") as f:
                _lists[path] = (mtime, json.load(f))
    except (OSError, ValueError):
        return None
    return _lists[path][1]


def _some(what: str, names: list) -> list:
    return [f"{what} ({', '.join(names[:4])}{' and more' if len(names) > 4 else ''})"] if names else []


def estimate(names, known: dict) -> tuple:
    """(bracket 2 to 4, why) of a Commander deck with these cards."""
    deck = {front(n): n.split(" // ")[0] for n in names}
    changers, denial, turns = ([deck[n] for n in known[k] if n in deck] for k in ("game_changers", "land_denial", "extra_turns"))
    combos = [(early, f"{deck[a]} + {deck[b]}") for a, b, early in known["combos"] if a in deck and b in deck]
    early, late = [c for e, c in combos if e], [c for e, c in combos if not e]
    chained = turns if len(turns) > 2 else []  # one or two are allowed anywhere; three or more are there to be chained
    why = (_some(f"{len(changers)} Game Changer{'s' * (len(changers) != 1)}", changers) + _some("mass land denial", denial)
           + _some("many extra turns", chained) + _some("early two-card combo", early) + _some("late two-card combo", late))
    level = 4 if len(changers) > 3 or denial or chained or early else 3 if changers or late else 2
    return level, "; ".join(why) or "no Game Changers, mass land denial, chained extra turns or two-card combos"
