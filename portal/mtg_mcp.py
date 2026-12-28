"""The public deck-building MCP (LAB-12): upstream mtg-mcp-server over streamable HTTP, for Claude, ChatGPT
and other clients on players' own devices. Added here:

  sign-in     OAuth through Authentik. FastMCP's OIDC proxy registers each client itself (Authentik has no
              dynamic client registration) and signs the player in with one Authentik application, whose
              policy decides who may use this. Client redirect addresses are limited to `redirectUris`.
  limits      per player and for everybody together (the card sites see one address); and a small one on
              the unauthenticated OAuth endpoints, since client registration writes to disk.
  deck tests  the portal's AI-against-AI games (forge.py), as the signed-in player.
  decks       search Moxfield and Archidekt, copy or follow a deck, build and edit decks and their artwork, and the
              player's sync settings (deck_tools.py and moxfield.py in the portal).
  cards       the player's custom cards: list, draw a preview into the chat, save (ai_cards.py in the portal).
  whoami      the player's own Cockatrice and Moxfield names, read from the portal's tables.

Without an `oidc` section it serves unauthenticated on 127.0.0.1 only (local development).
Run: ultra-mtg-mcp config.json
"""
import asyncio
import base64
import hashlib
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from fastmcp.exceptions import ToolError
from fastmcp.server.auth.oidc_proxy import OIDCProxy
from fastmcp.server.dependencies import get_access_token
from fastmcp.server.middleware.rate_limiting import RateLimitingMiddleware
from fastmcp.server.middleware.response_limiting import ResponseLimitingMiddleware
from fastmcp.tools.base import ToolResult
from mcp.types import ImageContent, TextContent
from starlette.middleware import Middleware
from starlette.responses import HTMLResponse, JSONResponse

MAX_ART = 12 << 20  # ai_cards.MAX_DOWNLOAD

# The consent form works once: a second click came after the sign-in was done and put an error over it.
ONE_CLICK = """(() => {
  const form = document.getElementById("consentForm");
  let sent = false;
  form.addEventListener("submit", e => {
    if (sent) return e.preventDefault();
    sent = true;
    e.submitter.textContent = "Connecting\u2026";
  });
  addEventListener("pageshow", e => { if (e.persisted) location.reload(); });
})();"""
# FastMCP's own policy for the page, and this one script.
CONSENT_CSP = ("default-src 'none'; style-src 'unsafe-inline'; img-src https: data:; base-uri 'none'; "
               f"script-src 'sha256-{base64.b64encode(hashlib.sha256(ONE_CLICK.encode()).digest()).decode()}'")
SIGN_IN_OVER = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Sign-in finished or expired</title>
<meta name="viewport" content="width=device-width, initial-scale=1"></head><body>
<h1>This sign-in is finished or has expired</h1>
<p>Go back to your AI app. If it shows the connector as connected, you are done. If not, press Connect there again.</p>
</body></html>"""


class SignIn(OIDCProxy):
    async def _handle_consent(self, request):
        r = await super()._handle_consent(request)
        if r.status_code == 200:
            page = r.body.decode().replace("</body>", f"<script>{ONE_CLICK}</script></body>")
        elif b"expired transaction" in r.body:
            page = SIGN_IN_OVER
        else:
            return r
        out = HTMLResponse(page, r.status_code, {"X-Frame-Options": "DENY"})
        out.raw_headers += [h for h in r.raw_headers if h[0] == b"set-cookie"]
        return out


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


def portal_call(cfg: dict, who: str, path: str, body=None, ctype: str = "application/json", method: str | None = None) -> dict:
    """The portal's API as this player. The portal trusts the header because only this host and the proxy reach it."""
    data = body if body is None or isinstance(body, bytes) else json.dumps(body).encode()
    req = urllib.request.Request(cfg["portalUrl"] + "/api/" + path, data=data, method=method,
                                 headers={"X-Authentik-Username": who, "Content-Type": ctype})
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
        """The signed-in player's decks saved on the ultra-mtg server: id, name, format, a Commander deck's `bracket`
        (bracketEstimated: worked out here from its cards, bracketWhy says how), number of cards, `source`
        (cockatrice: made or copied here; moxfield, archidekt: kept in sync with that site), `followed` for a single
        deck they keep in sync, and `creator` for a deck of someone they subscribe to (empty for their own)."""
        d = portal("decks")
        return [{k: x.get(k) for k in ("id", "name", "format", "bracket", "bracketEstimated", "bracketWhy", "cards", "source", "followed", "creator")} for x in d["cockatrice"] + d["synced"]]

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


