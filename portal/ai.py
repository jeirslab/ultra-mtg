"""Play against the AI (LAB-11): copy the player's Cockatrice deck storage into Grimório, then send them there.

GET /ai/ syncs and redirects, on the portal and on Grimório's own hostname, where the proxy sends / without ?synced. Cockatrice is the source of truth: a synced deck is overwritten by the
next visit; decks deleted in Cockatrice stay in Grimório until removed there. A deck with a card Grimório has no
rules for (a custom card) is not copied. Deck owner = Authentik username, which
the portal passes to Grimório as Remote-User (the same header the reverse proxy sets for the browser).
"""
import hashlib
import html
import json
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

MAX_DECKS = 100
COMMANDER_FORMATS = {"commander", "brawl", "standardbrawl", "paupercommander", "oathbreaker", "duel", "predh"}


def cod_to_deck(content: str, fallback_name: str, full_names: dict):
    """A .cod file as Grimório's deck JSON; None if it has no cards or is not one."""
    if "<!DOCTYPE" in content or "<!ENTITY" in content:
        return None
    try:
        root = ET.fromstring(content.encode("utf-8"))
    except ET.ParseError:
        return None
    zones = {"main": {}, "side": {}, "commander": {}}
    for zone in root.iter("zone"):
        key = {"main": "main", "side": "side", "commander": "commander", "commanders": "commander"}.get(zone.get("name"))
        if not key:
            continue  # maybeboard, tokens
        for card in zone.iter("card"):
            name, qty = card.get("name") or "", card.get("number") or "1"
            if name and qty.isdigit() and 0 < int(qty) <= 250:
                name = full_names.get(name, name)  # Cockatrice names two-faced cards by their front face
                z = zones["commander" if card.get("commander") == "1" else key]  # Webatrice's mark
                z[name] = min(250, z.get(name, 0) + int(qty))
    fmt = (root.findtext("format") or "").strip().lower()
    main, side, commanders = zones["main"], zones["side"], list(zones["commander"])
    # Cockatrice players keep the commander in the sideboard.
    if fmt in COMMANDER_FORMATS and not commanders and 0 < len(side) <= 2 and sum(main.values()) + sum(side.values()) == 100:
        commanders, side = list(side), {}
    if not main and not commanders:
        return None
    name = (root.findtext("deckname") or "").strip() or fallback_name
    return {"name": name[:200], "format": fmt[:40] or ("commander" if commanders else "casual"), "main": main,
            "side": side, "commanders": commanders, "count": sum(main.values()) + len(commanders),
            "cover": (commanders or list(main))[0]}


def decks_of(store, name):
    """(file id, file name, .cod text) of the decks in that Cockatrice account's deck storage, subscribed ones last."""
    return store._q("servatrice",
                    "SELECT d.id, d.name, d.content FROM cockatrice_decklist_files d"
                    " JOIN cockatrice_users u ON u.id=d.id_user LEFT JOIN ultra_mtg.moxfield_decks m ON m.file_id=d.id"
                    " WHERE u.name=%s ORDER BY COALESCE(m.source LIKE '%%:%%', 0), d.id LIMIT %s",
                    (name, MAX_DECKS))[1]


class Table:
    """Grimório's HTTP API as one player."""

    def __init__(self, base: str, who: str, open_=urllib.request.urlopen):
        self.base, self.who, self.open = base, who, open_

    def call(self, method, path, body=None):
        req = urllib.request.Request(self.base + path, method=method,
                                     data=None if body is None else json.dumps(body).encode(),
                                     headers={"Remote-User": self.who, "Content-Type": "application/json"})
        with self.open(req, timeout=30) as r:
            return json.loads(r.read())


def full_names(table) -> dict:
    """{name or front face: Grimório's name} of every card it knows."""
    names = [c["n"] for c in table.call("GET", "/data/cards.json")]
    return {**{n.split(" // ")[0]: n for n in names if " // " in n}, **{n: n for n in names}}


def sync(table, who: str, rows) -> int:
    """Write the changed decks into Grimório; returns how many were written."""
    if not rows:
        return 0
    names, written = full_names(table), 0
    owner = hashlib.sha256(who.encode()).hexdigest()[:12]
    for file_id, file_name, content in rows:
        deck = cod_to_deck(content, file_name, names)
        if not deck or not all(c in names for c in (*deck["main"], *deck["side"], *deck["commanders"])):
            continue
        path = f"/api/decks/cod-{owner}-{file_id}"
        try:
            try:
                old = table.call("GET", path)
                if all(old.get(k) == deck[k] for k in ("name", "format", "main", "side", "commanders")):
                    continue
            except urllib.error.HTTPError as ex:
                if ex.code != 404:
                    raise
            table.call("PUT", path, deck)
            written += 1
        except urllib.error.HTTPError as ex:  # one refused deck must not keep the others out
            print(f"portal: ai: deck {file_id}: HTTP {ex.code}", file=sys.stderr, flush=True)
    return written


def open_table(portal, who: str) -> tuple:
    """(redirect URL, "") or ("", error text) for GET /ai/."""
    url = portal.cfg.get("aiUrl")
    if not url:
        return "", "Playing against the AI is not switched on."
    name = portal.store.link_of(who)
    if name:
        try:
            sync(Table(portal.cfg["aiApi"], who), who, decks_of(portal.store, name))
        except (OSError, ValueError) as ex:
            print(f"portal: ai: {ex!r}", file=sys.stderr, flush=True)
            return "", "The AI table is not answering. Try again in a minute, or tell an admin."
    return url + "?synced=1", ""


def card(cfg: dict) -> str:
    if not cfg.get("aiUrl"):
        return ""
    return ("<div class=card><h2>Play against the AI</h2><p><a href=/ai/><b>Open the AI table</b></a> "
            "&mdash; the decks saved on the server (your Cockatrice deck storage) are copied in first.</p>"
            f"<p class=muted>Runs <a href='{html.escape('https://github.com/hubertdungen/grimorio')}'>Grim&oacute;rio</a> "
            "with the Forge rules engine.</p></div>")
