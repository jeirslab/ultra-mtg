"""ultra-mtg portal: the one page a player lands on after signing in with Authentik.

Caddy puts the whole portal behind Authentik forward-auth and passes who the player is in
X-Authentik-* headers; the host firewall lets only Caddy reach this port, so the headers are trusted.

  /         the app (static/app), a hash-routed page over the JSON API below; /app/* is its files.
  /api/*    that API (api.py): the player, their decks, settings, Cockatrice account and picture.
  /settings, /account/*, /moxfield/sync  the old hub's form posts; a GET goes to the app's settings.
  /admin    for members of the admin groups: every Cockatrice account, set password, admin, ban, delete.
  /web/     Webatrice (Cockatrice in the browser); /web/session.json hands it the server and the player's login.
  /web/deck-import?url=  a Moxfield or Archidekt deck link as {name, text} for Webatrice's importer.
  /custom   players' own cards and sets (custom_cards.py).
  /proxies  proxy printing (proxies.py): a PDF or MPC Autofill order from a deck.
  /card-maker  describe a card, an AI writes and draws it (card_maker.py).
  /mockup/  the design mockup the app was built from, frozen, sample data only.
  /forge/   start the group's Forge table and go there (forge.py).
  /ai/      copy the player's Cockatrice decks into the AI table (ai.py) and go there.
  /feed/*   the card feed (feed.py writes it), served without sign-in because Oracle cannot sign in.
  /sync     Authentik's account changes (sync.py), with a shared secret instead of forward-auth.
  /plugin/* the Claude Code plugin's sign-in and AI seat (plugin.py), with an Authentik bearer token instead.

The Authentik username is the key every app links a player's data to (table `accounts` here;
Moxfield, Forge and the rest add their own columns or tables keyed the same way).

Cockatrice passwords use servatrice's own scheme: a 16-character alphanumeric salt, then 1000 rounds
of sha512 over utf8(salt + password), stored as salt + base64(digest).
"""
import base64
import email.utils
import hashlib
import html
import http.server
import json
import mimetypes
import os
import re
import secrets
import socketserver
import string
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))  # python -I leaves the script's folder out
import ai  # noqa: E402
import api  # noqa: E402
import card_chat  # noqa: E402
import card_maker  # noqa: E402
import custom_cards  # noqa: E402
import forge  # noqa: E402
import friends  # noqa: E402
import proxies  # noqa: E402

ALNUM = string.digits + string.ascii_uppercase + string.ascii_lowercase
MIN_NAME, MAX_NAME, MIN_PW = 3, 35, 8
# Per-player settings the apps need, one row per setting in the hub's Settings card. Stored as key/value per
# Authentik user (table `settings`), so a new app adds a row here and needs no migration.
#   key, label, the app that reads it, allowed pattern, help text, link template for a saved value ({v})
USERNAME = {"moxfield": r"[A-Za-z0-9_.-]{1,40}", "archidekt": r"[A-Za-z0-9_.@+ -]{1,40}"}
SETTINGS = [
    ("moxfield_user", "Moxfield username", "Deck sync", USERNAME["moxfield"],
     "The decks on your public Moxfield profile are the ones the sync brings in.", "https://moxfield.com/users/{v}"),
    ("archidekt_user", "Archidekt username", "Deck sync", USERNAME["archidekt"],
     "The decks on your public Archidekt profile are the ones the sync brings in.", "https://archidekt.com/u/{v}"),
]
FEED_FILES = {"AllPrintings.json.xz": "application/x-xz", "tokens.xml": "application/xml", "meta.json": "application/json"}


# ── servatrice's password scheme ────────────────────────────────────────────

def gen_salt(n: int = 16) -> str:
    return "".join(secrets.choice(ALNUM) for _ in range(n))


def compute_hash(password: str, salt: str) -> str:
    h = (salt + password).encode("utf-8")
    for _ in range(1000):
        h = hashlib.sha512(h).digest()
    return salt + base64.b64encode(h).decode("ascii")


def check_password(password: str, stored: str) -> bool:
    return bool(stored) and secrets.compare_digest(compute_hash(password, stored[:16]), stored)


def valid_name(u: str) -> bool:
    # Mirrors servatrice.ini [users] (module.nix): length, letters, digits and _ . -, no punctuation first.
    return MIN_NAME <= len(u) <= MAX_NAME and u[0].isalnum() and all(c.isalnum() or c in "_.-" for c in u)


def groups_of(header: str) -> set:
    # Authentik's proxy outpost joins group names with "|".
    return {g for g in header.split("|") if g}


