"""Proxy printing (LAB-13): a deck list in, a print-ready PDF or an MPC Autofill order out.

  /proxies            the deck box; ?url=<Moxfield or Archidekt link> or ?deck=<server deck id> fills it
  POST /proxies       format=pdf: 3x3 pages of 63x88 mm cards, optional bleed, crop marks
                      format=mpc: a zip with order.xml and cards/ for MPC Autofill's desktop tool ("Local File")

The app's sheets (api.py routes them here); <key> is a server deck id, "custom" or "paste":
  GET  /api/proxies                 the player's saved sheets and the custom cards
  GET  /api/proxies/<key>           the sheet: every card with its quantity and picture
  PUT  /api/proxies/<key>           {paper, qty: {card key: n}} replaces the saved setup
  POST /api/proxies/<key>/add       {ids: [custom card id]}; a card already on the sheet keeps its quantity
  POST /api/proxies/paste           {text}: a list, or a Moxfield or Archidekt link, becomes the "paste" sheet
  POST /api/proxies/<key>/order     {format: "pdf" | "mpc", bleed} answers the file
A card key is its lowercased name, or "custom:<id>". A sheet keeps quantities by card key, so a card added to the
deck later shows up at its deck quantity, and loading the deck again never adds a card twice.

A card's picture is a custom card of that name (custom_cards.py), else the
printing the list names, else Scryfall's default. Pictures come only from cards.scryfall.io (fetch_image) and from the
custom cards' files on disk; nothing a player types becomes a URL.

mpc-proxy-forge (MIT, Node) is not used: it only takes Moxfield links with Scryfall's own prints.
"""
import concurrent.futures
import html
import io
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

from custom_cards import ART_ID

SCRYFALL = "https://api.scryfall.com/"
IMAGE_HOST = "https://cards.scryfall.io/"
MAX_IMAGE, MAX_JSON = 8 << 20, 8 << 20
GAP = 0.55  # seconds between API calls: Scryfall allows 2 a second
MAX_CARDS = 612  # MPC's largest project
MAX_PIXELS = 10_000_000  # custom cards are at most 3000x3000
COLLECTION = SCRYFALL + "cards/collection"
PAPER = {"letter": (215.9, 279.4), "a4": (210.0, 297.0)}  # mm
CARD_W, CARD_H = 63, 88  # mm
PDF_PX = (744, 1039)  # 63x88 mm at 300 dpi
MPC_PX, MPC_BLEED = (750, 1050), 36  # MakePlayingCards' 822x1122 poker template
BRACKETS = (18, 36, 55, 72, 90, 108, 126, 144, 162, 180, 198, 216, 234, 396, 504, 612)
LINE = re.compile(r"(?:SB:\s*)?(?:(\d{1,3})\s*[xX]?\s+)?(.+?)(?:\s+\(([A-Za-z0-9]{2,6})\)(?:\s+([^\s]{1,10}))?)?(?:\s+\*\w\*)?")
HEADERS = {"deck", "commander", "sideboard", "mainboard", "companion", "maybeboard", "main", "side", "tokens"}
_busy = threading.Lock()  # one order at a time: bounds memory, disk and Scryfall traffic
_api, _last = threading.Lock(), [0.0]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_a):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def fetch_image(url: str, open_=None) -> bytes:
    if not url.startswith(IMAGE_HOST):
        raise ValueError("Not a Scryfall image.")
    req = urllib.request.Request(url, headers={"User-Agent": "ultra-mtg/1.0", "Accept": "*/*"})
    with (open_ or _OPENER.open)(req, timeout=15) as r:
        body = r.read(MAX_IMAGE + 1)
        if len(body) > MAX_IMAGE or not r.headers.get("Content-Type", "").startswith("image/"):
            raise ValueError("Not an image of a sane size.")
    return body


