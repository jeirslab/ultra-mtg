"""The public deck-building MCP (LAB-12): upstream mtg-mcp-server over streamable HTTP, for Claude, ChatGPT
and other clients on players' own devices. Added here:

  sign-in     OAuth through Authentik. FastMCP's OIDC proxy registers each client itself (Authentik has no
              dynamic client registration) and signs the player in with one Authentik application, whose
              policy decides who may use this. Client redirect addresses are limited to `redirectUris`.
  limits      per player and for everybody together (the card sites see one address); and a small one on
              the unauthenticated OAuth endpoints, since client registration writes to disk.
  deck tests  the portal's AI-against-AI games (forge.py), as the signed-in player.
  cards       the player's custom cards: list, draw a preview into the chat, save (ai_cards.py in the portal).
  whoami      the player's own Cockatrice and Moxfield names, read from the portal's tables.

Without an `oidc` section it serves unauthenticated on 127.0.0.1 only (local development).
Run: ultra-mtg-mcp config.json
"""
import asyncio
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.request

from fastmcp.exceptions import ToolError
from fastmcp.server.auth.oidc_proxy import OIDCProxy
from fastmcp.server.dependencies import get_access_token
from fastmcp.server.middleware.rate_limiting import RateLimitingMiddleware
from fastmcp.server.middleware.response_limiting import ResponseLimitingMiddleware
from fastmcp.tools.base import ToolResult
from mcp.types import ImageContent, TextContent
from starlette.middleware import Middleware
from starlette.responses import JSONResponse

MAX_ART = 12 << 20  # ai_cards.MAX_DOWNLOAD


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


def portal_call(cfg: dict, who: str, path: str, body=None, ctype: str = "application/json") -> dict:
    """The portal's API as this player. The portal trusts the header because only this host and the proxy reach it."""
    data = body if body is None or isinstance(body, bytes) else json.dumps(body).encode()
    req = urllib.request.Request(cfg["portalUrl"] + "/api/" + path, data=data, headers={"X-Authentik-Username": who, "Content-Type": ctype})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as ex:
        raise ToolError(json.loads(ex.read()).get("error") or "The portal refused that.") from ex
    except OSError as ex:
        raise ToolError("The ultra-mtg portal is not answering.") from ex


def portal_art(cfg: dict, who: str, data: bytes) -> dict:
    edge = secrets.token_hex(16)
    head = f'--{edge}\r\nContent-Disposition: form-data; name="image"; filename="art"\r\n\r\n'
    return portal_call(cfg, who, "cards/ai/art", head.encode() + data + f"\r\n--{edge}--\r\n".encode(), f"multipart/form-data; boundary={edge}")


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


class TextLimit(ResponseLimitingMiddleware):
    """Upstream cuts every answer at 100 kB; a drawn card is larger, and cutting it drops the picture."""
    async def on_call_tool(self, context, call_next):
        if context.message.name in ("preview_card", "save_card"):
            return await call_next(context)
        return await super().on_call_tool(context, call_next)


