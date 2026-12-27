"""Custom cards made in the player's own AI app (LAB-24), for the MCP's card tools (mtg_mcp.py).

  POST /api/cards/ai   {name, type_line, mana_cost, text, keywords, flavor, pt, art | art_url, set, id, save}
                       -> {card, art, image}: the drawn card as base64 JPEG, with `art` as the kept picture's address
  POST /api/cards/ai/art   multipart "image", larger than the editor takes -> {art}

The AI writes the card; the checks are the editor's. Without `save` only the picture is kept, so that a link that
expires in the AI app still works when the card is saved. A card saved here opens in the editor like any other.
"""
import base64
import http.client
import io
import ipaddress
import json
import re
import socket
import ssl
import time
import urllib.error
import urllib.parse

import card_maker
import cards_api
import custom_cards as cc

MAX_DOWNLOAD = 12 << 20
FETCH_SECONDS = 20


class _Pinned(http.client.HTTPSConnection):
    """HTTPS to an address that was already checked, so a second DNS answer cannot point somewhere else."""

    def __init__(self, host, ip):
        super().__init__(host, timeout=10, context=ssl.create_default_context())
        self.ip = ip

    def connect(self):
        self.sock = self._context.wrap_socket(socket.create_connection((self.ip, 443), self.timeout), server_hostname=self.host)


def _ips(host: str) -> set:
    try:
        return {x[4][0] for x in socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)}
    except OSError as ex:
        raise cc.CardError(f"Could not find {host}.") from ex


def public_ip(host: str, own: str = "") -> str:
    """The host's IPv4 address, only if every one of them is on the public internet: players choose these links.
    Not our own public address (`own` is the portal's name) either: from in here it reaches the sites that are
    only for the home network."""
    ips = _ips(host)
    if not ips or not all(ipaddress.ip_address(ip).is_global for ip in ips) or (own and ips & _ips(own)):
        raise cc.CardError("That picture's address is not on the public internet.")
    return min(ips)


def download(url: str, own: str = "", connect=_Pinned) -> bytes:
    until = time.monotonic() + FETCH_SECONDS
    for _ in range(4):
        u = urllib.parse.urlsplit(url)
        if u.scheme != "https" or not u.hostname or u.port not in (None, 443) or u.username:
            raise cc.CardError("The picture needs a plain https:// link.")
        conn = connect(u.hostname, public_ip(u.hostname, own))
        try:
            conn.request("GET", urllib.parse.quote(u.path or "/", safe="/%:@!$&'()*+,;=~") + (f"?{u.query}" if u.query else ""),
                         headers={"User-Agent": "ultra-mtg/1.0", "Accept": "image/*"})
            r = conn.getresponse()
            if r.status in (301, 302, 303, 307, 308):
                url = urllib.parse.urljoin(url, r.headers.get("Location") or "")
                continue
            if r.status != 200:
                raise cc.CardError(f"The picture's site answered {r.status}.")
            data = b""
            while chunk := r.read1(1 << 16):
                data += chunk
                if len(data) > MAX_DOWNLOAD:
                    raise cc.CardError("That picture is too large.")
                if time.monotonic() > until:
                    raise cc.CardError("That picture took too long to download.")
            return data
        except (OSError, http.client.HTTPException, ValueError) as ex:
            raise cc.CardError("Could not download that picture.") from ex
        finally:
            conn.close()
    raise cc.CardError("That link redirects too often.")


def jpeg(data: bytes) -> bytes:
    """Any PNG, JPEG or WebP as a JPEG of at most 1600 pixels."""
    from PIL import Image
    try:
        im = Image.open(io.BytesIO(data), formats=("PNG", "JPEG", "WEBP"))
        if im.width * im.height > 5000 * 5000:
            raise cc.CardError("That picture has too many pixels.")
        im = im.convert("RGB")
    except (OSError, ValueError, Image.DecompressionBombError) as ex:
        raise cc.CardError("The link must lead straight to a PNG, JPEG or WebP picture.") from ex
    im.thumbnail((1600, 1600))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=90)
    return out.getvalue()


def post_ai_art(r) -> dict:
    data = r.body.get("image")
    if not isinstance(data, bytes):
        raise cc.CardError("Choose an image.")
    return {"art": cards_api.store_art(r, jpeg(data), "jpg")}


def _blank() -> bytes:
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (665, 500), (150, 146, 138)).save(out, "JPEG")
    return out.getvalue()


