"""ultra-mtg portal: the one page a player lands on after signing in with Authentik.

Caddy puts the whole portal behind Authentik forward-auth and passes who the player is in
X-Authentik-* headers; the host firewall lets only Caddy reach this port, so the headers are trusted.

  /         hub: a table of every app (live ones linked, planned ones with their ticket), then the player's
            Cockatrice account (create, link, change password) and the card feed.
  /settings POST: the player's per-app settings (SETTINGS below), e.g. the Moxfield username the sync reads.
  /moxfield/sync POST: bring the player's Moxfield decks into their Cockatrice deck storage (moxfield.py).
  /admin    for members of the admin groups: every Cockatrice account, set password, admin, ban, delete.
  /web/     Webatrice (Cockatrice in the browser); /web/session.json hands it the server and the player's login.
  /web/deck-import?url=  a Moxfield or Archidekt deck link as {name, text} for Webatrice's importer.
  /custom   players' own cards and sets (custom_cards.py).
  /proxies  proxy printing (proxies.py): a PDF or MPC Autofill order from a deck.
  /card-maker  describe a card, an AI writes and draws it (card_maker.py).
  /ai/      copy the player's Cockatrice decks into the AI table (ai.py) and go there.
  /feed/*   the card feed (feed.py writes it), served without sign-in because Oracle cannot sign in.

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
import art  # noqa: E402
import card_maker  # noqa: E402
import custom_cards  # noqa: E402
import proxies  # noqa: E402

ALNUM = string.digits + string.ascii_uppercase + string.ascii_lowercase
MIN_NAME, MAX_NAME, MIN_PW = 3, 35, 8
# Per-player settings the apps need, one row per setting in the hub's Settings card. Stored as key/value per
# Authentik user (table `settings`), so a new app adds a row here and needs no migration.
#   key, label, the app that reads it, allowed pattern, help text, link template for a saved value ({v})
SETTINGS = [
    ("moxfield_user", "Moxfield username", "Moxfield sync", r"[A-Za-z0-9_.-]{1,40}",
     "The decks on your public Moxfield profile are the ones the sync brings in.", "https://moxfield.com/users/{v}"),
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
        for e in deck.get("cards") or []:
            first = (e.get("categories") or [""])[0]
            if e.get("deletedAt") or (first in out and first != "Sideboard"):
                continue
            c = e["card"]
            oracle = c["oracleCard"]
            zone = first if first in ("Commander", "Sideboard") else "Deck"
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
        return {"name": str(deck.get("name") or "")[:80], "text": deck_text(site, deck)}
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

        art.migrate(self._q)
        custom_cards.migrate(self)

    def settings_of(self, who):
        return dict(self._q("ultra_mtg", "SELECT k, v FROM settings WHERE authentik_user=%s", (who,))[1])

    def set_setting(self, who, k, v):
        if v:
            self._q("ultra_mtg", "INSERT INTO settings (authentik_user, k, v) VALUES (%s,%s,%s)"
                    " ON DUPLICATE KEY UPDATE v=VALUES(v)", (who, k, v))
        else:
            self._q("ultra_mtg", "DELETE FROM settings WHERE authentik_user=%s AND k=%s", (who, k))

    def link_of(self, who):
        _, rows = self._q("ultra_mtg", "SELECT cockatrice_name FROM accounts WHERE authentik_user=%s", (who,))
        return rows[0][0] if rows else None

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
MOCKUP_TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                ".svg": "image/svg+xml", ".woff2": "font/woff2", ".txt": "text/plain; charset=utf-8"}
NAV = [("/", "Home", ""), ("/art", "Card art", "Card art"), ("/custom", "Custom cards", "Custom cards"),
       ("/proxies", "Proxies", "Proxy printing"), ("/card-maker", "Card maker", "AI card maker"), ("/web/", "Play", "")]


def _asset(name: str) -> str:
    """The file's URL, changing with its content so browsers may keep it."""
    with open(os.path.join(STATIC_DIR, name), "rb") as f:
        return f"/static/{name}?v={hashlib.sha256(f.read()).hexdigest()[:10]}"


def page(title: str, body: str) -> str:
    current = next((href for href, _, t in NAV if t == title), "/" if title == "ultra-mtg" else "")
    nav = "".join(f"<a href={href}{' aria-current=page' if href == current else ''}>{label}</a>" for href, label, _ in NAV)
    # same-origin: other sites learn nothing from the Referer, and our own POSTs keep a real Origin.
    return ("<!doctype html><html lang=en><head><meta charset=utf-8>"
            "<meta name=viewport content='width=device-width,initial-scale=1'><meta name=referrer content=same-origin>"
            f"<title>{html.escape(title)}</title><link rel=icon href='data:,'>"
            f"<link rel=stylesheet href='{_asset('font.css')}'><link rel=stylesheet href='{_asset('portal.css')}'>"
            f"<script src='{_asset('portal.js')}' defer></script></head><body><a class=skip href=#main>Skip to content</a>"
            f"<header class=top><div><a class=brand href=/>ultra-mtg</a><nav aria-label=Main>{nav}</nav></div></header>"
            f"<main id=main>{body}</main></body></html>")


