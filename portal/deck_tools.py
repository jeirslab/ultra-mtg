"""Finding, copying and editing decks and choosing their artwork, for the app and for players' AI apps (mtg_mcp.py).

  GET  /api/decks/search?site=&q=&commander=&format=&bracket=&sort=&page=   public decks on Moxfield and Archidekt
  GET  /api/decks/public?link=                {name, format, text}: a public deck, without saving it
  POST /api/decks/bracket    {cards: [name]}  {bracket, bracketEstimated, bracketWhy}: the estimate of a Commander deck with these cards
  POST /api/decks            {link, sync}     copy a public deck into the player's storage; sync keeps it up to date
                             {name, format, cards}: a new deck, cards as below
  POST /api/decks/<id>       {name, format, cards: [{name, qty, zone, printing}]}
                             qty is the number of copies the zone then has, 0 takes the card out; what is left out stays
  POST /api/decks/<id>/unfollow               stop keeping it in sync; the deck stays
  GET  /api/printings?name=                   the printings of a card: real ones, and pictures players gave it
  POST /api/printings        {name, art | art_url, full_card, shown_name, flavor, save}   a picture of the player's own for a real
                                                 card; shown_name and flavor are drawn on it (a reskin), the rules stay the real card's

A printing is "neo:123" (set and collector number), or the id of a player's own picture: a UUID beginning with
custom_cards.ART_PREFIX, which no Scryfall card has. It is the card's `uuid` in the .cod, where Cockatrice and Webatrice keep
Scryfall's id, so the choice survives edits in both. The card keeps its rules: only its picture is a player's.
"""
import base64
import datetime
import json
import os
import re
import sys
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

import ai
import brackets
import custom_cards as cc
import deck_links
import moxfield

PRINTING = re.compile(r"([A-Za-z0-9]{2,6}):([0-9A-Za-z\u2605\u2020-]{1,12})")
ZONES = ("main", "side", "commander")
MAX_CHANGES, MAX_DECKS = 300, 500  # Store.decks shows no more
SORTS = {"views": ("views", "-viewCount"), "updated": ("updated", "-updatedAt")}
FORMATS = {name: number for number, name in deck_links.ARCHIDEKT_FORMATS.items()}
MOXFIELD_CARDS = "https://api2.moxfield.com/v2/cards/search?"
PRINTINGS = "https://api.scryfall.com/cards/search?"
PAGE = 20
_turn, _last = threading.Lock(), [0.0]


def _bad(message: str, code: int = 400):
    from api import ApiError  # api imports this module
    return ApiError(code, message)


# ── search ──────────────────────────────────────────────────────────────────

def ask(url: str, open_=deck_links._DECK_OPENER.open, body: dict | None = None) -> dict:
    """A JSON answer of a card or deck site, a POST with a body; one request a second for everybody together."""
    with _turn:
        time.sleep(max(0.0, _last[0] + moxfield.DELAY - time.monotonic()))
        _last[0] = time.monotonic()
    req = urllib.request.Request(url, None if body is None else json.dumps(body).encode(),
                                 {"User-Agent": "ultra-mtg/1.0", "Accept": "application/json", **({"Content-Type": "application/json"} if body else {})})
    with open_(req, timeout=20) as r:
        answer = r.read(deck_links.DECK_MAX_BYTES + 1)
    if len(answer) > deck_links.DECK_MAX_BYTES:
        raise ValueError("answer too large")
    return json.loads(answer)


