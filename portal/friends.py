"""Friend groups and the home feed (LAB-33). Groups are the portal's own, not Authentik's.

  GET  /api/groups                  the player's groups, members and invite tokens, and what they share
  POST /api/groups         {name}
  POST /api/groups/join    {token, preview}   preview: only say which group the invite is for
  PUT  /api/groups/share   {results, replays, cards, decks}
  POST /api/groups/<id>/leave
  POST /api/groups/<id>/invite      a new invite link, the old one stops working (owner)
  POST /api/groups/<id>/revoke      no invite link until a new one is made (owner)
  GET  /api/groups/<id>/feed?kind=&page=&per=  what the members did, newest first, members only: kind games, decks
                                    or cards (all when empty), page from 0, per at most 100 (40); {events, more}
  GET  /api/groups/<id>/decks/<id>  a member's deck, if they share decks
  GET  /api/groups/<id>/replays/<game id>  a game's replay (.cor, for desktop Cockatrice), if a member in it shares replays

The feed holds what the server records: games, decks saved and custom cards made. A game's players, decks and winner
come from its match log (nix/match-log.patch): a deck by its hash, the winner the one player left who has not
conceded, by the button or by saying only "concede" in chat. A replay is omniscient: every hand, once the game is over.
"""
import datetime
import hashlib
import json
import os
import re
import secrets
import xml.etree.ElementTree as ET

# what a member can show their groups, and whether they do before choosing: everything (LAB-60, the owner's call)
SHARE = {"results": True, "replays": True, "cards": True, "decks": True}
MAX_GROUPS, MAX_MEMBERS, FEED_LIMIT = 20, 50, 40
FEED_KINDS, FEED_DEPTH = ("games", "decks", "cards"), 5000  # how far back paging reaches
# LAB-60: the first group, made once with everyone who had an account then. Leaving it later sticks.
FIRST_GROUP, FIRST_OWNER = "Closeted Magical Gays", "jeirmeister"
# a whole chat message that concedes; "don't concede yet" or "should I concede?" do not
CONCEDE = re.compile(r"\s*(gg[\s,.!]*)?(i\s+)?concede[sd]?[\s.!]*", re.I)


def migrate(store) -> None:
    store._q("ultra_mtg",
             "CREATE TABLE IF NOT EXISTS friend_groups ("
             " id BIGINT PRIMARY KEY, name VARCHAR(60) NOT NULL, owner VARCHAR(150) NOT NULL,"
             " token CHAR(32) NULL UNIQUE)")
    store._q("ultra_mtg",
             "CREATE TABLE IF NOT EXISTS friend_members ("
             " group_id BIGINT NOT NULL, authentik_user VARCHAR(150) NOT NULL,"
             " joined_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY (group_id, authentik_user))")


def bootstrap(store, bots=()) -> None:
    """Make FIRST_GROUP once, with every person linked to a Cockatrice account (not bots or the moderator)."""
    import bans
    if store.settings_of("").get("first_group"):
        return
    people = sorted({u for u, _ in _q(store, "SELECT authentik_user, cockatrice_name FROM accounts")}
                    - set(bots) - {bans.MOD})
    if FIRST_OWNER not in people:
        return  # nobody to own it yet; tried again at the next start
    gid = secrets.randbits(31) + 1
    _q(store, "INSERT INTO friend_groups (id, name, owner, token) VALUES (%s,%s,%s,%s)",
       (gid, FIRST_GROUP, FIRST_OWNER, secrets.token_urlsafe(24)))
    for who in people:
        _q(store, "INSERT INTO friend_members (group_id, authentik_user) VALUES (%s,%s)", (gid, who))
    store.set_setting("", "first_group", str(gid))


def deck_hash(content: str) -> str:
    """Cockatrice's hash of a .cod deck (DecklistNodeTree::computeDeckHash), as servatrice puts it in the match log."""
    cards = []
    for zone in ET.fromstring(content.encode("utf-8")).iter("zone"):
        if zone.get("name") in ("main", "side"):
            prefix = "SB:" if zone.get("name") == "side" else ""
            for c in zone.iter("card"):
                cards += [prefix + (c.get("name") or "").lower()] * int(c.get("number") or 1)
    n = int.from_bytes(hashlib.sha1(";".join(sorted(cards)).encode("utf-8")).digest()[:5], "big")
    digits = ""
    while n:
        n, d = divmod(n, 32)
        digits = "0123456789abcdefghijklmnopqrstuv"[d] + digits
    return digits.rjust(8, "0")


