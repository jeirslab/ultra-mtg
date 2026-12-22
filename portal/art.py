"""Alternative artwork (LAB-5): each player picks, per card name, the art they see.

  /art                        picker: search a card, see its printings, pick one; the player's choices
  /art/url?card=NAME          {"url", "chosen"} for the signed-in player (other features; in-process: image_url())
  /feed/art/<token>?card=NAME desktop Cockatrice's picture URL template. No sign-in (Cockatrice cannot, and Caddy
                              already lets /feed/* through), so the player is the unguessable token. 200 with the
                              chosen image, or 404 so Cockatrice goes on to its next (default Scryfall) URL.
  /web/art-sw.js              service worker that swaps Webatrice's Scryfall image requests for the choices in
  /web/art-choices.json       this file (registered by a tag added to Webatrice's index.html).

The token route answers with the bytes, never a redirect: Cockatrice remembers redirects for 30 days, so a
changed choice would not show.

A source (SOURCES) has search(text, page) -> (card name, [Art], more?), pick(art_id) -> Picked and
fetch(url) -> (content type, bytes). The browser only ever sends (source, art_id); image URLs come from the source.
"""
import html
import json
import os
import re
import secrets
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import NamedTuple

SCRYFALL = "https://api.scryfall.com/"
IMAGE_HOST = "https://cards.scryfall.io/"
MAX_IMAGE, MAX_JSON, MAX_PAGES = 8 << 20, 8 << 20, 12  # 12 pages of 175: more printings than any basic land has
UUID = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")


class Art(NamedTuple):
    id: str
    label: str
    thumb: str


class Picked(NamedTuple):
    card: str    # the card's full name
    names: dict  # every name a client may ask by (lower case) -> (image URL, back face URL or "")
    ids: list    # every printing id of the card, for clients that ask by Scryfall id (Webatrice)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_a):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _get(url: str, limit: int, open_=None) -> tuple:
    req = urllib.request.Request(url, headers={"User-Agent": "ultra-mtg/1.0", "Accept": "*/*"})
    with (open_ or _OPENER.open)(req, timeout=15) as r:
        body = r.read(limit + 1)
        if len(body) > limit:
            raise ValueError("The answer was too large.")
        return r.headers.get("Content-Type", ""), body


class Scryfall:
    def __init__(self, open_=None, gap: float = 0.55):
        self.open, self.gap = open_, gap  # Scryfall allows its search and named endpoints 2 requests a second
        self.lock, self.last = threading.Lock(), 0.0

    def _json(self, url: str) -> dict:
        if not url.startswith(SCRYFALL):  # next_page and prints_search_uri come from the answer
            raise ValueError("Unexpected Scryfall link.")
        with self.lock:
            time.sleep(max(0.0, self.last + self.gap - time.monotonic()))
            self.last = time.monotonic()
        try:
            return json.loads(_get(url, MAX_JSON, self.open)[1])
        except urllib.error.HTTPError as ex:
            raise ValueError("No card found by that name (or it matches several)." if ex.code == 404
                             else f"Scryfall answered {ex.code}.") from ex
        except OSError as ex:
            raise ValueError("Could not reach Scryfall.") from ex

    @staticmethod
    def _prints(card: dict) -> str:
        return card["prints_search_uri"] + "&include_extras=true&include_variations=true"

    @staticmethod
    def _images(card: dict) -> list:
        """[image_uris] of the printing: one, or two for a card with art on both sides."""
        if card.get("image_uris"):
            return [card["image_uris"]]
        return [f["image_uris"] for f in card.get("card_faces") or [] if f.get("image_uris")]

    def search(self, text: str, page: int = 1) -> tuple:
        card = self._json(SCRYFALL + "cards/named?" + urllib.parse.urlencode({"fuzzy": text}))
        found = self._json(self._prints(card) + f"&page={int(page)}")
        arts = []
        for p in found.get("data") or []:
            images = self._images(p)
            if not images:
                continue
            tags = [p.get("set_name", ""), "#" + p.get("collector_number", "")]
            tags += ["borderless"] if p.get("border_color") == "borderless" else []
            tags += p.get("frame_effects") or []
            tags += ["full art"] if p.get("full_art") else []
            tags += ["promo"] if p.get("promo") else []
            tags += [p["lang"]] if p.get("lang", "en") != "en" else []
            arts.append(Art(p["id"], " · ".join(tags), images[0]["small"]))
        return card["name"], arts, bool(found.get("has_more"))

    def pick(self, art_id: str) -> Picked:
        if not UUID.fullmatch(art_id):
            raise ValueError("Unknown printing.")
        card = self._json(SCRYFALL + "cards/" + art_id)
        images = self._images(card)
        if not images:
            raise ValueError("That printing has no image.")
        front = images[0]["large"]
        back = images[1]["large"] if len(images) > 1 else ""
        full = card["name"]
        names = {full.lower(): (front, back)}
        faces = [f["name"].lower() for f in card.get("card_faces") or []]
        # Cockatrice names two-sided and flip cards by face; split and adventure cards by the full name.
        if faces and (back or card.get("layout") == "flip"):
            names.setdefault(faces[0], (front, back))
            if back:
                names.setdefault(faces[1], (back, ""))
        ids, url = [], self._prints(card)
        for _ in range(MAX_PAGES):
            found = self._json(url)
            ids += [p["id"] for p in found.get("data") or []]
            if not found.get("has_more"):
                break
            url = found["next_page"]
        return Picked(full, names, ids or [art_id])

    def fetch(self, url: str) -> tuple:
        if not url.startswith(IMAGE_HOST):
            raise ValueError("Not a Scryfall image.")
        ctype, body = _get(url, MAX_IMAGE, self.open)
        if not ctype.startswith("image/"):
            raise ValueError("Not an image.")
        return ctype, body


