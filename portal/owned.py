"""Owned cards (LAB-54): a player's public Moxfield or Archidekt collections, copied here to read, never to edit.

  GET    /api/owned                    {collections: [{id, name, site, link, printed, cards, message, synced, running}]}
  GET    /api/owned/progress           {progress: {id: {seconds, steps: [{text, done, total}], latest: [{name, img}]}}}: reads going on now
  POST   /api/owned {link, printed}    add one collection by its link, and read it
  POST   /api/owned/<id>/sync          read it again
  PUT    /api/owned/<id> {printed}     whether the player has these cards on paper ("Print owned")
  DELETE /api/owned/<id>               forget it
  GET    /api/owned/cards?text=&type=&colors=&max_mv=&collection=&page=    search, a page of cards by name
  POST   /api/owned/check {deck} or {cards: [{name, qty}]}                 {owned, of, missing}
  GET    /api/decks/<id>/owned         the deck's cards the player owns, each with a picture of their printing
  GET    /api/card?name=               one card: its text, the player's copies and their decks with it

Only collections marked "Print owned" count as owned, any printing of a card does, and basic lands always do. Everything
here is the player's own: nobody else can read it. A collection is read only when its player asks, one request a second.
A read is stored under a new `run` and shown once complete, so a failed one leaves the cards as they were.
"""
import csv
import datetime
import functools
import io
import re
import secrets
import sys
import threading
import time
import urllib.error
import urllib.parse

import deck_links
import deck_tools
import moxfield

LINKS = ((r"https://(?:www\.)?moxfield\.com/collection/([A-Za-z0-9_-]{6,40})", "moxfield", "collection"),
         (r"https://(?:www\.)?moxfield\.com/binders/([A-Za-z0-9_-]{6,40})", "moxfield", "binder"),
         (r"https://(?:www\.)?archidekt\.com/collection/(?:v2/)?(\d{1,12})", "archidekt", "collection"))
PAGES = {("moxfield", "collection"): "https://moxfield.com/collection/", ("moxfield", "binder"): "https://moxfield.com/binders/",
         ("archidekt", "collection"): "https://archidekt.com/collection/v2/"}
MOXFIELD = {"collection": "https://api2.moxfield.com/v1/collections/search/{}?", "binder": "https://api2.moxfield.com/v1/trade-binders/{}/search?"}
ARCHIDEKT = "https://archidekt.com/api/collection/export/v2/{}/"  # what its own export button asks
FIELDS = ["quantity", "card__oracleCard__name", "modifier", "card__uid", "card__edition__editioncode", "card__collectorNumber"]
MAX_COLLECTIONS, MAX_ROWS = 10, 50000
COOLDOWN = 60     # seconds between two reads of a collection
PAGE = 40         # cards in a search answer: the MCP cuts answers at 100 kB
NOT_CARDS = {"token", "double_faced_token", "emblem", "art_series"}
BASICS = {"plains", "island", "swamp", "mountain", "forest"}
LATEST = 6        # cards shown while a collection is read
_running, _pressed, _guard = {}, {}, threading.Lock()  # _running: {collection id: what get_progress shows of its read}


class Refused(ValueError):
    """Why a collection was not read, for the player."""


def _bad(message: str, code: int = 400):
    from api import ApiError  # api imports this module
    return ApiError(code, message)


def migrate(store) -> None:
    store._q("ultra_mtg", "CREATE TABLE IF NOT EXISTS owned_collections (id CHAR(12) PRIMARY KEY, authentik_user VARCHAR(150) NOT NULL,"
                          " site VARCHAR(20) NOT NULL, kind VARCHAR(20) NOT NULL, ref VARCHAR(40) NOT NULL, name VARCHAR(100) NOT NULL,"
                          " printed TINYINT NOT NULL, run CHAR(12) NOT NULL DEFAULT '', message VARCHAR(255) NOT NULL DEFAULT '',"
                          " synced VARCHAR(20) NOT NULL DEFAULT '', added BIGINT NOT NULL)")
    store._q("ultra_mtg", "CREATE TABLE IF NOT EXISTS owned_cards (collection CHAR(12) NOT NULL, run CHAR(12) NOT NULL, scryfall_id CHAR(36) NOT NULL,"
                          " finish VARCHAR(10) NOT NULL, qty INT NOT NULL, front VARCHAR(200) NOT NULL, name VARCHAR(200) NOT NULL,"
                          " set_code VARCHAR(10) NOT NULL, number VARCHAR(20) NOT NULL, type_line VARCHAR(200) NOT NULL, cost VARCHAR(100) NOT NULL,"
                          " mv INT NOT NULL, colors VARCHAR(5) NOT NULL, rules TEXT NOT NULL, PRIMARY KEY (collection, run, scryfall_id, finish))")


