"""The JSON API under /api/, what the portal's app (static/app) reads and writes.

One function per endpoint and one row in ROUTES. A function takes a Req (and the URL's captured parts) and
returns a dict (sent as JSON) or a Raw; it refuses with ApiError. Errors are {"error": text}; an action that
worked answers {"message": text}. portal.py has already checked sign-in and, for anything but GET, the origin.

  GET  /api/me                                who is signed in, settings, and the addresses the app shows
  GET  /api/decks                             {cockatrice: [deck], synced: [deck]}; Commander decks have a bracket (brackets.py)
  GET  /api/decks/<id>                        one deck with its cards
  GET  /api/decks/covers                      {covers: {deck id: {art, colors}}}: the banner of your decks and friends'
  /api/decks/search, POST /api/decks...       find, copy, follow and edit decks; /api/printings: artwork (deck_tools.py)
  GET  /api/brewers?q=                        {brewers: [{name, avatar}]}
  GET  /api/avatar/<key>                      a player's picture
  PUT  /api/settings         {moxfield_user, archidekt_user}
  GET  /api/subscriptions                     {subscriptions: [{site, name, decks}]}: creators whose decks are synced
  POST /api/subscriptions    {site, name}     name: a username or a profile link; DELETE the same
  POST /api/moxfield/sync
  POST /api/moxfield/sync/<id>                one synced deck, read from its site now: {message, id}
  POST /api/account/create   {name, password, confirm}
  POST /api/account/link     {name, password}
  POST /api/account/password {password, confirm}
  POST /api/avatar           multipart, field "image"
  /api/catalog, /api/cards*  the card editor, collection and community (cards_api.py)
  /api/proxies...            proxy sheets (proxies.py)
  /api/groups...             friend groups and their feed; /api/groups/decks?q=: decks friends share (friends.py)
  /api/bots, /api/bot/order  the bot players (bots.py)
  /api/now                   what the player is doing right now (now.py)
  /api/forge...              the Forge table and deck tests (forge.py)
  /api/convoke               open webcam tables at convoke.games (convoke.py)
  /api/owned..., /api/decks/<id>/owned, /api/card   the cards a player owns, and a card's page (owned.py)
  /api/bans                  admins: GET, POST {name, minutes, reason}, DELETE {name} (bans.py)
"""
import hashlib
import json
import os
import re
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import NamedTuple

import ai
import bans
import bots
import brackets
import ai_cards
import cards_api
import convoke
import custom_cards
import deck_tools
import friends
import owned
import proxies

MAX_BODY = 1 << 16
CACHE_MAX = 20000
_cards = {}  # (name, set, number) -> what the deck page shows of a card; Scryfall is asked once per printing


class ApiError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


class Raw(NamedTuple):
    body: bytes
    ctype: str


class Req(NamedTuple):
    portal: object
    who: str
    display: str
    email: str
    is_admin: bool | None  # None: the request does not carry Authentik's groups
    query: dict
    body: dict


def _done(kind: str, message: str) -> dict:
    """The (ok|err, text) pairs the portal's actions return, as an answer."""
    if kind != "ok":
        raise ApiError(400, message)
    return {"message": message}


def _strings(body: dict) -> dict:
    return {k: v for k, v in body.items() if isinstance(v, str)}


# ── pictures of players ─────────────────────────────────────────────────────

def _avatar_dir(portal) -> str:
    c = portal.cfg
    return c.get("avatarDir") or (os.path.join(c["customDir"], "avatars") if c.get("customDir") else "")


def _avatar_key(who: str) -> str:
    return hashlib.sha256(who.encode()).hexdigest()[:20]


def avatar_url(portal, who: str):
    folder, key = _avatar_dir(portal), _avatar_key(who)
    try:
        return f"/api/avatar/{key}?v={int(os.stat(os.path.join(folder, key)).st_mtime)}" if folder else None
    except OSError:
        return None


def get_avatar(r: Req, key: str) -> Raw:
    try:
        with open(os.path.join(_avatar_dir(r.portal) or "/nonexistent", key), "rb") as f:
            data = f.read()
    except OSError:
        raise ApiError(404, "No picture.") from None
    return Raw(data, custom_cards.CTYPES[custom_cards.image_type(data)])


