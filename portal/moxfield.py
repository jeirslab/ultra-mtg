"""Moxfield deck sync: a player's public Moxfield decks in their Cockatrice deck storage, folder "Moxfield".

The folder is a mirror, but only of the files the sync itself wrote (table ultra_mtg.moxfield_decks). A player's
own decks are never touched, and a synced deck they have edited is kept: a newer Moxfield version is added next
to it, and it stays if the deck leaves Moxfield.

Runs from the app's "Sync now" button (a thread in the portal) and daily as `python moxfield.py <config.json>`.
Those find changed decks by the dates in Moxfield's search, which can lag behind an edit. A deck's own "Sync"
button (sync_one) reads that deck directly instead.
The API is unofficial: one request a second, and the run stops after a few failures in a row.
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

import portal

FOLDER = "Moxfield"
SEARCH = "https://api2.moxfield.com/v2/decks/search?"
PAGE_SIZE, MAX_PAGES = 100, 3
DELAY = 1.0            # seconds between Moxfield requests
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


# ── Moxfield ────────────────────────────────────────────────────────────────

def list_decks(username: str, open_=portal._DECK_OPENER.open, sleep=time.sleep) -> tuple:
    """([{id, name, format, updated}], complete) of the public decks `username` made."""
    decks, total = {}, 0
    for number in range(1, MAX_PAGES + 1):
        if number > 1:
            sleep(DELAY)
        url = SEARCH + urllib.parse.urlencode(
            {"authorUserNames": username, "showIllegal": "true", "pageNumber": number, "pageSize": PAGE_SIZE})
        req = urllib.request.Request(url, headers={"User-Agent": "ultra-mtg/1.0", "Accept": "application/json"})
        try:
            with open_(req, timeout=20) as r:
                body = r.read(portal.DECK_MAX_BYTES + 1)
            if len(body) > portal.DECK_MAX_BYTES:
                raise ValueError("answer too large")
            answer = json.loads(body)
            total, pages = int(answer["totalResults"]), int(answer["totalPages"])
            for d in answer["data"]:
                # Should Moxfield ever ignore the author filter, we must not sync strangers' decks.
                authors = [d.get("createdByUser") or {}, *(d.get("authors") or [])]
                if not any(str(a.get("userName", "")).lower() == username.lower() for a in authors):
                    continue
                pid = str(d["publicId"])
                if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", pid):
                    decks[pid] = {"id": pid, "name": str(d.get("name") or ""), "format": str(d.get("format") or ""),
                                  "updated": str(d.get("lastUpdatedAtUtc") or "")[:40]}
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as ex:
            print(f"moxfield: list {username}: {ex!r}", file=sys.stderr, flush=True)
            raise ValueError("Could not list your decks on Moxfield; try again later.") from ex
        if number >= pages:
            break
    return list(decks.values()), len(decks) == total


def _clean(s: str) -> str:
    """Without the characters XML cannot hold."""
    return re.sub(r"[^\t\n\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", "", s)


def deck_name(name: str) -> str:
    return " ".join(_clean(name).split())[:50].rstrip() or "Unnamed deck"  # the column is VARCHAR(50)


def cod(text: str, name: str, fmt: str, updated: str) -> str:
    """portal.deck_text's list as a Cockatrice .cod. A commander is in the main zone, marked the way Webatrice
    marks one (commander="1", meta.commanders in the comments, and the banner card)."""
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
    """Whether Moxfield's search knows a later edit than the one synced (ISO dates, fractions of any length)."""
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

    def lock(self, who) -> bool:
        return self._q("SELECT GET_LOCK(%s, 0)", ("moxfield:" + sha(who)[:40],))[0][0][0] == 1

    def players(self) -> list:
        return [r[0] for r in self._q("SELECT authentik_user FROM settings WHERE k='moxfield_user'")[0]]

    def player(self, who) -> tuple:
        """(Moxfield username or None, cockatrice user id or None)."""
        rows = self._q("SELECT v FROM settings WHERE authentik_user=%s AND k='moxfield_user'", (who,))[0]
        uid = self._q("SELECT u.id FROM accounts a JOIN servatrice.cockatrice_users u ON u.name=a.cockatrice_name"
                      " WHERE a.authentik_user=%s", (who,))[0]
        return (rows[0][0] if rows else None), (uid[0][0] if uid else None)

    def folder(self, uid) -> int:
        rows = self._q("SELECT id FROM servatrice.cockatrice_decklist_folders"
                       " WHERE id_parent=0 AND id_user=%s AND name=%s ORDER BY id LIMIT 1", (uid, FOLDER))[0]
        if rows:
            return rows[0][0]
        return self._q("INSERT INTO servatrice.cockatrice_decklist_folders (id_parent, id_user, name)"
                       " VALUES (0,%s,%s)", (uid, FOLDER))[1]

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
        rows = self._q("SELECT public_id, file_id, moxfield_updated, sha256 FROM moxfield_decks"
                       " WHERE authentik_user=%s", (who,))[0]
        return {r[0]: (r[1], r[2], r[3]) for r in rows}

    def track(self, who, public_id, file_id, updated, digest):
        self._q("REPLACE INTO moxfield_decks (authentik_user, public_id, file_id, moxfield_updated, sha256)"
                " VALUES (%s,%s,%s,%s,%s)", (who, public_id, file_id, updated, digest))

    def forget(self, who, public_id):
        self._q("DELETE FROM moxfield_decks WHERE authentik_user=%s AND public_id=%s", (who, public_id))

    def set_status(self, who, message):
        self._q("REPLACE INTO moxfield_status (authentik_user, message, finished_at) VALUES (%s,%s,UTC_TIMESTAMP())",
                (who, message[:255]))

    def status(self, who):
        rows = self._q("SELECT message, finished_at FROM moxfield_status WHERE authentik_user=%s", (who,))[0]
        return (rows[0][0], rows[0][1]) if rows else None