# ── reading the sites ───────────────────────────────────────────────────────

def parse_link(link: str) -> tuple:
    """(site, kind, id) of a collection link."""
    url = str(link).strip().split("?")[0].split("#")[0].rstrip("/")
    for pattern, site, kind in LINKS:
        if m := re.fullmatch(pattern, url):
            return site, kind, m[1]
    raise _bad("Paste the link of one collection: https://moxfield.com/collection/..., https://moxfield.com/binders/... "
               "or https://archidekt.com/collection/v2/...")


def _moxfield(kind: str, ref: str, ask, _lookup, tell) -> tuple:
    """(name, [(copies, finish, card)]); tell(step, done, total, its latest cards) as it goes."""
    tell("Reading it from Moxfield", 0, 0)
    rows, page, pages, name = {}, 1, 1, ""
    while page <= pages:
        d = ask(MOXFIELD[kind].format(ref) + urllib.parse.urlencode({"pageNumber": page, "pageSize": 100}))
        total, pages = int(d["totalResults"]), int(d["totalPages"])
        if total > MAX_ROWS:
            raise Refused(f"That collection has more than {MAX_ROWS} entries, the most this server reads.")
        rows.update((r["id"], r) for r in d["data"])
        tell("Reading it from Moxfield", len(rows), total, [(r["card"]["name"], r["card"].get("scryfall_id")) for r in d["data"][-LATEST:]])
        if page == 1 and d["data"]:
            name = d["data"][0]["tradeBinder"]["name"] if kind == "binder" else f"{d['user']['userName']}'s collection"
        page += 1
    if len(rows) != total:
        raise Refused("The collection changed while it was being read. Sync it again.")
    return name, [(r["quantity"], r["finish"], r["card"]) for r in rows.values() if r.get("game") == "paper" and not r.get("isProxy")]


def _archidekt(_kind: str, ref: str, ask, lookup, tell) -> tuple:
    rows, page, more, columns = [], 1, True, None
    tell("Reading it from Archidekt", 0, 0)
    while more:
        d = ask(ARCHIDEKT.format(ref), body={"fields": FIELDS, "page": page, "game": 1, "pageSize": 2500})  # game 1: paper
        if d["totalRows"] > MAX_ROWS:
            raise Refused(f"That collection has more than {MAX_ROWS} entries, the most this server reads.")
        got = list(csv.reader(io.StringIO(d["content"])))
        columns = columns or got.pop(0)  # only the first page names them
        rows, page, more = rows + [dict(zip(columns, x)) for x in got], page + 1, d["moreContent"] and bool(got)
        tell("Reading it from Archidekt", len(rows), d["totalRows"], [(r["Name"], r["Scryfall ID"]) for r in rows[-LATEST:]])
    if len(rows) != d["totalRows"]:
        raise Refused("The collection changed while it was being read. Sync it again.")
    # The export has no card text.
    ids, known = [{"id": i} for i in dict.fromkeys(r["Scryfall ID"] for r in rows) if i], {}
    try:
        for i in range(0, len(ids), 75):  # as many as Scryfall takes at once
            tell("Looking the cards up on Scryfall", i, len(ids), [(p["name"], p["id"]) for p in [*known.values()][-LATEST:]])
            known.update((p["id"], p) for p in lookup(ids[i:i + 75]))
    except ValueError as ex:
        raise Refused("Scryfall did not answer. Sync it again later.") from ex
    return f"Archidekt collection {ref}", [
        (r["Quantity"], r["Finish"], known.get(r["Scryfall ID"]) or {"id": r["Scryfall ID"], "name": r["Name"], "set": r["Edition Code"],
                                                                      "collector_number": r["Collector Number"]}) for r in rows]


