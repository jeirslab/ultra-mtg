"""Admins ban players: rows in servatrice's own cockatrice_bans, which it checks at every login.

The ban is placed by servatrice's moderator command (BAN_FROM_SERVER), because that also disconnects a player
who is online. The portal sends it as its own moderator account, over the native protocol on localhost, with a
new password each time. In the row, visible_reason is what the player is told and reason is the admin who did it.
A player's ban covers their AI seat too (plugin.py). Not `active`: an Authentik push would undo that (sync.py).
"""
import socket
import struct
import sys
import threading

import api
import plugin
import portal as P

MOD = "portal-mod"  # the portal's moderator account, linked to itself so no player can take it
MAX_MINUTES = 10 * 365 * 24 * 60
MAX_REASON = 255
_lock = threading.Lock()  # one login of MOD at a time


def migrate(store) -> None:
    store._q("ultra_mtg", "CREATE TABLE IF NOT EXISTS seen_admins ("
             " authentik_user VARCHAR(150) COLLATE utf8mb4_bin PRIMARY KEY)")


# ── servatrice's protocol: just enough protobuf for a login and a ban ───────

def _varint(n: int) -> bytes:
    out = bytearray()
    while n > 0x7F:
        out.append(n & 0x7F | 0x80)
        n >>= 7
    out.append(n)
    return bytes(out)


def _field(number: int, value) -> bytes:
    if isinstance(value, int):
        return _varint(number << 3) + _varint(value)
    value = value.encode() if isinstance(value, str) else value
    return _varint(number << 3 | 2) + _varint(len(value)) + value


def _fields(data: bytes) -> dict:
    """{field number: int or bytes} of a message; only the two wire types a Response uses."""
    out, i = {}, 0

    def varint():
        nonlocal i
        n = shift = 0
        while True:
            b = data[i]
            i, n, shift = i + 1, n | (b & 0x7F) << shift, shift + 7
            if not b & 0x80:
                return n

    while i < len(data):
        key = varint()
        if key & 7 == 0:
            out[key >> 3] = varint()
        elif key & 7 == 2:
            size = varint()
            out[key >> 3], i = data[i:i + size], i + size
        else:
            break
    return out


def login_command(cmd_id: int, name: str, password: str) -> bytes:
    login = _field(1, name) + _field(2, password)
    return _field(1, cmd_id) + _field(100, _field(1001, login))  # SessionCommand.Command_Login


def ban_command(cmd_id: int, name: str, minutes: int, by: str, reason: str) -> bytes:
    ban = _field(1, name) + _field(3, minutes) + _field(4, by) + _field(5, reason)
    return _field(1, cmd_id) + _field(103, _field(1000, ban))  # ModeratorCommand.Command_BanFromServer


class Servatrice:
    """A logged-in moderator session."""

    def __init__(self, port: int, password: str):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=10)
        self.n = 0
        try:
            greeting = b""
            while not greeting.endswith(b'version="14">'):  # the XML preamble old clients expect
                greeting += self._read(1)
                if len(greeting) > 200:
                    raise OSError("not a servatrice")
            self._send(b"")  # the handshake: a command without an id
            self._call(login_command, MOD, password)
        except BaseException:
            self.sock.close()
            raise

    def _read(self, n: int) -> bytes:
        data = b""
        while len(data) < n:
            got = self.sock.recv(n - len(data))
            if not got:
                raise OSError("servatrice closed the connection")
            data += got
        return data

    def _send(self, message: bytes) -> None:
        self.sock.sendall(struct.pack(">I", len(message)) + message)

    def _call(self, command, *args) -> None:
        self.n += 1
        self._send(command(self.n, *args))
        while True:  # events arrive in between
            message = _fields(self._read(struct.unpack(">I", self._read(4))[0]))
            response = _fields(message.get(2, b""))
            if response.get(1) == self.n:
                if response.get(2) != 1:  # RespOk
                    raise OSError(f"servatrice answered {response.get(2)}")
                return

    def ban(self, name: str, minutes: int, by: str, reason: str) -> None:
        self._call(ban_command, name, minutes, by, reason)

    def close(self) -> None:
        self.sock.close()


