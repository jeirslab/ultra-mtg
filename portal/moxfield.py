"""Deck sync: public Moxfield and Archidekt decks in a player's Cockatrice deck storage.

A player's profiles are their own (settings moxfield_user and archidekt_user, folders "Moxfield" and "Archidekt")
and the creators they subscribe to (table ultra_mtg.deck_subscriptions, a folder per creator, their MAX_SUBSCRIBED
most recently updated decks). In code a profile is its key: "moxfield" or "archidekt" for the player's own,
"moxfield:SomeCreator" for a subscription, "moxfield:" for single decks they follow. A deck two profiles list belongs to
the first: followed decks, then the player's own, then others. A followed deck the player deletes is no longer followed.

A folder is a mirror, but only of the files the sync itself wrote (table ultra_mtg.moxfield_decks, both sites). A
player's own decks are never touched, and a synced deck they have edited is kept: a newer version is added next
to it, and it stays if the deck leaves the site or the player unsubscribes.

Runs from the app's "Sync now" button (a thread in the portal), after subscribing, and daily as
`python moxfield.py <config.json>`. Those find changed decks by the dates in the sites' listings, which on Moxfield can
lag behind an edit. A deck's own "Sync" button (sync_one) reads that deck directly instead.
The APIs are unofficial: one request a second, and a profile is given up after a few failures in a row.
"""
import hashlib
import json
import re
import sys
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

import deck_links

SITES = {"moxfield": "Moxfield", "archidekt": "Archidekt"}
PROFILE = {"moxfield": r"https://(?:www\.)?moxfield\.com/users/([^/?#]+)/?", "archidekt": r"https://(?:www\.)?archidekt\.com/u/([^/?#]+)/?"}
SEARCH = "https://api2.moxfield.com/v2/decks/search?"
ARCHIDEKT_SEARCH = "https://archidekt.com/api/decks/v3/?"
MAX_SUBSCRIPTIONS, MAX_SUBSCRIBED = 10, 30  # creators per player, decks per creator
MAX_FOLLOWED = 50      # single decks per player: each is read on every sync
PAGE_SIZE, MAX_PAGES = 100, 3
DELAY = 1.0            # seconds between requests
MAX_FAILURES = 3       # in a row
MAX_COD_BYTES = 65535  # cockatrice_decklist_files.content is TEXT
COOLDOWN = 60          # seconds between two presses of the button
DECK_COOLDOWN = 5      # the same for one deck's button


def migrate(store) -> None:
    store._q("ultra_mtg",
             "CREATE TABLE IF NOT EXISTS moxfield_decks ("
             " authentik_user VARCHAR(150) NOT NULL, public_id VARCHAR(64) NOT NULL, file_id INT UNSIGNED NOT NULL,"
             " moxfield_updated VARCHAR(40) NOT NULL, sha256 CHAR(64) NOT NULL,"
             " PRIMARY KEY (authentik_user, public_id))")
    store._q("ultra_mtg",
             "CREATE TABLE IF NOT EXISTS moxfield_status ("
             " authentik_user VARCHAR(150) PRIMARY KEY, message VARCHAR(255) NOT NULL,"
             " finished_at DATETIME NOT NULL)")
    store._q("ultra_mtg", "ALTER TABLE moxfield_decks ADD COLUMN IF NOT EXISTS source VARCHAR(80) NOT NULL DEFAULT 'moxfield'")
    store._q("ultra_mtg",
             "CREATE TABLE IF NOT EXISTS deck_subscriptions ("
             " authentik_user VARCHAR(150) NOT NULL, source VARCHAR(80) NOT NULL,"
             " created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY (authentik_user, source))")


# ── the sites ────────────────────────────────────────────────────────────────

def _moxfield_page(username: str, number: int) -> str:
    return SEARCH + urllib.parse.urlencode({"authorUserNames": username, "showIllegal": "true", "pageNumber": number,
                                            "pageSize": PAGE_SIZE, "sortType": "updated", "sortDirection": "descending"})


def _moxfield_decks(answer: dict) -> tuple:
    decks = [([d.get("createdByUser") or {}, *(d.get("authors") or [])], "userName",
              {"id": str(d["publicId"]), "updated": str(d.get("lastUpdatedAtUtc") or "")[:40], "bracket": deck_links.bracket(d)}) for d in answer["data"]]
    return decks, int(answer["totalResults"]), int(answer["totalPages"])


