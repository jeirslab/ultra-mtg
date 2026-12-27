"""Forge on the Play tab (LAB-47): a link into the group's Forge table, and AI-against-AI deck tests.

forge_table.py runs both on this host; this side decides who may ask for what. Cockatrice's deck storage is the
source of truth: the table gets every linked player's decks each time it starts. Forge lists them to everybody
at the table, so they carry their owner's folder. A test only takes the asking player's own decks.

  GET  /forge/           start the table if needed and go there. On Forge's own hostname, where the proxy sends / without a
                         token, it is a page that tells Forge the player's name first
  GET  /api/forge        {running, players, run, test}
  POST /api/forge/stop   end the table, also when a host left it stuck
  POST /api/forge/tests  {deck: id, opponents: [id or null], games}; null is a random Commander precon
"""
import json
import sys
import urllib.error
import urllib.parse
import urllib.request

import ai
import api


def call(cfg: dict, path: str, body=None, timeout: float = 20) -> dict:
    """Ask forge_table.py; its refusals come back as ApiError with its own words."""
    if not cfg.get("forgeApi"):
        raise api.ApiError(503, "Forge is not switched on.")
    req = urllib.request.Request(cfg["forgeApi"] + path, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as ex:
        raise api.ApiError(ex.code, json.loads(ex.read())["error"]) from ex
    except OSError as ex:
        print(f"portal: forge: {ex!r}", file=sys.stderr, flush=True)
        raise api.ApiError(503, "The Forge table is not answering. Try again in a minute, or tell an admin.") from ex


def convert(rows) -> list:
    """(owner, deck name, .cod text) rows as the table's decks; what is not a deck is left out."""
    decks = ((owner, ai.cod_to_deck(content, name, {})) for owner, name, content in rows)
    return [{"owner": owner, **{k: d[k] for k in ("name", "commanders", "main", "side", "printings")}} for owner, d in decks if d]


def enter(portal, who: str, host: str) -> tuple:
    """(redirect, "") from the portal, or ("", page) on Forge's hostname. Forge keeps a player's name in the browser, and
    only a page of its own origin can write it there."""
    link, home = open_table(portal, who), portal.cfg["forgeUrl"]
    if host != urllib.parse.urlsplit(home).netloc:
        return home, ""
    name = json.dumps(portal.store.link_of(who) or who).replace("<", "\\u003c")
    return "", ("<!doctype html><meta charset=utf-8><title>Forge</title><script>"
                f"localStorage.setItem('forge.playerName', {name}); location.replace({json.dumps(link)})</script>")


def open_table(portal, who: str) -> str:
    bots = portal.cfg.get("bots", [])
    decks = convert(row for row in portal.store.player_decks() if row[0] not in bots)
    table = call(portal.cfg, "/open", {"decks": decks, "art": f"http://127.0.0.1:{portal.cfg.get('port', 80)}/feed/custom/art/"}, timeout=100)
    portal.forge_runs[who] = table["run"]  # now.py: this player went there
    return portal.cfg["forgeUrl"] + "?token=" + urllib.parse.quote(table["token"])


def get_forge(r) -> dict:
    return {**call(r.portal.cfg, "/status"), **call(r.portal.cfg, "/tests/" + urllib.parse.quote(r.who, safe=""))}


def post_stop(r) -> dict:
    call(r.portal.cfg, "/stop", {}, timeout=40)
    return {"message": "The table is closed. Open Forge to start a fresh one."}


def post_test(r) -> dict:
    deck, opponents, games = r.body.get("deck"), r.body.get("opponents"), r.body.get("games")
    if type(deck) is not int or not isinstance(opponents, list) or not all(o is None or type(o) is int for o in opponents):
        raise api.ApiError(400, "Choose a deck and its opponents.")
    name = r.portal.store.link_of(r.who)
    mine = {i: (name, title, content) for i, title, content in ai.decks_of(r.portal.store, name)} if name else {}
    if not all(i in mine for i in [deck, *opponents] if i is not None):
        raise api.ApiError(404, "That is not one of your decks.")

    def one(i):
        found = convert([mine[i]])
        if not found:
            raise api.ApiError(400, f"{mine[i][1]} has no cards.")
        return found[0]
    return call(r.portal.cfg, "/tests", {"who": r.who, "deck": one(deck), "opponents": [o if o is None else one(o) for o in opponents], "games": games})