def _row(card: dict) -> tuple:
    """What is kept of a card; Moxfield's cards have the shape of Scryfall's."""
    faces = card.get("card_faces") or [card]
    return (deck_tools._front(card["name"])[:200], card["name"][:200], str(card.get("set") or "").lower()[:10],
            str(card.get("cn") or card.get("collector_number") or "")[:20], (card.get("type_line") or "")[:200],
            (card.get("mana_cost") or faces[0].get("mana_cost") or "")[:100], int(card.get("cmc") or 0),
            "".join(c for c in "WUBRG" if c in (card.get("color_identity") or [])),
            "\n//\n".join(t for f in faces if (t := f.get("oracle_text") or "")) or card.get("oracle_text") or "")


def _read(site: str, kind: str, ref: str, ask, lookup, tell) -> tuple:
    """(name, {(Scryfall id, finish): [copies, kept fields]}, entries left out)"""
    name, entries = {"moxfield": _moxfield, "archidekt": _archidekt}[site](kind, ref, ask, lookup, tell)
    cards, skipped = {}, 0
    for qty, finish, card in entries:
        sid, finish = str(card.get("scryfall_id") or card.get("id") or ""), str(finish).lower()
        if card.get("layout") in NOT_CARDS:
            continue
        if not re.fullmatch(r"[0-9a-f-]{36}", sid):
            skipped += 1
            continue
        kept = cards.setdefault((sid, finish if finish in ("foil", "etched") else ""), [0, _row(card)])
        kept[0] += int(qty)
    return name, cards, skipped


def _tell(cid: str, text: str, done: int, total: int, latest=()) -> None:
    """Keep how far the read of a collection is, for get_progress."""
    now = _running[cid]
    now["steps"] = [*(s for s in now["steps"] if s["text"] != text), {"text": text, "done": done, "total": total}]
    if latest:
        now["latest"] = [{"name": name, "img": image(sid)} for name, sid in latest if re.fullmatch(r"[0-9a-f-]{36}", str(sid))]


def sync(store, cid: str, ask=None, lookup=None) -> None:
    """Read one collection and replace what is here of it."""
    site, kind, ref, name, old = store._q("ultra_mtg", "SELECT site, kind, ref, name, run FROM owned_collections WHERE id=%s", (cid,))[1][0]
    try:
        new, cards, skipped = _read(site, kind, ref, ask or deck_tools.ask, lookup, functools.partial(_tell, cid))
    except Refused as ex:
        message = str(ex)
    except urllib.error.HTTPError as ex:
        print(f"owned: {site} {kind} {ref}: {ex!r}", file=sys.stderr, flush=True)
        message = (f"There is no public collection at that link. Make it public on {moxfield.SITES[site]}, then sync it again."
                   if ex.code in (400, 401, 403, 404) else f"{moxfield.SITES[site]} answered {ex.code}. Try again later.")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as ex:
        print(f"owned: {site} {kind} {ref}: {ex!r}", file=sys.stderr, flush=True)
        message = f"{moxfield.SITES[site]} did not answer as expected. Try again later."
    else:
        run = secrets.token_hex(6)
        store._q("ultra_mtg", "DELETE FROM owned_cards WHERE collection=%s AND run<>%s", (cid, old))  # of a read that was cut off
        rows = [(cid, run, sid, finish, qty, *kept) for (sid, finish), (qty, kept) in cards.items() if qty > 0]
        for i in range(0, len(rows), 500):
            _tell(cid, "Saving the cards", i, len(rows))
            part = rows[i:i + 500]
            store._q("ultra_mtg", "INSERT INTO owned_cards (collection, run, scryfall_id, finish, qty, front, name, set_code, number, type_line,"
                                  " cost, mv, colors, rules) VALUES " + ",".join(["(" + ",".join(["%s"] * 14) + ")"] * len(part)),
                     tuple(v for row in part for v in row))
        done = f"{sum(r[4] for r in rows)} cards." + (f" {skipped} entries without a known printing were left out." if skipped else "")
        store._q("ultra_mtg", "UPDATE owned_collections SET run=%s, name=%s, message=%s, synced=%s WHERE id=%s",
                 (run, (new or name)[:100], done, f"{datetime.datetime.now(datetime.timezone.utc):%Y-%m-%d %H:%M:%S}", cid))
        # Also when the collection was removed meanwhile: then no run of it is the current one.
        store._q("ultra_mtg", "DELETE FROM owned_cards WHERE collection=%s AND run NOT IN (SELECT run FROM owned_collections WHERE id=%s)", (cid, cid))
        return
    store._q("ultra_mtg", "UPDATE owned_collections SET message=%s WHERE id=%s", (message[:255], cid))