def _moxfield(q: dict, ask_) -> list:
    args = {"pageNumber": q["page"], "pageSize": PAGE, "sortType": SORTS[q["sort"]][0], "sortDirection": "descending"}
    if q["commander"]:
        # Moxfield ignores a commander's name without a word; it wants its own id of the card.
        cards = ask_(MOXFIELD_CARDS + urllib.parse.urlencode({"q": q["commander"]}))["data"]
        card = next((c["id"] for c in cards if c["name"].lower() == q["commander"].lower()), None)
        if not card:
            return []
        args["commanderCardId"] = card
    if q["q"]:
        args["filter"] = q["q"]
    if q["format"]:
        args["fmt"] = q["format"]
    if q["bracket"]:
        args.update(minBracket=q["bracket"], maxBracket=q["bracket"])
    return [{"site": "moxfield", "link": moxfield.deck_url(d["publicId"]), "name": d["name"], "by": (d.get("createdByUser") or {}).get("userName", ""),
             "format": d.get("format") or "", "colors": "".join(d.get("colorIdentity") or []), "bracket": d.get("bracket"),
             "cards": d.get("mainboardCount"), "views": d.get("viewCount"), "updated": str(d.get("lastUpdatedAtUtc") or "")[:10]}
            for d in ask_(moxfield.SEARCH + urllib.parse.urlencode(args))["data"]]


def _archidekt(q: dict, ask_) -> list:
    # It mostly sends pages of 60, whatever is asked for: three of ours.
    theirs, part = divmod(int(q["page"]) - 1, 3)
    args = {"page": theirs + 1, "pageSize": 3 * PAGE, "orderBy": SORTS[q["sort"]][1]}
    if q["commander"]:
        args["commanderName"] = q["commander"]
    if q["q"]:
        args["name"] = q["q"]
    if q["format"]:
        args["deckFormat"] = FORMATS[q["format"]]
    if q["bracket"]:
        args["edhBracket"] = q["bracket"]
    return [{"site": "archidekt", "link": moxfield.deck_url(f"archidekt:{int(d['id'])}"), "name": d["name"], "by": (d.get("owner") or {}).get("username", ""),
             "format": deck_links.ARCHIDEKT_FORMATS.get(d.get("deckFormat"), ""), "colors": "".join(c for c, n in (d.get("colors") or {}).items() if n),
             "bracket": d.get("edhBracket"), "cards": d.get("size"), "views": d.get("viewCount"), "updated": str(d.get("updatedAt") or "")[:10]}
            for d in ask_(moxfield.ARCHIDEKT_SEARCH + urllib.parse.urlencode(args))["results"][part * PAGE:][:PAGE]]


def get_search(r, ask_=None) -> dict:
    q = {k: " ".join(str(r.query.get(k, "")).split())[:100] for k in ("site", "q", "commander", "format", "bracket", "sort", "page")}
    q["format"], q["sort"], q["page"] = q["format"].lower(), q["sort"] or "views", q["page"] or "1"
    if q["site"] not in ("", *moxfield.SITES) or q["sort"] not in SORTS or not re.fullmatch(r"[1-9]\d?", q["page"]) \
            or (q["format"] and q["format"] not in FORMATS) or not re.fullmatch(r"[1-5]?", q["bracket"]):
        raise _bad(f"Search with site moxfield or archidekt, format {', '.join(FORMATS)}, bracket 1 to 5, sort views or updated.")
    if q["commander"]:
        q["commander"] = _real([{"name": q["commander"]}], r.portal.lookup)[0]["name"]
    decks, notes = [], []
    for site, search in (("moxfield", _moxfield), ("archidekt", _archidekt)):
        if q["site"] in ("", site):
            try:
                decks.append(search(q, ask_ or ask))
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as ex:
                print(f"portal: deck search: {site}: {ex!r}", file=sys.stderr, flush=True)
                notes.append(f"{moxfield.SITES[site]} did not answer.")
    if not decks:
        raise _bad(" ".join(notes), 503)
    # Moxfield also finds decks by its automatic bracket while showing the one the author set: keep those that show the wanted one.
    return {"decks": [d for found in decks for d in found if not q["bracket"] or d["bracket"] == int(q["bracket"])], "page": int(q["page"]), "note": " ".join(notes)}


