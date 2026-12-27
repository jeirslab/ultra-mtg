"""Paper cards over webcam at convoke.games: the portal lists the tables players opened there and links their decks.

  GET    /api/convoke          {tables: [{name, avatar, you, url, age}], decks: [{name, url}]}
  POST   /api/convoke {url}    list this table for everyone signed in; one per player, a new one replaces it
  DELETE /api/convoke          take it off the list

Convoke makes games by API only with a key of theirs, so the host makes the game there and pastes its link. It
reads decks from a Moxfield or Archidekt link, so `decks` holds only the synced ones.
"""
import re
import time

import moxfield

GAME = re.compile(r"https://(?:www\.)?convoke\.games/(?:[a-z]{2}(?:-[a-z]{2})?/)?play/([A-Za-z0-9_-]{4,64})/?(?:[?#].*)?")
# shortcut: Convoke does not tell us when a game ends, so a table nobody took down is listed this long
OPEN = 6 * 3600


def migrate(store) -> None:
    store._q("ultra_mtg", "CREATE TABLE IF NOT EXISTS convoke_tables ("
                          " authentik_user VARCHAR(150) PRIMARY KEY, game VARCHAR(64) NOT NULL, opened BIGINT NOT NULL)")


def get_convoke(r) -> dict:
    import api  # api imports this module
    store, now = r.portal.store, int(time.time())
    tables = store._q("ultra_mtg", "SELECT authentik_user, game, opened FROM convoke_tables WHERE opened>%s"
                                   " ORDER BY opened DESC", (now - OPEN,))[1]
    synced = dict(store._q("ultra_mtg", "SELECT file_id, public_id FROM moxfield_decks WHERE authentik_user=%s", (r.who,))[1])
    return {"tables": [{"name": store.link_of(who) or who, "avatar": api.avatar_url(r.portal, who), "you": who == r.who,
                        "url": f"https://convoke.games/en/play/{game}", "age": max(0, now - opened)}
                       for who, game, opened in tables],
            "decks": sorted(({"name": d[1], "url": moxfield.deck_url(synced[d[0]])}
                             for d in store.decks(r.who) if d[0] in synced), key=lambda d: d["name"].lower())}


def post_convoke(r) -> dict:
    import api
    m = GAME.fullmatch(str(r.body.get("url") or "").strip())
    if not m:
        raise api.ApiError(400, "Paste the game's link from Convoke. It looks like https://convoke.games/en/play/...")
    r.portal.store._q("ultra_mtg", "REPLACE INTO convoke_tables (authentik_user, game, opened) VALUES (%s,%s,%s)",
                      (r.who, m[1], int(time.time())))
    return {"message": "Your table is on the Play page."}


def delete_convoke(r) -> dict:
    r.portal.store._q("ultra_mtg", "DELETE FROM convoke_tables WHERE authentik_user=%s", (r.who,))
    return {"message": "Your table is off the Play page."}