# LAB-6's slot: SOURCES["local"] = <object with search, pick, fetch>, and add "local" to the portal's artSources.
SOURCES = {"scryfall": Scryfall()}


def sources(cfg: dict) -> dict:
    return {n: SOURCES[n] for n in cfg.get("artSources", ["scryfall"]) if n in SOURCES}


# ── storage (q is Store._q: q(database, sql, args) -> (count, rows)) ────────

def migrate(q) -> None:
    q("ultra_mtg", "CREATE TABLE IF NOT EXISTS art_choice ("
      " authentik_user VARCHAR(150) NOT NULL, name VARCHAR(191) NOT NULL, card VARCHAR(191) NOT NULL,"
      " source VARCHAR(16) NOT NULL, art_id VARCHAR(191) NOT NULL, url VARCHAR(512) NOT NULL,"
      " back VARCHAR(512) NOT NULL, ids MEDIUMTEXT NOT NULL, PRIMARY KEY (authentik_user, name))")
    q("ultra_mtg", "CREATE TABLE IF NOT EXISTS art_token ("
      " authentik_user VARCHAR(150) PRIMARY KEY, token VARCHAR(64) NOT NULL UNIQUE)")


def token_of(q, who: str) -> str:
    select = "SELECT token FROM art_token WHERE authentik_user=%s"
    rows = q("ultra_mtg", select, (who,))[1]
    if not rows:
        try:
            q("ultra_mtg", "INSERT INTO art_token (authentik_user, token) VALUES (%s,%s)", (who, secrets.token_urlsafe(24)))
        except Exception:  # noqa: BLE001 - a second request made it first; the select below finds it
            pass
        rows = q("ultra_mtg", select, (who,))[1]
    return rows[0][0]


def user_of(q, token: str):
    rows = q("ultra_mtg", "SELECT authentik_user FROM art_token WHERE token=%s", (token,))[1]
    return rows[0][0] if rows else None


def forget(q, who: str, card: str) -> None:
    q("ultra_mtg", "DELETE FROM art_choice WHERE authentik_user=%s AND card=%s", (who, card))


def save(q, who: str, source: str, art_id: str, picked: Picked) -> None:
    forget(q, who, picked.card)
    ids = ",".join(picked.ids)
    for name, (url, back) in picked.names.items():
        q("ultra_mtg", "REPLACE INTO art_choice (authentik_user, name, card, source, art_id, url, back, ids)"
          " VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
          (who, name, picked.card, source, art_id, url, back, ids if name == picked.card.lower() else ""))


def chosen(q, who: str, card: str):
    """(source, image URL) the player chose for this card name, or None."""
    rows = q("ultra_mtg", "SELECT source, url FROM art_choice WHERE authentik_user=%s AND name=%s",
             (who, " ".join(card.split()).lower()))[1]
    return tuple(rows[0]) if rows else None


def image_url(q, who: str, card: str, size: str = "large") -> str:
    """The image to use for (player, card name): their choice, else Scryfall's default. size "png" is for print."""
    pick = chosen(q, who, card)
    if not pick:
        return SCRYFALL + "cards/named?" + urllib.parse.urlencode({"exact": card, "format": "image", "version": size})
    url = pick[1]
    if size == "png" and url.startswith(IMAGE_HOST):
        url = re.sub(r"\.jpg(?=\?|$)", ".png", url.replace("/large/", "/png/", 1))
    return url