def _spawn(fn) -> None:
    threading.Thread(target=fn, daemon=True).start()


def _start(r, cid: str) -> None:
    with _guard:
        if cid in _running or time.monotonic() - _pressed.get(cid, float("-inf")) < COOLDOWN:
            raise _bad("That collection was just synced; give it a minute.")
        _running[cid] = {"who": r.who, "started": time.monotonic(), "steps": [], "latest": []}
        _pressed[cid] = time.monotonic()
    store, lookup = r.portal.store, r.portal.lookup

    def go():
        try:
            sync(store, cid, None, lookup)
        except Exception as ex:  # noqa: BLE001 - the player must see that it did not work
            print(f"owned: {cid}: {ex!r}", file=sys.stderr, flush=True)
            store._q("ultra_mtg", "UPDATE owned_collections SET message=%s WHERE id=%s", ("The sync failed; tell an admin.", cid))
        finally:
            _running.pop(cid, None)
    _spawn(go)


# ── the player's collections ────────────────────────────────────────────────

def _collections(r) -> list:
    rows = r.portal.store._q("ultra_mtg", "SELECT c.id, c.name, c.site, c.kind, c.ref, c.printed, c.message, c.synced, COALESCE(SUM(o.qty), 0)"
                                          " FROM owned_collections c LEFT JOIN owned_cards o ON o.collection=c.id AND o.run=c.run"
                                          " WHERE c.authentik_user=%s GROUP BY c.id, c.name, c.site, c.kind, c.ref, c.printed, c.message, c.synced, c.added"
                                          " ORDER BY c.added, c.id", (r.who,))[1]
    return [{"id": i, "name": name, "site": site, "link": PAGES[site, kind] + ref, "printed": bool(printed), "cards": int(n),
             "message": message, "synced": synced, "running": i in _running} for i, name, site, kind, ref, printed, message, synced, n in rows]


def _mine(r, cid: str) -> dict:
    found = next((c for c in _collections(r) if c["id"] == cid), None)
    if not found:
        raise _bad("No such collection of yours.", 404)
    return found


def get_owned(r) -> dict:
    return {"collections": _collections(r)}


def get_progress(r) -> dict:
    return {"progress": {cid: {"seconds": int(time.monotonic() - p["started"]), "steps": p["steps"], "latest": p["latest"]}
                         for cid, p in list(_running.items()) if p["who"] == r.who}}


