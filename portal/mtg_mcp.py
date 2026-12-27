"""The public deck-building MCP (LAB-12): upstream mtg-mcp-server over streamable HTTP, for Claude, ChatGPT
and other clients on players' own devices. Added here:

  sign-in     OAuth through Authentik. FastMCP's OIDC proxy registers each client itself (Authentik has no
              dynamic client registration) and signs the player in with one Authentik application, whose
              policy decides who may use this. Client redirect addresses are limited to `redirectUris`.
  limits      per player and for everybody together (the card sites see one address); and a small one on
              the unauthenticated OAuth endpoints, since client registration writes to disk.
  deck tests  the portal's AI-against-AI games (forge.py), as the signed-in player.
  whoami      the player's own Cockatrice and Moxfield names, read from the portal's tables.

Without an `oidc` section it serves unauthenticated on 127.0.0.1 only (local development).
Run: ultra-mtg-mcp config.json
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

from fastmcp.exceptions import ToolError
from fastmcp.server.auth.oidc_proxy import OIDCProxy
from fastmcp.server.dependencies import get_access_token
from fastmcp.server.middleware.rate_limiting import RateLimitingMiddleware
from starlette.middleware import Middleware


def username() -> str:
    """The Authentik username of the signed-in player (the key all the apps share); "" when not signed in."""
    token = get_access_token()
    return str(token.claims.get("preferred_username") or "") if token else ""


class Throttle:
    """One token bucket for every request outside the MCP endpoint (sign-in, registration, token)."""

    def __init__(self, app, rate: float = 1.0, burst: int = 30, path: str = "/mcp", clock=time.monotonic):
        self.app, self.rate, self.burst, self.path, self.clock = app, rate, burst, path, clock
        self.tokens, self.at = float(burst), clock()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"] != self.path:
            now = self.clock()
            self.tokens, self.at = min(self.burst, self.tokens + (now - self.at) * self.rate), now
            if self.tokens < 1:
                await send({"type": "http.response.start", "status": 429, "headers": [(b"retry-after", b"30")]})
                await send({"type": "http.response.body", "body": b"Too many requests\n"})
                return
            self.tokens -= 1
        await self.app(scope, receive, send)


def player_data(cfg: dict, who: str) -> dict:
    import pymysql  # as in portal.py

    conn = pymysql.connect(unix_socket=cfg["dbSocket"], user=cfg["dbUser"], database="ultra_mtg")
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT cockatrice_name FROM accounts WHERE authentik_user=%s", (who,))
            row = cur.fetchone()
            cur.execute("SELECT k, v FROM settings WHERE authentik_user=%s", (who,))
            settings = dict(cur.fetchall())
    finally:
        conn.close()
    return {"cockatrice_name": row[0] if row else None, **{k: settings.get(k) for k in ("moxfield_user", "archidekt_user")}}


def add_whoami(mcp, cfg: dict, data=player_data):
    @mcp.tool(annotations={"readOnlyHint": True})
    def whoami() -> dict:
        """The signed-in player: username, Cockatrice name, Moxfield and Archidekt usernames (set on the ultra-mtg hub).
        Use moxfield_user with the moxfield tools when they ask about their own decks."""
        who = username()
        if not who:
            raise ToolError("Not signed in.")
        return {"username": who, **data(cfg, who)}


def portal_call(cfg: dict, who: str, path: str, body=None) -> dict:
    """The portal's API as this player. The portal trusts the header because only this host and the proxy reach it."""
    req = urllib.request.Request(cfg["portalUrl"] + "/api/" + path, data=None if body is None else json.dumps(body).encode(),
                                 headers={"X-Authentik-Username": who, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as ex:
        raise ToolError(json.loads(ex.read()).get("error") or "The portal refused that.") from ex
    except OSError as ex:
        raise ToolError("The ultra-mtg portal is not answering.") from ex


def add_deck_tests(mcp, cfg: dict, call=portal_call):
    def portal(path, body=None):
        who = username()
        if not who:
            raise ToolError("Not signed in.")
        return call(cfg, who, path, body)

    @mcp.tool(annotations={"readOnlyHint": True})
    def my_decks() -> list[dict]:
        """The signed-in player's decks saved on the ultra-mtg server: id, name, format, number of cards, and
        `creator` for a deck of someone they subscribe to (empty for their own)."""
        d = portal("decks")
        return [{k: x[k] for k in ("id", "name", "format", "cards", "creator")} for x in d["cockatrice"] + d["synced"]]

    @mcp.tool
    def start_deck_test(deck_id: int, games: int = 5, opponent_deck_ids: list[int] | None = None, random_precons: int = 1) -> dict:
        """Have the computer (Forge's AI) play one of the player's Commander decks and count the wins. Ids come from
        my_decks. Opponents: up to 3 of the player's own decks, or, without opponent_deck_ids, that many random
        Commander precons. 1 to 20 games. It runs in the background, often a minute or more per game, one test per
        player at a time: read it with deck_test_result."""
        opponents = opponent_deck_ids or [None] * max(0, min(random_precons, 4))  # the server refuses 0 and 4
        return portal("forge/tests", {"deck": deck_id, "opponents": opponents, "games": games})["test"]

    @mcp.tool(annotations={"readOnlyHint": True})
    def deck_test_result() -> dict:
        """The player's latest deck test: state (waiting, running, done, failed), opponents, and each finished game's
        winner (0 is the tested deck, 1 and up the opponents in order, null a draw), turns (all players' counted) and
        seconds. The AI plays simply and few games say little: present the result as a hint, not a rating."""
        return portal("forge")["test"] or {"state": "none"}


def add_limits(mcp, per_user: float, burst: int, total: float, total_burst: int):
    mcp.add_middleware(RateLimitingMiddleware(per_user, burst, get_client_id=lambda _ctx: username() or "local"))
    mcp.add_middleware(RateLimitingMiddleware(total, total_burst, global_limit=True))


def main() -> None:  # pragma: no cover
    with open(sys.argv[1], encoding="utf-8") as f:
        cfg = json.load(f)
    from mtg_mcp_server.server import mcp  # reads MTG_MCP_* from the environment at import

    oidc = cfg.get("oidc")
    if oidc:
        with open(os.path.join(os.environ["CREDENTIALS_DIRECTORY"], "oidc-secret"), encoding="utf-8") as f:
            secret = f.read().strip()
        mcp.auth = OIDCProxy(
            config_url=oidc["configUrl"],
            client_id=oidc["clientId"],
            client_secret=secret,
            audience=None,
            base_url=cfg["baseUrl"],
            required_scopes=["openid", "profile"],
            # offline_access makes Authentik give a refresh token, so players don't sign in every day.
            extra_authorize_params={"scope": "openid profile offline_access"},
            allowed_client_redirect_uris=cfg["redirectUris"],
        )
        add_whoami(mcp, cfg)
        if cfg.get("portalUrl"):
            add_deck_tests(mcp, cfg)
    limits = cfg.get("limits", {})
    add_limits(mcp, limits.get("perUser", 2), limits.get("perUserBurst", 30),
               limits.get("total", 8), limits.get("totalBurst", 60))
    mcp.run(transport="streamable-http", host=cfg.get("listen", "0.0.0.0") if oidc else "127.0.0.1",
            port=cfg.get("port", 8090), show_banner=False, middleware=[Middleware(Throttle)])


if __name__ == "__main__":  # pragma: no cover
    main()
