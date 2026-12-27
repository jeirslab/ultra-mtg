"""Players' own cards and sets (LAB-6), shared with everyone.

  /custom                        upload (one card, or a zip set), list, delete; admins also hide and unhide
  /feed/tokens.xml               the mirrored token list with the custom sets and cards spliced in: Cockatrice's
                                 Oracle downloads it on every card update, so desktop players get them unasked
  /feed/custom/cards.xml         only the custom ones, in Cockatrice's cards.xml v4 format (Webatrice, customsets/)
  /feed/custom/pics/<id>.<ext>   their images
  /feed/custom/art/<id>.jpg      players' pictures for real cards (deck_tools.py); the token list has them as printings

/feed/* is public, because neither Oracle nor the card picture loader can sign in.

For other features (the portal's instance is Portal.custom):
  create_card(user, fields, image_bytes) -> card    user is the Authentik username; CardError says what is wrong
  list_cards(include_hidden=False) -> [card]        card is a dict with the COLUMNS below
  get_card(card_id) -> card | None
  image_path(card) -> the image file on disk
"""
import email.parser
import email.policy
import html
import io
import json
import os
import re
import secrets
import struct
import sys
import urllib.parse
import zipfile
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape, quoteattr

COLUMNS = ("id", "owner", "name", "set_code", "mana_cost", "type_line", "pt", "text", "ext", "hidden", "updated_at")
MAX_IMAGE = 2 << 20
MAX_DIM = 3000
MAX_UPLOAD = 50 << 20  # a whole set as one zip
MAX_ZIP_ENTRIES = 1001
MAX_XML = 1 << 20
DEFAULT_SET = "CSTM"
ART_SET = "UMART"
ART_PREFIX = "c057a47e-0000-4000-8000-"  # deck_tools.py says what these are
ART_ID = re.compile(re.escape(ART_PREFIX) + r"([0-9a-f]{12})")
LIMITS = {"name": 100, "mana_cost": 50, "type_line": 100, "pt": 15, "text": 2000}
TYPES = ("Creature", "Planeswalker", "Land", "Instant", "Sorcery", "Artifact", "Enchantment", "Battle")
CTYPES = {"png": "image/png", "jpg": "image/jpeg"}


class CardError(ValueError):
    def __init__(self, message: str, code: int = 400):
        super().__init__(message)
        self.code = code  # what the JSON API answers with


def mana_value(cost: str) -> int:
    """Of a cost like 2W{G/U} or {2}{W}: generic numbers count themselves, X/Y/Z nothing, other symbols one."""
    total = 0
    for t in re.findall(r"\{[^}]*\}|\d+|[WUBRGCSXYZ]", cost):
        t = t.strip("{}")
        n = re.match(r"\d+", t)
        total += int(n.group()) if n else 0 if t in ("X", "Y", "Z") else 1
    return total


def migrate(store):
    store._q("ultra_mtg",
             "CREATE TABLE IF NOT EXISTS custom_cards ("
             " id CHAR(16) PRIMARY KEY, owner VARCHAR(150) NOT NULL, name VARCHAR(100) NOT NULL UNIQUE,"
             " set_code VARCHAR(5) NOT NULL, mana_cost VARCHAR(50) NOT NULL, type_line VARCHAR(100) NOT NULL,"
             " pt VARCHAR(15) NOT NULL, text TEXT NOT NULL, ext VARCHAR(4) NOT NULL,"
             " hidden TINYINT NOT NULL DEFAULT 0, created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP)")
    # data: the editor's fields as JSON, NULL for an uploaded picture (cards_api.py reads the columns above then).
    for column, kind in (("data", "TEXT"), ("updated_at", "BIGINT NOT NULL DEFAULT 0")):
        try:
            store._q("ultra_mtg", f"SELECT {column} FROM custom_cards LIMIT 0")
        except Exception:  # noqa: BLE001 - the column is not there yet
            store._q("ultra_mtg", f"ALTER TABLE custom_cards ADD COLUMN {column} {kind}")
    store._q("ultra_mtg",
             "CREATE TABLE IF NOT EXISTS custom_entries ("
             " owner VARCHAR(150) NOT NULL, kind VARCHAR(10) NOT NULL, value VARCHAR(40) NOT NULL,"
             " PRIMARY KEY (owner, kind, value))")
    store._q("ultra_mtg", "CREATE TABLE IF NOT EXISTS card_art (id CHAR(12) PRIMARY KEY, owner VARCHAR(150) NOT NULL,"
             " name VARCHAR(150) NOT NULL, created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP)")
    # shown: the name drawn on the picture of a reskin ("Rhystic Muthafuckin Study" on Rhystic Study), else empty.
    try:
        store._q("ultra_mtg", "SELECT shown FROM card_art LIMIT 0")
    except Exception:  # noqa: BLE001 - the column is not there yet
        store._q("ultra_mtg", "ALTER TABLE card_art ADD COLUMN shown VARCHAR(100) NOT NULL DEFAULT ''")
    # A set belongs to the whole group; whoever names it first can rename it.
    store._q("ultra_mtg",
             "CREATE TABLE IF NOT EXISTS custom_sets ("
             " code VARCHAR(5) PRIMARY KEY, name VARCHAR(60) NOT NULL, owner VARCHAR(150) NOT NULL)")