# ── sync ────────────────────────────────────────────────────────────────────

def sync(db, who, list_=list_decks, fetch=portal.fetch_deck, sleep=time.sleep):
    """Sync one player; returns the message shown on the hub, or None if a sync of theirs is already running."""
    if not db.lock(who):
        return None
    try:
        message = _sync(db, who, list_, fetch, sleep)
    except ValueError as ex:
        message = str(ex)
    except Exception:
        db.set_status(who, "The sync failed; tell an admin.")
        raise
    db.set_status(who, message)
    return message


def _store(db, who, uid, public_id, fetch) -> tuple:
    """Bring one deck in; (file id, what happened): same, updated, added, or kept (added beside an edited copy)."""
    row = db.tracked(who).get(public_id)
    current = db.content(uid, row[0]) if row else None
    deck = fetch("https://moxfield.com/decks/" + public_id)
    name = deck_name(deck["name"])
    content = cod(deck["text"], deck["name"], deck["format"], deck["updated"])
    if len(content.encode("utf-8")) > MAX_COD_BYTES:
        raise ValueError("That deck is too large to sync.")
    edited = current is not None and sha(current) != row[2]
    if current == content or (edited and same_cards(current, content)):
        db.track(who, public_id, row[0], deck["updated"], row[2])  # an edited copy stays marked as edited
        return row[0], "same"
    if current is not None and not edited:
        file_id, did = row[0], "updated"
        db.update(uid, file_id, name, content)
    else:  # never synced, deleted by the player, or edited by them (their copy stays)
        file_id, did = db.insert(uid, db.folder(uid), name, content), "kept" if edited else "added"
    db.track(who, public_id, file_id, deck["updated"], sha(content))
    return file_id, did


ONE_DECK = {"same": "Already up to date with Moxfield.", "updated": "Updated from Moxfield.",
            "added": "Added from Moxfield.",
            "kept": "Added the Moxfield version. The copy you edited here is kept under Cockatrice decks."}


def sync_one(db, who, file_id, fetch=portal.fetch_deck) -> tuple:
    """Sync the deck behind one of the player's synced files; (file id now, message)."""
    if not db.lock(who):
        raise ValueError("A sync is already running; give it a minute.")
    uid = db.player(who)[1]
    public_id = next((pid for pid, row in db.tracked(who).items() if row[0] == file_id), None)
    if uid is None or public_id is None:
        raise ValueError("That deck is not synced from Moxfield.")
    now, did = _store(db, who, uid, public_id, fetch)
    return now, ONE_DECK[did]


def _sync(db, who, list_, fetch, sleep) -> str:
    username, uid = db.player(who)
    if not username:
        return "Set your Moxfield username first."
    if uid is None:
        return "Create or link your Cockatrice account first."
    decks, complete = list_(username)
    if not decks:
        # Also what a mistyped username looks like, so nothing is removed.
        return f"No public decks found for {username} on Moxfield."
    tracked = db.tracked(who)
    new = changed = removed = failed = in_a_row = 0
    for d in decks:
        row = tracked.get(d["id"])
        current = db.content(uid, row[0]) if row else None
        if current is not None and not is_newer(d["updated"], row[1]):
            continue
        sleep(DELAY)
        try:
            _, did = _store(db, who, uid, d["id"], fetch)
        except ValueError as ex:
            print(f"moxfield: {who}: {d['id']}: {ex}", file=sys.stderr, flush=True)
            failed, in_a_row = failed + 1, in_a_row + 1
            if in_a_row >= MAX_FAILURES:
                return f"Stopped after {in_a_row} failures in a row ({new} added, {changed} updated); try again later."
            continue
        in_a_row = 0
        new, changed = new + (did in ("added", "kept")), changed + (did == "updated")
    if complete:
        for pid in tracked.keys() - {d["id"] for d in decks}:
            file_id, _, digest = tracked[pid]
            current = db.content(uid, file_id)
            if current is not None and sha(current) == digest:
                db.delete(uid, file_id)
                removed += 1
            db.forget(who, pid)
    return (f"{len(decks)} decks on Moxfield: {new} added, {changed} updated, {removed} removed"
            + (f", {failed} could not be read." if failed else "."))


def run_one(store, who, file_id):
    db = DB(store)
    try:
        return sync_one(db, who, file_id)
    finally:
        db.close()


def run(store, who):
    db = DB(store)
    try:
        return sync(db, who)
    finally:
        db.close()


# ── the app's button ────────────────────────────────────────────────────────

class Hub:
    """The "Sync now" button, each deck's "Sync", and what the last run did."""

    def __init__(self, store, run_=run, run_one_=run_one):
        self.store, self.run, self.run_one = store, run_, run_one_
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
        return self.run_one(self.store, who, file_id)

    def post(self, who: str) -> tuple:
        if not self._press(who, COOLDOWN):
            return "err", "A sync was just started; give it a minute."
        threading.Thread(target=self.run, args=(self.store, who), daemon=True).start()
        return "ok", "Sync started."


def main() -> None:
    """The daily run: everyone with a Moxfield username."""
    cfg = json.load(open(sys.argv[1], encoding="utf-8"))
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