# ── deck links ──────────────────────────────────────────────────────────────
# The browser cannot call the deck sites (CORS), so the portal does. The sites and endpoints are the ones
# Cockatrice's "load deck from website" uses. Only the deck id is taken from the player's link; the URL fetched
# is built here, so no link can point the portal anywhere else.

DECK_SITES = {
    "moxfield.com": (r"/decks/([A-Za-z0-9_-]+)/?", "https://api.moxfield.com/v2/decks/all/{}"),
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
        fmt = ARCHIDEKT_FORMATS.get(deck.get("deckFormat")) if site == "archidekt.com" else deck.get("format")
        return {"name": str(deck.get("name") or "")[:80], "text": deck_text(site, deck), "format": str(fmt or ""),
                "updated": str(deck.get("lastUpdatedAtUtc") or deck.get("updatedAt") or "")[:40]}
    except urllib.error.HTTPError as ex:
        print(f"portal: deck import: {url}: HTTP {ex.code}", file=sys.stderr, flush=True)
        why = "no public deck at that link" if ex.code in (403, 404) else f"it answered {ex.code}"
        raise ValueError(f"{site}: {why}.") from ex
    except (OSError, KeyError, TypeError, AttributeError, json.JSONDecodeError) as ex:
        print(f"portal: deck import: {url}: {ex!r}", file=sys.stderr, flush=True)
        raise ValueError(f"Could not read that deck from {site}.") from ex


# ── storage ─────────────────────────────────────────────────────────────────

class Store:
    """MariaDB over the local socket, as this service's own user (unix_socket auth)."""

    def __init__(self, socket_path: str, user: str):
        import pymysql  # imported here so the tests run without it
        self._connect = lambda db: pymysql.connect(unix_socket=socket_path, user=user, database=db, autocommit=True)

    def _q(self, db, sql, args=()):
        conn = self._connect(db)
        try:
            with conn.cursor() as cur:
                n = cur.execute(sql, args)
                return n, cur.fetchall()
        finally:
            conn.close()

    def migrate(self):
        self._q("ultra_mtg",
                "CREATE TABLE IF NOT EXISTS accounts ("
                " authentik_user VARCHAR(150) PRIMARY KEY,"
                " cockatrice_name VARCHAR(35) NOT NULL UNIQUE,"
                " linked_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP)")
        self._q("ultra_mtg",
                "CREATE TABLE IF NOT EXISTS settings ("
                " authentik_user VARCHAR(150) NOT NULL, k VARCHAR(64) NOT NULL, v VARCHAR(255) NOT NULL,"
                " updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,"
                " PRIMARY KEY (authentik_user, k))")
        import moxfield
        moxfield.migrate(self)

        custom_cards.migrate(self)
        proxies.migrate(self)
        import plugin  # imported late, as moxfield: it imports this module
        plugin.migrate(self)
        friends.migrate(self)
        import sync
        sync.migrate(self)
        import bots
        bots.migrate(self)
        import bans
        bans.migrate(self)

    def see_admin(self, who, is_admin):
        self._q("ultra_mtg", "REPLACE INTO seen_admins (authentik_user) VALUES (%s)" if is_admin
                else "DELETE FROM seen_admins WHERE authentik_user=%s", (who,))

    def is_seen_admin(self, who):
        return bool(self._q("ultra_mtg", "SELECT 1 FROM seen_admins WHERE authentik_user=%s", (who,))[1])

    # A ban runs while minutes is 0 (permanent) or time_from + minutes is ahead; servatrice reads the same.
    BANS = ("SELECT user_name, visible_reason, reason, UNIX_TIMESTAMP(time_from), minutes FROM cockatrice_bans"
            " WHERE (minutes=0 OR time_from + INTERVAL minutes MINUTE > NOW())")

    def _bans(self, more="", args=()):
        return [{"name": n, "reason": why, "by": by, "since": int(since),
                 "until": int(since) + minutes * 60 if minutes else None}
                for n, why, by, since, minutes in self._q("servatrice", self.BANS + more, args)[1]]

    def bans(self):
        return self._bans(" AND user_name<>'' ORDER BY time_from DESC LIMIT 500")

    def ban_of(self, name):
        return next(iter(self._bans(" AND user_name=%s ORDER BY time_from DESC LIMIT 1", (name,))), None)

    def lift_ban(self, name):
        self._q("servatrice", "DELETE FROM cockatrice_bans WHERE user_name=%s", (name,))

    def settings_of(self, who):
        return dict(self._q("ultra_mtg", "SELECT k, v FROM settings WHERE authentik_user=%s", (who,))[1])

    def set_setting(self, who, k, v):
        if v:
            self._q("ultra_mtg", "INSERT INTO settings (authentik_user, k, v) VALUES (%s,%s,%s)"
                    " ON DUPLICATE KEY UPDATE v=VALUES(v)", (who, k, v))
        else:
            self._q("ultra_mtg", "DELETE FROM settings WHERE authentik_user=%s AND k=%s", (who, k))

    def link_of(self, who):
        _, rows = self._q("ultra_mtg", "SELECT authentik_user, cockatrice_name FROM accounts WHERE authentik_user=%s", (who,))
        # The column ignores case, Authentik does not: "Bob" must not get bob's account.
        return rows[0][1] if rows and rows[0][0] == who else None

    def sync_state(self, who):
        _, rows = self._q("ultra_mtg", "SELECT pending_hash, disabled FROM sync_state WHERE authentik_user=%s", (who,))
        return (rows[0][0], bool(rows[0][1])) if rows else (None, False)

    def set_sync_state(self, who, pending, disabled):
        if pending or disabled:
            self._q("ultra_mtg", "REPLACE INTO sync_state (authentik_user, pending_hash, disabled) VALUES (%s,%s,%s)",
                    (who, pending, int(disabled)))
        else:
            self._q("ultra_mtg", "DELETE FROM sync_state WHERE authentik_user=%s", (who,))

    def owner_of(self, name):
        _, rows = self._q("ultra_mtg", "SELECT authentik_user FROM accounts WHERE cockatrice_name=%s", (name,))
        return rows[0][0] if rows else None

    def link(self, who, name):
        self._q("ultra_mtg", "INSERT INTO accounts (authentik_user, cockatrice_name) VALUES (%s,%s)", (who, name))

    def unlink_name(self, name):
        self._q("ultra_mtg", "DELETE FROM accounts WHERE cockatrice_name=%s", (name,))

    def user_hash(self, name):
        _, rows = self._q("servatrice", "SELECT password_sha512 FROM cockatrice_users WHERE name=%s", (name,))
        return rows[0][0] if rows else None

    def create_user(self, name, pwhash, email):
        self._q("servatrice",
                "INSERT INTO cockatrice_users "
                "(admin, name, realname, password_sha512, email, country, avatar_bmp, registrationDate, active,"
                " clientid, adminnotes, privlevel, privlevelStartDate, privlevelEndDate) "
                "VALUES (0,%s,'',%s,%s,'','',NOW(),1,'','','NONE',NOW(),NOW())",
                (name, pwhash, email))

    def set_hash(self, name, pwhash):
        return self._q("servatrice", "UPDATE cockatrice_users SET password_sha512=%s WHERE name=%s", (pwhash, name))[0]

    def set_flag(self, name, column, value):
        assert column in ("admin", "active")
        return self._q("servatrice", f"UPDATE cockatrice_users SET {column}=%s WHERE name=%s", (value, name))[0]

    def delete_user(self, name):
        self.unlink_name(name)
        return self._q("servatrice", "DELETE FROM cockatrice_users WHERE name=%s", (name,))[0]

    def decks(self, who):
        """(file id, name, uploaded, .cod text, the profile it is synced from or None) of the player's decks on the server."""
        name = self.link_of(who)
        if not name:
            return []
        return self._q("servatrice",
                       "SELECT f.id, f.name, f.upload_time, f.content, m.source"
                       " FROM cockatrice_decklist_files f JOIN cockatrice_users u ON u.id=f.id_user"
                       " LEFT JOIN ultra_mtg.moxfield_decks m ON m.file_id=f.id AND m.authentik_user=%s"
                       " WHERE u.name=%s ORDER BY f.name LIMIT 500", (who, name))[1]

    def all_decks(self):
        """(file id, owner's Cockatrice name, deck name) of every deck on the server."""
        return self._q("servatrice",
                       "SELECT f.id, u.name, f.name FROM cockatrice_decklist_files f"
                       " JOIN cockatrice_users u ON u.id=f.id_user ORDER BY u.name, f.name LIMIT 2000")[1]

    def player_decks(self):
        """(owner's Cockatrice name, deck name, .cod text) of every deck of a player with a portal account."""
        return self._q("servatrice",
                       "SELECT u.name, f.name, f.content FROM cockatrice_decklist_files f"
                       " JOIN cockatrice_users u ON u.id=f.id_user JOIN ultra_mtg.accounts a ON a.cockatrice_name=u.name"
                       " ORDER BY u.name, f.id LIMIT 2000")[1]

    def copy_deck(self, deck_id, to):
        """Copy a deck into the root of `to`'s deck storage; the name it has there, or None. The source is only read."""
        _, rows = self._q("servatrice", "SELECT u.name, f.name, f.content FROM cockatrice_decklist_files f"
                          " JOIN cockatrice_users u ON u.id=f.id_user WHERE f.id=%s", (deck_id,))
        _, uid = self._q("servatrice", "SELECT id FROM cockatrice_users WHERE name=%s", (to,))
        if not rows or not uid:
            return None
        owner, name, content = rows[0]
        if owner.lower() == to.lower():
            return name
        suffix = f" ({owner})"
        name = name[:50 - len(suffix)] + suffix  # cockatrice_decklist_files.name is VARCHAR(50)
        _, old = self._q("servatrice", "SELECT id FROM cockatrice_decklist_files WHERE id_user=%s AND id_folder=0"
                         " AND name=%s LIMIT 1", (uid[0][0], name))
        if old:
            self._q("servatrice", "UPDATE cockatrice_decklist_files SET upload_time=NOW(), content=%s WHERE id=%s",
                    (content, old[0][0]))
        else:
            self._q("servatrice", "INSERT INTO cockatrice_decklist_files (id_folder, id_user, name, upload_time, content)"
                    " VALUES (0,%s,%s,NOW(),%s)", (uid[0][0], name, content))
        return name

    def set_order(self, bot, game, deck):
        self._q("ultra_mtg", "REPLACE INTO bot_orders (bot, game, deck) VALUES (%s,%s,%s)", (bot, game, deck))

    def orders(self):
        return {b: {"game": g, "deck": d} for b, g, d in self._q("ultra_mtg", "SELECT bot, game, deck FROM bot_orders")[1]}

    def take_order(self, bot):
        order = self.orders().get(bot)
        if order:
            self._q("ultra_mtg", "DELETE FROM bot_orders WHERE bot=%s", (bot,))
        return order

    def users(self):
        _, rows = self._q("servatrice",
                          "SELECT name, admin, active, registrationDate FROM cockatrice_users ORDER BY admin DESC, name")
        _, links = self._q("ultra_mtg", "SELECT cockatrice_name, authentik_user FROM accounts")
        owners = dict(links)
        return [(n, a, act, reg, owners.get(n)) for n, a, act, reg in rows]


# ── pages ───────────────────────────────────────────────────────────────────

# The one look: static/ beside this file, served to signed-in players under /static/.
STATIC_DIR = os.path.join(os.path.dirname(os.path.realpath(__file__)), "static")
STATIC = {"portal.css": "text/css; charset=utf-8", "portal.js": "text/javascript; charset=utf-8",
          "font.css": "text/css; charset=utf-8", "OFL.txt": "text/plain; charset=utf-8"}
FOLDER_TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                ".svg": "image/svg+xml", ".webp": "image/webp", ".woff2": "font/woff2", ".txt": "text/plain; charset=utf-8"}
NAV = [("/", "Home", ""), ("/#/play", "Play", ""), ("/#/decks", "Decks", ""), ("/custom", "Custom cards", "Custom cards"),
       ("/proxies", "Proxies", "Proxy printing"), ("/card-maker", "Card maker", "AI card maker"), ("/#/help", "Help", "")]
