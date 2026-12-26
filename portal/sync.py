"""Authentik is the source of truth for players' accounts (FLEET-27); this is servatrice's side of it.

Authentik (on every password, group, active and delete change) POSTs JSON to /sync with a shared bearer secret.
It never sends the password: only servatrice's own salted hash of it (see compute_hash in portal.py).

  {"user", "check": true}  -> {"free"}: may a new sign-up take this name?
  {"user", "hash"?, "member"?, "keep"?, "active"?, "deleted"?} -> {"linked", "name"}

The linked account gets the hash. A member (group mtg) with none gets one made under their Authentik name, never
an existing account. keep: a sign-up not yet in mtg, whose hash is held until they are. An account this disabled
is enabled again when Authentik says so; one an admin banned here stays banned.
"""
import json
import re
import secrets

import portal as P

HASH = re.compile(r"[0-9A-Za-z]{16}[A-Za-z0-9+/]{86}==")
MAX_BODY = 4096


def migrate(store) -> None:
    store._q("ultra_mtg", "CREATE TABLE IF NOT EXISTS sync_state ("
             " authentik_user VARCHAR(150) COLLATE utf8mb4_bin PRIMARY KEY,"
             " pending_hash VARCHAR(120), disabled TINYINT NOT NULL DEFAULT 0)")


def apply(portal, msg: dict) -> dict:
    store, who = portal.store, msg["user"]
    if not isinstance(who, str) or not who:
        raise ValueError("no user")

    def free():
        return P.valid_name(who) and store.user_hash(who) is None and not store.owner_of(who)

    if msg.get("check"):
        return {"free": free()}
    pwhash = msg.get("hash")
    if pwhash is not None and not HASH.fullmatch(str(pwhash)):
        raise ValueError("bad hash")
    name = store.link_of(who)
    if who in portal.cfg.get("bots", []):
        return {"linked": bool(name), "name": name}
    pending, disabled = store.sync_state(who)
    if msg.get("deleted"):
        # Unlinked as well as disabled: the next person under this name must not inherit the account.
        if name:
            store.set_flag(name, "active", 0)
            store.unlink_name(name)
        store.set_sync_state(who, None, False)
        return {"linked": False, "name": name}
    if pwhash and name:
        if store.user_hash(name) is None:
            store.create_user(name, pwhash, "")  # an admin deleted it here
        else:
            store.set_hash(name, pwhash)
    elif pwhash and (msg.get("member") or msg.get("keep")):
        pending = pwhash
    if not name and msg.get("member") and pending and free():
        store.create_user(who, pending, "")
        store.link(who, who)
        name = who
    if name:
        pending = None
        if msg.get("active") is False and store.set_flag(name, "active", 0):
            disabled = True
        elif msg.get("active") is True and disabled:
            store.set_flag(name, "active", 1)
            disabled = False
    store.set_sync_state(who, pending, disabled)
    return {"linked": bool(name), "name": name}


def handle(portal, authorization: str, body: bytes) -> tuple:
    """(status, body bytes, content type) for POST /sync."""
    try:
        with open(portal.cfg["syncSecretFile"], encoding="utf-8") as f:
            secret = f.read().strip()
    except (KeyError, OSError):
        return 404, b"{}", "application/json"
    if not secret or not secrets.compare_digest((authorization or "").encode(), f"Bearer {secret}".encode()):
        return 401, b"{}", "application/json"
    try:
        out = apply(portal, json.loads(body))
    except (ValueError, KeyError, TypeError) as ex:
        return 400, json.dumps({"error": str(ex)}).encode(), "application/json"
    return 200, json.dumps(out).encode(), "application/json"