def post_owned(r) -> dict:
    site, kind, ref = parse_link(r.body.get("link") or "")
    have = _collections(r)
    if any(c["link"] == PAGES[site, kind] + ref for c in have):
        raise _bad("You already added that collection. Use its Sync button.")
    if len(have) >= MAX_COLLECTIONS:
        raise _bad(f"You have {MAX_COLLECTIONS} collections, the most this server keeps. Remove one first.")
    cid = secrets.token_hex(6)
    r.portal.store._q("ultra_mtg", "INSERT INTO owned_collections (id, authentik_user, site, kind, ref, name, printed, added) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                      (cid, r.who, site, kind, ref, f"{moxfield.SITES[site]} {kind}", int(r.body.get("printed") is True), int(time.time())))
    _start(r, cid)
    return {"message": "Reading the collection. A large one takes a minute or two.", "id": cid}


def post_sync(r, cid: str) -> dict:
    _mine(r, cid)
    _start(r, cid)
    return {"message": "Reading the collection again."}


def put_owned(r, cid: str) -> dict:
    printed, name = r.body.get("printed"), _mine(r, cid)["name"]
    if not isinstance(printed, bool):
        raise _bad("printed is true or false.")
    r.portal.store._q("ultra_mtg", "UPDATE owned_collections SET printed=%s WHERE id=%s", (int(printed), cid))
    return {"message": f"{name} counts as owned." if printed else f"{name} no longer counts as owned."}


def delete_owned(r, cid: str) -> dict:
    name = _mine(r, cid)["name"]
    r.portal.store._q("ultra_mtg", "DELETE FROM owned_collections WHERE id=%s", (cid,))
    r.portal.store._q("ultra_mtg", "DELETE FROM owned_cards WHERE collection=%s", (cid,))
    return {"message": f"Removed {name}. Nothing changed on its site."}


# ── what the player owns ────────────────────────────────────────────────────

OWNED = " FROM owned_cards o JOIN owned_collections c ON c.id=o.collection AND c.run=o.run WHERE c.authentik_user=%s"


def counts(store, who: str) -> dict | None:
    """{front face: copies on paper}; None for a player without a "Print owned" collection."""
    if not store._q("ultra_mtg", "SELECT 1 FROM owned_collections WHERE authentik_user=%s AND printed=1 AND run<>'' LIMIT 1", (who,))[1]:
        return None
    return {front: int(n) for front, n in store._q("ultra_mtg", "SELECT o.front, SUM(o.qty)" + OWNED + " AND c.printed=1 GROUP BY o.front", (who,))[1]}


def tally(cards, have: dict | None) -> dict | None:
    """{owned, of, missing: [{name, qty, owned}]} of (name, copies) pairs."""
    if have is None:
        return None
    want = {}
    for name, qty in cards:
        kept = want.setdefault(deck_tools._front(name), [name, 0])
        kept[1] += qty
    missing = [{"name": name, "qty": qty, "owned": have.get(front, 0)} for front, (name, qty) in want.items()
               if front not in BASICS and have.get(front, 0) < qty]
    of = sum(qty for _, qty in want.values())
    return {"owned": of - sum(m["qty"] - m["owned"] for m in missing), "of": of, "missing": missing}


def deck_cards(deck: dict | None) -> list:
    """(name, copies) of ai.cod_to_deck's deck, without its sideboard."""
    return [*deck["main"].items(), *((c, 1) for c in deck["commanders"])] if deck else []


def _deck(r, deck_id) -> list:
    import ai
    row = next((x for x in r.portal.store.decks(r.who) if x[0] == int(deck_id)), None)
    if not row:
        raise _bad("No such deck of yours.", 404)
    return deck_cards(ai.cod_to_deck(row[3], row[1], {}))


def post_check(r) -> dict:
    cards = r.body.get("cards")
    if type(r.body.get("deck")) is int:
        cards = _deck(r, r.body["deck"])
    elif isinstance(cards, list) and 0 < len(cards) <= deck_tools.MAX_CHANGES and all(
            isinstance(c, dict) and isinstance(c.get("name"), str) and type(c.get("qty", 1)) is int and 0 < c.get("qty", 1) <= 250 for c in cards):
        cards = [(c["name"], c.get("qty", 1)) for c in cards]
    else:
        raise _bad(f'Send a deck id, or cards as a list of 1 to {deck_tools.MAX_CHANGES} like {{"name": "Sol Ring", "qty": 1}}.')
    out = tally(cards, counts(r.portal.store, r.who))
    if out is None:
        raise _bad("No collection here is marked Print owned yet. Add one in the Collection tab.")
    return out


def image(sid: str) -> str:
    return f"https://cards.scryfall.io/normal/front/{sid[0]}/{sid[1]}/{sid}.jpg"


def _printings(r) -> dict:
    """{front face: [{name, set, number, finish, qty, img, collection}]} on paper, the most copies first."""
    out = {}
    for front, name, sid, set_code, number, finish, qty, collection in r.portal.store._q(
            "ultra_mtg", "SELECT o.front, o.name, o.scryfall_id, o.set_code, o.number, o.finish, o.qty, c.name" + OWNED
            + " AND c.printed=1 ORDER BY o.qty DESC, o.scryfall_id", (r.who,))[1]:
        out.setdefault(front, []).append({"name": name, "set": set_code, "number": number, "finish": finish, "qty": int(qty),
                                          "img": image(sid), "collection": collection})
    return out


def get_deck_owned(r, deck_id: str) -> dict:
    have, want = _printings(r), {}
    for name, qty in _deck(r, deck_id):
        front = deck_tools._front(name)
        if front in have:
            want.setdefault(front, [name, 0])[1] += qty
    return {"cards": [{"name": name, "qty": qty, "owned": sum(p["qty"] for p in have[front]), "img": have[front][0]["img"]}
                      for front, (name, qty) in sorted(want.items())]}


def get_cards(r) -> dict:
    q = {k: " ".join(str(r.query.get(k, "")).lower().split())[:100] for k in ("text", "type", "colors", "max_mv", "collection", "page")}
    q["page"] = q["page"] or "1"
    if not re.fullmatch(r"[wubrg]{0,5}|c", q["colors"]) or not re.fullmatch(r"\d{0,2}", q["max_mv"]) or not re.fullmatch(r"[1-9]\d{0,3}", q["page"]):
        raise _bad("colors is letters of WUBRG, or C for colourless; max_mv and page are numbers.")
    where, args = OWNED, [r.who]
    if q["collection"]:
        where, args = where + " AND c.id=%s", [*args, q["collection"]]
    else:
        where += " AND c.printed=1"
    # Every word, wherever it stands. INSTR: a % or _ from the player is only a letter.
    for word in q["text"].split():
        where, args = where + " AND (INSTR(LOWER(o.name), %s) > 0 OR INSTR(LOWER(o.rules), %s) > 0)", [*args, word, word]
    for word in q["type"].split():
        where, args = where + " AND INSTR(LOWER(o.type_line), %s) > 0", [*args, word]
    if q["colors"]:
        for c in set("WUBRG") - set(q["colors"].upper()):
            where += f" AND INSTR(o.colors, '{c}') = 0"
    if q["max_mv"]:
        where, args = where + " AND o.mv <= %s", [*args, int(q["max_mv"])]
    total, copies = r.portal.store._q("ultra_mtg", "SELECT COUNT(DISTINCT o.front), COALESCE(SUM(o.qty), 0)" + where, tuple(args))[1][0]
    rows = r.portal.store._q("ultra_mtg", "SELECT MIN(o.name), SUM(o.qty), MAX(o.type_line), MAX(o.cost), MAX(o.colors), MAX(o.rules), MIN(o.scryfall_id)" + where
                             + " GROUP BY o.front ORDER BY o.front LIMIT %s OFFSET %s", (*args, PAGE, PAGE * (int(q["page"]) - 1)))[1]
    return {"cards": [{"name": name, "owned": int(n), "type": type_line, "cost": cost, "colors": colors, "text": rules, "img": image(sid)}
                      for name, n, type_line, cost, colors, rules, sid in rows],
            "total": int(total), "copies": int(copies), "page": int(q["page"]), "pages": -(-int(total) // PAGE),
            "collections": [{k: c[k] for k in ("id", "name", "printed", "cards", "synced")} for c in _collections(r)]}


# ── one card ────────────────────────────────────────────────────────────────

def get_card(r) -> dict:
    import ai
    card = deck_tools._real([{"name": r.query.get("name", "")[:200]}], r.portal.lookup)[0]
    front = deck_tools._front(card["name"])
    faces = [{"name": f["name"], "cost": f.get("mana_cost") or "", "type": f.get("type_line") or "", "text": f.get("oracle_text") or "",
              "pt": f"{f['power']}/{f['toughness']}" if f.get("power") is not None else f.get("loyalty") or f.get("defense") or "",
              "img": (f.get("image_uris") or {}).get("normal", "")} for f in card.get("card_faces") or [card]]
    faces[0]["img"] = faces[0]["img"] or (card.get("image_uris") or {}).get("normal", "")
    decks = []
    for i, name, _uploaded, content, _source in r.portal.store.decks(r.who):
        deck = ai.cod_to_deck(content, name, {})
        if deck and (n := sum(q for c, q in [*deck_cards(deck), *deck["side"].items()] if deck_tools._front(c) == front)):
            decks.append({"id": i, "name": name, "qty": n})
    return {"name": card["name"], "faces": faces, "url": card.get("scryfall_uri") or "", "decks": decks, "printings": _printings(r).get(front, [])}