def post_bracket(r) -> dict:
    names, known = r.body.get("cards"), brackets.lists(r.portal.cfg.get("feedDir", ""))
    if not isinstance(names, list) or not 0 < len(names) <= MAX_CHANGES or not all(isinstance(n, str) for n in names):
        raise _bad(f"cards is a list of 1 to {MAX_CHANGES} card names.")
    if not known:
        raise _bad("The bracket lists are not here yet. Try again later.", 503)
    level, why = brackets.estimate([" ".join(n.split()) for n in names], known)
    return {"bracket": level, "bracketEstimated": True, "bracketWhy": why}


def get_public(r) -> dict:
    try:
        return {k: v for k, v in r.portal.deck_link(r.query.get("link", "")).items() if k != "ids"}
    except ValueError as ex:
        raise _bad(str(ex)) from ex


# ── cards and printings ─────────────────────────────────────────────────────

def _front(name: str) -> str:
    return " ".join(str(name).split()).split(" // ")[0].lower()


def _real(ids: list, lookup) -> list:
    """Scryfall's card for each {"name"} or {"set", "collector_number"}, in order; all of them or an error."""
    found = {}
    try:
        for p in lookup([{"name": i["name"].split(" // ")[0]} if "name" in i else i for i in ids]):  # it knows "Fire // Ice" as Fire
            for k in (_front(p["name"]), *(_front(f["name"]) for f in p.get("card_faces") or []), (p["set"], p["collector_number"].lower())):
                found.setdefault(k, p)
    except ValueError as ex:
        raise _bad(str(ex), 503) from ex
    out = [found.get(_front(i["name"]) if "name" in i else (i["set"], i["collector_number"].lower())) for i in ids]
    missing = [i.get("name") or f"{i['set']}:{i['collector_number']}" for i, p in zip(ids, out) if not p]
    if missing:
        raise _bad("Not a Magic card or printing: " + ", ".join(missing[:20]))
    return out


def _cod_name(card: dict) -> str:
    """The name Cockatrice has a Scryfall card under."""
    return deck_links.card_line(1, card["name"], card.get("layout"), "", "")[2:]


def get_printings(r, ask_=None) -> dict:
    card = _real([{"name": r.query.get("name", "")}], r.portal.lookup)[0]
    name = _cod_name(card)
    own = [{"printing": cc.ART_PREFIX + a["id"], "by": a["owner"], "img": f"/feed/custom/art/{a['id']}.jpg",
            **({"shown_name": a["shown"]} if a["shown"] else {})}
           for a in r.portal.custom.arts() if a["name"] == name]
    try:
        found = (ask_ or ask)(PRINTINGS + urllib.parse.urlencode(
            {"q": f'oracleid:{card["oracle_id"]} game:paper', "unique": "prints", "order": "released"}))["data"]
    except (OSError, ValueError, KeyError) as ex:
        raise _bad("Scryfall did not answer. Try again in a moment.", 503) from ex
    faces = lambda p: p.get("image_uris") or (p.get("card_faces") or [{}])[0].get("image_uris") or {}  # noqa: E731
    return {"name": name, "own": own, "real": [
        {"printing": f"{p['set']}:{p['collector_number']}", "set": p.get("set_name", ""), "released": p.get("released_at", ""), "artist": p.get("artist", ""),
         "style": [x for x, on in (("full art", p.get("full_art")), ("borderless", p.get("border_color") == "borderless"),
                                   ("old frame", p.get("frame") in ("1993", "1997")), *((e, True) for e in p.get("frame_effects") or [])) if on],
         "img": faces(p).get("normal", "")} for p in found]}


