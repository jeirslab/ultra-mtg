"""The card editor's, collection's and community's side of /api/ (rows in api.py's ROUTES).

  GET    /api/catalog                Scryfall's types, subtypes, keywords, sets and symbols, plus your own entries
  POST   /api/catalog/custom         {kind: types|subtypes|keywords|sets, value}: save an entry to your account
  DELETE /api/catalog/custom         {kind, value}: forget it again; cards that use it keep it
  POST   /api/catalog/sets           {code, name}: a custom set's name, for everyone
  GET    /api/cards?q=&text=&type=&colors=WU&mode=any|all|exact&op==|<=|>=&mv=&set=&creator=&sort=new|name|mv
  GET    /api/cards/mine             your cards, hidden ones too
  GET    /api/cards/<id>
  POST   /api/cards[/<id>]           multipart: "card" (the editor's fields as JSON), "image" (the drawing, PNG)
  DELETE /api/cards/<id>             the owner or an admin
  POST   /api/cards/<id>/hidden      {hidden: bool}, admins
  POST   /api/cards/art              multipart "image" -> {url}; GET /api/cards/art/<name>
  GET    /api/cards/maker            {available}; POST {prompt}: the house card maker writes and draws one
  GET    /api/cards/chat             {available}; POST {log, draft} -> {text, cards}: ask Claude (card_chat.py)

Errors are custom_cards.CardError(message, status).
"""
import hashlib
import json
import os
import re
import secrets
import sys
import threading
import time
import urllib.parse
import urllib.request

import custom_cards as cc

SCRYFALL = "https://api.scryfall.com/"
CATALOG_AGE = 86400
SUPERTYPES = ("Legendary", "Basic", "Snow", "World", "Ongoing")
CARD_TYPES = ("Artifact", "Battle", "Creature", "Enchantment", "Instant", "Kindred", "Land", "Planeswalker", "Sorcery")
SUBTYPE_CATALOGS = {"Artifact": "artifact-types", "Battle": "battle-types", "Creature": "creature-types",
                    "Enchantment": "enchantment-types", "Instant": "spell-types", "Sorcery": "spell-types",
                    "Kindred": "creature-types", "Land": "land-types", "Planeswalker": "planeswalker-types"}
KINDS = ("types", "subtypes", "keywords", "sets")
FRAMES = ("", "W", "U", "B", "R", "G", "Gold", "Artifact", "Land")
BORDERS = ("black", "white", "borderless")
ART = re.compile(r"/api/cards/art/[0-9a-f]{12}-[0-9a-f]{16}\.(png|jpg)"
                 r"|https://cards\.scryfall\.io/[A-Za-z0-9/_.-]+(\?[0-9]+)?")
MAX_ENTRIES = 200


def fetch_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "ultra-mtg/1.0", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read(16 << 20))


def _custom(r):
    c = r.portal.custom
    if not c.dir:
        raise cc.CardError("Custom cards are not set up.", 503)
    return c


def _write(path: str, data: bytes) -> None:
    tmp = f"{path}.{secrets.token_hex(4)}.part"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


# ── Scryfall's catalogs ─────────────────────────────────────────────────────

_catalog_lock = threading.Lock()
_failed = 0.0


def build_catalog() -> dict:
    def get(path):
        time.sleep(0.1)  # Scryfall asks for 50-100 ms between requests
        return fetch_json(SCRYFALL + path)["data"]
    names = sorted(set(SUBTYPE_CATALOGS.values()))
    subtypes = {n: get("catalog/" + n) for n in names}
    return {"supertypes": list(get("catalog/supertypes")), "types": list(get("catalog/card-types")),
            "subtypes": {t: subtypes[n] for t, n in SUBTYPE_CATALOGS.items()},
            "keywords": sorted(set(get("catalog/keyword-abilities")) | set(get("catalog/keyword-actions"))),
            "sets": [{"code": s["code"].upper(), "name": s["name"]} for s in get("sets")],
            "symbols": [{"s": s["symbol"][1:-1], "svg": s["svg_uri"], "en": s["english"], "colors": s["colors"],
                         "mv": s.get("mana_value") or 0, "cost": s["appears_in_mana_costs"]} for s in get("symbology")]}