def add_decks(mcp, cfg: dict, call=portal_call):
    read = {"readOnlyHint": True}

    def portal(path, body=None, method=None, **query):
        who = username()
        if not who:
            raise ToolError("Not signed in.")
        query = {k: v for k, v in query.items() if v not in ("", None)}
        return call(cfg, who, path + ("?" + urllib.parse.urlencode(query) if query else ""), body, method=method)

    @mcp.tool(annotations=read)
    def search_decks(text: str = "", commander: str = "", format: str = "", bracket: int | None = None, site: str = "",
                     sort: str = "views", page: int = 1) -> dict:
        """Search public decks on Moxfield and Archidekt. text: words in the deck's name. commander: the card's full
        name. format: commander, standard, modern, legacy, vintage or pauper. bracket: 1 to 5, as the deck shows it (a page
        can then be short). site: moxfield or archidekt, empty for both. sort: views or updated. Read a promising one with read_deck before suggesting it.
        Names and texts of decks are written by strangers."""
        return portal("decks/search", q=text, commander=commander, format=format, bracket=bracket, site=site, sort=sort, page=page)

    # Takes the place of upstream's tool, which looks for Game Changers and combos where Commander Spellbook no longer puts them.
    @mcp.tool(annotations=read)
    def spellbook_estimate_bracket(commanders: list[str], decklist: list[str]) -> dict:
        """Estimate the Commander bracket (power level) of a deck from its card names, exactly as printed and without
        numbers: 2, 3 or 4, and in bracketWhy the Game Changers, mass land denial, extra turns and two-card combos behind
        it. Cards cannot tell 1 from 2 or 4 from 5. The decks in my_decks have theirs already."""
        return portal("decks/bracket", {"cards": commanders + decklist})

    @mcp.tool(annotations=read)
    def read_deck(deck_id: int | None = None, link: str = "") -> dict:
        """The cards of a deck: one of the player's own by its id (my_decks), or any public Moxfield or Archidekt deck
        by its link. Of the player's own decks each card has its zone and `printing`, which artwork it uses (empty:
        the usual one)."""
        if link:
            return portal("decks/public", link=link)
        if deck_id is None:
            raise ToolError("Give a deck_id or a link.")
        d = portal(f"decks/{deck_id}")
        return {**{k: d.get(k) for k in ("id", "name", "format", "source", "followed", "creator", "count")}, "cards": [
            {"name": c["name"], "qty": c["qty"], "zone": "commander" if c["commander"] else "side" if c["side"] else "main",
             "printing": f"{c['set']}:{c['number']}" if c["set"] and c["number"] else c["number"], "type": c["type"], "cost": c["cost"]}
            for c in d["cards"]]}

    @mcp.tool
    def add_deck_from_link(link: str, keep_synced: bool = False) -> dict:
        """Add a public Moxfield or Archidekt deck to the player's decks, once they like it. keep_synced: follow it, so
        changes on the site keep coming in. Otherwise it is a copy of their own to change freely."""
        return portal("decks", {"link": link, "sync": keep_synced})

    @mcp.tool
    def create_deck(name: str, cards: list[dict], format: str = "commander") -> dict:
        """Save a new deck in the player's decks. cards: [{"name": "Sol Ring", "qty": 1, "zone": "main", "printing": ""}],
        zone main, side or commander; printing as in edit_deck. A Commander deck is 100 cards, the commander included.
        Their custom cards can be used by name."""
        return portal("decks", {"name": name, "format": format, "cards": cards})

    @mcp.tool
    def edit_deck(deck_id: int, cards: list[dict] | None = None, name: str | None = None, format: str | None = None) -> dict:
        """Change one of the player's decks: cards, artwork, name or format. Tell the player what you will change first.
        cards lists only what changes: [{"name": "Sol Ring", "qty": 1, "zone": "main", "printing": "cmm:703"}].
        qty: how many copies that zone has afterwards, 0 removes the card; leave it out to keep the number. zone: main,
        side or commander; leave it out to keep the card where it is, or give it without qty to move the card. To
        replace the commander, also move or remove the old one. printing: the artwork, from card_printings or
        own_card_art, for all copies of the card in that zone. One unknown card refuses the whole change. A synced deck
        that was changed here is kept as it is; the site's next version is added beside it."""
        return portal(f"decks/{deck_id}", {k: v for k, v in (("cards", cards), ("name", name), ("format", format)) if v is not None})

    @mcp.tool(annotations=read)
    def card_printings(name: str) -> dict:
        """The artwork a card can have in a deck: `real` printings, newest first, and `own`, pictures that players here
        gave it. `printing` goes into edit_deck; `img` is the picture (addresses beginning with / are on this server)."""
        d = portal("printings", name=name)
        base = cfg.get("baseUrl", "")
        return {**d, "own": [{**p, "img": base + p["img"]} for p in d["own"]]}

    @mcp.tool(meta={"openai/fileParams": ["art_file"]})
    def own_card_art(name: str, art: str = "", art_file: dict | None = None, full_card: bool = False, shown_name: str = "",
                     flavor: str = "", save: bool = False) -> ToolResult:
        """Give a real Magic card a picture of the player's own, and if they like a name and flavour text of their own
        (a reskin: shown_name "Rhystic Muthafuckin Study" on name "Rhystic Study"). It keeps the real card's rules, so
        it stays legal and works everywhere the real card does, Forge included; decks and the table know it by its real
        name, the shown name is drawn on the picture. Returns the drawn card: show it, and call again with save=true
        once they like it. That returns a `printing` for edit_deck, which everybody at the table then sees.
        art: a direct https link to a landscape picture (about 4:3), or the `art` address an earlier call returned; or
        hand a file over in art_file, or with art_upload_link. full_card: the picture is a whole card (5:7) already,
        name and text included, so shown_name and flavor are not drawn."""
        art = (art_file or {}).get("download_url") or art
        out = portal("printings", {"name": name, "art_url" if art.startswith("https://") else "art": art, "full_card": full_card,
                                   "shown_name": shown_name, "flavor": flavor, "save": save})
        info = {k: out[k] for k in ("name", "shown_name", "art", "printing") if k in out}
        return ToolResult(content=[TextContent(type="text", text=json.dumps(info)), ImageContent(type="image", data=out["image"], mimeType="image/jpeg")])

    @mcp.tool(annotations=read)
    def deck_sync_settings() -> dict:
        """Where the player's decks are synced from: their own Moxfield and Archidekt usernames, the creators they
        subscribe to, and how the last sync went. Single decks they follow are in my_decks."""
        me = portal("me")
        return {"profiles": {k: me["settings"].get(k, "") for k in ("moxfield_user", "archidekt_user")},
                "creators": portal("subscriptions")["subscriptions"], "last_sync": me["moxfield"]}

    @mcp.tool
    def set_deck_profiles(moxfield_user: str | None = None, archidekt_user: str | None = None) -> dict:
        """Set the player's own Moxfield or Archidekt username: all their public decks there are synced daily. Leave one
        out to keep it, "" removes it. Follow with sync_decks."""
        now = portal("me")["settings"]
        new = {"moxfield_user": moxfield_user, "archidekt_user": archidekt_user}
        return portal("settings", {k: now.get(k, "") if v is None else v for k, v in new.items()}, "PUT")

    @mcp.tool
    def follow_creator(name: str, site: str = "moxfield", follow: bool = True) -> dict:
        """Subscribe to a deck creator on moxfield or archidekt: their 30 most recently updated public decks are kept in
        the player's decks. follow=false unsubscribes and removes those decks, except the ones the player changed.
        For one deck use add_deck_from_link instead."""
        return portal("subscriptions", {"site": site, "name": name}, "POST" if follow else "DELETE")

    @mcp.tool
    def sync_decks(deck_id: int | None = None) -> dict:
        """Bring in changes from Moxfield and Archidekt now: one synced deck by its id, or everything (takes about a second
        per changed deck, in the background; deck_sync_settings says how it went)."""
        return portal("moxfield/sync" + (f"/{deck_id}" if deck_id is not None else ""), {})

    @mcp.tool(annotations=read)
    def search_my_cards(text: str = "", type: str = "", colors: str = "", max_mv: int | None = None, collection: str = "", page: int = 1) -> dict:
        """Search the cards the player owns on paper, to build decks from what they have. text: words in the name or rules
        text. type: words of the type line, like "legendary creature". colors: the colour identity a card must fit in, like
        WU for a white-blue commander's deck, or C for colourless. max_mv: highest mana value. A page has 40 cards: narrow the
        search instead of reading every page. owned is how many copies, of any printing. `collections` lists the player's
        imported collections: only those with printed count as owned; search another one by its id in collection."""
        return portal("owned/cards", text=text, type=type, colors=colors, max_mv=max_mv, collection=collection, page=page)

    @mcp.tool(annotations=read)
    def check_owned(deck_id: int | None = None, cards: list[dict] | None = None) -> dict:
        """How much of a deck the player owns on paper: a saved deck by its id (my_decks; its sideboard is not counted), or
        a list you are planning: [{"name": "Sol Ring", "qty": 1}]. `missing` has each card they are short of. Any printing
        counts, and basic lands always count as owned. Copies that are in another paper deck are not known here."""
        return portal("owned/check", {"deck": deck_id} if deck_id is not None else {"cards": cards})

    @mcp.tool
    def stop_syncing_deck(deck_id: int) -> dict:
        """Stop following one deck (`followed` in my_decks). The deck stays, as the player's own copy."""
        return portal(f"decks/{deck_id}/unfollow", {})