def parse_list(text: str) -> list:
    """[(quantity, name, set or "", collector number or "")] from a pasted or exported deck list."""
    out, total = [], 0
    for line in text.splitlines():
        line = " ".join(line.split())
        if not line or line.startswith(("//", "#")) or line.rstrip(":").lower() in HEADERS:
            continue
        qty, name, set_code, number = LINE.fullmatch(line).groups()
        qty = int(qty or 1)
        if not qty:
            continue
        if len(name) > 150:
            raise ValueError("A card name is too long.")
        total += qty
        if total > MAX_CARDS:
            raise ValueError(f"At most {MAX_CARDS} cards in one order.")
        out.append((qty, name, (set_code or "").lower(), number or ""))
    if not out:
        raise ValueError("The list has no cards.")
    return out


def cod_text(content: str) -> str:
    """A server deck (.cod XML) as list lines."""
    if "<!DOCTYPE" in content or "<!ENTITY" in content:
        raise ValueError("That deck file is not plain deck XML.")
    try:
        root = ET.fromstring(content)
    except ET.ParseError as ex:
        raise ValueError("Could not read that deck.") from ex
    lines = []
    for zone in root.iter("zone"):
        if zone.get("name") == "tokens":
            continue
        for c in zone.iter("card"):
            line = f"{c.get('number', '1')} {c.get('name', '')}"
            if c.get("setShortName") and c.get("collectorNumber"):  # shortcut: a player's own picture prints from the sheets, not here
                line += f" ({c.get('setShortName')}) {c.get('collectorNumber')}"
            lines.append(line)
    return "\n".join(lines) + "\n"


def server_decks(store, who: str, deck_id=None) -> list:
    """[(id, name, content)] of the player's own decks on the server."""
    name = store.link_of(who)
    if not name:
        return []
    sql = ("SELECT f.id, f.name, f.content FROM cockatrice_decklist_files f JOIN cockatrice_users u ON u.id=f.id_user"
           " WHERE u.name=%s")
    args = (name,)
    if deck_id is not None:
        sql, args = sql + " AND f.id=%s", (name, deck_id)
    return list(store._q("servatrice", sql + " ORDER BY f.name", args)[1])


# ── pictures ────────────────────────────────────────────────────────────────

def collection(identifiers: list, open_=None) -> list:
    """Scryfall's card objects for up to any number of identifiers; the ones it does not know are left out."""
    found = []
    for i in range(0, len(identifiers), 75):
        req = urllib.request.Request(
            COLLECTION, data=json.dumps({"identifiers": identifiers[i:i + 75]}).encode(),
            headers={"User-Agent": "ultra-mtg/1.0", "Accept": "application/json", "Content-Type": "application/json"})
        with _api:
            time.sleep(max(0.0, _last[0] + GAP - time.monotonic()))
            _last[0] = time.monotonic()
        try:
            with (open_ or _OPENER.open)(req, timeout=20) as r:
                found += json.loads(r.read(MAX_JSON)).get("data") or []
        except (OSError, ValueError) as ex:
            raise ValueError("Could not reach Scryfall.") from ex
    return found


def _faces(card: dict) -> list:
    """The PNG of the printing: one, or two for a card with art on both sides."""
    if card.get("image_uris"):
        return [card["image_uris"]["png"]]
    return [f["image_uris"]["png"] for f in card.get("card_faces") or [] if f.get("image_uris")]


def resolve(custom, cards: list, lookup=collection) -> list:
    """[(quantity, name, front, back or None)], a face being ("file", path) or ("scryfall", URL)."""
    own = {c["name"].lower(): custom.image_path(c) for c in custom.list_cards()} if custom and custom.dir else {}
    faces, rest = {}, []
    for card in cards:
        key = card[1].lower()
        if len(card) > 3 and (art := ART_ID.fullmatch(card[3])):
            faces[card] = (("file", custom.art_path(art[1])), None)
        elif key in own:
            faces[card] = (("file", own[key]), None)
        else:
            rest.append(card)
    for by_printing in (True, False):  # an unknown printing falls back to the name
        ask = [c for c in rest if c not in faces]
        if not ask:
            break
        found = {}
        # Scryfall finds "Fire // Ice" only as "Fire".
        for p in lookup([{"set": c[2], "collector_number": c[3]} if by_printing and c[3]
                         else {"name": c[1].split(" // ")[0]} for c in ask]):
            names = [p.get("name", "")] + [f.get("name", "") for f in p.get("card_faces") or []]
            for k in [(p.get("set"), p.get("collector_number")), *(n.lower() for n in names)]:
                found.setdefault(k, p)
        for c in ask:
            p = found.get((c[2], c[3]) if by_printing and c[3] else c[1].lower())
            urls = _faces(p) if p else []
            if urls:
                faces[c] = (("scryfall", urls[0]), ("scryfall", urls[1]) if len(urls) > 1 else None)
    unknown = [c[1] for c in cards if c not in faces]
    if unknown:
        raise ValueError("No picture for: " + ", ".join(dict.fromkeys(unknown[:20])))
    return [(c[0], c[1], *faces[c]) for c in cards]