def _stored(r, address: str) -> bytes:
    if address.startswith("https://cards.scryfall.io/"):
        return download(address)
    return cards_api.get_art(r, address.rsplit("/", 1)[1]).body


def _cost(text) -> str:
    """{2}{R}, 2R or 2 R, as the editor keeps it."""
    s = str(text or "").upper().replace(" ", "")
    return "".join(x if x[0] == "{" else f"{{{x}}}" for x in re.findall(r"\{[^{}]*\}|\d+|.", s))


def _rules(text, name) -> str:
    """Rules text to compare: the card's own name as ~, case and spacing ignored."""
    return " ".join(re.sub(re.escape(str(name)), "~", str(text or ""), flags=re.I).lower().split()) if name else ""


def real_card(name: str, text: str, lookup, ask_=None) -> str | None:
    """The real card a custom one copies, by its name or its whole rules text: "" for none, None when Scryfall did not answer."""
    import deck_tools  # it imports api, which imports this module
    try:
        if found := lookup([{"name": name}]):
            return found[0]["name"]
        mine = _rules(text, name)
        if len(mine) < 12:  # "Flying" alone is half the creatures in the game
            return ""
        line = max(str(text).splitlines(), key=len)
        line = re.sub(re.escape(name), "~", line, flags=re.I).replace('"', "")[:120]
        try:
            hits = (ask_ or deck_tools.ask)(deck_tools.PRINTINGS + urllib.parse.urlencode({"q": f'o:"{line}"', "unique": "cards"}))["data"]
        except urllib.error.HTTPError as ex:
            if ex.code == 404:  # Scryfall's answer for no cards
                return ""
            raise
        return next((c["name"] for c in hits if _rules(c.get("oracle_text"), c["name"]) == mine), "")
    except (OSError, ValueError, KeyError, TypeError):
        return None


def post_ai_card(r) -> dict:
    b, old = r.body, None
    fields, card_id, set_code = {}, str(b.get("id") or ""), str(b.get("set") or "")
    if card_id:
        old = cards_api._row(r, card_id)
        if old["owner"] != r.who:
            raise cc.CardError("Only its maker can change that card.", 403)
        fields, set_code = json.loads(old["data"] or "{}"), set_code or old["set_code"]
    types, _, subs = re.sub(r"\s+(-|\u2013|\u2014)\s+", "\u2014", str(b.get("type_line") or ""), count=1).partition("\u2014")
    fields.update(name=b.get("name"), cost=_cost(b.get("mana_cost")), types=types.split(), subs=subs.split(),
                  keywords=b.get("keywords") or [], text=b.get("text"), flavor=b.get("flavor"), pt=b.get("pt"))
    if not fields["types"]:
        raise cc.CardError("The card needs a type line, like: Legendary Creature \u2014 Goblin Wizard.")
    if b.get("art_url"):
        fields.update(art="", artist="", zoom=1, x=0, y=0)
    elif b.get("art"):
        fields["art"] = b["art"]
    data = cards_api.clean(fields)  # before the picture, which costs a download
    if b.get("art_url"):
        picture = jpeg(download(str(b["art_url"]), r.portal.cfg.get("host", "")))
        data["art"] = cards_api.store_art(r, picture, "jpg")
    else:
        picture = jpeg(_stored(r, data["art"])) if data["art"] else _blank()
    name, rules = " ".join(data["name"].split()), "\n".join(x for x in (", ".join(data["keywords"]), data["text"]) if x)
    # A copy of a real card belongs on the real card (own_card_art): Forge has rules only for real cards.
    real = real_card(name, rules, r.portal.lookup)
    if real and b.get("save") is True:
        raise cc.CardError(f"This is the real card {real}, by its name or its rules text. Give {real} a picture, and a name of your own "
                           "if you like, with own_card_art instead: then it keeps its rules, its legality and works in Forge.")
    drawn = card_maker.render({
        "name": name, "mana_cost": data["cost"], "pt": data["pt"], "flavour": data["flavor"],
        "type_line": " ".join(data["supertypes"] + data["types"]) + (" \u2014 " + " ".join(data["subs"]) if data["subs"] else ""),
        "text": rules}, picture)
    card = cards_api.save(r, data, set_code, drawn, card_id) if b.get("save") is True else data
    return {"card": card, "art": data["art"], "image": base64.b64encode(drawn).decode(), "real_card": real}