def _refresh(path: str) -> None:
    global _failed
    if not _catalog_lock.acquire(blocking=False):
        return
    try:
        _write(path, json.dumps(build_catalog()).encode())
    except Exception as ex:  # noqa: BLE001 - the old copy (or none) still serves
        _failed = time.monotonic()
        print(f"portal: catalog: {ex!r}", file=sys.stderr, flush=True)
    finally:
        _catalog_lock.release()


def catalog(folder: str) -> dict:
    """The cached catalogs; fetched now if there are none, refreshed behind the request if a day old."""
    path = os.path.join(folder, "catalog.json")
    try:
        age = time.time() - os.stat(path).st_mtime
    except OSError:
        age = None
    if not _failed or time.monotonic() - _failed > 60:
        if age is None:
            _refresh(path)
        elif age > CATALOG_AGE:
            threading.Thread(target=_refresh, args=(path,), daemon=True).start()
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"supertypes": list(SUPERTYPES[:3]), "types": list(CARD_TYPES), "subtypes": {}, "keywords": [],
                "sets": [], "symbols": []}


def get_catalog(r) -> dict:
    c = _custom(r)
    out = catalog(c.dir)
    mine = {k: [] for k in KINDS}
    for kind, value in c.store._q("ultra_mtg", "SELECT kind, value FROM custom_entries WHERE owner=%s ORDER BY value",
                                  (r.who,))[1]:
        mine.setdefault(kind, []).append(value)
    counts = {}
    for card in c.list_cards():
        counts[card["set_code"]] = counts.get(card["set_code"], 0) + 1
    counts.setdefault(cc.DEFAULT_SET, 0)
    return {**out, "mine": mine, "customSets": sorted(counts.items()), "setNames": c.set_names(),
            "defaultSet": cc.DEFAULT_SET}


def delete_entry(r) -> dict:
    kind, value = r.body.get("kind"), str(r.body.get("value") or "")
    _custom(r).store._q("ultra_mtg", "DELETE FROM custom_entries WHERE owner=%s AND kind=%s AND value=%s", (r.who, kind, value))
    return {"message": f'"{value}" removed from your list'}


def post_set(r) -> dict:
    """Save a set code to the player's list and, when given, its name for the whole group."""
    c, name = _custom(r), " ".join(cc._clean(r.body.get("name")).split())
    if len(name) > 60:
        raise cc.CardError("A set name is at most 60 characters.")
    code = cc._clean(r.body.get("code")).upper()
    if code != cc.DEFAULT_SET:
        code = post_entry(r._replace(body={"kind": "sets", "value": code}))["value"]
    have = c.store._q("ultra_mtg", "SELECT name, owner FROM custom_sets WHERE code=%s", (code,))[1]
    if name and (not have or have[0][0] != name):
        if not r.is_admin and (code == cc.DEFAULT_SET or (have and have[0][1] != r.who)):
            raise cc.CardError(f"Only whoever named {code}, or an admin, can rename it.", 403)
        c.store._q("ultra_mtg", "REPLACE INTO custom_sets (code, name, owner) VALUES (%s,%s,%s)",
                   (code, name, have[0][1] if have else r.who))
    name = name or (have[0][0] if have else "")
    return {"code": code, "name": name, "message": f"Set {code}{': ' + name if name else ''} saved"}


def post_entry(r) -> dict:
    c = _custom(r)
    kind, value = r.body.get("kind"), cc._clean(r.body.get("value"))
    if kind not in KINDS or not 0 < len(value) <= 40:
        raise cc.CardError("An entry is 1 to 40 characters.")
    if kind == "sets":
        value = value.upper()
        if not re.fullmatch(r"[A-Z0-9]{2,5}", value) or value in c._real_sets():
            raise cc.CardError("A set code is 2 to 5 letters or digits, and not a real set's.")
    have = c.store._q("ultra_mtg", "SELECT value FROM custom_entries WHERE owner=%s AND kind=%s", (r.who, kind))[1]
    if value not in [v for v, in have]:
        if len(have) >= MAX_ENTRIES:
            raise cc.CardError("That is plenty of custom entries.")
        c.store._q("ultra_mtg", "INSERT INTO custom_entries (owner, kind, value) VALUES (%s,%s,%s)", (r.who, kind, value))
    return {"value": value, "message": f'"{value}" saved to your account'}


