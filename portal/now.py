"""What the player is doing right now, for the bar under the header: GET /api/now -> {now: [{text, href?, link?}]}.

Cockatrice games come from servatrice's match log (nix/match-log.patch): its database only learns of a game when
it ends. Grimorio lists a player's own games. Forge knows how many are connected but not who, so a player counts
as there once they opened the table from here and while anybody is still connected.
"""
import glob
import json
import os
import sys
import time

import ai
import api
import forge

# shortcut: a servatrice that crashed leaves its games unclosed in the log, shown for this long; ask servatrice if that bothers
QUIET = 30 * 60


def players(path: str):
    """The names of who sits in the game this match log is about; empty once it is over."""
    here = {}
    with open(path, encoding="utf-8") as f:
        for text in f:
            if not any(k in text for k in ("Event_Join", "Event_Leave", "Event_GameClosed")):
                continue
            try:
                events = json.loads(text)["events"]
            except ValueError:  # the line being written now
                continue
            for e in events:
                if e["type"] == "Event_GameClosed":
                    return []
                if e["type"] == "Event_Leave":
                    here.pop(e.get("player_id", 0), None)
                if e["type"] == "Event_Join" and not e["v"]["player_properties"].get("spectator"):
                    p = e["v"]["player_properties"]
                    here[p.get("player_id", 0)] = p["user_info"]["name"]
    return list(here.values())


def cockatrice(folder: str, name: str) -> list:
    for path in glob.glob(os.path.join(folder, "*.jsonl")):
        try:
            if time.time() - os.path.getmtime(path) < QUIET and name in (who := players(path)):
                others = [w for w in who if w != name]
                return [{"text": "In a Cockatrice game" + (f" with {', '.join(others)}" if others else ", waiting for players")}]
        except OSError:
            continue
    return []


def get_now(r) -> dict:
    p, out = r.portal, []
    name = p.store.link_of(r.who)
    if name and p.cfg.get("matchDir"):
        out += cockatrice(p.cfg["matchDir"], name)
    if p.cfg.get("aiApi"):
        try:
            if any(not g["ended"] for g in ai.Table(p.cfg["aiApi"], r.who).call("GET", "/api/playnet")):
                out.append({"text": "Playing the computer in Grimorio", "href": "/ai/", "link": "Go to it"})
        except (OSError, ValueError, KeyError) as ex:
            print(f"portal: now: grimorio: {ex!r}", file=sys.stderr, flush=True)
    if p.cfg.get("forgeApi"):
        try:
            f = forge.get_forge(r)
        except api.ApiError:
            f = {"players": 0, "test": None}
        if f["players"] and p.forge_runs.get(r.who) == f["run"]:
            out.append({"text": f"At the Forge table, {f['players']} connected", "href": "/forge/", "link": "Go to it"})
        test = f["test"]
        if test and test["state"] in ("waiting", "running"):
            game = f"game {min(len(test['results']) + 1, test['games'])} of {test['games']}" if test["state"] == "running" else "waiting for its turn"
            out.append({"text": f"Testing {test['deck']}: {game}", "href": "#/play", "link": "Results"})
    return {"now": out}