# Browsers that opened Webatrice while card art picks existed have a service worker registered; this retires it.
RETIRED_SW = b"addEventListener('install', () => skipWaiting()); addEventListener('activate', () => registration.unregister());\n"


def _asset(name: str) -> str:
    """The file's URL, changing with its content so browsers may keep it."""
    with open(os.path.join(STATIC_DIR, name), "rb") as f:
        return f"/static/{name}?v={hashlib.sha256(f.read()).hexdigest()[:10]}"


def page(title: str, body: str) -> str:
    current = next((href for href, _, t in NAV if t and t == title), "")
    nav = "".join(f"<a href={href}{' aria-current=page' if href == current else ''}>{label}</a>" for href, label, _ in NAV)
    # same-origin: other sites learn nothing from the Referer, and our own POSTs keep a real Origin.
    return ("<!doctype html><html lang=en><head><meta charset=utf-8>"
            "<meta name=viewport content='width=device-width,initial-scale=1'><meta name=referrer content=same-origin>"
            f"<title>{html.escape(title)}</title><link rel=icon href=/app/mark.svg>"
            f"<link rel=stylesheet href='{_asset('font.css')}'><link rel=stylesheet href='{_asset('portal.css')}'>"
            f"<script src='{_asset('portal.js')}' defer></script></head><body><a class=skip href=#main>Skip to content</a>"
            f"<header class=top><div><a class=brand href=/>ultra-mtg</a><nav aria-label=Main>{nav}</nav></div></header>"
            f"<main id=main>{body}</main></body></html>")