# ── the card model ──────────────────────────────────────────────────────────

SELECT = f"SELECT {', '.join(cc.COLUMNS)}, data, created_at FROM custom_cards "


def view(row: dict, who: str) -> dict:
    """A card as the app's renderer reads it. An uploaded picture (no data) is derived from the columns."""
    if row["data"]:
        card = json.loads(row["data"])
        card["types"] = card["supertypes"] + card["types"]
    else:
        types, _, subs = row["type_line"].partition("\u2014")
        card = {"name": row["name"], "types": types.split(), "supertypes": [t for t in types.split() if t in SUPERTYPES],
                "subs": subs.split(), "keywords": [], "text": row["text"], "flavor": "", "pt": row["pt"],
                "cost": "".join(f"{{{s.strip('{}')}}}" for s in re.findall(r"\{[^}]*\}|\d+|[WUBRGCSXYZ]", row["mana_cost"])),
                "uploaded": True}
    cost = card["cost"]
    colors = card.get("colors")
    card.update(id=row["id"], creator=row["owner"], mine=row["owner"] == who, set=row["set_code"],
                hidden=bool(row["hidden"]), mv=cc.mana_value(cost),
                colorKey=colors if colors is not None else [x for x in "WUBRG" if x in cost],
                created=str(row["created_at"]), image=f"/feed/custom/pics/{row['id']}.{row['ext']}?v={row['updated_at']}")
    return card


def rows(custom, where="", args=()) -> list:
    names = cc.COLUMNS + ("data", "created_at")
    return [dict(zip(names, x)) for x in custom.store._q("ultra_mtg", SELECT + where, args)[1]]


def _row(r, card_id) -> dict:
    found = rows(_custom(r), "WHERE id=%s", (card_id,))
    if not found or (found[0]["hidden"] and not (r.is_admin or found[0]["owner"] == r.who)):
        raise cc.CardError("No such card.", 404)
    return found[0]


def get_card(r, card_id: str) -> dict:
    return view(_row(r, card_id), r.who)


def get_mine(r) -> dict:
    found = rows(_custom(r), "WHERE owner=%s ORDER BY created_at DESC, name", (r.who,))
    return {"cards": [view(x, r.who) for x in found]}


def search(cards: list, q: dict) -> list:
    """The community page's filters, over view() dicts that come newest first."""
    name, text, kind = q.get("q", "").lower(), q.get("text", "").lower(), q.get("type", "")
    want, mode = [x for x in "WUBRG" if x in q.get("colors", "")], q.get("mode", "any")
    mv, op = q.get("mv", ""), q.get("op", "=")

    def match(c):
        have = c["colorKey"]
        if name not in c["name"].lower() or text not in (c["text"] + " " + " ".join(c["keywords"])).lower():
            return False
        if kind and kind not in c["types"] + c["subs"]:
            return False
        if want and not (any(x in have for x in want) if mode == "any" else
                         all(x in have for x in want) and (mode == "all" or len(have) == len(want))):
            return False
        if mv.isdigit() and not {"<=": c["mv"] <= int(mv), ">=": c["mv"] >= int(mv)}.get(op, c["mv"] == int(mv)):
            return False
        return (not q.get("set") or c["set"] == q["set"]) and (not q.get("creator") or c["creator"] == q["creator"])
    out = [c for c in cards if match(c)]
    if q.get("sort") in ("name", "mv"):
        out.sort(key=lambda c: c["name"].lower() if q["sort"] == "name" else c["mv"])
    return out