def post_printing(r) -> dict:
    """Put a player's picture on a real card: in our frame with the card's own text, or as the whole card."""
    import ai_cards
    import card_maker
    import cards_api
    custom, b = r.portal.custom, r.body
    if not custom.dir:
        raise _bad("Custom pictures are not set up.", 503)
    card = _real([{"name": str(b.get("name") or "")}], r.portal.lookup)[0]
    full = b.get("full_card") is True
    shown, flavor = cc._clean(b.get("shown_name")), cc._clean(b.get("flavor"))
    if len(shown) > cc.LIMITS["name"] or len(flavor) > 300:
        raise _bad(f"A shown name is at most {cc.LIMITS['name']} characters, flavour text at most 300.")
    shown = "" if _front(shown) == _front(card["name"]) else shown
    if card.get("card_faces") and (not full or not card.get("image_uris")):
        raise _bad("A card with two faces cannot get a picture of your own here." if not card.get("image_uris")
                   else "This card has two sets of rules text: send a picture of the whole card, with full_card.")
    if b.get("art_url"):
        picture = ai_cards.jpeg(ai_cards.download(str(b["art_url"]), r.portal.cfg.get("host", "")))
        kept = cards_api.store_art(r, picture, "jpg")
    elif re.fullmatch(r"/api/cards/art/[0-9a-f]{12}-[0-9a-f]{16}\.(png|jpg)", str(b.get("art") or "")):
        kept, picture = b["art"], ai_cards.jpeg(ai_cards._stored(r, b["art"]))
    else:
        raise _bad("Give a picture: a direct https link, or the address an earlier call returned.")
    if full:
        drawn = card_maker.whole(picture)
    else:
        pt = f"{card['power']}/{card['toughness']}" if card.get("power") is not None else card.get("loyalty") or card.get("defense") or ""
        # A reskin keeps the real name in the foot, so whoever holds it can tell what the card is.
        foot = (card["name"] + " \u00b7 " if shown else "") + "ultra-mtg \u00b7 a player's own picture"
        drawn = card_maker.render({"name": shown or card["name"], "mana_cost": card.get("mana_cost") or "", "pt": pt, "type_line": card.get("type_line") or "",
                                   "text": card.get("oracle_text") or "", "flavour": flavor, "foot": foot}, picture)
    out = {"name": _cod_name(card), "art": kept, "image": base64.b64encode(drawn).decode()}
    if shown:
        out["shown_name"] = f"{shown} // {out['name']}"
    if b.get("save") is True:
        out["printing"] = cc.ART_PREFIX + custom.add_art(r.who, out["name"], drawn, shown)
    return out


# ── editing ─────────────────────────────────────────────────────────────────

def _parse(content: str) -> ET.Element:
    if "<!DOCTYPE" in content or "<!ENTITY" in content:
        raise _bad("That deck file is not plain deck XML.")
    try:
        return ET.fromstring(content.encode("utf-8"))
    except ET.ParseError as ex:
        raise _bad("That deck could not be read.") from ex


def _meta(root) -> dict | None:
    """Webatrice's notes in <comments>; None when a player wrote something else there."""
    text = (root.findtext("comments") or "").strip()
    try:
        meta = json.loads(text) if text else {"v": 1}
    except ValueError:
        return None
    return meta if isinstance(meta, dict) else None


def commanders(content: str) -> set:
    """The front faces of a deck's commanders, however the app that wrote it marks them."""
    deck, meta = ai.cod_to_deck(content, "", {}) or {"commanders": []}, _meta(_parse(content)) or {}
    names = meta.get("commanders")
    return {_front(n) for n in [*deck["commanders"], *(names if isinstance(names, list) else [])]}