def note(kind: str, text: str) -> str:
    return f"<div class='msg {kind}' id=say role=status>{html.escape(text)}</div>" if text else ""


def pw_fields(confirm: bool = True) -> str:
    out = f"<label>Password (at least {MIN_PW} characters)</label><input type=password name=password autocomplete=new-password required>"
    if confirm:
        out += "<label>Confirm password</label><input type=password name=confirm autocomplete=new-password required>"
    return out


class Portal:
    moxfield = None  # moxfield.Hub, set in main()

    def __init__(self, store, cfg: dict):
        self.store, self.cfg = store, cfg
        self.admin_groups = set(cfg.get("adminGroups", []))
        self.custom = custom_cards.CustomCards(store, cfg)
        self.maker = card_maker.CardMaker(self.custom, cfg)

    # ---- hub
    def hub(self, who: str, display: str, is_admin: bool, msg: str = "") -> str:
        c = self.cfg
        name = self.store.link_of(who)
        e = html.escape
        room = c.get("roomName")
        if name:
            acct = ("<h2>Play</h2>" + (f"<p>Games are in the <b>{e(room)}</b> room.</p>" if room else "") +
                    "<div class=actions><a class=button href=/web/>Play in your browser</a>"
                    + ("<a class='button plain' href=/ai/>Play against the AI</a>" if c.get("aiUrl") else "") + "</div>"
                    f"<p class='muted small'>Signs you in as <b>{e(name)}</b>. If you close the tab mid-game, open it again "
                    "to get back to your game. Against the AI, your saved server decks are copied over first.</p>"
                    "<details><summary>Play from the desktop app instead</summary>"
                    "<p>In Cockatrice choose <i>Connect</i>, use port <code>443</code> (websocket) and log in as "
                    f"<code>{e(name)}</code>. The host:</p><div class=copy data-copy><code>{e(c['playHost'])}</code></div>"
                    f"<p class='muted small'>At home, <code>{e(c['lanHost'])}:4747</code> works too.</p></details>"
                    "<details><summary>Change your Cockatrice password</summary>"
                    "<form method=post action=/account/password>" + pw_fields() + "<button>Change password</button></form></details>")
        else:
            suggested = who if valid_name(who) else ""
            acct = ("<h2>Make your Cockatrice account</h2><p>You need one before you can sit down at a table.</p>"
                    "<form method=post action=/account/create>"
                    f"<label>Cockatrice name ({MIN_NAME}&ndash;{MAX_NAME} letters, digits, _ . -)"
                    f"<input type=text name=name value='{e(suggested)}' autocomplete=username required></label>" + pw_fields() +
                    "<button>Create account</button></form>"
                    "<details><summary>I already have a Cockatrice account on this server</summary>"
                    "<form method=post action=/account/link>"
                    "<label>Cockatrice name<input type=text name=name required></label>"
                    "<label>Its current password<input type=password name=password autocomplete=current-password required></label>"
                    "<button>Link it</button></form></details>")
        admin = "<p><a href=/admin>Manage accounts</a></p>" if is_admin else ""
        return page(c["title"],
                    f"<h1>Hi {e(display or who)}, pull up a chair.</h1>"
                    f"<p class=lead>Signed in as {e(who)}. <a href='{e(c['logoutUrl'])}'>Sign out</a></p>{msg}"
                    f"<div class=work><div class=stack><section class='card play'>{acct}</section>{self.apps_table()}"
                    f"{art.hub_card(self.store, c, who)}{self.feed_card()}</div>"
                    f"<div class=stack>{self.settings_card(who)}{admin}</div></div>")

    def apps_table(self) -> str:
        e, c = html.escape, self.cfg
        rows = ""
        for a in c.get("apps", []):
            name = f"<a href='{e(a['url'])}'>{e(a['name'])}</a>" if a.get("url") else e(a["name"])
            live = a.get("status") == "live"
            status = "<span class=tag>live</span>" if live else "<span class='tag off'>planned</span>"
            if live and self.maker.cfg and (a.get("url") or "").endswith("/card-maker"):
                status = self.maker.status_tag()  # it depends on a ComfyUI that is started by hand
            t = a.get("ticket") or ""
            ticket = f"<a href='{e(c.get('ticketUrl', '') + t)}'>{e(t)}</a>" if t and c.get("ticketUrl") else e(t)
            rows += f"<tr><td>{name}</td><td class=muted>{e(a.get('description', ''))}</td><td>{status}</td><td>{ticket}</td></tr>"
        if not rows:
            return ""
        return ("<section class=card><h2>What you can do</h2><table class=apps><tr><th>App</th><th>What it's for</th><th>Status</th><th>Ticket</th></tr>"
                f"{rows}</table></section>")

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

    def settings_card(self, who: str) -> str:
        e, saved, fields = html.escape, self.store.settings_of(who), ""
        for k, label, _app, _pattern, help_, link in SETTINGS:
            v = saved.get(k, "")
            now = f" Now: <a href='{e(link.format(v=urllib.parse.quote(v)))}'>{e(v)}</a>." if v else ""
            fields += (f"<label>{e(label)}<input type=text name={k} value='{e(v)}' autocomplete=off></label>"
                       f"<p class='muted small'>{e(help_)}{now}</p>")
        return ("<section class=card><h2>Your decks</h2>"
                + (self.moxfield.card(who) if self.moxfield else "") +
                f"<form method=post action=/settings>{fields}<button class=plain>Save username</button></form>"
                "<p class='muted small'>Leave it empty to stop syncing.</p></section>")

    def settings_post(self, who: str, form: dict) -> tuple:
        for k, label, _app, pattern, *_ in SETTINGS:
            v = form.get(k, "").strip()
            if v and not re.fullmatch(pattern, v):
                return "err", f"{label}: that doesn't look right."
        for k, *_ in SETTINGS:
            self.store.set_setting(who, k, form.get(k, "").strip())
        return "ok", "Settings saved."

    def feed_card(self) -> str:
        e, c = html.escape, self.cfg
        url = f"https://{c.get('host', '')}/feed/AllPrintings.json.xz"
        try:
            with open(os.path.join(c.get("feedDir", ""), "meta.json"), encoding="utf-8") as f:
                m = json.load(f)
            status = f"MTGJSON {e(str(m['version']))}, updated {e(time.strftime('%Y-%m-%d', time.gmtime(m['updated'])))}."
        except (OSError, ValueError, KeyError):
            status = "Not downloaded yet; it refreshes daily."
        return ("<section class=card><h2>New sets in desktop Cockatrice</h2>"
                "<p>Once, in Cockatrice: <i>Help &rarr; Check for Card Updates...</i>, then put this in <i>Download URL</i>:</p>"
                f"<div class=copy data-copy><code>{e(url)}</code></div>"
                f"<p class='muted small'>{status} New sets appear within a day of MTGJSON. Under <i>Settings &rarr; General</i>, "
                "set <i>Check for card database updates on startup</i> to update by itself, every 1 day.</p></section>")

    def account_post(self, path: str, who: str, email: str, form: dict) -> tuple:
        name = form.get("name", "").strip()
        pw, confirm = form.get("password", ""), form.get("confirm", "")
        linked = self.store.link_of(who)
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
            if self.store.owner_of(name):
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
            tags = ("<span class=tag>admin</span> " if adm else "") + ("" if active else "<span class='tag off'>banned</span>")
            rows += (f"<tr><td>{n}</td><td>{e(owner or '')}</td><td>{tags}</td><td>{e(str(reg))}</td><td>"
                     + (btn("demote", "unadmin") if adm else btn("promote", "make admin"))
                     + (btn("unban", "unban") if not active else btn("ban", "ban", "Ban"))
                     + btn("delete", "delete", "Delete the account")
                     + f"<form class=inline method=post action=/admin><input type=hidden name=action value=setpw>"
                       f"<input type=hidden name=name value='{n}'><input type=password name=password placeholder='new password' aria-label='New password for {n}' "
                       f"autocomplete=new-password required> <button class=plain>set password</button></form></td></tr>")
        return page("Cockatrice admin",
                    f"<h1>Cockatrice accounts</h1><p class=lead>Signed in as {e(who)}.</p>{msg}"
                    "<section class='card wide'><div data-filter='.wide tr+tr' data-placeholder='Find a player'></div><table>"
                    "<tr><th>Cockatrice</th><th>Authentik</th><th>Flags</th><th>Registered</th><th>Actions</th></tr>"
                    f"{rows}</table></section>")

    def admin_post(self, form: dict) -> tuple:
        action, name = form.get("action", ""), form.get("name", "").strip()
        if action == "setpw":
            pw = form.get("password", "")
            if len(pw) < MIN_PW:
                return "err", f"Passwords are at least {MIN_PW} characters."
            n = self.store.set_hash(name, compute_hash(pw, gen_salt()))
            return ("ok", f"Password for {name} set.") if n else ("err", f"No account {name}.")
        flags = {"promote": ("admin", 1, "is now an admin"), "demote": ("admin", 0, "is no longer an admin"),
                 "ban": ("active", 0, "is banned"), "unban": ("active", 1, "is unbanned")}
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

        def _mockup(self, rest: str) -> None:
            """The design mockup (static/mockup): pages only, sample data, nothing behind it."""
            root = os.path.realpath(os.path.join(STATIC_DIR, "mockup"))
            rest = {"": "index.html", "logo": "logo.html"}.get(rest, rest)
            path = os.path.realpath(os.path.join(root, rest))
            ctype = MOCKUP_TYPES.get(os.path.splitext(path)[1])
            if not ctype or not path.startswith(root + os.sep) or not self._file(path, ctype, "no-cache"):
                self._send(404, page("Not found", "<p><a href=/mockup/>Mockup</a></p>"))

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

        def _route(self, post: bool) -> None:
            path = urllib.parse.urlsplit(self.path).path
            if path == "/healthz":
                return self._send(200, "ok")
            if not post and art.public(self, portal.store, portal.cfg):
                return None
            if path.startswith("/feed/") and not post:
                return self._feed(path.removeprefix("/feed/"))
            who, display, email, groups = self._who()
            if not who:
                return self._send(403, page("Forbidden", "<p>Sign in through the portal.</p>"))
            # Same-origin POSTs only (forms here); a cross-site form would carry the Authentik cookie otherwise.
            origin = self.headers.get("Origin")
            if post and origin and urllib.parse.urlsplit(origin).netloc != self.headers.get("Host", ""):
                return self._send(403, page("Forbidden", "<p>Cross-site request refused.</p>"))
            is_admin = bool(groups & portal.admin_groups)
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
                if art.signed_in(self, portal.store, portal.cfg, who, path, post, form, page):
                    return None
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
                    return self._mockup(path.removeprefix("/mockup/"))
                if path == "/proxies":
                    return proxies.route(self, portal.store, portal.custom, who, post, form, page, fetch_deck)
                if path == "/custom":
                    msg = note(*portal.custom.post(who, is_admin, form)) if post else ""
                    body = msg + portal.custom.page(who, is_admin)
                    return self._send(200, page("Custom cards", body))
                if path == "/card-maker":
                    msg = note(*portal.maker.post(who, form)) if post else ""
                    return self._send(200, page("AI card maker", msg + portal.maker.page(who)))
                if post and path == "/settings":
                    return self._send(200, portal.hub(who, display, is_admin, note(*portal.settings_post(who, form))))
                if post and path == "/moxfield/sync" and portal.moxfield:
                    msg = note(*portal.moxfield.post(who))
                    return self._send(200, portal.hub(who, display, is_admin, msg))
                if post and path.startswith("/account/"):
                    return self._send(200, portal.hub(who, display, is_admin, note(*portal.account_post(path, who, email, form))))
                if path in ("/ai", "/ai/") and not post:
                    url, err = ai.open_table(portal, who)
                    if url:
                        return self._send(302, location=url)
                    return self._send(503, portal.hub(who, display, is_admin, note("err", err)))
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
                if path == "/" and not post:
                    return self._send(200, portal.hub(who, display, is_admin))
                return self._send(404, page("Not found", "<p><a href=/>Portal</a></p>"))
            except Exception as ex:  # noqa: BLE001 - one bad request must not kill the server
                print(f"portal: {path}: {ex!r}", file=sys.stderr, flush=True)
                return self._send(500, page("Error", "<p>Server error. Try again, or tell an admin.</p>"))

        def do_GET(self):  # noqa: N802
            self._route(False)

        def do_POST(self):  # noqa: N802
            self._route(True)

        def log_message(self, *_a):
            pass

    return Handler


def main() -> None:
    cfg = json.load(open(sys.argv[1], encoding="utf-8"))
    store = Store(cfg["dbSocket"], cfg["dbUser"])
    store.migrate()
    import moxfield
    app = Portal(store, cfg)
    app.moxfield = moxfield.Hub(store)
    socketserver.ThreadingTCPServer.allow_reuse_address = True
    socketserver.ThreadingTCPServer.daemon_threads = True
    with socketserver.ThreadingTCPServer((cfg.get("listen", "0.0.0.0"), int(cfg["port"])), make_handler(app)) as srv:
        srv.serve_forever()


if __name__ == "__main__":
    # python -I leaves the script's directory off sys.path; the sibling modules are there.
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    main()