def get_community(r) -> dict:
    # shortcut: every card is read and filtered here; move the filters into SQL past a few thousand cards.
    where = "" if r.is_admin else "WHERE hidden=0 "
    cards = [view(x, r.who) for x in rows(_custom(r), where + "ORDER BY created_at DESC, name")]
    return {"cards": search(cards, r.query), "sets": sorted({c["set"] for c in cards}),
            "creators": sorted({c["creator"] for c in cards})}


# ── saving ──────────────────────────────────────────────────────────────────

_official = {}


def official(name: str) -> dict:
    """What a variant of the real card `name` is allowed to be: everything but its name and flavour."""
    key = name.strip().lower()
    if key not in _official:
        try:
            card = fetch_json(SCRYFALL + "cards/named?exact=" + urllib.parse.quote(name.strip()))
            face = (card.get("card_faces") or [card])[0]
            types, _, subs = face["type_line"].partition("\u2014")
            images = card.get("image_uris") or face.get("image_uris") or {}
            pt = f"{face['power']}/{face['toughness']}" if "power" in face else face.get("loyalty") or face.get("defense") or ""
            if len(_official) > 2000:
                _official.clear()
            _official[key] = {
                "variantOf": card["name"].split(" // ")[0], "cost": face.get("mana_cost") or "",
                "types": [t for t in types.split() if t not in SUPERTYPES],
                "supertypes": [t for t in types.split() if t in SUPERTYPES], "subs": subs.split(), "keywords": [],
                "reminders": False, "text": face.get("oracle_text") or "", "pt": pt,
                "colors": face.get("colors", card.get("colors")) or [], "art": images.get("art_crop", ""),
                "artist": face.get("artist") or card.get("artist") or "", "border": "black", "holo": False,
                "frame": "", "frameImg": "", "frameX": 50, "frameY": 50, "zoom": 1, "x": 0, "y": 0}
        except (OSError, ValueError, KeyError) as ex:
            raise cc.CardError(f"Could not find the official card {name} on Scryfall.") from ex
    return _official[key]


def clean(fields) -> dict:
    """The editor's fields, each checked: what is stored in `data`."""
    if not isinstance(fields, dict):
        raise cc.CardError("That card could not be read.")

    def text(key, limit, multiline=False):
        s = cc._clean(fields.get(key), multiline)
        if len(s) > limit:
            raise cc.CardError(f"{key} is longer than {limit} characters.")
        return s

    def words(key, limit=12):
        v = fields.get(key) or []
        if not isinstance(v, list) or len(v) > limit:
            raise cc.CardError(f"Too many {key}.")
        out = [cc._clean(x) for x in v]
        if any(not 0 < len(x) <= 40 for x in out):
            raise cc.CardError(f"Each of the {key} is 1 to 40 characters.")
        return out

    def number(key, low, high, default):
        v = fields.get(key, default)
        return min(max(v, low), high) if isinstance(v, (int, float)) and v == v else default

    def art(key):
        v = fields.get(key) or ""
        if v and not (isinstance(v, str) and ART.fullmatch(v)):
            raise cc.CardError("Art is an upload or a Scryfall picture.")
        return v

    name = "\n".join(" ".join(x.split()) for x in text("name", cc.LIMITS["name"], True).split("\n")[:2])
    if not name:
        raise cc.CardError("The card needs a name.")
    out = {"name": name, "flavor": text("flavor", 300, True)}
    if fields.get("variantOf"):
        real = official(str(fields["variantOf"])[:150])
        if " ".join(name.split()).lower() == real["variantOf"].lower():
            raise cc.CardError("Give your variant its own name, so it does not replace the real card.")
        return {**real, **out}
    cost = text("cost", 80)
    if not re.fullmatch(r"(\{[0-9A-Z/\u00bd\u221e]{1,6}\}){0,12}", cost):
        raise cc.CardError("That mana cost could not be read.")
    types = words("types")
    out.update(cost=cost, types=[t for t in types if t not in SUPERTYPES],
               supertypes=[t for t in types if t in SUPERTYPES], subs=words("subs"), keywords=words("keywords"),
               reminders=fields.get("reminders") is True, text=text("text", 600, True), pt=text("pt", 7),
               border=fields.get("border") if fields.get("border") in BORDERS else "black",
               holo=fields.get("holo") is True, frame=fields.get("frame") if fields.get("frame") in FRAMES else "",
               art=art("art"), artist=text("artist", 80), frameImg=art("frameImg"),
               frameX=number("frameX", 0, 100, 50), frameY=number("frameY", 0, 100, 50),
               zoom=number("zoom", 1, 3, 1), x=number("x", -115, 115, 0), y=number("y", -115, 115, 0))
    return out