def note(kind: str, text: str) -> str:
    return f"<div class='msg {kind}' id=say role=status>{html.escape(text)}</div>" if text else ""


def banned_page(ban: dict) -> str:
    until = (time.strftime("until %Y-%m-%d %H:%M UTC", time.gmtime(ban["until"])) if ban["until"] else "permanently")
    return page("Banned", f"<h1>You are banned</h1><p class=lead>You are banned {until}.</p>"
                          f"<p>Reason: {html.escape(ban['reason'])}</p>")


class Portal:
    moxfield = None  # moxfield.Hub, set in main()

    def __init__(self, store, cfg: dict):
        self.store, self.cfg = store, cfg
        self.forge_runs = {}  # player -> the Forge table they opened last (forge.py)
        self.admin_groups = set(cfg.get("adminGroups", []))
        self.custom = custom_cards.CustomCards(store, cfg)
        self.maker = card_maker.CardMaker(self.custom, cfg)
        self.chat = card_chat.CardChat(cfg)

    lookup = staticmethod(proxies.collection)  # Scryfall's cards for the deck page
    deck_link = staticmethod(fetch_deck)  # a Moxfield or Archidekt link, for the proxy sheets
    fetch_picture = staticmethod(proxies.fetch)  # a card picture, for proxy orders

    def suggested_name(self, who: str) -> str:
        return who if valid_name(who) else ""

    def web_session(self, who: str) -> dict:
        """What the Webatrice build reads at start: this server, and the player's login if they have an account.
        hashedPassword is the stored salted hash, which servatrice accepts as a login (Webatrice's own
        "remember password" keeps the same value). Only ever sent to its owner, behind Authentik."""
        c, name = self.cfg, self.store.link_of(who)
        s = {"name": c["title"], "host": c["playHost"], "port": "443"}
        h = self.store.user_hash(name) if name else None
        if h:
            s.update(userName=name, hashedPassword=h)
        return s

    def settings_post(self, who: str, form: dict) -> tuple:
        for k, label, _app, pattern, *_ in SETTINGS:
            v = form.get(k, "").strip()
            if v and not re.fullmatch(pattern, v):
                return "err", f"{label}: that doesn't look right."
        for k, *_ in SETTINGS:
            self.store.set_setting(who, k, form.get(k, "").strip())
        return "ok", "Settings saved."

    def feed_status(self) -> str:
        try:
            with open(os.path.join(self.cfg.get("feedDir", ""), "meta.json"), encoding="utf-8") as f:
                m = json.load(f)
            return f"MTGJSON {m['version']}, updated {time.strftime('%Y-%m-%d', time.gmtime(m['updated']))}."
        except (OSError, ValueError, KeyError):
            return "Not downloaded yet; it refreshes daily."

    def account_post(self, path: str, who: str, email: str, form: dict) -> tuple:
        name = form.get("name", "").strip()
        pw, confirm = form.get("password", ""), form.get("confirm", "")
        linked = self.store.link_of(who)
        if self.cfg.get("accountUrl") and path in ("/account/create", "/account/password"):
            return "err", "Your Cockatrice password is your sign-in password: change it in your account settings."
        if path == "/account/create":
            if linked:
                return "err", f"You already have the account {linked}."
            if not valid_name(name):
                return "err", f"The name must be {MIN_NAME}-{MAX_NAME} letters, digits or _ . -, starting with a letter or digit."
            if len(pw) < MIN_PW or pw != confirm:
                return "err", f"The passwords must match and be at least {MIN_PW} characters."
            if self.store.user_hash(name) is not None:
                return "err", f"The name {name} is taken. If it's yours, link it instead."
            self.store.create_user(name, compute_hash(pw, gen_salt()), email)
            self.store.link(who, name)
            return "ok", f"Account {name} created. Log in from Cockatrice."
        if path == "/account/link":
            if linked:
                return "err", f"You already have the account {linked}."
            import plugin
            if self.store.owner_of(name) or plugin.is_seat(self.store, name):
                return "err", f"{name} is already linked to someone."
            if not check_password(pw, self.store.user_hash(name) or ""):
                return "err", "That name and password don't match an account here."
            self.store.link(who, name)
            return "ok", f"Linked {name} to your sign-in."
        if path == "/account/password":
            if not linked:
                return "err", "You don't have a Cockatrice account yet."
            if len(pw) < MIN_PW or pw != confirm:
                return "err", f"The passwords must match and be at least {MIN_PW} characters."
            self.store.set_hash(linked, compute_hash(pw, gen_salt()))
            return "ok", "Password changed. Use it next time you log in to Cockatrice."
        return "err", "Unknown action."

    # ---- admin
    def admin(self, who: str, msg: str = "") -> str:
        e = html.escape
        rows = ""
        for name, adm, active, reg, owner in self.store.users():
            n = e(name)

            def btn(action, label, ask=""):
                ask = f' data-confirm="{ask} {n}?"' if ask else ""
                return (f"<form class=inline method=post action=/admin><input type=hidden name=action value={action}>"
                        f"<input type=hidden name=name value='{n}'><button class=plain{ask}>{label}</button></form> ")
            tags = ("<span class=tag>admin</span> " if adm else "") + ("" if active else "<span class='tag off'>disabled</span>")
            rows += (f"<tr><td>{n}</td><td>{e(owner or '')}</td><td>{tags}</td><td>{e(str(reg))}</td><td>"
                     + (btn("demote", "unadmin") if adm else btn("promote", "make admin"))
                     + (btn("unban", "enable") if not active else btn("ban", "disable", "Disable"))
                     + btn("delete", "delete", "Delete the account")
                     + f"<form class=inline method=post action=/admin><input type=hidden name=action value=setpw>"
                       f"<input type=hidden name=name value='{n}'><input type=password name=password placeholder='new password' aria-label='New password for {n}' "
                       f"autocomplete=new-password required> <button class=plain>set password</button></form></td></tr>")
        return page("Cockatrice admin",
                    f"<h1>Cockatrice accounts</h1><p class=lead>Signed in as {e(who)}. <a href='/#/bans'>Ban a player</a></p>{msg}"
                    "<section class='card wide'><div data-filter='.wide tr+tr' data-placeholder='Find a player'></div><table>"
                    "<tr><th>Cockatrice</th><th>Authentik</th><th>Flags</th><th>Registered</th><th>Actions</th></tr>"
                    f"{rows}</table></section>")

    def admin_post(self, form: dict) -> tuple:
        action, name = form.get("action", ""), form.get("name", "").strip()
        if action == "setpw":
            pw = form.get("password", "")
            owner = self.store.owner_of(name)
            if self.cfg.get("accountUrl") and owner and owner not in self.cfg.get("bots", []):
                return "err", f"{name} signs in with {owner}'s password: reset it in Authentik."
            if len(pw) < MIN_PW:
                return "err", f"Passwords are at least {MIN_PW} characters."
            n = self.store.set_hash(name, compute_hash(pw, gen_salt()))
            return ("ok", f"Password for {name} set.") if n else ("err", f"No account {name}.")
        flags = {"promote": ("admin", 1, "is now an admin"), "demote": ("admin", 0, "is no longer an admin"),
                 "ban": ("active", 0, "is disabled"), "unban": ("active", 1, "is enabled")}
        if action in flags:
            col, val, verb = flags[action]
            n = self.store.set_flag(name, col, val)
            return ("ok", f"{name} {verb}.") if n else ("err", f"No account {name}.")
        if action == "delete":
            n = self.store.delete_user(name)
            return ("ok", f"{name} deleted.") if n else ("err", f"No account {name}.")
        return "err", "Unknown action."