def image_type(data: bytes) -> str:
    """'png' or 'jpg' for an image within the caps, judged by its bytes; CardError otherwise."""
    if len(data) > MAX_IMAGE:
        raise CardError(f"The image is larger than {MAX_IMAGE >> 20} MiB.")
    size = None
    if data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR" and len(data) >= 24:
        ext, size = "png", struct.unpack(">II", data[16:24])
    elif data[:3] == b"\xff\xd8\xff":
        ext, i = "jpg", 2
        while i + 9 <= len(data) and data[i] == 0xFF:
            marker = data[i + 1]
            if marker == 0xFF:
                i += 1
                continue
            if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):  # start of frame: height, width
                h, w = struct.unpack(">HH", data[i + 5:i + 9])
                size = (w, h)
                break
            i += 2 + int.from_bytes(data[i + 2:i + 4], "big")
    if not size:
        raise CardError("The image must be a PNG or JPEG file.")
    if not (0 < size[0] <= MAX_DIM and 0 < size[1] <= MAX_DIM):
        raise CardError(f"The image must be at most {MAX_DIM}x{MAX_DIM} pixels.")
    return ext


def _clean(value, multiline=False) -> str:
    s = str(value or "").replace("\r\n", "\n")
    # Drop what XML 1.0 cannot carry.
    s = re.sub(r"[^\t\n\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", "", s)
    return s.strip() if multiline else " ".join(s.split())


def clean_fields(fields: dict) -> dict:
    out = {k: _clean(fields.get(k), k == "text") for k in LIMITS}
    for k, limit in LIMITS.items():
        if len(out[k]) > limit:
            raise CardError(f"{k.replace('_', ' ').capitalize()} is longer than {limit} characters.")
    if not out["name"]:
        raise CardError("The card needs a name.")
    out["mana_cost"] = re.sub(r"\{([0-9WUBRGCXYZS])\}", r"\1", out["mana_cost"].upper().replace(" ", ""))
    if not re.fullmatch(r"[0-9WUBRGCXYZPS/{}]*", out["mana_cost"]):
        raise CardError("Mana cost looks like 2WW or 1{G/U}.")
    out["set_code"] = _clean(fields.get("set_code")).upper() or DEFAULT_SET
    if not re.fullmatch(r"[A-Z0-9]{2,5}", out["set_code"]):
        raise CardError("A set code is 2 to 5 letters or digits.")
    return out