def save(r, data: dict, set_code: str, image: bytes, card_id: str = "") -> dict:
    c = _custom(r)
    ext = cc.image_type(image)
    set_code = cc._clean(set_code).upper() or cc.DEFAULT_SET
    if not re.fullmatch(r"[A-Z0-9]{2,5}", set_code):
        raise cc.CardError("A set code is 2 to 5 letters or digits.")
    if set_code in c._real_sets():
        raise cc.CardError(f"{set_code} is a real set's code; pick another.")
    name = " ".join(data["name"].split())
    old = _row(r, card_id) if card_id else None
    if old and old["owner"] != r.who:
        raise cc.CardError("Only its maker can change that card.", 403)
    if not old:
        mine = c.store._q("ultra_mtg", "SELECT COUNT(*) FROM custom_cards WHERE owner=%s", (r.who,))[1][0][0]
        if mine >= c.max_per_user:
            raise cc.CardError(f"You already have {mine} cards, the most one player can have. Delete some first.")
    if c._rows("WHERE LOWER(name)=LOWER(%s) AND id<>%s", (name, card_id)):
        raise cc.CardError(f"There is already a custom card called {name}. Give yours another name.")
    keywords = ", ".join(data["keywords"])
    row = {"name": name, "set_code": set_code,
           # the upload form's spelling: single symbols bare, hybrids in braces
           "mana_cost": re.sub(r"\{([0-9WUBRGCXYZS])\}", r"\1", data["cost"])[:50],
           "type_line": " ".join(data["supertypes"] + data["types"])
                        + (" \u2014 " + " ".join(data["subs"]) if data["subs"] else ""),
           "pt": data["pt"][:15], "text": "\n".join(x for x in (keywords, data["text"]) if x), "ext": ext,
           "updated_at": int(time.time()), "data": json.dumps(data, ensure_ascii=False)}
    if len(row["type_line"]) > cc.LIMITS["type_line"]:
        raise cc.CardError("Too many types for one card.")
    card_id = card_id or secrets.token_hex(8)
    path = c.image_path({"id": card_id, "ext": ext})
    part = path + ".part"
    with open(part, "wb") as f:
        f.write(image)
    try:
        if old:
            c.store._q("ultra_mtg", f"UPDATE custom_cards SET {', '.join(k + '=%s' for k in row)} WHERE id=%s",
                       (*row.values(), card_id))
        else:
            row.update(id=card_id, owner=r.who, hidden=0)
            c.store._q("ultra_mtg", f"INSERT INTO custom_cards ({', '.join(row)}) VALUES ({','.join(['%s'] * len(row))})",
                       tuple(row.values()))
    except Exception:
        os.remove(part)
        raise
    os.replace(part, path)
    if old and old["ext"] != ext:
        try:
            os.remove(c.image_path(old))
        except FileNotFoundError:
            pass
    return view(_row(r, card_id), r.who)


def post_card(r, card_id: str = "") -> dict:
    image, raw = r.body.get("image"), r.body.get("card")
    if not isinstance(image, bytes) or not isinstance(raw, str):
        raise cc.CardError("Send the card and its picture.")
    fields = json.loads(raw)
    data = clean(fields)
    card = save(r, data, str(fields.get("set") or ""), image, card_id)
    return {"card": card, "message": f"{card['name'].replace(chr(10), ' ')} saved. Everyone gets it on their next card update."}