def choices(q, who: str) -> dict:
    out = {"names": {}, "ids": {}}
    for name, url, back, ids in q("ultra_mtg", "SELECT name, url, back, ids FROM art_choice WHERE authentik_user=%s", (who,))[1]:
        art = {"front": url, "back": back}
        out["names"][name] = art
        for i in filter(None, ids.split(",")):
            out["ids"][i] = art
    return out


# ── Webatrice ───────────────────────────────────────────────────────────────

REGISTER = "<script>navigator.serviceWorker&&navigator.serviceWorker.register('/web/art-sw.js')</script>"

SERVICE_WORKER = r"""// ultra-mtg: show the player's chosen art in place of Scryfall's (LAB-5).
let cache, when = 0;
addEventListener('install', () => skipWaiting());
addEventListener('activate', e => e.waitUntil(clients.claim()));
async function choices() {
  if (!cache || Date.now() - when > 15000) {
    const r = await fetch('/web/art-choices.json');
    if (!r.ok) throw new Error(r.status);
    cache = await r.json(); when = Date.now();
  }
  return cache;
}
addEventListener('fetch', e => {
  const u = new URL(e.request.url);
  const m = u.pathname.match(/^\/cards\/([^/]+)$/);
  if (u.hostname !== 'api.scryfall.com' || !m || u.searchParams.get('format') !== 'image'
      || u.searchParams.get('version') === 'art_crop') return;
  e.respondWith(choices().then(c => {
    const art = m[1] === 'named'
      ? c.names[(u.searchParams.get('exact') || '').toLowerCase()] : c.ids[m[1]];
    const url = art && (u.searchParams.get('face') === 'back' && art.back || art.front);
    return url ? Response.redirect(url, 302) : fetch(e.request);
  }).catch(() => fetch(e.request)));
});
"""


# ── pages and routes ────────────────────────────────────────────────────────

def template_url(q, cfg: dict, who: str) -> str:
    return f"https://{cfg.get('host', '')}/feed/art/{token_of(q, who)}?card=!name!"


def hub_card(store, cfg: dict, who: str) -> str:
    q = getattr(store, "_q", None)
    if not q:
        return ""
    return ("<section class=card><h2>Your art in desktop Cockatrice</h2><p>Webatrice uses your "
            "<a href=/art>art picks</a> by itself (reload it once). In Cockatrice, once: <i>Settings &rarr; Card Sources "
            "&rarr; Add URL</i>, paste this and move it to the top:</p>"
            f"<div class=copy data-copy><code>{html.escape(template_url(q, cfg, who))}</code></div>"
            "<p class='muted small'>Keep it to yourself: it is your own link. After changing a pick, desktop Cockatrice shows "
            "it within an hour of a restart (or at once after <i>Delete downloaded images</i>).</p></section>")


def picker(q, cfg: dict, who: str, text: str, source: str, pageno: int, msg: str) -> str:
    e, names = html.escape, sources(cfg)
    source = source if source in names else next(iter(names), "")
    out = ("<h1>Card art</h1><p class=lead>Pick the printing you see for a card. Only your screen changes.</p>" + msg +
           "<form class='card row' method=get action=/art><label class=grow>Card name"
           f"<input type=text name=card value='{e(text)}' data-autocomplete required></label>")
    if len(names) > 1:
        out += "<label>Source<select name=source>" + "".join(
            f"<option{' selected' if n == source else ''}>{e(n)}</option>" for n in names) + "</select></label>"
    out += "<button>Search</button></form>"
    found = ""
    if text and source:
        try:
            name, arts, more = names[source].search(text, pageno)
            mine = q("ultra_mtg", "SELECT art_id FROM art_choice WHERE authentik_user=%s AND card=%s", (who, name))[1]
            current = mine[0][0] if mine else None
            tiles = "".join(
                f"<li{' class=current' if a.id == current else ''}><form method=post action=/art>"
                f"<input type=hidden name=source value='{e(source)}'><input type=hidden name=id value='{e(a.id)}'>"
                f"<img src='{e(a.thumb)}' alt='{e(a.label)}' loading=lazy width=146 height=204>"
                f"<p>{e(a.label)}</p><button class='use plain'>Use this</button><span class=yours>Your pick</span></form></li>"
                for a in arts)
            nav = " ".join(
                f"<a class='button plain' href='/art?{e(urllib.parse.urlencode({'card': name, 'source': source, 'page': n}))}'>{label}</a>"
                for n, label, show in ((pageno - 1, "Newer printings", pageno > 1), (pageno + 1, "Older printings", more)) if show)
            found = (f"<div class=work><section class=card><h2>{e(name)}</h2>"
                     "<div data-filter='[data-prints] li' data-placeholder='Filter by set, borderless, full art'></div>"
                     + (f"<ul class=tiles data-prints>{tiles}</ul>" if tiles else "<p>No images for this card.</p>")
                     + f"<div class=actions>{nav}</div></section><aside class='card sticky preview side' aria-label=Preview></aside></div>")
        except ValueError as ex:
            found = f"<div class='msg err' role=status>{e(str(ex))}</div>"
    rows = ""
    for card, src, url in q("ultra_mtg", "SELECT card, source, MIN(url) FROM art_choice WHERE authentik_user=%s"
                            " GROUP BY card, source ORDER BY card", (who,))[1]:
        link = e("/art?" + urllib.parse.urlencode({"card": card, "source": src}))
        rows += (f"<li><img class=pic src='{e(url.replace('/large/', '/small/'))}' alt='' loading=lazy>"
                 f"<a href='{link}'>{e(card)}</a><form method=post action=/art>"
                 f"<input type=hidden name=forget value='{e(card)}'><button class=plain>Use default</button></form></li>")
    picks = (f"<h2>Your picks</h2><ul class=picks>{rows}</ul>" if rows else
             "<h2>No picks yet</h2><p class=muted>Search a card above and choose the printing you like.</p>")
    return out + found + f"<section class='card gap' id=picks>{picks}</section>"