# ── HTTP ────────────────────────────────────────────────────────────────────

def make_handler(portal: Portal):
    class Handler(http.server.BaseHTTPRequestHandler):
        def _send(self, code: int, body: str = "", location: str = "") -> None:
            b = body.encode("utf-8")
            self.send_response(code)
            if location:
                self.send_header("Location", location)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(b)

        def _feed(self, name: str) -> None:
            if portal.custom.serve_feed(self, name):
                return None
            if name not in FEED_FILES:
                return self._send(404, page("Not found", "<p>No such feed file.</p>"))
            path = os.path.join(portal.cfg.get("feedDir", ""), name)
            if not self._file(path, FEED_FILES[name], "no-cache"):
                return self._send(503, page("Not ready", "<p>The card feed has not been downloaded yet.</p>"))

        def _folder(self, folder: str, rest: str) -> None:
            """A file under static/<folder>: the app, or the frozen design mockup."""
            root = os.path.realpath(os.path.join(STATIC_DIR, folder))
            rest = {"": "index.html", "logo": "logo.html"}.get(rest, rest)
            path = os.path.realpath(os.path.join(root, rest))
            ctype = FOLDER_TYPES.get(os.path.splitext(path)[1])
            if not ctype or not path.startswith(root + os.sep) or not self._file(path, ctype, "no-cache"):
                self._send(404, page("Not found", "<p><a href=/>Portal</a></p>"))

        def _bytes(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _web(self, rest: str) -> None:
            root = os.path.realpath(portal.cfg.get("webDir", "") or "/nonexistent")
            path = os.path.realpath(os.path.join(root, rest or "index.html"))
            if not path.startswith(root + os.sep) or not os.path.isfile(path):
                return self._send(404, page("Not found", "<p><a href=/web/>Webatrice</a></p>"))
            ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
            # Vite names assets by content hash, so they never change; everything else is checked each time.
            cache = "public, max-age=31536000, immutable" if rest.startswith("assets/") else "no-cache"
            self._file(path, ctype, cache)

        def _json(self, obj, code: int = 200) -> None:
            b = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(b)

        def _static(self, name: str) -> None:
            if name not in STATIC or not self._file(os.path.join(STATIC_DIR, name), STATIC[name],
                                                    "private, max-age=31536000, immutable"):
                self._send(404, page("Not found", "<p><a href=/>Portal</a></p>"))

        def _file(self, path: str, ctype: str, cache: str) -> bool:
            try:
                f = open(path, "rb")
            except OSError:
                return False
            with f:
                st = os.fstat(f.fileno())
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(st.st_size))
                self.send_header("Last-Modified", email.utils.formatdate(st.st_mtime, usegmt=True))
                self.send_header("Cache-Control", cache)
                self.end_headers()
                try:
                    while chunk := f.read(1 << 20):
                        self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    pass  # the client went away mid-download
            return True

        def _who(self):
            return (self.headers.get("X-Authentik-Username", ""), self.headers.get("X-Authentik-Name", ""),
                    self.headers.get("X-Authentik-Email", ""), groups_of(self.headers.get("X-Authentik-Groups", "")))

        def _route(self, method: str) -> None:
            path = urllib.parse.urlsplit(self.path).path
            post = method != "GET"
            if path == "/healthz":
                return self._send(200, "ok")
            if path.startswith("/feed/") and not post:
                return self._feed(path.removeprefix("/feed/"))
            if path.startswith("/plugin/"):
                # The Claude Code plugin: no forward-auth here, plugin.py checks its Authentik bearer token.
                import plugin
                return self._bytes(*plugin.handle(portal, method, path, self.headers.get("Authorization", "")))
            if path == "/sync" and method == "POST":
                import sync
                n = int(self.headers.get("Content-Length", 0) or 0)
                body = self.rfile.read(max(0, min(n, sync.MAX_BODY)))
                return self._bytes(*sync.handle(portal, self.headers.get("Authorization", ""), body))
            who, display, email, groups = self._who()
            if not who:
                return self._send(403, page("Forbidden", "<p>Sign in through the portal.</p>"))
            # Same-origin writes only; a cross-site form would carry the Authentik cookie otherwise.
            origin = self.headers.get("Origin")
            if post and ((origin and urllib.parse.urlsplit(origin).netloc != self.headers.get("Host", ""))
                         or self.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none")):
                return self._send(403, page("Forbidden", "<p>Cross-site request refused.</p>"))
            is_admin = bool(groups & portal.admin_groups)
            # A banned player gets one page, whatever they ask for. Admins stay in, so they can lift it.
            import bans
            if not is_admin and (ban := bans.of_player(portal, who)):
                if path.startswith("/api/"):
                    return self._json({"error": f"You are banned: {ban['reason']}"}, 403)
                if path.startswith("/static/") and not post:
                    return self._static(path.removeprefix("/static/"))
                return self._send(403, banned_page(ban))
            if path.startswith("/api/"):
                return self._bytes(*api.handle(self, portal, method, who, display, email, is_admin))
            if method not in ("GET", "POST"):
                return self._send(405, page("Not allowed", "<p><a href=/>Portal</a></p>"))
            form = {}
            if post and path == "/custom":
                n = int(self.headers.get("Content-Length", 0) or 0)
                if not 0 <= n <= custom_cards.MAX_UPLOAD:
                    return self._send(413, page("Too large", "<p>That upload is too large. <a href=/custom>Back</a></p>"))
                form = custom_cards.parse_form(self.headers.get("Content-Type", ""), self.rfile.read(n))
            elif post:
                n = int(self.headers.get("Content-Length", 0) or 0)
                form = {k: v[0] for k, v in urllib.parse.parse_qs(self.rfile.read(min(n, 65536)).decode("utf-8")).items()}
            try:
                if path in ("/admin", "/admin/"):
                    if not is_admin:
                        return self._send(403, page("Forbidden", "<p>Admins only.</p>"))
                    msg = note(*portal.admin_post(form)) if post else ""
                    return self._send(200, portal.admin(who, msg))
                if path.startswith("/static/") and not post:
                    return self._static(path.removeprefix("/static/"))
                if path == "/mockup" and not post:
                    return self._send(302, location="/mockup/")
                if path.startswith("/mockup/") and not post:
                    return self._folder("mockup", path.removeprefix("/mockup/"))
                if path.startswith("/app/") and not post:
                    return self._folder("app", path.removeprefix("/app/"))
                if path == "/" and not post:
                    return self._folder("app", "")
                if path == "/art" and not post:
                    return self._send(302, location="/")
                if path == "/web/art-sw.js" and not post:
                    return self._bytes(200, RETIRED_SW, "text/javascript")
                if path == "/proxies":
                    return proxies.route(self, portal.store, portal.custom, who, post, form, page, fetch_deck)
                if path == "/custom":
                    msg = note(*portal.custom.post(who, is_admin, form)) if post else ""
                    body = msg + portal.custom.page(who, is_admin)
                    return self._send(200, page("Custom cards", body))
                if path == "/card-maker":
                    msg = note(*portal.maker.post(who, form)) if post else ""
                    return self._send(200, page("AI card maker", msg + portal.maker.page(who)))
                if path == "/settings" or path == "/moxfield/sync" or path.startswith("/account/"):
                    if post and path == "/settings":
                        portal.settings_post(who, form)
                    elif post and path == "/moxfield/sync" and portal.moxfield:
                        portal.moxfield.post(who)
                    elif post:
                        portal.account_post(path, who, email, form)
                    return self._send(303 if post else 302, location="/#/settings")
                if path in ("/ai", "/ai/") and not post:
                    url, err = ai.open_table(portal, who)
                    if url:
                        return self._send(302, location=url)
                    return self._send(503, page("AI table", note("err", err) + "<p><a href=/#/play>Back</a></p>"))
                if path in ("/forge", "/forge/") and not post:
                    try:
                        to, body = forge.enter(portal, who, self.headers.get("Host", ""))
                        return self._send(302 if to else 200, body, to)
                    except api.ApiError as ex:
                        return self._send(ex.code, page("Forge", note("err", str(ex)) + f"<p><a href='https://{portal.cfg['host']}/#/play'>Back</a></p>"))
                if path == "/web/session.json" and not post:
                    return self._json(portal.web_session(who))
                if path == "/web/deck-import" and not post:
                    q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                    try:
                        return self._json(fetch_deck(q.get("url", [""])[0]))
                    except ValueError as ex:
                        return self._json({"error": str(ex)}, 400)
                if path in ("/web", "/web/") and not post:
                    return self._web("")
                if path.startswith("/web/") and not post:
                    return self._web(path.removeprefix("/web/"))
                return self._send(404, page("Not found", "<p><a href=/>Portal</a></p>"))
            except Exception as ex:  # noqa: BLE001 - one bad request must not kill the server
                print(f"portal: {path}: {ex!r}", file=sys.stderr, flush=True)
                return self._send(500, page("Error", "<p>Server error. Try again, or tell an admin.</p>"))

        def do_GET(self):  # noqa: N802
            self._route("GET")

        def do_POST(self):  # noqa: N802
            self._route("POST")

        def do_PUT(self):  # noqa: N802
            self._route("PUT")

        def do_DELETE(self):  # noqa: N802
            self._route("DELETE")

        def log_message(self, *_a):
            pass

    return Handler


def main() -> None:
    cfg = json.load(open(sys.argv[1], encoding="utf-8"))
    store = Store(cfg["dbSocket"], cfg["dbUser"])
    store.migrate()
    import bots
    import moxfield
    app = Portal(store, cfg)
    bots.provision(app)
    app.moxfield = moxfield.Hub(store)
    socketserver.ThreadingTCPServer.allow_reuse_address = True
    socketserver.ThreadingTCPServer.daemon_threads = True
    with socketserver.ThreadingTCPServer((cfg.get("listen", "0.0.0.0"), int(cfg["port"])), make_handler(app)) as srv:
        srv.serve_forever()


if __name__ == "__main__":
    # python -I leaves the script's directory off sys.path; the sibling modules are there.
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    main()