def outcome(path: str) -> dict:
    """{"players": [{name, deck hash, commanders}] in seat order, "winner": name or None} of a game's match log."""
    seats, conceded = {}, set()
    with open(path, encoding="utf-8") as f:
        for text in f:
            try:
                events = json.loads(text)["events"]
            except (ValueError, KeyError):  # the line being written now
                continue
            for e in events:
                kind, v, pid = e.get("type"), e.get("v") or {}, e.get("player_id", 0)
                props = v.get("player_properties") or {}
                if kind == "Event_Join" and not props.get("spectator"):
                    seats[props.get("player_id", 0)] = {"name": props["user_info"]["name"], "deck": None, "commanders": []}
                elif kind == "Event_PlayerPropertiesChanged" and pid in seats:
                    seats[pid]["deck"] = props.get("deck_hash") or seats[pid]["deck"]
                    if "conceded" in props:
                        (conceded.add if props["conceded"] else conceded.discard)(pid)
                elif kind == "Event_GameSay" and pid in seats and CONCEDE.fullmatch(v.get("message", "")):
                    conceded.add(pid)
                elif kind == "Event_GameStateChanged":
                    for p in v.get("player_list", []):
                        seat = seats.get(p.get("properties", {}).get("player_id", 0))
                        named = [c["name"] for z in p.get("zone_list", []) if z.get("name") == "command"
                                 for c in z.get("card_list", []) if c.get("name")]
                        if seat and named:
                            seat["commanders"] = named
    standing = [s["name"] for pid, s in seats.items() if pid not in conceded]
    return {"players": list(seats.values()), "winner": standing[0] if len(seats) > 1 and len(standing) == 1 else None}


def _q(store, sql, args=()):
    return store._q("ultra_mtg", sql, args)[1]


def _marks(values) -> str:
    return ",".join(["%s"] * len(values))


def shares(store, who: str) -> dict:
    saved = store.settings_of(who)
    return {k: saved.get("share_" + k, "1" if on else "0") == "1" for k, on in SHARE.items()}


def _groups_of(store, who: str) -> list:
    return _q(store, "SELECT g.id, g.name, g.owner, g.token FROM friend_groups g JOIN friend_members m"
                     " ON m.group_id=g.id WHERE m.authentik_user=%s ORDER BY m.joined_at, g.name", (who,))


def _members(store, gid: int) -> list:
    rows = _q(store, "SELECT authentik_user FROM friend_members WHERE group_id=%s ORDER BY joined_at, authentik_user",
              (gid,))
    return [r[0] for r in rows]


def _mine(r, gid: int) -> list:
    """The group's members, only for one of them."""
    import api  # api imports this module
    members = _members(r.portal.store, gid)
    if r.who not in members:
        raise api.ApiError(404, "No such group of yours.")  # the same answer whether or not it exists
    return members


def _person(r, user: str) -> dict:
    import api
    return {"name": r.portal.store.link_of(user) or user, "avatar": api.avatar_url(r.portal, user),
            "you": user == r.who}


def get_groups(r) -> dict:
    store = r.portal.store
    return {"groups": [{"id": gid, "name": name, "owner": owner == r.who, "invite": token,
                        "members": [_person(r, m) for m in _members(store, gid)]}
                       for gid, name, owner, token in _groups_of(store, r.who)],
            "share": shares(store, r.who)}


def _room(r) -> None:
    import api
    if len(_groups_of(r.portal.store, r.who)) >= MAX_GROUPS:
        raise api.ApiError(400, f"At most {MAX_GROUPS} groups. Leave one first.")


def post_group(r) -> dict:
    import api
    name = " ".join(str(r.body.get("name") or "").split())
    if not 0 < len(name) <= 60:
        raise api.ApiError(400, "Give the group a name of up to 60 characters.")
    _room(r)
    gid = secrets.randbits(31) + 1  # random: a later group never takes a deleted one's id
    _q(r.portal.store, "INSERT INTO friend_groups (id, name, owner, token) VALUES (%s,%s,%s,%s)",
       (gid, name, r.who, secrets.token_urlsafe(24)))
    _q(r.portal.store, "INSERT INTO friend_members (group_id, authentik_user) VALUES (%s,%s)", (gid, r.who))
    return {"message": f"{name} is ready. Send your friends the invite link.", "id": gid}