def _changes(cards, custom, lookup) -> list:
    """The wanted changes, checked: [(name, qty or None, zone or None, the printing's attributes or None)]."""
    if not isinstance(cards, list) or len(cards) > MAX_CHANGES or not all(isinstance(c, dict) for c in cards):
        raise _bad(f"cards is a list of at most {MAX_CHANGES} changes.")
    own = {c["name"].lower(): c["name"] for c in custom.list_cards()} if custom and custom.dir else {}
    arts = {a["id"]: a["name"] for a in custom.arts()} if custom and custom.dir and any(c.get("printing") for c in cards) else {}
    ids = []
    for c in cards:
        name, qty, zone, printing = str(c.get("name") or "").strip(), c.get("qty"), c.get("zone"), c.get("printing")
        if not name or len(name) > 150 or zone not in (None, "", *ZONES) or not (qty is None or (type(qty) is int and 0 <= qty <= 250)):
            raise _bad(f"{name or 'A card'}: qty is 0 to 250 and zone is main, side or commander.")
        if printing and name.lower() in own:
            raise _bad(f"{name} is a custom card: it has only its own picture.")
        if name.lower() not in own and qty != 0:
            ids.append({"name": name})
        if printing and not cc.ART_ID.fullmatch(str(printing)):
            m = PRINTING.fullmatch(str(printing))
            if not m:
                raise _bad(f"{name}: a printing looks like neo:123.")
            ids.append({"set": m[1].lower(), "collector_number": m[2]})
    found = iter(_real(ids, lookup) if ids else [])
    out = []
    for c in cards:
        name, qty, zone, attrs = str(c["name"]).strip(), c.get("qty"), c.get("zone") or None, None
        if name.lower() in own:
            name = own[name.lower()]
        elif qty != 0:
            card = next(found)
            name = _cod_name(card)
        if printing := str(c.get("printing") or ""):
            if m := cc.ART_ID.fullmatch(printing):
                shown, attrs = arts.get(m[1], ""), {"uuid": printing}
            else:
                p = next(found)
                shown, attrs = _cod_name(p), {"setShortName": p["set"].upper(), "collectorNumber": p["collector_number"], "uuid": p["id"]}
            if _front(shown) != _front(name):
                raise _bad(f"{printing} is not a printing of {name}.")
        out.append((name, qty, zone, attrs))
    return out


def _apply(root, zones: dict, change: tuple) -> None:
    name, qty, zone, attrs = change

    def where(el, parent):
        return "commander" if el.get("commander") == "1" else parent.get("name")

    rows = [(el, z) for z in zones.values() for el in z.findall("card") if _front(el.get("name") or "") == _front(name)]
    if qty is None and not rows:
        raise _bad(f"{name} is not in this deck: say how many.")
    target = zone or (where(*rows[0]) if rows else "main")
    here = [(el, z) for el, z in rows if where(el, z) == target]
    if qty is None and not here:  # moved as it is
        parent = zones["side" if target == "side" else "main"]
        for el, z in rows:
            z.remove(el)
            el.attrib.pop("commander", None)
            if target == "commander":
                el.set("commander", "1")
            parent.append(el)
        here = [(el, parent) for el, _ in rows]
    copies = [int(el.get("number") or 1) for el, _ in here]
    have = sum(copies)
    want = have if qty is None else qty
    if want and not here:
        parent = zones["side" if target == "side" else "main"]
        el = ET.SubElement(parent, "card", number="0", name=name, **({"commander": "1"} if target == "commander" else {}))
        here, copies = [(el, parent)], [0]
    if attrs is not None and want:  # one printing for all copies of the card in that zone
        for el, z in here[1:]:
            z.remove(el)
        here, copies = here[:1], [want]
        for k in ("setShortName", "collectorNumber", "uuid"):
            here[0][0].attrib.pop(k, None)
        here[0][0].attrib.update(attrs)
    elif want > have:
        copies[0] += want - have
    for i in reversed(range(len(here))):  # fewer: the printings listed last go first
        cut = max(0, sum(copies) - want)
        copies[i] -= min(cut, copies[i])
    for (el, z), n in zip(here, copies):
        el.set("number", str(n)) if n else z.remove(el)