def delete_card(r, card_id: str) -> dict:
    row = _row(r, card_id)
    if not (r.is_admin or row["owner"] == r.who):
        raise cc.CardError("Only its maker or an admin can delete that card.", 403)
    r.portal.custom.delete(row)
    return {"message": f"{row['name']} deleted."}


def post_hidden(r, card_id: str) -> dict:
    if not r.is_admin:
        raise cc.CardError("Admins only.", 403)
    row = _row(r, card_id)
    hidden = r.body.get("hidden") is True
    r.portal.custom.set_hidden(card_id, hidden)
    return {"message": f"{row['name']} is {'hidden' if hidden else 'visible again'}."}


# ── art ─────────────────────────────────────────────────────────────────────

def _art_dir(c) -> str:
    folder = os.path.join(c.dir, "art")
    os.makedirs(folder, mode=0o750, exist_ok=True)
    return folder


def store_art(r, data: bytes, ext: str) -> str:
    """Keep a player's art; at the cap, their day-old pictures that no card uses make room."""
    c = _custom(r)
    folder, mine = _art_dir(c), hashlib.sha256(r.who.encode()).hexdigest()[:12]
    have = [n for n in os.listdir(folder) if n.startswith(mine)]
    cap = 2 * c.max_per_user
    if len(have) >= cap:
        used = "".join(x for x, in c.store._q("ultra_mtg", "SELECT data FROM custom_cards WHERE data IS NOT NULL")[1])
        for n in list(have):
            path = os.path.join(folder, n)
            if n not in used and time.time() - os.stat(path).st_mtime > 86400:
                os.remove(path)
                have.remove(n)
        if len(have) >= cap:
            raise cc.CardError("You have too many uploaded pictures. Delete some cards, then try tomorrow.")
    name = f"{mine}-{secrets.token_hex(8)}.{ext}"
    _write(os.path.join(folder, name), data)
    return f"/api/cards/art/{name}"


def post_art(r) -> dict:
    data = r.body.get("image")
    if not isinstance(data, bytes):
        raise cc.CardError("Choose an image.")
    return {"url": store_art(r, data, cc.image_type(data))}


def get_art(r, name: str):
    from api import Raw  # api imports this module
    try:
        with open(os.path.join(_art_dir(_custom(r)), name), "rb") as f:
            return Raw(f.read(), cc.CTYPES[name.rsplit(".", 1)[1]])
    except FileNotFoundError:
        raise cc.CardError("No such picture.", 404) from None


# ── the house card maker (card_maker.py) ────────────────────────────────────

def get_maker(r) -> dict:
    maker = r.portal.maker
    return {"available": bool(maker.cfg and r.portal.custom.dir) and maker.available()}


def get_chat(r) -> dict:
    return {"available": bool(r.portal.chat.cfg and r.portal.custom.dir)}


def post_chat(r) -> dict:
    mine = [view(x, r.who) for x in rows(_custom(r), "WHERE owner=%s ORDER BY created_at DESC, name", (r.who,))]
    return r.portal.chat.reply(r.who, r.body.get("log"), r.body.get("draft"), mine)


def post_maker(r) -> dict:
    import card_maker
    maker = r.portal.maker
    _custom(r)
    if not maker.cfg:
        raise cc.CardError("The card maker is not set up.", 503)
    try:
        draft = maker.generate(r.who, str(r.body.get("prompt") or ""))
    except card_maker.MakerError as ex:
        raise cc.CardError(str(ex), 503) from ex
    card, art = draft["card"], draft["art"]
    types, _, subs = card["type_line"].partition("\u2014")
    ext = "png" if art[:4] == b"\x89PNG" else "jpg"
    return {"card": {"name": card["name"], "types": types.split(), "subs": subs.split(), "text": card["text"],
                     "pt": card["pt"], "art": store_art(r, art, ext), "artist": "House card maker",
                     "cost": "".join(f"{{{s.strip('{}')}}}" for s in re.findall(r"\{[^}]*\}|\d+|[WUBRGCSXYZ]", card["mana_cost"]))}}