def _archidekt_page(username: str, number: int) -> str:
    return ARCHIDEKT_SEARCH + urllib.parse.urlencode({"ownerUsername": username, "page": number, "pageSize": PAGE_SIZE,
                                                      "orderBy": "-updatedAt"})


def _archidekt_decks(answer: dict) -> tuple:
    decks = [([d.get("owner") or {}], "username", {"id": f"archidekt:{int(d['id'])}", "updated": str(d.get("updatedAt") or "")[:40],
                                                        "bracket": deck_links.bracket(d)})
             for d in answer["results"]]
    total = max(0, int(answer["count"]))  # -1: no such user
    return decks, total, -(-total // PAGE_SIZE)


def list_decks(site: str, username: str, pages=MAX_PAGES, open_=deck_links._DECK_OPENER.open, sleep=time.sleep) -> tuple:
    """([{id, updated, bracket}] newest first, complete) of the public decks `username` made."""
    page, read = (_moxfield_page, _moxfield_decks) if site == "moxfield" else (_archidekt_page, _archidekt_decks)
    decks, total = {}, 0
    for number in range(1, pages + 1):
        if number > 1:
            sleep(DELAY)
        req = urllib.request.Request(page(username, number), headers={"User-Agent": "ultra-mtg/1.0", "Accept": "application/json"})
        try:
            with open_(req, timeout=20) as r:
                body = r.read(deck_links.DECK_MAX_BYTES + 1)
            if len(body) > deck_links.DECK_MAX_BYTES:
                raise ValueError("answer too large")
            found, total, last = read(json.loads(body))
            for authors, key, d in found:
                # Should a site ever ignore the author filter, we must not sync strangers' decks.
                if any(str(a.get(key, "")).lower() == username.lower() for a in authors) and re.fullmatch(r"[A-Za-z0-9:_-]{1,64}", d["id"]):
                    decks[d["id"]] = d
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as ex:
            print(f"moxfield: list {site} {username}: {ex!r}", file=sys.stderr, flush=True)
            raise ValueError(f"Could not list {username}'s decks on {SITES[site]}; try again later.") from ex
        if number >= last:
            break
    return list(decks.values()), len(decks) == total


def profile(site: str, name: str) -> tuple:
    """(site, username) from a chosen site and what the player typed: a username, or a link to a profile on either site."""
    name = name.strip()
    for s, pattern in PROFILE.items():
        if m := re.fullmatch(pattern, name, re.I):
            site, name = s, urllib.parse.unquote(m.group(1))
    if site not in SITES or not re.fullmatch(deck_links.USERNAME[site], name):
        raise ValueError("Give a username, or a link like https://moxfield.com/users/... or https://archidekt.com/u/...")
    return site, name


def deck_url(public_id: str) -> str:
    site, _, number = public_id.rpartition(":")
    return f"https://archidekt.com/decks/{number}" if site else f"https://moxfield.com/decks/{number}"


def folder_name(source: str) -> str:
    site, _, creator = source.partition(":")
    return f"{creator} ({SITES[site]})"[:30] if creator else SITES[site]


def _clean(s: str) -> str:
    """Without the characters XML cannot hold."""
    return re.sub(r"[^\t\n\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", "", s)


def deck_name(name: str) -> str:
    return " ".join(_clean(name).split())[:50].rstrip() or "Unnamed deck"  # the column is VARCHAR(50)


def cod(text: str, name: str, fmt: str, updated: str, ids: dict) -> str:
    """deck_links.deck_text's list as a Cockatrice .cod, with Scryfall's ids of the printings (deck_links.deck_ids). A
    commander is in the main zone, marked the way Webatrice marks one (commander="1", meta.commanders in the comments, and the banner card)."""
    zones, commanders, zone = {"main": [], "side": []}, [], "Deck"
    for line in text.splitlines():
        if line in ("Commander", "Deck", "Sideboard"):
            zone = line
            continue
        m = re.fullmatch(r"(\d+) (.+?)(?: \(([A-Z0-9]{2,5})\) (\S+))?", line)
        if not m:
            continue
        qty, card, set_code, number = m.groups()
        attrs = {"number": qty, "name": _clean(card)}
        if set_code:
            attrs.update(setShortName=set_code, collectorNumber=number)
            if f"{set_code} {number}" in ids:
                attrs["uuid"] = ids[f"{set_code} {number}"]
        if zone == "Commander":
            attrs["commander"] = "1"
            commanders.append(attrs["name"])
        zones["side" if zone == "Sideboard" else "main"].append(attrs)
    root = ET.Element("cockatrice_deck", version="1")
    ET.SubElement(root, "deckname").text = deck_name(name)
    ET.SubElement(root, "format").text = _clean(fmt)
    if commanders:
        ET.SubElement(root, "bannerCard", providerId="").text = commanders[0]
    meta = {"v": 1, "updatedAt": updated}
    if commanders:
        meta["commanders"] = commanders
    ET.SubElement(root, "comments").text = json.dumps(meta)
    for zname, cards in zones.items():
        if cards:
            z = ET.SubElement(root, "zone", name=zname)
            for attrs in cards:
                ET.SubElement(z, "card", attrs)
    ET.indent(root, "    ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def card_counts(content: str) -> dict:
    """{(zone, front face): copies} of a .cod: what two copies of a deck are compared by, whoever wrote the file."""
    out = {}
    for zone in ET.fromstring(content.encode("utf-8")).iter("zone"):
        for c in zone.iter("card"):
            key = ("side" if zone.get("name") == "side" else "main", (c.get("name") or "").split(" // ")[0])
            out[key] = out.get(key, 0) + int(c.get("number") or 1)
    return out


def same_cards(a: str, b: str) -> bool:
    try:
        return card_counts(a) == card_counts(b)
    except (ET.ParseError, ValueError):
        return False


def is_newer(listed: str, synced: str) -> bool:
    """Whether the listing knows a later edit than the one synced (ISO dates, fractions of any length)."""
    return listed.rstrip("Z") > synced.rstrip("Z")


def sha(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


# ── storage ─────────────────────────────────────────────────────────────────

class DB:
    """One connection, so the per-player lock (GET_LOCK) lasts as long as the sync using it."""

    def __init__(self, store):
        self._conn = store._connect("ultra_mtg")

    def close(self):
        self._conn.close()

    def _q(self, sql, args=()):
        with self._conn.cursor() as cur:
            cur.execute(sql, args)
            return cur.fetchall(), cur.lastrowid

    def lock(self, who, wait=0) -> bool:
        return self._q("SELECT GET_LOCK(%s, %s)", ("moxfield:" + sha(who)[:40], wait))[0][0][0] == 1

    def players(self) -> list:
        return [r[0] for r in self._q("SELECT authentik_user FROM settings WHERE k IN ('moxfield_user','archidekt_user')"
                                      " UNION SELECT authentik_user FROM deck_subscriptions"
                                      " UNION SELECT authentik_user FROM moxfield_decks WHERE RIGHT(source, 1)=':'")[0]]

    def uid(self, who):
        """The player's Cockatrice user id, or None."""
        uid = self._q("SELECT u.id FROM accounts a JOIN servatrice.cockatrice_users u ON u.name=a.cockatrice_name"
                      " WHERE a.authentik_user=%s", (who,))[0]
        return uid[0][0] if uid else None

    def profiles(self, who) -> list:
        """[(source, username)], the player's own first."""
        own = dict(self._q("SELECT k, v FROM settings WHERE authentik_user=%s", (who,))[0])
        return ([(site, own[f"{site}_user"]) for site in SITES if own.get(f"{site}_user")]
                + [(s, s.partition(":")[2]) for s in self.subscriptions(who)])

    def subscriptions(self, who) -> list:
        return [r[0] for r in self._q("SELECT source FROM deck_subscriptions WHERE authentik_user=%s ORDER BY created_at, source",
                                      (who,))[0]]

    def subscribe(self, who, source):
        self._q("INSERT IGNORE INTO deck_subscriptions (authentik_user, source) VALUES (%s,%s)", (who, source))

    def unsubscribe(self, who, source):
        self._q("DELETE FROM deck_subscriptions WHERE authentik_user=%s AND source=%s", (who, source))

    def _folder(self, uid, name):
        rows = self._q("SELECT id FROM servatrice.cockatrice_decklist_folders"
                       " WHERE id_parent=0 AND id_user=%s AND name=%s ORDER BY id LIMIT 1", (uid, name))[0]
        return rows[0][0] if rows else None

    def folder(self, uid, name) -> int:
        return self._folder(uid, name) or self._q("INSERT INTO servatrice.cockatrice_decklist_folders (id_parent, id_user, name)"
                                                  " VALUES (0,%s,%s)", (uid, name))[1]

    def drop_folder(self, uid, name):
        """Delete the folder if nothing is left in it."""
        i = self._folder(uid, name)
        if i and not self._q("SELECT 1 FROM servatrice.cockatrice_decklist_files WHERE id_folder=%s UNION"
                             " SELECT 1 FROM servatrice.cockatrice_decklist_folders WHERE id_parent=%s", (i, i))[0]:
            self._q("DELETE FROM servatrice.cockatrice_decklist_folders WHERE id=%s AND id_user=%s", (i, uid))

    def content(self, uid, file_id):
        rows = self._q("SELECT content FROM servatrice.cockatrice_decklist_files WHERE id=%s AND id_user=%s",
                       (file_id, uid))[0]
        return rows[0][0] if rows else None

    def insert(self, uid, folder, name, content) -> int:
        return self._q("INSERT INTO servatrice.cockatrice_decklist_files (id_folder, id_user, name, upload_time,"
                       " content) VALUES (%s,%s,%s,NOW(),%s)", (folder, uid, name, content))[1]

    def update(self, uid, file_id, name, content):
        self._q("UPDATE servatrice.cockatrice_decklist_files SET name=%s, upload_time=NOW(), content=%s"
                " WHERE id=%s AND id_user=%s", (name, content, file_id, uid))

    def delete(self, uid, file_id):
        self._q("DELETE FROM servatrice.cockatrice_decklist_files WHERE id=%s AND id_user=%s", (file_id, uid))

    def tracked(self, who) -> dict:
        rows = self._q("SELECT public_id, file_id, moxfield_updated, sha256, source FROM moxfield_decks"
                       " WHERE authentik_user=%s", (who,))[0]
        return {r[0]: tuple(r[1:]) for r in rows}

    def track(self, who, public_id, file_id, updated, digest, source):
        self._q("REPLACE INTO moxfield_decks (authentik_user, public_id, file_id, moxfield_updated, sha256, source)"
                " VALUES (%s,%s,%s,%s,%s,%s)", (who, public_id, file_id, updated, digest, source))

    def forget(self, who, public_id):
        self._q("DELETE FROM moxfield_decks WHERE authentik_user=%s AND public_id=%s", (who, public_id))

    def set_bracket(self, file_id, content, bracket):
        """The site's bracket for a deck, as long as its text stays this one (brackets.py)."""
        self._q("REPLACE INTO deck_brackets (file_id, sha256, bracket) VALUES (%s,%s,%s)", (file_id, sha(content), bracket))

    def set_status(self, who, message):
        self._q("REPLACE INTO moxfield_status (authentik_user, message, finished_at) VALUES (%s,%s,UTC_TIMESTAMP())",
                (who, message[:255]))

    def status(self, who):
        rows = self._q("SELECT message, finished_at FROM moxfield_status WHERE authentik_user=%s", (who,))[0]
        return (rows[0][0], rows[0][1]) if rows else None


# ── sync ────────────────────────────────────────────────────────────────────

def sync(db, who, only=None, list_=list_decks, fetch=deck_links.fetch_deck, sleep=time.sleep):
    """Sync one player, or only one profile of theirs, which waits for a sync already running. Returns the message
    shown on the hub, or None if a sync of theirs is already running."""
    if not db.lock(who, 900 if only else 0):
        return None
    try:
        message = _sync(db, who, only, list_, fetch, sleep)
    except ValueError as ex:
        message = str(ex)
    except Exception:
        db.set_status(who, "The sync failed; tell an admin.")
        raise
    db.set_status(who, message)
    return message


def _store(db, who, uid, public_id, source, fetch) -> tuple:
    """Bring one deck in; (file id, what happened): same, updated, added, or kept (added beside an edited copy)."""
    row = db.tracked(who).get(public_id)
    current = db.content(uid, row[0]) if row else None
    deck = fetch(deck_url(public_id))
    name = deck_name(deck["name"])
    content = cod(deck["text"], deck["name"], deck["format"], deck["updated"], deck.get("ids", {}))
    if len(content.encode("utf-8")) > MAX_COD_BYTES:
        raise ValueError("That deck is too large to sync.")
    edited = current is not None and sha(current) != row[2]
    if current == content or (edited and same_cards(current, content)):
        db.track(who, public_id, row[0], deck["updated"], row[2], source)  # an edited copy stays marked as edited
        db.set_bracket(row[0], current, deck.get("bracket"))
        return row[0], "same"
    if current is not None and not edited:
        file_id, did = row[0], "updated"
        db.update(uid, file_id, name, content)
    else:  # never synced, deleted by the player, or edited by them (their copy stays)
        file_id, did = db.insert(uid, db.folder(uid, folder_name(source)), name, content), "kept" if edited else "added"
    db.track(who, public_id, file_id, deck["updated"], sha(content), source)
    db.set_bracket(file_id, content, deck.get("bracket"))
    return file_id, did


ONE_DECK = {"same": "Already up to date with {}.", "updated": "Updated from {}.", "added": "Added from {}.",
            "kept": "Added the {} version. The copy you edited here is kept under Cockatrice decks."}


def sync_one(db, who, file_id, fetch=deck_links.fetch_deck) -> tuple:
    """Sync the deck behind one of the player's synced files; (file id now, message)."""
    if not db.lock(who):
        raise ValueError("A sync is already running; give it a minute.")
    uid = db.uid(who)
    public_id, source = next(((pid, row[3]) for pid, row in db.tracked(who).items() if row[0] == file_id), (None, ""))
    if uid is None or public_id is None:
        raise ValueError("That deck is not a synced one.")
    now, did = _store(db, who, uid, public_id, source, fetch)
    return now, ONE_DECK[did].format(SITES[source.partition(":")[0]])


def _sync(db, who, only, list_, fetch, sleep) -> str:
    profiles, uid, tracked = db.profiles(who), db.uid(who), db.tracked(who)
    followed = {pid: row for pid, row in tracked.items() if row[3].endswith(":")}
    if not profiles and not followed:
        return "Add your Moxfield or Archidekt username first."
    if uid is None:
        return "Create or link your Cockatrice account first."
    total = new = changed = removed = failed = 0
    problems, claimed = [], set(followed)  # claimed: decks an earlier profile has

    for pid, row in followed.items() if only is None else ():
        if db.content(uid, row[0]) is None:
            db.forget(who, pid)
            continue
        total += 1
        sleep(DELAY)
        try:
            _, did = _store(db, who, uid, pid, row[3], fetch)
        except ValueError as ex:  # also a deck that is private now: the copy here stays
            print(f"moxfield: {who}: {pid}: {ex}", file=sys.stderr, flush=True)
            failed += 1
            continue
        new, changed = new + (did == "kept"), changed + (did == "updated")

    for source, username in profiles:
        site, _, creator = source.partition(":")
        before = {pid for pid, row in tracked.items() if row[3] == source}
        if only not in (None, source):
            claimed |= before
            continue
        sleep(DELAY)
        try:
            # A creator's newest decks are on the first page.
            decks, complete = list_(site, username, 1 if creator else MAX_PAGES)
        except ValueError as ex:
            problems.append(str(ex))
            claimed |= before
            continue
        if not decks:
            # Also what a mistyped username looks like, so nothing is removed.
            problems.append(f"No public decks found for {username} on {SITES[site]}.")
            claimed |= before
            continue
        if creator:
            complete = complete or len(decks) >= MAX_SUBSCRIBED
            decks = sorted(decks, key=lambda d: d["updated"].rstrip("Z"), reverse=True)[:MAX_SUBSCRIBED]
        decks = [d for d in decks if d["id"] not in claimed]
        claimed |= {d["id"] for d in decks}
        in_a_row = 0
        for d in decks:
            row = tracked.get(d["id"])
            current = db.content(uid, row[0]) if row else None
            if current is not None and not is_newer(d["updated"], row[1]):
                if row[3] != source:
                    db.track(who, d["id"], *row[:3], source)
                if sha(current) == row[2]:
                    db.set_bracket(row[0], current, d.get("bracket"))
                continue
            sleep(DELAY)
            try:
                _, did = _store(db, who, uid, d["id"], source, fetch)
            except ValueError as ex:
                print(f"moxfield: {who}: {d['id']}: {ex}", file=sys.stderr, flush=True)
                failed, in_a_row = failed + 1, in_a_row + 1
                if in_a_row >= MAX_FAILURES:
                    problems.append(f"Stopped {username} on {SITES[site]} after {in_a_row} failures in a row; try again later.")
                    break
                continue
            in_a_row = 0
            new, changed = new + (did in ("added", "kept")), changed + (did == "updated")
        total += len(decks)
        if complete and in_a_row < MAX_FAILURES:
            removed += _remove(db, who, uid, {pid: tracked[pid] for pid in before - claimed})
    return " ".join([f"{total} decks: {new} added, {changed} updated, {removed} removed"
                     + (f", {failed} could not be read." if failed else "."), *problems])


def _remove(db, who, uid, rows: dict) -> int:
    """Forget these tracked decks and delete their files, except the ones the player edited; how many were deleted."""
    removed = 0
    for pid, (file_id, _, digest, _source) in rows.items():
        current = db.content(uid, file_id)
        if current is not None and sha(current) == digest:
            db.delete(uid, file_id)
            removed += 1
        db.forget(who, pid)
    return removed


def subscribe(db, who, site, name, list_=list_decks) -> tuple:
    """Follow a creator; (source, message). Their decks come with the next sync of that source."""
    site, name = profile(site, name)
    have = db.subscriptions(who)
    if any(s.lower() == f"{site}:{name}".lower() for s in have):
        raise ValueError(f"You already subscribe to {name} on {SITES[site]}.")
    if len(have) >= MAX_SUBSCRIPTIONS:
        raise ValueError(f"You can subscribe to {MAX_SUBSCRIPTIONS} creators. Unsubscribe from one first.")
    if db.uid(who) is None:
        raise ValueError("Create or link your Cockatrice account first.")
    if not list_(site, name, 1)[0]:
        raise ValueError(f"No public decks found for {name} on {SITES[site]}.")
    db.subscribe(who, f"{site}:{name}")
    return f"{site}:{name}", f"Subscribed to {name}. Their decks are coming in, about one a second."


def unsubscribe(db, who, site, name) -> str:
    source = next((s for s in db.subscriptions(who) if s.lower() == f"{site}:{name}".lower()), None)
    if not source:
        raise ValueError("You do not subscribe to that creator.")
    if not db.lock(who, 5):
        raise ValueError("A sync is running; give it a minute.")
    db.unsubscribe(who, source)
    rows, uid = {pid: row for pid, row in db.tracked(who).items() if row[3] == source}, db.uid(who)
    if uid is not None:
        _remove(db, who, uid, rows)
        db.drop_folder(uid, folder_name(source))
    return f"Unsubscribed from {name}. Decks of theirs that you edited are kept."


def _public_id(link: str) -> str:
    site, url = deck_links.deck_api_url(link)
    number = url.rstrip("/").rsplit("/", 1)[1]
    return f"archidekt:{number}" if site == "archidekt.com" else number


def add(db, who, name, content) -> int:
    """A new file in the root of the player's deck storage; its id."""
    uid = db.uid(who)
    if uid is None:
        raise ValueError("Create or link your Cockatrice account first.")
    if len(content.encode("utf-8")) > MAX_COD_BYTES:
        raise ValueError("That deck is too large to save.")
    return db.insert(uid, 0, name, content)


def copy(db, who, link, fetch=deck_links.fetch_deck) -> tuple:
    """Copy a public deck once; (file id, message)."""
    deck = fetch(link)
    name = deck_name(deck["name"])
    content = cod(deck["text"], deck["name"], deck["format"], deck["updated"], deck.get("ids", {}))
    file_id = add(db, who, name, content)
    db.set_bracket(file_id, content, deck.get("bracket"))
    return file_id, f"Copied {name}."


def follow(db, who, link, fetch=deck_links.fetch_deck) -> tuple:
    """Copy a public deck and keep it up to date with its site; (file id, message)."""
    pid = _public_id(link)
    if not db.lock(who, 5):
        raise ValueError("A sync is running; give it a minute.")
    uid, tracked = db.uid(who), db.tracked(who)
    if uid is None:
        raise ValueError("Create or link your Cockatrice account first.")
    if pid in tracked and db.content(uid, tracked[pid][0]) is not None:
        return tracked[pid][0], "That deck is already kept in sync here."
    if sum(row[3].endswith(":") for row in tracked.values()) >= MAX_FOLLOWED:
        raise ValueError(f"You can follow {MAX_FOLLOWED} single decks. Stop syncing one first.")
    site = "archidekt" if pid.startswith("archidekt:") else "moxfield"
    return _store(db, who, uid, pid, site + ":", fetch)[0], f"Added from {SITES[site]}. It is updated once a day, or with its Sync button."


def unfollow(db, who, file_id) -> str:
    if not db.lock(who, 5):
        raise ValueError("A sync is running; give it a minute.")
    row = next(((pid, row[3]) for pid, row in db.tracked(who).items() if row[0] == file_id), None)
    if not row:
        raise ValueError("That deck is not a synced one.")
    if not row[1].endswith(":"):
        raise ValueError("That deck comes with a profile or a subscription. Change that instead.")
    db.forget(who, row[0])
    return "It is no longer synced. The deck stays in your decks."


def run(store, who, fn=sync, *args):
    """fn(db, who, *args) with a database connection of its own."""
    db = DB(store)
    try:
        return fn(db, who, *args)
    finally:
        db.close()


# ── the app's button ────────────────────────────────────────────────────────

class Hub:
    """The "Sync now" button, each deck's "Sync", and what the last run did."""

    def __init__(self, store, run_=run):
        self.store, self.run = store, run_
        self.started = {}  # who, or (who, file id) -> monotonic time of the last press
        self.guard = threading.Lock()

    def last(self, who: str) -> str:
        db = DB(self.store)
        try:
            last = db.status(who)
        finally:
            db.close()
        return f"Last sync {last[1]:%Y-%m-%d %H:%M} UTC: {last[0]}" if last else "Not synced yet; it also runs daily."

    def _press(self, key, wait: int) -> bool:
        with self.guard:
            if time.monotonic() - self.started.get(key, float("-inf")) < wait:
                return False
            self.started[key] = time.monotonic()
            return True

    def post_one(self, who: str, file_id: int) -> tuple:
        """(file id now, message); ValueError with the reason when it could not be synced."""
        if not self._press((who, file_id), DECK_COOLDOWN):
            raise ValueError("That deck was just synced; give it a few seconds.")
        return self.run(self.store, who, sync_one, file_id)

    def post(self, who: str) -> tuple:
        if not self._press(who, COOLDOWN):
            return "err", "A sync was just started; give it a minute."
        threading.Thread(target=self.run, args=(self.store, who), daemon=True).start()
        return "ok", "Sync started."

    def subscriptions(self, who: str) -> list:
        """[{site, name, decks}], decks being how many are here now."""
        def read(db, who):
            sources = [row[3] for row in db.tracked(who).values()]
            return [{"site": s.partition(":")[0], "name": s.partition(":")[2], "decks": sources.count(s)} for s in db.subscriptions(who)]
        return self.run(self.store, who, read)

    def subscribe(self, who: str, site: str, name: str) -> str:
        if not self._press((who, "subscribe"), DECK_COOLDOWN):
            raise ValueError("One at a time; give it a few seconds.")
        source, message = self.run(self.store, who, subscribe, site, name)
        threading.Thread(target=self.run, args=(self.store, who, sync, source), daemon=True).start()
        return message

    def unsubscribe(self, who: str, site: str, name: str) -> str:
        return self.run(self.store, who, unsubscribe, site, name)


def main() -> None:
    """The daily run: everyone with a profile or a subscription."""
    cfg = json.load(open(sys.argv[1], encoding="utf-8"))
    import portal  # it imports this module's callers
    store = portal.Store(cfg["dbSocket"], cfg["dbUser"])
    store.migrate()
    db = DB(store)
    players = db.players()
    db.close()
    broken = 0
    for who in players:
        try:
            print(f"moxfield: {who}: {run(store, who)}", flush=True)
        except Exception as ex:  # noqa: BLE001 - one player's failure must not stop the others
            print(f"moxfield: {who}: {ex!r}", file=sys.stderr, flush=True)
            broken += 1
        time.sleep(DELAY)
    sys.exit(1 if broken else 0)


if __name__ == "__main__":
    main()