def post_join(r) -> dict:
    import api
    store, token = r.portal.store, r.body.get("token")
    rows = (_q(store, "SELECT id, name, token FROM friend_groups WHERE token=%s", (token,))
            if isinstance(token, str) and len(token) == 32 and token.isascii() else [])
    # the column compares without case; the token does not
    if not rows or not secrets.compare_digest(rows[0][2], token):
        raise api.ApiError(404, "That invite link does not work any more. Ask for a new one.")
    gid, name, _ = rows[0]
    members = _members(store, gid)
    joined = r.who in members
    if not r.body.get("preview") and not joined:
        _room(r)
        if len(members) >= MAX_MEMBERS:
            raise api.ApiError(400, "That group is full.")
        _q(store, "INSERT INTO friend_members (group_id, authentik_user) VALUES (%s,%s)", (gid, r.who))
    return {"message": f"You are in {name}.", "name": name, "members": len(members), "joined": joined}


def post_action(r, group_id: str, action: str) -> dict:
    import api
    store, gid = r.portal.store, int(group_id)
    members = _mine(r, gid)
    owner, name = _q(store, "SELECT owner, name FROM friend_groups WHERE id=%s", (gid,))[0]
    if action == "leave":
        _q(store, "DELETE FROM friend_members WHERE group_id=%s AND authentik_user=%s", (gid, r.who))
        rest = [m for m in members if m != r.who]
        if not rest:
            _q(store, "DELETE FROM friend_groups WHERE id=%s", (gid,))
        elif owner == r.who:
            # the longest-standing member takes over, and the link the leaver may have handed out stops working
            _q(store, "UPDATE friend_groups SET owner=%s, token=NULL WHERE id=%s", (rest[0], gid))
        return {"message": f"You left {name}."}
    if owner != r.who:
        raise api.ApiError(403, "Only the group's owner can change the invite link.")
    token = secrets.token_urlsafe(24) if action == "invite" else None
    _q(store, "UPDATE friend_groups SET token=%s WHERE id=%s", (token, gid))
    return {"message": "New invite link made; the old one stopped working." if token else "Invite link revoked."}


def put_share(r) -> dict:
    import api
    if not all(isinstance(r.body.get(k), bool) for k in SHARE):
        raise api.ApiError(400, "That could not be read.")
    for k in SHARE:
        r.portal.store.set_setting(r.who, "share_" + k, "1" if r.body[k] else "0")
    return {"message": "Sharing saved."}


def _age(value) -> int:
    """Seconds since a DATETIME; the database is on this host and keeps its local time."""
    then = datetime.datetime.fromisoformat(str(value)[:19])
    return max(0, int((datetime.datetime.now() - then).total_seconds()))


def _deck_names(store, players: list) -> dict:
    """{(Cockatrice name in lower case, deck hash): deck name} of these players' saved decks."""
    if not players:
        return {}
    out = {}
    for owner, title, content in store._q("servatrice",
                                          "SELECT u.name, f.name, f.content FROM cockatrice_decklist_files f"
                                          " JOIN cockatrice_users u ON u.id=f.id_user"
                                          f" WHERE u.name IN ({_marks(players)})", tuple(players))[1]:
        try:
            out[(owner.lower(), deck_hash(content))] = title
        except (ET.ParseError, ValueError):
            continue
    return out


def _result(r, gid, known: dict, decks: dict) -> list:
    """[seats, result] from the game's match log; only members (known: lower-case name -> user) are named."""
    folder = r.portal.cfg.get("matchDir")
    try:
        game = outcome(os.path.join(folder, f"{int(gid)}.jsonl")) if folder else None
    except OSError:
        game = None
    if not game:
        return []
    seats = []
    for p in game["players"]:
        low = p["name"].lower()
        if low in known:
            deck = decks.get((low, p["deck"])) or " and ".join(p["commanders"])
            label = "you" if known[low] == r.who else p["name"]
            seats.append(f"{label} with {deck}" if deck else label)
    winner = (game["winner"] or "").lower()
    won = ("no result" if not winner else "you won" if known.get(winner) == r.who
           else f"{game['winner']} won" if winner in known else "someone else won")
    return [", ".join(seats), won]