class CustomCards:
    def __init__(self, store, cfg: dict):
        self.store = store
        self.dir = cfg.get("customDir", "")
        self.max_per_user = int(cfg.get("customMaxPerUser", 200))
        self.base = f"https://{cfg.get('host', '')}/feed/custom/pics/"
        self.feed_dir = cfg.get("feedDir", "")

    def _rows(self, where="", args=()):
        _, rows = self.store._q("ultra_mtg", f"SELECT {', '.join(COLUMNS)} FROM custom_cards {where}", args)
        return [dict(zip(COLUMNS, r)) for r in rows]

    def list_cards(self, include_hidden=False):
        return self._rows(("" if include_hidden else "WHERE hidden=0 ") + "ORDER BY set_code, name")

    def set_names(self) -> dict:
        return dict(self.store._q("ultra_mtg", "SELECT code, name FROM custom_sets")[1])

    def get_card(self, card_id):
        rows = self._rows("WHERE id=%s", (card_id,))
        return rows[0] if rows else None

    def image_path(self, card) -> str:
        return os.path.join(self.dir, f"{card['id']}.{card['ext']}")

    def _real_sets(self) -> set:
        try:  # Scryfall's set list, once the editor's catalogs have been fetched (cards_api.py)
            with open(os.path.join(self.dir, "catalog.json"), encoding="utf-8") as f:
                known = {s["code"] for s in json.load(f)["sets"]}
        except (OSError, ValueError, KeyError):
            known = set()
        # shortcut: the real set codes are those the token list names (nearly every set); use MTGJSON's SetList
        # if a custom set ever lands on a real one without tokens.
        try:
            with open(os.path.join(self.feed_dir, "tokens.xml"), encoding="utf-8") as f:
                return known | set(re.findall(r"<set\b[^>]*>([A-Z0-9]+)</set>", f.read()))
        except OSError:
            return known

    def create_card(self, user: str, fields: dict, image_bytes: bytes) -> dict:
        if not self.dir or not user:
            raise CardError("Custom cards are not set up.")
        card = clean_fields(fields)
        ext = image_type(image_bytes)
        if card["set_code"] in self._real_sets() | {ART_SET}:
            raise CardError(f"{card['set_code']} is a real set's code; pick another.")
        mine = self.store._q("ultra_mtg", "SELECT COUNT(*) FROM custom_cards WHERE owner=%s", (user,))[1][0][0]
        if mine >= self.max_per_user:
            raise CardError(f"You already have {mine} cards, the most one player can upload. Delete some first.")
        if self._rows("WHERE LOWER(name)=LOWER(%s)", (card["name"],)):
            raise CardError(f"There is already a custom card called {card['name']}.")
        card.update(id=secrets.token_hex(8), owner=user, ext=ext, hidden=0, updated_at=0)
        path = self.image_path(card)
        with open(path, "wb") as f:
            f.write(image_bytes)
        try:
            self.store._q("ultra_mtg",
                          f"INSERT INTO custom_cards ({', '.join(COLUMNS)}) VALUES ({','.join(['%s'] * len(COLUMNS))})",
                          tuple(card[c] for c in COLUMNS))
        except Exception:
            os.remove(path)
            raise
        return card

    # ── players' pictures for real cards ────────────────────────────────────

    def arts(self) -> list:
        return [dict(zip(("id", "owner", "name", "shown"), r))
                for r in self.store._q("ultra_mtg", "SELECT id, owner, name, shown FROM card_art ORDER BY created_at, id")[1]]

    def art_path(self, art_id: str) -> str:
        return os.path.join(self.dir, "printings", f"{art_id}.jpg")

    def art(self, art_id: str) -> bytes:
        with open(self.art_path(art_id), "rb") as f:
            return f.read()

    def add_art(self, user: str, name: str, picture: bytes, shown: str = "") -> str:
        if sum(a["owner"] == user for a in self.arts()) >= self.max_per_user:
            raise CardError(f"You already have {self.max_per_user} pictures for cards, the most one player can save.")
        art_id = secrets.token_hex(6)
        os.makedirs(os.path.dirname(self.art_path(art_id)), mode=0o750, exist_ok=True)
        with open(self.art_path(art_id), "wb") as f:
            f.write(picture)
        self.store._q("ultra_mtg", "INSERT INTO card_art (id, owner, name, shown) VALUES (%s,%s,%s,%s)", (art_id, user, name, shown))
        return art_id

    def _art_xml(self) -> tuple:
        """Cockatrice adds a printing of a card it already has to that card. Lowest priority: only for who picks it."""
        body = "".join(
            f"<card><name>{escape(a['name'])}</name><text></text><set uuid=\"{ART_PREFIX}{a['id']}\" num=\"{a['id']}\""
            f" picURL={quoteattr(self.base.replace('/pics/', '/art/') + a['id'] + '.jpg')}>{ART_SET}</set></card>\n" for a in self.arts())
        return (f"<set><name>{ART_SET}</name><longname>Players' own pictures</longname><settype>Custom</settype>"
                "<priority>100</priority></set>\n" if body else ""), body

    def set_hidden(self, card_id, hidden: bool):
        self.store._q("ultra_mtg", "UPDATE custom_cards SET hidden=%s WHERE id=%s", (int(hidden), card_id))

    def delete(self, card):
        self.store._q("ultra_mtg", "DELETE FROM custom_cards WHERE id=%s", (card["id"],))
        try:
            os.remove(self.image_path(card))
        except FileNotFoundError:
            pass

    def import_zip(self, user: str, data: bytes, set_code: str = "") -> tuple:
        """A set as a zip: one Cockatrice XML (v3 or v4) and an image per card named after it, the layout Magic
        Set Editor's Cockatrice export makes. Returns (cards added, [why each other one was not])."""
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
            infos = [i for i in z.infolist() if not i.is_dir()]
            if len(infos) > MAX_ZIP_ENTRIES:
                raise CardError("Too many files in the zip.")
            xmls = [i for i in infos if i.filename.lower().endswith(".xml")]
            if len(xmls) != 1:
                raise CardError("The zip needs exactly one .xml file.")

            def read(info, limit):
                with z.open(info) as f:  # reads at most limit+1 bytes, whatever the header claims
                    return f.read(limit + 1)
            text = read(xmls[0], MAX_XML)
            # No DTD: nothing here needs one, and entity tricks do.
            if len(text) > MAX_XML or b"<!DOCTYPE" in text or b"<!ENTITY" in text or b"\0" in text:
                raise CardError("The XML file is too large or not plain card XML.")
            root = ET.fromstring(text)
            images = {os.path.basename(i.filename).rsplit(".", 1)[0].removesuffix(".full").lower(): i
                      for i in infos if i.filename.lower().endswith((".png", ".jpg", ".jpeg"))}
            added, errors = 0, []
            for el in root.iter("card"):
                def get(tag):
                    v = el.findtext(tag)
                    return el.findtext("prop/" + tag, "") if v is None else v
                name = _clean(get("name"))
                try:
                    if name.lower() not in images:
                        raise CardError("no image named after it.")
                    self.create_card(user, {"name": name, "text": get("text"), "mana_cost": get("manacost"),
                                            "type_line": get("type"), "pt": get("pt"),
                                            "set_code": set_code or get("set")},
                                     read(images[name.lower()], MAX_IMAGE))
                    added += 1
                except CardError as ex:
                    errors.append(f"{name or '(no name)'}: {ex}")
        except (zipfile.BadZipFile, ET.ParseError, RuntimeError, NotImplementedError, EOFError) as ex:
            raise CardError("Could not read that zip.") from ex
        return added, errors

    # ── feed ────────────────────────────────────────────────────────────────

    def _xml_parts(self) -> tuple:
        cards, names = self.list_cards(), self.set_names()
        sets = "".join(f"<set><name>{s}</name><longname>{escape(names.get(s) or 'Custom: ' + s)}</longname><settype>Custom</settype></set>\n"
                       for s in sorted({c["set_code"] for c in cards}))
        body = ""
        for c in cards:
            main = next((t for t in TYPES if t in c["type_line"].split("\u2014")[0].split()), "")
            row = 0 if main == "Land" else 3 if main in ("Instant", "Sorcery") else 2 if main == "Creature" else 1
            cost = c["mana_cost"]
            colors = "".join(x for x in "WUBRG" if x in cost)
            cmc = mana_value(cost)
            props = "".join(f"<{k}>{escape(str(v))}</{k}>" for k, v in
                            (("type", c["type_line"]), ("maintype", main), ("manacost", cost), ("cmc", cmc),
                             ("colors", colors), ("pt", c["pt"])) if v != "")
            # Cockatrice keeps pictures by URL, so an edited card needs a new one.
            rev = f"?v={c['updated_at']}" if c["updated_at"] else ""
            url = quoteattr(self.base + f"{c['id']}.{c['ext']}{rev}")
            body += (f"<card><name>{escape(c['name'])}</name><text>{escape(c['text'])}</text><prop>{props}</prop>"
                     f"<set picURL={url}>{c['set_code']}</set><tablerow>{row}</tablerow></card>\n")
        return sets, body

    def cards_xml(self) -> str:
        sets, body = self._xml_parts()
        return ('<?xml version="1.0" encoding="UTF-8"?>\n<cockatrice_carddatabase version="4">\n'
                f"<sets>\n{sets}</sets>\n<cards>\n{body}</cards>\n</cockatrice_carddatabase>\n")

    def merged_tokens(self, tokens: str) -> str:
        sets, body = (a + b for a, b in zip(self._xml_parts(), self._art_xml()))
        start, end = tokens.find("<cards>"), tokens.rfind("</cards>")
        if not body or start < 0 or end < start:
            return tokens
        return f"{tokens[:start]}<sets>\n{sets}</sets>\n{tokens[start:end]}{body}{tokens[end:]}"

    def serve_feed(self, h, name: str) -> bool:
        """Answer the /feed/ requests custom cards change; False leaves the request to the plain feed."""
        if not self.dir:
            return False
        try:
            if name == "tokens.xml":
                with open(os.path.join(self.feed_dir, name), encoding="utf-8") as f:
                    tokens = f.read()
                _bytes(h, self.merged_tokens(tokens).encode(), "application/xml", "no-cache")
                return True
            if name == "custom/cards.xml":
                _bytes(h, self.cards_xml().encode(), "application/xml", "no-cache")
                return True
            m = re.fullmatch(r"custom/pics/([0-9a-f]{16})\.(png|jpg)", name)
            card = self.get_card(m.group(1)) if m else None
            if art := re.fullmatch(r"custom/art/([0-9a-f]{12})\.jpg", name):
                _bytes(h, self.art(art[1]), "image/jpeg", "public, max-age=604800")
                return True
            if card and card["ext"] == m.group(2) and not card["hidden"]:
                with open(self.image_path(card), "rb") as f:
                    _bytes(h, f.read(), CTYPES[card["ext"]], "public, max-age=3600")
                return True
        except Exception as ex:  # noqa: BLE001 - the token list still has to reach players if this breaks
            print(f"portal: custom feed {name}: {ex!r}", file=sys.stderr, flush=True)
        if name.startswith("custom/"):
            _bytes(h, b"not found\n", "text/plain", "no-store", 404)
            return True
        return False

    # ── pages ───────────────────────────────────────────────────────────────

    def page(self, who: str, is_admin: bool) -> str:
        e, tiles = html.escape, ""
        for c in self.list_cards(include_hidden=True):
            mine = c["owner"] == who
            if c["hidden"] and not (mine or is_admin):
                continue

            def btn(action, label, ask=""):
                ask = f" data-confirm='{ask}'" if ask else ""
                return (f"<form method=post action=/custom><input type=hidden name=action value={action}>"
                        f"<input type=hidden name=id value={c['id']}><button class=plain{ask}>{label}</button></form>")
            img = ("<div class=noimg>Hidden</div>" if c["hidden"] else
                   f"<img class=pic src='/feed/custom/pics/{c['id']}.{c['ext']}' loading=lazy alt=''>")
            actions = (btn("delete", "Delete", "Delete this card for everyone?") if mine or is_admin else "") + \
                (btn("unhide", "Unhide") if c["hidden"] else btn("hide", "Hide")) * is_admin
            tiles += (f"<li>{img}<h3>{e(c['name'])} {e(c['mana_cost'])}</h3><p>{e(c['type_line'])} {e(c['pt'])}<br>"
                      f"{e(c['text'])}<br>{e(c['set_code'])}, by {e(c['owner'])}</p><div class=actions>{actions}</div></li>")
        inputs = "".join(f"<label>{label}<input type=text name={k} maxlength={LIMITS.get(k, 5)}{req}></label>"
                         for k, label, req in (("name", "Name", " required"), ("mana_cost", "Mana cost, like 2WW", ""),
                                               ("type_line", "Type, like Creature — Elf", ""),
                                               ("pt", "Power/toughness, like 2/3", ""),
                                               ("set_code", f"Set code (empty: {DEFAULT_SET})", "")))
        file_form = "method=post action=/custom enctype=multipart/form-data"
        gallery = (f"<div data-filter='.pics li' data-placeholder='Find a card'></div><ul class='tiles pics'>{tiles}</ul>"
                   if tiles else "<p class=muted>No custom cards yet. Yours can be the first.</p>")
        return ("<h1>Custom cards</h1><p class=lead>Upload your own cards and sets; everyone at the table gets them. "
                "Or <a href=/card-maker>let the card maker draw one</a>.</p>"
                f"<div class=work><section class=card><h2>Add a card</h2><form {file_form} data-card>"
                "<input type=hidden name=action value=add>"
                f"<label>Card image (PNG or JPEG, up to {MAX_IMAGE >> 20} MiB)"
                f"<input type=file name=image accept='image/png,image/jpeg' data-max={MAX_IMAGE} required></label>{inputs}"
                "<label>Rules text<textarea name=text rows=4 maxlength=2000></textarea></label>"
                "<button>Upload card</button></form>"
                f"<details><summary>Add a whole set from a zip</summary><form {file_form}><input type=hidden name=action value=zip>"
                f"<label>A zip with one Cockatrice .xml and an image per card, named like the card (up to {MAX_UPLOAD >> 20} MiB)"
                f"<input type=file name=zip accept=.zip data-max={MAX_UPLOAD - 4096} required></label>"
                "<label>Set code (empty: the XML's)<input type=text name=set_code maxlength=5></label>"
                "<button>Upload set</button></form></details></section>"
                "<aside class='card sticky' id=card-preview aria-label='Card preview'><noscript><p>Your card shows up in the "
                "list below after the upload.</p></noscript></aside></div>"
                f"<section class='card gap'><h2>The shared cards</h2>{gallery}</section>"
                "<section class='card gap'><h2>Get them in desktop Cockatrice</h2><p>Once: in the card "
                "update, set the <i>token</i> Download URL to this. Webatrice loads them by itself.</p>"
                f"<div class=copy data-copy><code>{e(self.base.replace('custom/pics/', 'tokens.xml'))}</code></div></section>")

    def post(self, who: str, is_admin: bool, form: dict) -> tuple:
        action = form.get("action", "")
        try:
            if action == "add":
                card = self.create_card(who, form, form.get("image") or b"")
                return "ok", f"{card['name']} added."
            if action == "zip":
                added, errors = self.import_zip(who, form.get("zip") or b"", form.get("set_code", ""))
                more = f" Not added: {' '.join(errors[:10])}" if errors else ""
                return ("ok" if added else "err"), f"{added} cards added.{more}"
            card = self.get_card(form.get("id", ""))
            if not card:
                return "err", "No such card."
            if action == "delete" and (is_admin or card["owner"] == who):
                self.delete(card)
                return "ok", f"{card['name']} deleted."
            if action in ("hide", "unhide") and is_admin:
                self.set_hidden(card["id"], action == "hide")
                return "ok", f"{card['name']}: {action} done."
            return "err", "Not allowed."
        except CardError as ex:
            return "err", str(ex)


def parse_form(ctype: str, body: bytes) -> dict:
    """A posted form, urlencoded or multipart. File fields come back as bytes, the rest as text."""
    if not ctype.startswith("multipart/form-data"):
        return {k: v[0] for k, v in urllib.parse.parse_qs(body.decode("utf-8", "replace")).items()}
    msg = email.parser.BytesParser(policy=email.policy.HTTP).parsebytes(
        b"Content-Type: " + ctype.encode("latin-1") + b"\r\n\r\n" + body)
    form = {}
    for part in msg.iter_parts():
        name = part.get_param("name", header="content-disposition")
        data = part.get_payload(decode=True)
        if name and data is not None:
            form[name] = data if part.get_filename() is not None else data.decode("utf-8", "replace")
    return form


def _bytes(h, body: bytes, ctype: str, cache: str, code: int = 200):
    h.send_response(code)
    h.send_header("Content-Type", ctype)
    h.send_header("Content-Length", str(len(body)))
    h.send_header("Cache-Control", cache)
    h.send_header("X-Content-Type-Options", "nosniff")
    h.end_headers()
    h.wfile.write(body)