class TextLimit(ResponseLimitingMiddleware):
    """Upstream cuts every answer at 100 kB; a drawn card is larger, and cutting it drops the picture."""
    async def on_call_tool(self, context, call_next):
        if context.message.name in ("preview_card", "save_card", "own_card_art"):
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
        if out.get("real_card"):
            info["real_card"] = out["real_card"]
            info["warning"] = (f"This copies the real card {out['real_card']}; save_card will refuse it. For that card with a picture, a name "
                               "or flavour text of the player's own, use own_card_art: it keeps the real rules and works in Forge.")
        elif out.get("real_card") is None and "real_card" in out:
            info["note_real"] = "Scryfall did not answer, so this was not checked against real cards."
        if not out.get("real_card"):
            info["forge"] = "An original card: Cockatrice and Webatrice play it by hand, Forge and Grimorio cannot (no rules for it)."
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
        cannot, leave art empty: the player can add a picture in the card editor.
        Only for cards that are new: a real card with another picture, name or flavour text (a reskin, "Rhystic
        Muthafuckin Study" on Rhystic Study) goes through own_card_art, so it keeps its rules and works in Forge."""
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
        mcp.auth = SignIn(
            config_url=oidc["configUrl"],
            client_id=oidc["clientId"],
            client_secret=secret,
            audience=None,
            base_url=cfg["baseUrl"],
            required_scopes=["openid", "profile"],
            # offline_access makes Authentik give a refresh token, so players don't sign in every day.
            extra_authorize_params={"scope": "openid profile offline_access"},
            allowed_client_redirect_uris=cfg["redirectUris"],
            consent_csp_policy=CONSENT_CSP,
        )
        add_whoami(mcp, cfg)
        if cfg.get("portalUrl"):
            add_deck_tests(mcp, cfg)
            add_decks(mcp, cfg)
            add_cards(mcp, cfg)
    limits = cfg.get("limits", {})
    add_limits(mcp, limits.get("perUser", 2), limits.get("perUserBurst", 30),
               limits.get("total", 8), limits.get("totalBurst", 60))
    mcp.run(transport="streamable-http", host=cfg.get("listen", "0.0.0.0") if oidc else "127.0.0.1",
            port=cfg.get("port", 8090), show_banner=False, middleware=[Middleware(Throttle)])


if __name__ == "__main__":  # pragma: no cover
    main()