def post_avatar(r: Req) -> dict:
    folder, data = _avatar_dir(r.portal), r.body.get("image")
    if not folder:
        raise ApiError(503, "Profile pictures are not set up.")
    if not isinstance(data, bytes):
        raise ApiError(400, "Choose an image.")
    try:
        custom_cards.image_type(data)
    except custom_cards.CardError as ex:
        raise ApiError(400, str(ex)) from ex
    os.makedirs(folder, mode=0o750, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as f:
        f.write(data)
    os.replace(f.name, os.path.join(folder, _avatar_key(r.who)))
    return {"message": "Picture saved.", "avatar": avatar_url(r.portal, r.who)}


# ── who and what ────────────────────────────────────────────────────────────

_release = {"tag": "", "at": float("-inf"), "busy": False}
RELEASE_TTL = 3600


def latest_release(repo_url: str, open_=urllib.request.urlopen,
                   start=lambda f: threading.Thread(target=f, daemon=True).start()) -> str:
    """The tag of the repository's latest GitHub release (LAB-67), "" until known. Looked up in the background at
    most hourly, so /api/me never waits on GitHub; a failed lookup keeps the last tag and is tried an hour later."""
    if not repo_url or _release["busy"] or time.monotonic() - _release["at"] < RELEASE_TTL:
        return _release["tag"]
    _release["busy"] = True

    def refresh():
        try:
            req = urllib.request.Request(repo_url + "/releases/latest", method="HEAD", headers={"User-Agent": "ultra-mtg/1.0"})
            with open_(req, timeout=10) as res:  # GitHub redirects it to /releases/tag/<tag>
                m = re.search(r"/releases/tag/([\w.+-]{1,40})$", res.geturl())
            if m:
                _release["tag"] = m[1]
        except (OSError, ValueError) as ex:
            print(f"portal: latest release: {ex!r}", file=sys.stderr, flush=True)
        finally:
            _release.update(at=time.monotonic(), busy=False)
    start(refresh)
    return _release["tag"]


def get_me(r: Req) -> dict:
    p, c = r.portal, r.portal.cfg
    if r.is_admin is not None:
        p.store.see_admin(r.who, r.is_admin)  # Authentik's groups are only known for who is asking (bans.py)
    base = f"https://{c.get('host', '')}"
    return {"user": r.who, "name": r.display or r.who, "isAdmin": bool(r.is_admin), "avatar": avatar_url(p, r.who),
            "cockatrice": p.store.link_of(r.who), "suggestedName": p.suggested_name(r.who),
            "settings": p.store.settings_of(r.who), "moxfield": p.moxfield.last(r.who) if p.moxfield else "",
            "ai": bool(c.get("aiUrl")), "forge": bool(c.get("forgeUrl")), "room": c.get("roomName", ""), "playHost": c.get("playHost", ""),
            "lanHost": c.get("lanHost", ""), "logoutUrl": c.get("logoutUrl", ""),
            "feedUrl": base + "/feed/AllPrintings.json.xz", "tokensUrl": base + "/feed/tokens.xml",
            "feedStatus": p.feed_status(), "mcpUrl": c.get("mcpUrl", ""),
            "accountUrl": c.get("accountUrl", ""), "repoUrl": c.get("repoUrl", ""),
            "release": latest_release(c.get("repoUrl", ""))}


def get_brewers(r: Req) -> dict:
    q = r.query.get("q", "").strip().lower()
    found = [{"name": name, "avatar": avatar_url(r.portal, owner)}
             for name, _adm, active, _reg, owner in r.portal.store.users() if owner and active and q in name.lower()]
    return {"brewers": found[:30]}


def put_settings(r: Req) -> dict:
    return _done(*r.portal.settings_post(r.who, _strings(r.body)))


def _hub(r: Req):
    if not r.portal.moxfield:
        raise ApiError(503, "Deck sync is not switched on.")
    return r.portal.moxfield


def post_sync(r: Req) -> dict:
    return _done(*_hub(r).post(r.who))


def get_subscriptions(r: Req) -> dict:
    return {"subscriptions": _hub(r).subscriptions(r.who)}


def _subscription(r: Req, change) -> dict:
    body = _strings(r.body)
    try:
        return {"message": change(r.who, body.get("site", ""), body.get("name", ""))}
    except ValueError as ex:
        raise ApiError(400, str(ex)) from ex


def post_subscription(r: Req) -> dict:
    return _subscription(r, _hub(r).subscribe)


def delete_subscription(r: Req) -> dict:
    return _subscription(r, _hub(r).unsubscribe)


def post_sync_deck(r: Req, deck_id: str) -> dict:
    try:
        now, message = _hub(r).post_one(r.who, int(deck_id))
    except ValueError as ex:
        raise ApiError(400, str(ex)) from ex
    return {"message": message, "id": now}


def post_account(r: Req, action: str) -> dict:
    return _done(*r.portal.account_post("/account/" + action, r.who, r.email, _strings(r.body)))


# ── decks ───────────────────────────────────────────────────────────────────

def _is_commander(deck: dict, content: str) -> bool:
    if deck["format"] in ai.COMMANDER_FORMATS or deck["commanders"]:
        return True
    # Cockatrice's own decks often name no format; "casual" is cod_to_deck's word for that.
    return deck["format"] == "casual" and (bool(deck_tools.commanders(content)) or deck["count"] + sum(deck["side"].values()) == 100)


def _bracket(r: Req, deck: dict, content: str, given) -> dict:
    """The deck site's bracket while the deck is as it was there, else an estimate; empty for other formats."""
    if deck["format"] != "commander":
        return {}  # brackets are for Commander, not Brawl or Pauper Commander
    if given and given[0] == hashlib.sha256(content.encode()).hexdigest():
        return {"bracket": given[1], "bracketEstimated": False, "bracketWhy": ""}
    known = brackets.lists(r.portal.cfg.get("feedDir", ""))
    if not known:
        return {}
    side = deck["side"] if sum(deck["side"].values()) <= 2 else ()  # a commander or a companion, else not in the game
    level, why = brackets.estimate([*deck["main"], *deck["commanders"], *side], known)
    return {"bracket": level, "bracketEstimated": True, "bracketWhy": why}


def _summary(r: Req, row: tuple, given: dict, have: dict | None = None) -> dict:
    deck_id, name, uploaded, content, profile = row
    site, _, creator = (profile or "cockatrice").partition(":")
    deck = ai.cod_to_deck(content, name, {})
    commander = bool(deck) and _is_commander(deck, content)
    if commander and deck["format"] == "casual":
        deck["format"] = "commander"
    return {"id": deck_id, "name": name, "commander": commander, **(_bracket(r, deck, content, given.get(deck_id)) if commander else {}), "updated": str(uploaded)[:19], "source": site, "creator": creator, "followed": bool(profile) and profile.endswith(":"),
            "owned": {k: v for k, v in (owned.tally(owned.deck_cards(deck), have) or {}).items() if k != "missing"} or None,
            "cards": deck["count"] if deck else 0, "format": (deck["format"].capitalize() if deck else "")}


def cod_cards(content: str) -> list:
    """[{name, qty, set, number, commander, side}] of a .cod file, the commander marked. A player's own picture is
    a printing without a set, its id as the number."""
    deck = ai.cod_to_deck(content, "", {})  # also refuses DTDs and anything that is not deck XML
    if not deck:
        return []
    out = {}
    for zone in ET.fromstring(content.encode("utf-8")).iter("zone"):
        if zone.get("name") not in ("main", "side", "commander", "commanders"):
            continue
        for c in zone.iter("card"):
            name, qty = c.get("name") or "", c.get("number") or "1"
            if not name or not qty.isdigit() or not 0 < int(qty) <= 250:
                continue
            commander = name in deck["commanders"]
            own = custom_cards.ART_ID.fullmatch(c.get("uuid") or "")
            side = zone.get("name") == "side" and not commander
            card = out.setdefault((name, side), {
                "name": name, "qty": 0, "set": "" if own else (c.get("setShortName") or "").lower(),
                "number": own[0] if own else c.get("collectorNumber") or "", "commander": commander, "side": side})
            card["qty"] = min(250, card["qty"] + int(qty))
    return list(out.values())


def _slim(card: dict) -> dict:
    face = (card.get("card_faces") or [card])[0]
    images = card.get("image_uris") or face.get("image_uris") or {}
    return {"cost": face.get("mana_cost") or "", "mv": int(card.get("cmc") or 0), "type": card.get("type_line") or "",
            "colors": card.get("color_identity") or [], "img": images.get("normal", ""), "art": images.get("art_crop", "")}


NO_CARD = {"cost": "", "mv": 0, "type": "", "colors": [], "img": "", "art": ""}


def card_data(cards: list, lookup, custom) -> tuple:
    """(the cards with cost, type and pictures, note) from the cache, the group's custom cards, else Scryfall."""
    key = lambda c: (c["name"].lower(), c["set"], c["number"])  # noqa: E731
    own, note = {}, ""
    if custom and custom.dir:
        try:
            for c in custom.list_cards():
                url = f"/feed/custom/pics/{c['id']}.{c['ext']}"
                own[c["name"].lower()] = {**NO_CARD, "cost": "".join(f"{{{s}}}" for s in re.findall(r"\d+|[WUBRGCXYZS]", c["mana_cost"])),
                                          "type": c["type_line"], "img": url, "art": url, "custom": True}
        except Exception as ex:  # noqa: BLE001 - only custom cards lose their pictures
            print(f"portal: api: custom cards: {ex!r}", file=sys.stderr, flush=True)
    if len(_cards) > CACHE_MAX:
        _cards.clear()
    try:
        for by_printing in (True, False):  # an unknown printing falls back to the name
            ask = [c for c in cards if key(c) not in _cards and c["name"].lower() not in own]
            if by_printing:
                ask = [c for c in ask if c["set"] and c["number"]]
            if not ask:
                continue
            found = {}
            for p in lookup([{"set": c["set"], "collector_number": c["number"]} if by_printing
                             else {"name": c["name"].split(" // ")[0]} for c in ask]):
                names = [p.get("name", "")] + [f.get("name", "") for f in p.get("card_faces") or []]
                for k in [(p.get("set"), p.get("collector_number")), *(n.lower() for n in names)]:
                    found.setdefault(k, p)
            for c in ask:
                p = found.get((c["set"], c["number"]) if by_printing else c["name"].lower())
                if p:
                    _cards[key(c)] = _slim(p)
    except ValueError as ex:
        note = f"{ex} Some cards show without details."
    def picture(c):
        m = custom_cards.ART_ID.fullmatch(c["number"])
        return {"img": f"/feed/custom/art/{m[1]}.jpg"} if m else {}
    return [{**c, **(own.get(c["name"].lower()) or _cards.get(key(c)) or NO_CARD), **picture(c)} for c in cards], note


def get_decks(r: Req) -> dict:
    out, given, have = {"cockatrice": [], "synced": []}, r.portal.store.brackets(r.who), owned.counts(r.portal.store, r.who)
    for row in r.portal.store.decks(r.who):
        d = _summary(r, row, given, have)
        out["cockatrice" if d["source"] == "cockatrice" else "synced"].append(d)
    return out


MAX_LOOKUP = 1500


def get_covers(r: Req) -> dict:
    """{deck id: {art, colors}} for the tiles of /api/decks and /api/groups/decks: the commander's, else the whole deck's.
    Apart from those lists because after a restart it waits for Scryfall."""
    decks, key = {}, lambda c: (c["name"], c["set"], c["number"])
    for row in [*r.portal.store.decks(r.who), *(row for _gid, _m, row in friends.shared(r))]:
        cards, names = cod_cards(row[3]), deck_tools.commanders(row[3])
        lead = [c for c in cards if c["commander"] or deck_tools._front(c["name"]) in names]
        decks[row[0]] = (bool(lead), lead or [c for c in cards if not c["side"]])
    # shortcut: at most MAX_LOOKUP cards, commanders first; when more decks have none, keep the covers in a table.
    ask = {key(c): c for _lead, cards in sorted(decks.values(), key=lambda d: not d[0]) for c in cards}
    known = {key(c): c for c in card_data(list(ask.values())[:MAX_LOOKUP], r.portal.lookup, r.portal.custom)[0]}
    out = {}
    for deck_id, (_lead, cards) in decks.items():
        cards = [known[key(c)] for c in cards if key(c) in known]
        cover = next((c for c in cards if c["art"] and "Land" not in c["type"]), None) or next((c for c in cards if c["art"]), NO_CARD)
        out[deck_id] = {"art": cover["art"], "colors": "".join(x for x in "WUBRG" if any(x in c["colors"] for c in cards))}
    return {"covers": out}


def get_deck(r: Req, deck_id: str) -> dict:
    row = next((x for x in r.portal.store.decks(r.who) if x[0] == int(deck_id)), None)  # the player's own only
    if not row:
        raise ApiError(404, "No such deck of yours.")
    return deck_page(r, row, r.portal.store.brackets(r.who))


def deck_page(r: Req, row: tuple, given: dict) -> dict:
    """A whole deck with its cards' details, and how many of each the one asking owns."""
    have = owned.counts(r.portal.store, r.who)
    s = _summary(r, row, given, have)
    cards, note = card_data(cod_cards(row[3]), r.portal.lookup, r.portal.custom)
    if have is not None:
        cards = [{**c, "owned": c["qty"] if deck_tools._front(c["name"]) in owned.BASICS else have.get(deck_tools._front(c["name"]), 0)} for c in cards]
    return {**s, "count": s["cards"], "cards": cards, "note": note}


# ── routing ─────────────────────────────────────────────────────────────────

# (method, path after /api/, function, largest body)
import forge  # noqa: E402 - it needs ApiError
import now  # noqa: E402

ROUTES = [
    ("GET", r"me", get_me, 0),
    ("GET", r"decks", get_decks, 0),
    ("GET", r"decks/(\d{1,10})", get_deck, 0),
    ("GET", r"decks/covers", get_covers, 0),
    ("POST", r"decks", deck_tools.post_deck, MAX_BODY),
    ("GET", r"decks/search", deck_tools.get_search, 0),
    ("GET", r"decks/public", deck_tools.get_public, 0),
    ("POST", r"decks/bracket", deck_tools.post_bracket, MAX_BODY),
    ("POST", r"decks/(\d{1,10})", deck_tools.post_edit, MAX_BODY),
    ("POST", r"decks/(\d{1,10})/unfollow", deck_tools.post_unfollow, MAX_BODY),
    ("GET", r"decks/(\d{1,10})/owned", owned.get_deck_owned, 0),
    ("GET", r"owned", owned.get_owned, 0),
    ("GET", r"owned/progress", owned.get_progress, 0),
    ("POST", r"owned", owned.post_owned, MAX_BODY),
    ("GET", r"owned/cards", owned.get_cards, 0),
    ("POST", r"owned/check", owned.post_check, MAX_BODY),
    ("POST", r"owned/([0-9a-f]{12})/sync", owned.post_sync, MAX_BODY),
    ("PUT", r"owned/([0-9a-f]{12})", owned.put_owned, MAX_BODY),
    ("DELETE", r"owned/([0-9a-f]{12})", owned.delete_owned, MAX_BODY),
    ("GET", r"card", owned.get_card, 0),
    ("GET", r"printings", deck_tools.get_printings, 0),
    ("POST", r"printings", deck_tools.post_printing, MAX_BODY),
    ("GET", r"brewers", get_brewers, 0),
    ("GET", r"avatar/([0-9a-f]{20})", get_avatar, 0),
    ("PUT", r"settings", put_settings, MAX_BODY),
    ("GET", r"subscriptions", get_subscriptions, 0),
    ("POST", r"subscriptions", post_subscription, MAX_BODY),
    ("DELETE", r"subscriptions", delete_subscription, MAX_BODY),
    ("POST", r"moxfield/sync", post_sync, MAX_BODY),
    ("POST", r"moxfield/sync/(\d{1,10})", post_sync_deck, MAX_BODY),
    ("POST", r"account/(create|link|password)", post_account, MAX_BODY),
    ("POST", r"avatar", post_avatar, custom_cards.MAX_IMAGE + MAX_BODY),
    ("GET", r"catalog", cards_api.get_catalog, 0),
    ("POST", r"catalog/custom", cards_api.post_entry, MAX_BODY),
    ("DELETE", r"catalog/custom", cards_api.delete_entry, MAX_BODY),
    ("POST", r"catalog/sets", cards_api.post_set, MAX_BODY),
    ("GET", r"cards", cards_api.get_community, 0),
    ("POST", r"cards", cards_api.post_card, custom_cards.MAX_IMAGE + MAX_BODY),
    ("GET", r"cards/mine", cards_api.get_mine, 0),
    ("GET", r"cards/chat", cards_api.get_chat, 0),
    ("POST", r"cards/chat", cards_api.post_chat, 4 * MAX_BODY),
    ("GET", r"cards/maker", cards_api.get_maker, 0),
    ("POST", r"cards/maker", cards_api.post_maker, MAX_BODY),
    ("POST", r"cards/ai", ai_cards.post_ai_card, MAX_BODY),
    ("POST", r"cards/ai/art", ai_cards.post_ai_art, ai_cards.MAX_DOWNLOAD + MAX_BODY),
    ("POST", r"cards/art", cards_api.post_art, custom_cards.MAX_IMAGE + MAX_BODY),
    ("GET", r"cards/art/([0-9a-f]{12}-[0-9a-f]{16}\.(?:png|jpg))", cards_api.get_art, 0),
    ("GET", r"cards/([0-9a-f]{16})", cards_api.get_card, 0),
    ("POST", r"cards/([0-9a-f]{16})", cards_api.post_card, custom_cards.MAX_IMAGE + MAX_BODY),
    ("DELETE", r"cards/([0-9a-f]{16})", cards_api.delete_card, MAX_BODY),
    ("POST", r"cards/([0-9a-f]{16})/hidden", cards_api.post_hidden, MAX_BODY),
    ("GET", r"proxies", proxies.get_sheets, 0),
    ("POST", r"proxies/paste", proxies.post_paste, MAX_BODY),
    ("GET", r"proxies/(\d{1,10}|custom|paste)", proxies.get_sheet, 0),
    ("PUT", r"proxies/(\d{1,10}|custom|paste)", proxies.put_sheet, MAX_BODY),
    ("POST", r"proxies/(\d{1,10}|custom|paste)/add", proxies.post_add, MAX_BODY),
    ("POST", r"proxies/(\d{1,10}|custom|paste)/order", proxies.post_order, MAX_BODY),
    ("GET", r"bans", bans.get_bans, 0),
    ("POST", r"bans", bans.post_ban, MAX_BODY),
    ("DELETE", r"bans", bans.delete_ban, MAX_BODY),
    ("GET", r"bots", bots.get_bots, 0),
    ("POST", r"bots/([A-Za-z0-9_.-]{3,35})", bots.post_bot, MAX_BODY),
    ("POST", r"bot/order", bots.post_order, MAX_BODY),
    ("GET", r"now", now.get_now, 0),
    ("GET", r"convoke", convoke.get_convoke, 0),
    ("POST", r"convoke", convoke.post_convoke, MAX_BODY),
    ("DELETE", r"convoke", convoke.delete_convoke, MAX_BODY),
    ("GET", r"forge", forge.get_forge, 0),
    ("POST", r"forge/stop", forge.post_stop, MAX_BODY),
    ("POST", r"forge/tests", forge.post_test, MAX_BODY),
    ("GET", r"groups", friends.get_groups, 0),
    ("POST", r"groups", friends.post_group, MAX_BODY),
    ("POST", r"groups/join", friends.post_join, MAX_BODY),
    ("PUT", r"groups/share", friends.put_share, MAX_BODY),
    ("POST", r"groups/(\d{1,10})/(leave|invite|revoke)", friends.post_action, MAX_BODY),
    ("GET", r"groups/decks", friends.get_shared_decks, 0),
    ("GET", r"groups/(\d{1,10})/feed", friends.get_feed, 0),
    ("GET", r"groups/(\d{1,10})/decks/(\d{1,10})", friends.get_friend_deck, 0),
    ("GET", r"groups/(\d{1,10})/replays/(\d{1,10})", friends.get_replay, 0),
]


def _body(h, limit: int) -> dict:
    n = int(h.headers.get("Content-Length", 0) or 0)
    if not 0 <= n <= limit:
        raise ApiError(413, "That is too large.")
    if not n:
        return {}
    ctype = h.headers.get("Content-Type", "")
    data = h.rfile.read(n)
    if ctype.startswith("multipart/form-data"):
        return custom_cards.parse_form(ctype, data)
    if ctype.startswith("application/json"):
        body = json.loads(data)
        if isinstance(body, dict):
            return body
        raise ApiError(400, "Send a JSON object.")
    raise ApiError(415, "Send JSON or multipart.")


def handle(h, portal, method: str, who: str, display: str, email: str, is_admin: bool | None) -> tuple:
    """(status, body bytes, content type) for a request under /api/."""
    url = urllib.parse.urlsplit(h.path)
    path = url.path.removeprefix("/api/")
    try:
        for verb, pattern, fn, limit in ROUTES:
            m = re.fullmatch(pattern, path)
            if m and verb == method:
                query = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
                body = _body(h, limit) if method != "GET" else {}
                out = fn(Req(portal, who, display, email, is_admin, query, body), *m.groups())
                if isinstance(out, Raw):
                    return 200, out.body, out.ctype
                return 200, json.dumps(out).encode(), "application/json"
        raise ApiError(404, "No such endpoint.")
    except ApiError as ex:
        code, message = ex.code, str(ex)
    except custom_cards.CardError as ex:
        code, message = ex.code, str(ex)
    except ValueError:
        code, message = 400, "That request could not be read."
    except Exception as ex:  # noqa: BLE001 - one bad request must not kill the server
        print(f"portal: api: {path}: {ex!r}", file=sys.stderr, flush=True)
        code, message = 500, "Server error. Try again, or tell an admin."
    return code, json.dumps({"error": message}).encode(), "application/json"