def moderator(portal) -> Servatrice:
    store, password = portal.store, P.gen_salt(32)
    if store.owner_of(MOD) not in (None, MOD):
        raise OSError(f"{MOD} is a player's account")
    hashed = P.compute_hash(password, P.gen_salt())
    if store.user_hash(MOD) is None:
        store.create_user(MOD, hashed, "")
    else:
        store.set_hash(MOD, hashed)
    if store.owner_of(MOD) is None:
        store.link(MOD, MOD)
    store.set_flag(MOD, "admin", 2)  # moderator
    store.set_flag(MOD, "active", 1)
    return Servatrice(int(portal.cfg.get("servatricePort", 4747)), password)


# ── who ─────────────────────────────────────────────────────────────────────

def of_player(portal, who: str):
    """The running ban on this Authentik user's account or AI seat, or None."""
    for name in (portal.store.link_of(who), plugin.seat_of(portal.store, who)):
        ban = name and portal.store.ban_of(name)
        if ban:
            return ban
    return None


def _names(portal, name: str) -> tuple:
    """(owner, every account of that player) for an account name."""
    store = portal.store
    owner = store.owner_of(name) or plugin.seat_owner(store, name)
    names = [name]
    if owner:
        for other in (store.link_of(owner), plugin.seat_of(store, owner)):
            if other and other.lower() not in (n.lower() for n in names):
                names.append(other)
    return owner, names


def _protected(portal, who: str, name: str):
    """Why this account cannot be banned by `who`, or None."""
    store = portal.store
    owner, names = _names(portal, name)
    mine = {n.lower() for n in (store.link_of(who), plugin.seat_of(store, who)) if n}
    if owner == who or mine & {n.lower() for n in names}:
        return "You cannot ban yourself."
    special = {n.lower() for n in [MOD, *portal.cfg.get("bots", [])]}
    if special & {n.lower() for n in names}:
        return "Bot and service accounts cannot be banned."
    admins = {n.lower() for n, adm, *_ in store.users() if adm}
    if (owner and store.is_seen_admin(owner)) or admins & {n.lower() for n in names}:
        return "Admins cannot be banned."
    return None


# ── the API ─────────────────────────────────────────────────────────────────

def _admin(r) -> None:
    if not r.is_admin:
        raise api.ApiError(403, "Admins only.")


def get_bans(r) -> dict:
    _admin(r)
    return {"bans": r.portal.store.bans(),
            "players": [n for n, *_ in r.portal.store.users() if not _protected(r.portal, r.who, n)]}


def _target(r) -> str:
    """The account's name as stored: servatrice finds the online player by the exact spelling."""
    name = r.body.get("name")
    if not isinstance(name, str):
        raise api.ApiError(400, "Choose a player.")
    found = next((n for n, *_ in r.portal.store.users() if n.lower() == name.strip().lower()), None)
    if found is None:
        raise api.ApiError(404, "No such player.")
    return found


def post_ban(r) -> dict:
    _admin(r)
    name = _target(r)
    minutes, reason = r.body.get("minutes"), r.body.get("reason")
    if type(minutes) is not int or not 0 <= minutes <= MAX_MINUTES:
        raise api.ApiError(400, "Choose how long: minutes, or 0 for permanent.")
    if not isinstance(reason, str) or not 0 < len(reason := reason.strip()) <= MAX_REASON:
        raise api.ApiError(400, f"Give a reason of at most {MAX_REASON} characters.")
    if why := _protected(r.portal, r.who, name):
        raise api.ApiError(400, why)
    _, names = _names(r.portal, name)
    try:
        with _lock:
            server = moderator(r.portal)
            try:
                for n in names:
                    r.portal.store.lift_ban(n)  # one row a name; two in one second would clash
                    server.ban(n, minutes, r.who, reason)
                    if not r.portal.store.ban_of(n):  # servatrice says Ok even if its INSERT failed
                        raise OSError(f"no ban row for {n}")
            finally:
                server.close()
    except OSError as ex:
        print(f"portal: ban {name}: {ex!r}", file=sys.stderr, flush=True)
        raise api.ApiError(503, "The game server did not take the ban. Try again.") from ex
    return {"message": f"{' and '.join(names)} banned."}


def delete_ban(r) -> dict:
    _admin(r)
    name = r.body.get("name")
    if not isinstance(name, str) or not r.portal.store.ban_of(name):
        raise api.ApiError(404, "No such ban.")
    _, names = _names(r.portal, name)  # by the ban's name: it outlives a deleted account
    for n in names:
        r.portal.store.lift_ban(n)
    return {"message": f"Ban on {' and '.join(names)} lifted."}