def _send(h, code: int, body: bytes, ctype: str, cache: str = "no-store") -> None:
    h.send_response(code)
    h.send_header("Content-Type", ctype)
    h.send_header("Content-Length", str(len(body)))
    h.send_header("Cache-Control", cache)
    h.end_headers()
    h.wfile.write(body)


def public(h, store, cfg: dict) -> bool:
    """The token route, served before the sign-in check. True if the request was ours."""
    u = urllib.parse.urlsplit(h.path)
    if not u.path.startswith("/feed/art/"):
        return False
    missing = (404, b"no chosen art\n", "text/plain")
    try:
        q = store._q
        who = user_of(q, u.path.removeprefix("/feed/art/"))
        pick = who and chosen(q, who, urllib.parse.parse_qs(u.query).get("card", [""])[0])
        if pick and pick[0] in sources(cfg):
            ctype, body = sources(cfg)[pick[0]].fetch(pick[1])
            _send(h, 200, body, ctype, "private, max-age=3600")
        else:
            _send(h, *missing)
    except Exception as ex:  # noqa: BLE001 - a 404 sends Cockatrice on to its default source
        print(f"portal: art: {ex!r}", file=sys.stderr, flush=True)
        _send(h, *missing)
    return True


def signed_in(h, store, cfg: dict, who: str, path: str, post: bool, form: dict, page) -> bool:
    """Routes behind sign-in. True if the request was ours."""
    query = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlsplit(h.path).query).items()}
    if path in ("/web", "/web/", "/web/index.html") and not post:
        try:
            with open(os.path.join(cfg.get("webDir", ""), "index.html"), "rb") as f:
                index = f.read()
        except OSError:
            return False
        _send(h, 200, index.replace(b"</head>", REGISTER.encode() + b"</head>", 1), "text/html; charset=utf-8", "no-cache")
    elif path == "/web/art-sw.js" and not post:
        _send(h, 200, SERVICE_WORKER.encode(), "text/javascript", "no-cache")
    elif path == "/web/art-choices.json" and not post:
        _send(h, 200, json.dumps(choices(store._q, who)).encode(), "application/json")
    elif path == "/art/url" and not post:
        card = query.get("card", "")
        _send(h, 200, json.dumps({"url": image_url(store._q, who, card),
                                  "chosen": bool(chosen(store._q, who, card))}).encode(), "application/json")
    elif path == "/art":
        q, msg, text, source = store._q, "", query.get("card", "")[:150], query.get("source", "")
        if post and form.get("forget"):
            forget(q, who, form["forget"])
            msg = "<div class='msg ok' id=say role=status>Back to the default art.</div>"
        elif post:
            source = form.get("source", "")
            try:
                if source not in sources(cfg):
                    raise ValueError("Unknown source.")
                picked = sources(cfg)[source].pick(form.get("id", ""))
                save(q, who, source, form["id"], picked)
                text = picked.card
                msg = f"<div class='msg ok' id=say role=status>Saved your art for {html.escape(picked.card)}.</div>"
            except ValueError as ex:
                msg = f"<div class='msg err' id=say role=status>{html.escape(str(ex))}</div>"
        n = query.get("page", "1")
        pageno = min(int(n), 100) if n.isdecimal() and int(n) > 0 else 1
        _send(h, 200, page("Card art", picker(q, cfg, who, text, source, pageno, msg)).encode(), "text/html; charset=utf-8")
    else:
        return False
    return True