def edit(content: str, name: str | None, fmt: str | None, changes: list, now: str) -> str:
    """The .cod with these changes; everything else in the file stays as it was."""
    root, lead = _parse(content), commanders(content)

    def put(tag, text):
        el = root.find(tag)
        if el is None:
            el = ET.Element(tag)
            root.insert(0, el)
        el.text = text

    zones = {z.get("name"): z for z in reversed(root.findall("zone"))}
    for z in ("main", "side"):
        if z not in zones:
            zones[z] = ET.SubElement(root, "zone", name=z)
    zones = {z: zones[z] for z in ("main", "side")}
    for z in root.findall("zone"):
        if z.get("name") in ("commander", "commanders"):  # old Webatrice files; servatrice reads only main and side
            for el in list(z):
                el.set("commander", "1")
                zones["main"].append(el)
            root.remove(z)
    for z in zones.values():
        for el in z.findall("card"):
            if _front(el.get("name") or "") in lead:
                el.set("commander", "1")
    for change in changes:
        _apply(root, zones, change)
    if name is not None:
        put("deckname", name)
    if fmt is not None:
        put("format", fmt)
    now_lead = [el.get("name") for z in zones.values() for el in z.findall("card") if el.get("commander") == "1"]
    if {_front(n) for n in now_lead} != lead:
        put("bannerCard", now_lead[0] if now_lead else "")
        root.find("bannerCard").attrib.clear()
    if (meta := _meta(root)) is not None:
        meta.update(updatedAt=now)
        meta.pop("commanders", None)
        if now_lead:
            meta["commanders"] = now_lead
        put("comments", json.dumps(meta))
    for z in zones.values():
        if not len(z):
            root.remove(z)
    ET.indent(root, "    ")
    out = '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"
    if len(out.encode("utf-8")) > moxfield.MAX_COD_BYTES:
        raise _bad("That deck is too large to save.")
    return out


# ── the player's decks ──────────────────────────────────────────────────────

def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _texts(b: dict) -> tuple:
    """(name, format) of a request, None for what it leaves out."""
    name, fmt = b.get("name"), b.get("format")
    if (name is not None and not (isinstance(name, str) and name.strip())) or (fmt is not None and not re.fullmatch(r"[A-Za-z ]{0,40}", str(fmt))):
        raise _bad("Give the deck a name, and a format like commander.")
    return moxfield.deck_name(name) if name is not None else None, str(fmt).strip().lower() if fmt is not None else None


def _add(r, fn, *args):
    from api import _hub
    if len(r.portal.store.decks(r.who)) >= MAX_DECKS:
        raise _bad(f"You have {MAX_DECKS} decks, the most this server shows. Delete some first.")
    hub = _hub(r)
    try:
        return hub.run(hub.store, r.who, fn, *args)
    except ValueError as ex:
        raise _bad(str(ex)) from ex


def post_deck(r) -> dict:
    b = r.body
    if b.get("link"):
        deck_id, message = _add(r, moxfield.follow if b.get("sync") is True else moxfield.copy, str(b["link"]), r.portal.deck_link)
        return {"message": message, "id": deck_id}
    name, fmt = _texts(b)
    if not name or not b.get("cards"):
        raise _bad("Send a deck link, or a name and cards.")
    now = _now()
    content = edit(moxfield.cod("", name, fmt or "", now, {}), None, None, _changes(b["cards"], r.portal.custom, r.portal.lookup), now)
    return {"message": f"Saved {name}.", "id": _add(r, moxfield.add, name, content)}


def post_edit(r, deck_id: str) -> dict:
    row = next((x for x in r.portal.store.decks(r.who) if x[0] == int(deck_id)), None)  # the player's own only
    if not row:
        raise _bad("No such deck of yours.", 404)
    name, fmt = _texts(r.body)
    changes = _changes(r.body.get("cards") or [], r.portal.custom, r.portal.lookup)
    if not changes and name is None and fmt is None:
        raise _bad("Nothing to change.")
    content = edit(row[3], name, fmt, changes, _now())
    if not r.portal.store.save_deck(row[0], name or row[1], content, row[3]):
        raise _bad("The deck was changed somewhere else just now. Read it again, then repeat the change.", 409)
    count = (ai.cod_to_deck(content, "", {}) or {"count": 0})["count"]
    kept = " The next sync leaves this version alone and adds a newer one beside it." if row[4] else ""
    return {"message": f"Saved. The deck has {count} cards.{kept}", "id": row[0], "cards": count}


def post_unfollow(r, deck_id: str) -> dict:
    from api import _hub
    hub = _hub(r)
    try:
        return {"message": hub.run(hub.store, r.who, moxfield.unfollow, int(deck_id))}
    except ValueError as ex:
        raise _bad(str(ex)) from ex
