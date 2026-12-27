"""The Claude Code plugin's side of the portal (LAB-17): the player's AI seat.

The plugin signs the player in to Authentik with a device code (client ultra-mtg-cli) and calls these with that
access token. Caddy serves /plugin/* without forward-auth (and drops callers' X-Authentik-* headers); the token
is checked here against Authentik's userinfo, and the player must be in one of `pluginGroups`.

  GET  /plugin/whoami   {user, name, cockatrice, seat, server}: who the token is, their own Cockatrice account and AI seat
  POST /plugin/seat     the same, and the AI seat's password: makes the seat (<name>-ai) on the first call, and
                        sets a new password on every call, so only the plugin that asked last holds it
  GET  /plugin/decks    {decks: [{name, commander, subscribed, cod}]}: the player's own saved decks, for the AI to play one

The AI seat is a second Cockatrice account per player, kept apart from `accounts` (a player's own login), so
the player's Claude Code can sit at a table as an opponent while the player plays as themselves.
"""
import json
import secrets
import string
import urllib.error
import urllib.request

import portal as P

SUFFIX = "-ai"


class PluginError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


def migrate(store) -> None:
    store._q("ultra_mtg",
             "CREATE TABLE IF NOT EXISTS ai_seats ("
             " authentik_user VARCHAR(150) PRIMARY KEY,"
             " cockatrice_name VARCHAR(35) NOT NULL UNIQUE,"
             " created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP)")


def seat_of(store, who: str):
    _, rows = store._q("ultra_mtg", "SELECT cockatrice_name FROM ai_seats WHERE authentik_user=%s", (who,))
    return rows[0][0] if rows else None


def is_seat(store, name: str) -> bool:
    _, rows = store._q("ultra_mtg", "SELECT 1 FROM ai_seats WHERE cockatrice_name=%s", (name,))
    return bool(rows)


def seat_owner(store, name: str):
    _, rows = store._q("ultra_mtg", "SELECT authentik_user FROM ai_seats WHERE cockatrice_name=%s", (name,))
    return rows[0][0] if rows else None


def userinfo(url: str, token: str) -> dict:
    """Authentik's answer for this access token; PluginError 401 when it is not a live token."""
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.load(r)
    except urllib.error.HTTPError as ex:
        if ex.code in (401, 403):
            raise PluginError(401, "The sign-in has expired or is not valid. Run the plugin's login again.") from None
        raise PluginError(502, "Authentik did not answer. Try again in a minute.") from None
    except (urllib.error.URLError, TimeoutError, ValueError):
        raise PluginError(502, "Authentik did not answer. Try again in a minute.") from None


def player(cfg: dict, authorization: str, fetch=None) -> tuple:
    """(Authentik username, display name) of the bearer, if they may use the plugin."""
    kind, _, token = (authorization or "").partition(" ")
    if kind.lower() != "bearer" or not token.strip():
        raise PluginError(401, "Sign in first: the plugin sends an Authentik access token.")
    if not cfg.get("pluginUserinfoUrl"):
        raise PluginError(503, "The Claude Code plugin is not switched on here.")
    info = (fetch or userinfo)(cfg["pluginUserinfoUrl"], token.strip())
    who = str(info.get("preferred_username") or "")
    if not who:
        raise PluginError(401, "That sign-in has no username.")
    if not set(info.get("groups") or []) & set(cfg.get("pluginGroups") or []):
        raise PluginError(403, "Your account is not allowed to play here yet. Ask the server's owner.")
    return who, str(info.get("name") or who)


def seat_name(store, who: str) -> str:
    """The seat's Cockatrice name: the player's own Cockatrice name (or Authentik username) and -ai."""
    base = store.link_of(who) or who
    base = "".join(c for c in base if c.isalnum() or c in "_.-").lstrip("_.-") or "player"
    return base[: P.MAX_NAME - len(SUFFIX)] + SUFFIX


def new_password(n: int = 24) -> str:
    return "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(n))


def describe(portal, who: str, display: str) -> dict:
    c = portal.cfg
    return {"user": who, "name": display, "cockatrice": portal.store.link_of(who), "seat": seat_of(portal.store, who),
            "server": {"host": c.get("playHost", ""), "port": 443, "room": c.get("roomName", "")}}


def post_seat(portal, who: str, display: str) -> dict:
    store, password = portal.store, new_password()
    name = seat_of(store, who)
    if name is None:
        name = seat_name(store, who)
        if not P.valid_name(name):
            raise PluginError(409, f"Could not make a Cockatrice name for your AI seat from {who!r}.")
        if store.user_hash(name) is not None:
            raise PluginError(409, f"The name {name} is already taken by another account. Ask the server's owner.")
        store.create_user(name, P.compute_hash(password, P.gen_salt()), "")
        store._q("ultra_mtg", "INSERT INTO ai_seats (authentik_user, cockatrice_name) VALUES (%s,%s)", (who, name))
    elif not store.set_hash(name, P.compute_hash(password, P.gen_salt())):
        # The seat's Cockatrice account was deleted (an admin did): make it again under the same name.
        store.create_user(name, P.compute_hash(password, P.gen_salt()), "")
    out = describe(portal, who, display)
    out["password"] = password
    return out


def decks(portal, who: str) -> dict:
    import ai  # imports portal
    read = ((ai.cod_to_deck(cod, name, {}), cod, source) for _, name, _, cod, source in portal.store.decks(who))
    return {"decks": [{"name": d["name"], "commander": bool(d["commanders"]), "subscribed": ":" in (source or ""), "cod": cod}
                      for d, cod, source in read if d]}


def handle(portal, method: str, path: str, authorization: str) -> tuple:
    """(status, body bytes, content type) for a request under /plugin/."""
    try:
        if (method, path) not in (("GET", "/plugin/whoami"), ("GET", "/plugin/decks"), ("POST", "/plugin/seat")):
            raise PluginError(404, "No such endpoint.")
        who, display = player(portal.cfg, authorization)
        import bans  # imports this module
        if ban := bans.of_player(portal, who):
            raise PluginError(403, f"You are banned: {ban['reason']}")
        if path == "/plugin/decks":
            out = decks(portal, who)
        else:
            out = describe(portal, who, display) if method == "GET" else post_seat(portal, who, display)
        return 200, json.dumps(out).encode(), "application/json"
    except PluginError as ex:
        return ex.code, json.dumps({"error": str(ex)}).encode(), "application/json"