def _games(r, members: list, share: dict, names: dict, n: int = FEED_LIMIT) -> list:
    """Games the members played. Only players who are in the group and share results are named."""
    store = r.portal.store
    sharers = {names[m].lower(): m for m in members if names[m] and share[m]["results"]}
    if not sharers:
        return []
    games = store._q("servatrice",
                     "SELECT g.id, g.descr, g.game_types, g.time_started FROM cockatrice_games g WHERE g.id IN"
                     f" (SELECT id_game FROM cockatrice_games_players WHERE player_name IN ({_marks(sharers)}))"
                     " AND g.time_finished IS NOT NULL AND g.time_started IS NOT NULL ORDER BY g.id DESC LIMIT %s",
                     (*[names[m] for m in sharers.values()], n))[1]
    if not games:
        return []
    ids = tuple(g[0] for g in games)
    players = {}
    for gid, name in store._q("servatrice", "SELECT id_game, player_name FROM cockatrice_games_players WHERE id_game"
                                            f" IN ({_marks(ids)})", ids)[1]:
        players.setdefault(int(gid), set()).add(name.lower())
    replays = {int(g) for (g,) in store._q("servatrice", "SELECT DISTINCT id_game FROM cockatrice_replays WHERE id_game"
                                                         f" IN ({_marks(ids)}) AND replay IS NOT NULL", ids)[1]}
    decks = _deck_names(store, [names[m] for m in sharers.values()])
    out, me = [], (names[r.who] or "").lower()
    for gid, descr, types, started in games:
        here = players.get(int(gid), set())
        if len(here) < 2:
            continue  # nobody played anybody
        friends_ = [m for name, m in sharers.items() if name in here]
        if not friends_:
            continue
        known = {names[m].lower(): m for m in friends_} | ({me: r.who} if me in here else {})
        actor = next((m for m in friends_ if m != r.who), r.who)
        shown = (["you"] if me in here and actor != r.who else []) + [names[m] for m in friends_ if m not in (actor, r.who)]
        others = len(here) - len(known)
        if others:
            shown.append("someone else" if others == 1 else f"{others} others")
        with_ = ", ".join(shown[:-1]) + (" and " if len(shown) > 1 else "") + shown[-1]
        detail = " · ".join(x for x in [descr, *_result(r, gid, known, decks)] if x)
        event = {"kind": "games", "user": actor, "age": _age(started),
                 "text": f"played a {types + ' ' if types else ''}game with {with_}", "detail": detail}
        if int(gid) in replays and any(share[m]["replays"] for m in friends_):
            event["replay"] = int(gid)
        out.append(event)
    return out


def get_replay(r, group_id: str, game_id: str):
    """The replay servatrice stored for a game a member who shares replays played in, as Cockatrice saves it (.cor)."""
    import api
    store = r.portal.store
    sharing = [n for m in _mine(r, int(group_id)) if (n := store.link_of(m)) and shares(store, m)["replays"]]
    rows = store._q("servatrice",
                    "SELECT replay FROM cockatrice_replays WHERE id_game=%s AND replay IS NOT NULL AND id_game IN"
                    f" (SELECT id_game FROM cockatrice_games_players WHERE player_name IN ({_marks(sharing)}))"
                    " ORDER BY id DESC LIMIT 1", (int(game_id), *sharing))[1] if sharing else []
    if not rows:
        raise api.ApiError(404, "No replay of that game is shared with this group.")
    return api.Raw(bytes(rows[0][0]), "application/octet-stream")