def add_cards(mcp, cfg: dict, call=portal_call, send_art=None, clock=time.monotonic):
    mcp.middleware[:] = [TextLimit(max_size=m.max_size, truncation_suffix=m.truncation_suffix, tools=m.tools)
                         if type(m) is ResponseLimitingMiddleware else m for m in mcp.middleware]
    links = {}  # one-time upload links: token -> (player, expiry). A restart forgets them; ask for a new one.

    def player() -> str:
        who = username()
        if not who:
            raise ToolError("Not signed in.")
        return who

    def draw(body: dict, art: str, art_file: dict | None) -> ToolResult:
        art = (art_file or {}).get("download_url") or art
        if art:
            body["art_url" if art.startswith("https://") and not art.startswith("https://cards.scryfall.io/") else "art"] = art
        out = call(cfg, player(), "cards/ai", body)
        info = {"art": out["art"], "saved": body["save"]}
        if body["save"]:
            info["card_id"] = out["card"]["id"]
        elif not out["art"]:
            info["note"] = "No art yet: the grey area is a placeholder."
        return ToolResult(content=[TextContent(type="text", text=json.dumps(info)),
                                   ImageContent(type="image", data=out["image"], mimeType="image/jpeg")])

    @mcp.tool(annotations={"readOnlyHint": True})
    def my_custom_cards() -> list[dict]:
        """The signed-in player's own custom Magic cards on the ultra-mtg server, newest first. `id` is what
        save_card takes to change one."""
        keep = ("id", "name", "cost", "types", "subs", "keywords", "text", "flavor", "pt", "set", "art")
        return [{k: c.get(k) for k in keep} for c in call(cfg, player(), "cards/mine")["cards"]]

    @mcp.tool(annotations={"readOnlyHint": True}, meta={"openai/fileParams": ["art_file"]})
    def preview_card(name: str, type_line: str, mana_cost: str = "", text: str = "", keywords: list[str] | None = None,
                     flavor: str = "", pt: str = "", art: str = "", art_file: dict | None = None) -> ToolResult:
        """Draw a custom Magic card and show it, without saving it. Show the player the picture and keep adjusting
        until they like it, then call save_card.
        type_line: "Legendary Creature \u2014 Goblin Wizard". mana_cost: "{1}{R}". text: rules text, one ability per
        line, symbols in braces; put keyword abilities (Flying, Haste) in `keywords`, not in text. pt: "2/1", or a
        planeswalker's loyalty.
        art: a direct https link to a landscape picture (about 4:3), or the `art` address an earlier call returned: pass
        that one on, links from AI apps expire. If you can generate pictures, make one without text or a frame and
        hand it over in art_file, as a link, or, when it is a file on this computer, with art_upload_link. If you
        cannot, leave art empty: the player can add a picture in the card editor."""
        return draw({"name": name, "type_line": type_line, "mana_cost": mana_cost, "text": text, "keywords": keywords or [],
                     "flavor": flavor, "pt": pt, "save": False}, art, art_file)

    @mcp.tool(meta={"openai/fileParams": ["art_file"]})
    def save_card(name: str, type_line: str, mana_cost: str = "", text: str = "", keywords: list[str] | None = None,
                  flavor: str = "", pt: str = "", art: str = "", art_file: dict | None = None, set_code: str = "",
                  card_id: str = "") -> ToolResult:
        """Save a custom card for the whole playgroup, in Cockatrice and on the website. Only when the player says so,
        after preview_card; same fields. set_code: 2 to 5 letters, empty for the group's set. card_id (from
        my_custom_cards or an earlier save) changes that card instead of adding one: send every field, not only the
        changed ones."""
        return draw({"name": name, "type_line": type_line, "mana_cost": mana_cost, "text": text, "keywords": keywords or [],
                     "flavor": flavor, "pt": pt, "set": set_code, "id": card_id, "save": True}, art, art_file)

    @mcp.tool
    def art_upload_link() -> dict:
        """A one-time address, good for 15 minutes, to upload one PNG, JPEG or WebP file (up to 12 MiB) from the computer you run
        on, for clients with a shell: run the returned command. The answer's `art` goes into preview_card."""
        who, now = player(), clock()
        for t in [t for t, (w, until) in links.items() if until < now or w == who]:
            del links[t]
        token = secrets.token_urlsafe(24)
        links[token] = (who, now + 900)
        return {"command": f"curl -sS --data-binary @FILE {cfg['baseUrl']}/art/{token}"}

    @mcp.custom_route("/art/{token}", methods=["POST"])
    async def upload(request):
        who, until = links.pop(request.path_params["token"], ("", 0))
        if not who or until < clock():
            return JSONResponse({"error": "This link was used or has expired."}, 404)
        data = b""
        async for chunk in request.stream():
            data += chunk
            if len(data) > MAX_ART:
                return JSONResponse({"error": "The file is larger than 12 MiB."}, 413)
        try:
            return JSONResponse({"art": (await asyncio.to_thread(send_art or portal_art, cfg, who, data))["art"]})
        except ToolError as ex:
            return JSONResponse({"error": str(ex)}, 400)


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
            add_cards(mcp, cfg)
    limits = cfg.get("limits", {})
    add_limits(mcp, limits.get("perUser", 2), limits.get("perUserBurst", 30),
               limits.get("total", 8), limits.get("totalBurst", 60))
    mcp.run(transport="streamable-http", host=cfg.get("listen", "0.0.0.0") if oidc else "127.0.0.1",
            port=cfg.get("port", 8090), show_banner=False, middleware=[Middleware(Throttle)])


if __name__ == "__main__":  # pragma: no cover
    main()