def fetch(face: tuple) -> bytes:
    source, ref = face
    if source == "file":
        with open(ref, "rb") as f:
            return f.read(MAX_IMAGE)
    return fetch_image(ref)  # allow-lists the host and caps the size


def prepare(data: bytes, size: tuple, bleed: int, path: str) -> None:
    """Write the picture as a JPEG of `size` pixels plus `bleed` pixels of mirrored edge on every side."""
    from PIL import Image
    im = Image.open(io.BytesIO(data))
    if im.width * im.height > MAX_PIXELS:
        raise ValueError("A card picture is too large.")
    im = im.convert("RGBA").resize(size, Image.LANCZOS)
    # Rounded corners are transparent: fill them with the border's colour.
    flat = Image.new("RGBA", size, im.getpixel((size[0] // 2, 3))[:3] + (255,))
    flat.alpha_composite(im)
    w, h, b = *size, bleed
    out = Image.new("RGB", (w + 2 * b, h + 2 * b))
    out.paste(flat.convert("RGB"), (b, b))
    if b:
        flip_x, flip_y = Image.Transpose.FLIP_LEFT_RIGHT, Image.Transpose.FLIP_TOP_BOTTOM
        out.paste(out.crop((b, b, 2 * b, b + h)).transpose(flip_x), (0, b))
        out.paste(out.crop((w, b, w + b, b + h)).transpose(flip_x), (w + b, b))
        out.paste(out.crop((0, b, w + 2 * b, 2 * b)).transpose(flip_y), (0, 0))
        out.paste(out.crop((0, h, w + 2 * b, h + b)).transpose(flip_y), (0, h + b))
    out.save(path, "JPEG", quality=92, dpi=(300, 300))


def pictures(deck: list, size: tuple, bleed: int, folder: str, fetch_=fetch) -> dict:
    """{face: JPEG path} for every distinct face of the deck."""
    faces = list(dict.fromkeys(f for _, _, front, back in deck for f in (front, back) if f))

    def one(item):
        i, face = item
        path = os.path.join(folder, f"{i:03d}.jpg")
        try:
            prepare(fetch_(face), size, bleed, path)
        except (OSError, SyntaxError) as ex:
            raise ValueError("Could not fetch a card picture; try again.") from ex
        return face, path

    with concurrent.futures.ThreadPoolExecutor(6) as pool:
        return dict(pool.map(one, enumerate(faces)))


# ── output ──────────────────────────────────────────────────────────────────

def pdf(deck: list, paths: dict, bleed_mm: float, paper: str, out) -> None:
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas
    pw, ph = PAPER[paper]
    cw, ch = CARD_W + 2 * bleed_mm, CARD_H + 2 * bleed_mm
    left, bottom = (pw - 3 * cw) / 2, (ph - 3 * ch) / 2
    # Back faces of two-sided cards print as cards of their own, after the front.
    cards = [paths[f] for qty, _, front, back in deck for _ in range(qty) for f in (front, back) if f]
    c = canvas.Canvas(out, pagesize=(pw * mm, ph * mm))
    for start in range(0, len(cards), 9):
        for n, path in enumerate(cards[start:start + 9]):
            col, row = n % 3, n // 3
            c.drawImage(path, (left + col * cw) * mm, (bottom + (2 - row) * ch) * mm, cw * mm, ch * mm)
        c.setLineWidth(0.25)
        for i in range(3):  # crop marks in the margins, on the trim lines
            for x in (left + i * cw + bleed_mm, left + i * cw + bleed_mm + CARD_W):
                c.line(x * mm, 0, x * mm, (bottom - 1) * mm)
                c.line(x * mm, (ph - bottom + 1) * mm, x * mm, ph * mm)
            for y in (bottom + i * ch + bleed_mm, bottom + i * ch + bleed_mm + CARD_H):
                c.line(0, y * mm, (left - 1) * mm, y * mm)
                c.line((pw - left + 1) * mm, y * mm, pw * mm, y * mm)
        c.showPage()
    c.save()


def mpc_xml(deck: list, names: dict) -> str:
    """MPC Autofill's order file; `names` is {face: path inside the zip}."""
    total = sum(d[0] for d in deck)
    root = ET.Element("order")
    details = ET.SubElement(root, "details")
    for tag, value in (("quantity", total), ("bracket", next(b for b in BRACKETS if total <= b)),
                       ("stock", "(S30) Standard Smooth"), ("foil", "false")):
        ET.SubElement(details, tag).text = str(value)
    sides = ET.SubElement(root, "fronts"), ET.SubElement(root, "backs")
    slot = 0
    for qty, name, front, back in deck:
        for side, face in zip(sides, (front, back)):
            if face:
                card = ET.SubElement(side, "card")
                for tag, value in (("id", names[face]), ("sourceType", "Local File"),
                                   ("slots", ",".join(map(str, range(slot, slot + qty)))),
                                   ("name", os.path.basename(names[face])), ("query", name.lower())):
                    ET.SubElement(card, tag).text = value
        slot += qty
    ET.SubElement(root, "cardback").text = "cards/back.jpg"
    ET.indent(root)
    return ET.tostring(root, encoding="unicode")


README = """1. Get the MPC Autofill desktop tool: https://github.com/chilli-axe/mpc-autofill
2. Unzip this into the folder you run the tool from (order.xml and cards/ side by side with it).
3. Run it. cards/back.jpg is a plain card back; replace that file to use your own.

Proxies are for play among friends, not for sale.
"""


def mpc_zip(deck: list, paths: dict, out) -> None:
    from PIL import Image, ImageDraw
    names = {face: "cards/" + os.path.basename(path) for face, path in paths.items()}
    back = Image.new("RGB", (MPC_PX[0] + 2 * MPC_BLEED, MPC_PX[1] + 2 * MPC_BLEED), (32, 24, 48))
    ImageDraw.Draw(back).text((back.width // 2, back.height // 2), "PROXY", fill=(200, 200, 200), anchor="mm",
                              font_size=96)
    buf = io.BytesIO()
    back.save(buf, "JPEG", quality=92)
    with zipfile.ZipFile(out, "w") as z:  # JPEGs do not compress further
        z.writestr("order.xml", mpc_xml(deck, names))
        z.writestr("README.txt", README)
        z.writestr("cards/back.jpg", buf.getvalue())
        for face, path in paths.items():
            z.write(path, names[face])


def build(store, custom, who: str, form: dict, folder: str, lookup=collection, fetch_=fetch) -> tuple:
    """(file path, content type, file name) of the order the form asks for."""
    return order(custom, parse_list(form.get("list", "")), form, folder, lookup, fetch_)


def order(custom, cards: list, form: dict, folder: str, lookup=collection, fetch_=fetch) -> tuple:
    """build() for cards already as [(quantity, name, set, number)]."""
    deck = resolve(custom, cards, lookup)
    if form.get("format") == "mpc":
        out = os.path.join(folder, "order.zip")
        mpc_zip(deck, pictures(deck, MPC_PX, MPC_BLEED, folder, fetch_), out)
        return out, "application/zip", "mpc-order.zip"
    bleed = int(form["bleed"]) if form.get("bleed") in ("0", "1", "2") else 0
    paper = form.get("paper") if form.get("paper") in PAPER else "letter"
    out = os.path.join(folder, "proxies.pdf")
    pdf(deck, pictures(deck, PDF_PX, round(bleed / 25.4 * 300), folder, fetch_), bleed, paper, out)
    return out, "application/pdf", "proxies.pdf"


# ── sheets (the app's) ──────────────────────────────────────────────────────

MAX_QTY, MAX_KEYS = 250, 1000


def migrate(store) -> None:
    store._q("ultra_mtg",
             "CREATE TABLE IF NOT EXISTS proxy_sheets ("
             " authentik_user VARCHAR(150) NOT NULL, deck_key VARCHAR(16) NOT NULL, data MEDIUMTEXT NOT NULL,"
             " PRIMARY KEY (authentik_user, deck_key))")


def _load(store, who: str) -> dict:
    """{deck key: saved setup} of the player."""
    rows = store._q("ultra_mtg", "SELECT deck_key, data FROM proxy_sheets WHERE authentik_user=%s", (who,))[1]
    return {k: json.loads(d) for k, d in rows}


def _save(store, who: str, key: str, setup: dict) -> None:
    store._q("ultra_mtg", "REPLACE INTO proxy_sheets (authentik_user, deck_key, data) VALUES (%s,%s,%s)",
             (who, key, json.dumps(setup)))


def custom_rows(store, custom) -> list:
    """The shared custom cards, with when they were made and changed."""
    if not custom or not custom.dir:
        return []
    sql = "SELECT id, owner, name, type_line, mana_cost, ext, created_at, {} FROM custom_cards WHERE hidden=0"
    try:
        rows = store._q("ultra_mtg", sql.format("updated_at"))[1]
    except Exception:  # noqa: BLE001 - a table without updated_at: a card last changed when it was made
        rows = store._q("ultra_mtg", sql.format("created_at"))[1]
    out = []
    for card_id, owner, name, type_line, cost, ext, created, updated in rows:
        mv = sum(int(t) if t.isdigit() else 0 if t in "XYZ" else 1
                 for t in re.findall(r"\{[^}]*\}|\d+|[WUBRGCSXYZ]", cost))
        out.append({"id": card_id, "name": name, "type": type_line, "mv": mv, "by": store.link_of(owner) or owner,
                    "created": str(created)[:19], "updated": str(updated)[:19],
                    "img": f"/feed/custom/pics/{card_id}.{ext}"})
    return out


def _custom_by_id(r) -> dict:
    return {c["id"]: c for c in custom_rows(r.portal.store, r.portal.custom)}


def _decks(r) -> dict:
    return {row[0]: row for row in r.portal.store.decks(r.who)}  # the player's own only


def _base(key: str, saved: dict, decks: dict) -> tuple:
    """(title, the cards the sheet starts from), before the player's changes."""
    import api  # api imports this module
    if key == "custom":
        return "Custom cards", []
    if key == "paste":
        if "list" not in saved:
            raise api.ApiError(404, "Paste a list first.")
        return saved["title"], [{"name": n, "qty": q, "set": s, "number": c} for q, n, s, c in saved["list"]]
    row = decks.get(int(key))
    if not row:
        raise api.ApiError(404, "No such deck of yours.")
    return row[1], api.cod_cards(row[3])


def _sheet(r, key: str) -> tuple:
    saved = _load(r.portal.store, r.who).get(key, {})
    return (saved, *_base(key, saved, _decks(r)))


def _entries(base: list, saved: dict, custom: dict) -> list:
    """[{key, name, qty, set, number}] of a sheet: the base cards, then the custom cards added to it."""
    qty, out = saved.get("qty", {}), {}
    for c in base:
        k = c["name"].lower()
        if k in out:
            out[k]["base"] = min(MAX_QTY, out[k]["base"] + c["qty"])
        else:
            out[k] = {"key": k, "name": c["name"], "base": c["qty"], "set": c["set"], "number": c["number"]}
    for k in qty:
        card = custom.get(k.removeprefix("custom:")) if k.startswith("custom:") else None
        if card:
            out[k] = {"key": k, "name": card["name"], "base": 0, "set": "", "number": "", "img": card["img"],
                      "custom": True}
    return [{**e, "qty": qty.get(k, e["base"])} for k, e in out.items()]


def get_sheets(r) -> dict:
    import api
    decks, cards = _decks(r), custom_rows(r.portal.store, r.portal.custom)
    by_id, out = {c["id"]: c for c in cards}, {}
    for key, saved in _load(r.portal.store, r.who).items():
        try:
            title, base = _base(key, saved, decks)
        except api.ApiError:
            continue  # the deck is gone
        out[key] = {"title": title, "total": sum(e["qty"] for e in _entries(base, saved, by_id))}
    return {"sheets": out, "custom": cards}


def get_sheet(r, key: str) -> dict:
    import api
    saved, title, base = _sheet(r, key)
    entries = _entries(base, saved, _custom_by_id(r))
    looked, note = api.card_data([e for e in entries if not e.get("custom")], r.portal.lookup, r.portal.custom)
    img = {e["key"]: e["img"] for e in looked}
    return {"key": key, "title": title, "paper": saved.get("paper", "a4"), "note": note, "saved": saved.get("qty", {}),
            "cards": [{"key": e["key"], "name": e["name"], "qty": e["qty"], "img": img.get(e["key"], e.get("img", ""))}
                      for e in entries]}


def put_sheet(r, key: str) -> dict:
    import api
    saved, _title, _cards = _sheet(r, key)
    qty, paper = r.body.get("qty"), r.body.get("paper")
    if (paper not in PAPER or not isinstance(qty, dict) or len(qty) > MAX_KEYS
            or any(len(k) > 160 or type(n) is not int or not 0 <= n <= MAX_QTY for k, n in qty.items())):
        raise api.ApiError(400, "That sheet could not be read.")
    _save(r.portal.store, r.who, key, {**saved, "paper": paper, "qty": qty})
    return {"message": "Saved."}


def post_add(r, key: str) -> dict:
    import api
    saved, _title, _cards = _sheet(r, key)
    ids, known = r.body.get("ids"), _custom_by_id(r)
    found = [i for i in ids if isinstance(i, str) and i in known] if isinstance(ids, list) else []
    if not found:
        raise api.ApiError(404, "No such custom card.")
    qty = dict(saved.get("qty", {}))
    for i in found:
        qty["custom:" + i] = qty.get("custom:" + i) or 1
    if len(qty) > MAX_KEYS:
        raise api.ApiError(400, "That sheet is full.")
    _save(r.portal.store, r.who, key, {**saved, "qty": qty})
    return {"message": "Added to the sheet."}


def post_paste(r) -> dict:
    import api
    text = r.body.get("text")
    if not isinstance(text, str) or not text.strip():
        raise api.ApiError(400, "Paste a list or a link first.")
    title = "Pasted list"
    try:
        if text.strip().startswith(("https://", "http://")):
            found = r.portal.deck_link(text.strip())
            title, text = found["name"] or title, found["text"]
        cards = parse_list(text)
    except ValueError as ex:
        raise api.ApiError(400, str(ex)) from ex
    paper = _load(r.portal.store, r.who).get("paste", {}).get("paper", "a4")
    _save(r.portal.store, r.who, "paste", {"paper": paper, "title": title, "list": cards})
    return {"message": "Sheet made."}


def post_order(r, key: str):
    import api
    saved, _title, base = _sheet(r, key)
    cards = [(e["qty"], e["name"], e["set"], e["number"])
             for e in _entries(base, saved, _custom_by_id(r)) if e["qty"]]
    if not cards:
        raise api.ApiError(400, "The sheet is empty.")
    if sum(c[0] for c in cards) > MAX_CARDS:
        raise api.ApiError(400, f"At most {MAX_CARDS} cards in one order.")
    form = {"format": r.body.get("format"), "bleed": r.body.get("bleed"), "paper": saved.get("paper", "a4")}
    if not _busy.acquire(timeout=60):
        raise api.ApiError(503, "Another order is being made; try again in a minute.")
    try:
        with tempfile.TemporaryDirectory() as folder:
            path, ctype, _name = order(r.portal.custom, cards, form, folder, r.portal.lookup, r.portal.fetch_picture)
            with open(path, "rb") as f:
                return api.Raw(f.read(), ctype)
    except ValueError as ex:
        raise api.ApiError(400, str(ex)) from ex
    finally:
        _busy.release()


# ── page and route ──────────────────────────────────────────────────────────

def body(decks: list, text: str, link: str, msg: str, own: dict) -> str:
    e = html.escape
    load = ("<form class=row method=get action=/proxies><label class=grow>Moxfield or Archidekt link"
            f"<input type=text name=url value='{e(link)}'></label><button class=plain>Load link</button></form>")
    if decks:
        options = "".join(f"<option value={int(i)}>{e(n)}</option>" for i, n, _ in decks)
        load += ("<form class=row method=get action=/proxies><label class=grow>Your server decks"
                 f"<select name=deck>{options}</select></label><button class=plain>Load deck</button></form>")
    # Custom cards' pictures for the preview; "<" escaped so a card name cannot close the script.
    data = json.dumps(own).replace("<", "\\u003c")
    return ("<h1>Proxy printing</h1><p class=lead>A deck list in, a print-ready file out, with the group's "
            "custom cards.</p>" + msg + "<div class='work even'><div class=stack>"
            f"<section class=card><h2>Load a deck</h2>{load}</section>"
            "<section class=card><h2>Cards and paper</h2><form method=post action=/proxies>"
            "<label for=list>Cards, one per line, like <code>4 Lightning Bolt</code></label>"
            f"<textarea id=list name=list rows=12 maxlength=20000 required>{e(text)}</textarea>"
            "<div class=row><label class=grow>PDF paper<select name=paper><option>letter</option><option>a4</option></select></label>"
            "<label class=grow>PDF bleed<select name=bleed><option value=0>none</option><option value=1>1 mm</option>"
            "<option value=2>2 mm</option></select></label></div>"
            "<div class=actions><button name=format value=pdf>Download PDF</button>"
            "<button class=plain name=format value=mpc>MPC Autofill zip</button></div>"
            "<p class='muted small'>Print the PDF at 100%, not &quot;fit to page&quot;. Proxies are for play among friends.</p>"
            "</form></section></div><section class=card id=deck-preview aria-label='Deck preview'>"
            "<noscript><p>The deck preview needs JavaScript; downloading works without it.</p></noscript></section></div>"
            f"<script type=application/json id=own-cards>{data}</script>")


def route(h, store, custom, who: str, post: bool, form: dict, page, fetch_deck) -> None:
    query = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlsplit(h.path).query).items()}
    link, msg, text = query.get("url", "")[:300], "", form.get("list", "")
    try:
        if post:
            if not _busy.acquire(timeout=60):
                raise ValueError("Another order is being made; try again in a minute.")
            try:
                with tempfile.TemporaryDirectory() as folder:
                    path, ctype, name = build(store, custom, who, form, folder)
                    h.send_response(200)
                    h.send_header("Content-Type", ctype)
                    h.send_header("Content-Length", str(os.path.getsize(path)))
                    h.send_header("Content-Disposition", f'attachment; filename="{name}"')
                    h.send_header("Cache-Control", "no-store")
                    h.end_headers()
                    with open(path, "rb") as f:
                        shutil.copyfileobj(f, h.wfile)
                    return
            finally:
                _busy.release()
        elif link:
            text = fetch_deck(link)["text"]
        elif query.get("deck", "").isdecimal():
            rows = server_decks(store, who, int(query["deck"]))
            if not rows:
                raise ValueError("No such deck of yours.")
            text = cod_text(rows[0][2])
    except ValueError as ex:
        msg = f"<div class='msg err' id=say role=status>{html.escape(str(ex))}</div>"
    try:
        decks = server_decks(store, who)
    except Exception as ex:  # noqa: BLE001 - the paste box works without the server's decks
        print(f"portal: proxies: server decks: {ex!r}", file=sys.stderr, flush=True)
        decks = []
    try:
        own = {c["name"].lower(): f"/feed/custom/pics/{c['id']}.{c['ext']}"
               for c in (custom.list_cards() if custom and custom.dir else [])}
    except Exception as ex:  # noqa: BLE001 - only the preview loses its custom pictures
        print(f"portal: proxies: custom cards: {ex!r}", file=sys.stderr, flush=True)
        own = {}
    out = page("Proxy printing", body(decks, text, link, msg, own)).encode()
    h.send_response(200)
    h.send_header("Content-Type", "text/html; charset=utf-8")
    h.send_header("Content-Length", str(len(out)))
    h.send_header("Cache-Control", "no-store")
    h.end_headers()
    h.wfile.write(out)