def _decks_saved(r, members: list, share: dict, names: dict, n: int = FEED_LIMIT) -> list:
    import api
    users = {names[m].lower(): m for m in members if names[m] and share[m]["decks"]}
    if not users:
        return []
    rows = r.portal.store._q("servatrice",
                             "SELECT f.id, f.name, f.upload_time, f.content, u.name FROM cockatrice_decklist_files f"
                             f" JOIN cockatrice_users u ON u.id=f.id_user LEFT JOIN ultra_mtg.moxfield_decks s ON s.file_id=f.id"
                             f" WHERE u.name IN ({_marks(users)}) AND (s.source IS NULL OR s.source NOT LIKE '%%:%%')"  # not creators' decks
                             " ORDER BY f.upload_time DESC, f.id DESC LIMIT %s",
                             (*[names[m] for m in users.values()], n))[1]
    return [{"kind": "decks", "user": users[owner.lower()], "age": _age(saved), "text": "saved a deck", "deck": deck_id,
             "detail": f"{name}, {sum(c['qty'] for c in api.cod_cards(content))} cards"}
            for deck_id, name, saved, content, owner in rows]


def _cards_made(r, members: list, share: dict, n: int = FEED_LIMIT) -> list:
    users = [m for m in members if share[m]["cards"]]
    if not users or not r.portal.custom.dir:
        return []
    rows = _q(r.portal.store, "SELECT id, owner, name, ext, created_at FROM custom_cards WHERE hidden=0 AND owner IN"
                              f" ({_marks(users)}) ORDER BY created_at DESC, id DESC LIMIT %s", (*users, n))
    return [{"kind": "cards", "user": owner, "age": _age(made), "text": "made a card", "card": name,
             "img": f"/feed/custom/pics/{card_id}.{ext}"} for card_id, owner, name, ext, made in rows]


def get_feed(r, group_id: str) -> dict:
    import api
    kind, page, per = r.query.get("kind", ""), int(r.query.get("page", 0)), int(r.query.get("per", FEED_LIMIT))
    if kind not in ("", *FEED_KINDS) or page < 0 or not 0 < per <= 100 or (page + 1) * per > FEED_DEPTH:
        raise api.ApiError(400, "That page of the feed could not be read.")
    members = _mine(r, int(group_id))
    share = {m: shares(r.portal.store, m) for m in members}
    names = {m: r.portal.store.link_of(m) for m in members}
    n = (page + 1) * per + 1  # each kind, enough for this page and to tell whether another follows
    events = ((_games(r, members, share, names, n) if kind in ("", "games") else [])
              + (_decks_saved(r, members, share, names, n) if kind in ("", "decks") else [])
              + (_cards_made(r, members, share, n) if kind in ("", "cards") else []))
    events.sort(key=lambda e: e["age"])
    people = {m: _person(r, m) for m in members}
    out = []
    for e in events[page * per:(page + 1) * per]:
        user = e.pop("user")  # the Authentik username stays here
        out.append({**e, "who": people[user]["name"], "avatar": people[user]["avatar"]})
    return {"events": out, "more": len(events) > (page + 1) * per}


def shared(r) -> list:
    """(group, member, deck row) of the decks friends in your groups share, a friend in two groups once. Not the decks of
    creators they subscribe to."""
    store, out, seen = r.portal.store, [], {r.who}
    for gid, _name, _owner, _token in _groups_of(store, r.who):
        for m in _members(store, gid):
            if m in seen or not shares(store, m)["decks"]:
                continue
            seen.add(m)
            out += [(gid, m, row) for row in store.decks(m) if ":" not in (row[4] or "")]
    return out


def get_shared_decks(r) -> dict:
    """Decks friends share, by words in the name: the home search (30), and without words the Decks page."""
    import api
    import owned
    q = " ".join(str(r.query.get("q", "")).split()).lower()[:100]
    found = [x for x in shared(r) if q in x[2][1].lower()][:30 if q else 200]
    have, people = owned.counts(r.portal.store, r.who), {}
    for m in {m for _gid, m, _row in found}:
        people[m] = (_person(r, m), r.portal.store.brackets(m))
    return {"decks": [{**api._summary(r, row, people[m][1], have), "group": gid, "who": people[m][0]["name"], "avatar": people[m][0]["avatar"]}
                      for gid, m, row in found]}


def get_friend_deck(r, group_id: str, deck_id: str) -> dict:
    import api
    for m in _mine(r, int(group_id)):
        if shares(r.portal.store, m)["decks"]:
            for row in r.portal.store.decks(m):
                if row[0] == int(deck_id):
                    person = _person(r, m)
                    return {**api.deck_page(r, row, r.portal.store.brackets(m)), "group": int(group_id), "who": person["name"], "avatar": person["avatar"]}
    raise api.ApiError(404, "That deck is not shared with this group.")
