"""AI card maker (LAB-14): a player's prompt becomes a silly card in the shared custom set.

  /card-maker   describe a card -> preview -> save (through custom_cards.create_card, set AICM)

Three steps: the fleet's LLM gateway writes the card (OpenAI chat completions), ComfyUI paints the art
(FLUX.1-schnell), and render() lays both into our own plain frame (drawn here: no Wizards frame images or
symbols). Both services are ours; a prompt never leaves the house. ComfyUI is started by hand and stopped
after use, so it is often off: that is checked first, before the LLM is woken.
"""
import base64
import html
import io
import json
import os
import re
import secrets
import sys
import threading
import time
import urllib.parse
import urllib.request

import custom_cards

SET_CODE = "AICM"
MAX_PROMPT = 500
MAX_REPLY = 1 << 20
MAX_ART = 8 << 20
ART_WAIT = 600  # seconds; a cold FLUX load takes about a minute
CAPS = {"name": 40, "mana_cost": 30, "type_line": 60, "pt": 7, "text": 400, "flavour": 160, "art": 600}

SYSTEM = """You design funny custom Magic: The Gathering cards for a group of friends, in the official templating.
Answer with one JSON object and nothing else, with these string keys:
name (short), mana_cost (like {1}{G}{U}; empty for a land), type_line (like "Creature \u2014 Goose Wizard"),
pt (like "2/3" for creatures, else empty), text (rules text, at most 3 short abilities, new line between them,
~ is not used: write the card's name), flavour (one witty line), art (a description of the illustration
for an image model: subject, setting, mood; no text, no card frame, no real people)."""


class MakerError(ValueError):
    pass


def _read(url, cap, data=None, headers=None, timeout=30) -> bytes:
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read(cap + 1)
    if len(body) > cap:
        raise MakerError("A service answered with too much data.")
    return body


def parse_card(reply: str) -> dict:
    """The model's answer as card fields: cut to length, mana cost reduced to symbols a card can have."""
    m = re.search(r"\{.*\}", reply, re.S)
    try:
        raw = json.loads(m.group(0))
        card = {k: str(raw.get(k) or "").strip()[:n] for k, n in CAPS.items()}
    except (AttributeError, ValueError) as ex:
        raise MakerError("The card writer answered nonsense. Try again.") from ex
    if not card["name"] or not card["type_line"]:
        raise MakerError("The card writer left the card unfinished. Try again.")
    card["mana_cost"] = "".join(f"{{{s}}}" for s in
                                re.findall(r"\d+|[WUBRGCXYZ](?:/[WUBRGP])?", card["mana_cost"].upper()))
    if not re.fullmatch(r"[0-9*X+-]{1,3}/[0-9*X+-]{1,3}", card["pt"]):
        card["pt"] = ""
    return card


def write_card(cfg: dict, prompt: str, key: str) -> dict:
    body = {"model": cfg["llmModel"], "temperature": 0.9, "max_tokens": 4000,
            "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}]}
    reply = _read(cfg["llmUrl"].rstrip("/") + "/chat/completions", MAX_REPLY, json.dumps(body).encode(),
                  {"Authorization": f"Bearer {key}"} if key else None, timeout=600)
    return parse_card(json.loads(reply)["choices"][0]["message"].get("content") or "")


def workflow(text: str, seed: int) -> dict:
    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "flux1-schnell-fp8.safetensors"}},
        "2": {"class_type": "CLIPTextEncode", "inputs": {"text": text, "clip": ["1", 1]}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": "", "clip": ["1", 1]}},
        "4": {"class_type": "EmptySD3LatentImage", "inputs": {"width": 1024, "height": 768, "batch_size": 1}},
        "5": {"class_type": "KSampler", "inputs": {
            "model": ["1", 0], "positive": ["2", 0], "negative": ["3", 0], "latent_image": ["4", 0], "seed": seed,
            "steps": 4, "cfg": 1.0, "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0}},
        "6": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
        "7": {"class_type": "SaveImage", "inputs": {"images": ["6", 0], "filename_prefix": "ultra-mtg"}},
    }


def paint(cfg: dict, description: str) -> bytes:
    base = cfg["comfyUrl"].rstrip("/")
    text = f"fantasy trading card illustration, painterly, humorous, no text, no border. {description}"
    job = {"prompt": workflow(text, secrets.randbelow(2 ** 31))}
    pid = json.loads(_read(base + "/prompt", MAX_REPLY, json.dumps(job).encode()))["prompt_id"]
    deadline = time.monotonic() + ART_WAIT
    while time.monotonic() < deadline:
        done = json.loads(_read(f"{base}/history/{urllib.parse.quote(pid)}", MAX_REPLY)).get(pid)
        if done:
            for node in done.get("outputs", {}).values():
                for im in node.get("images", []):
                    q = urllib.parse.urlencode({k: im.get(k, "") for k in ("filename", "subfolder", "type")})
                    return _read(f"{base}/view?{q}", MAX_ART)
            raise MakerError("The art machine could not paint that. Try again.")
        time.sleep(2)
    raise MakerError("The art took too long. Try again.")


# ── the frame ───────────────────────────────────────────────────────────────

W, H = 745, 1040
FRAME = {"W": (222, 214, 184), "U": (120, 165, 205), "B": (105, 95, 105), "R": (205, 120, 95),
         "G": (115, 160, 115), "gold": (200, 170, 95), "": (170, 170, 175)}
PIP = {"W": (248, 246, 216), "U": (170, 224, 250), "B": (170, 160, 160), "R": (249, 170, 143), "G": (155, 211, 174)}


def _font(style: str, size: int):
    from PIL import ImageFont
    return ImageFont.truetype(os.path.join(os.environ["ULTRA_MTG_FONTS"], f"DejaVuSerif{style}.ttf"), size)


_symbols = {}


def _symbol(code: str):
    """Scryfall's drawing of a symbol, the one the card editor shows, or None; kept once fetched."""
    code = code.upper().replace("/", "")
    if code in _symbols or not re.fullmatch(r"[A-Z0-9\u00bd\u221e]{1,6}", code):
        return _symbols.get(code)
    import cairosvg
    from PIL import Image
    names = {"\u00bd": "HALF", "\u221e": "INFINITY"}
    try:
        req = urllib.request.Request(f"https://svgs.scryfall.io/card-symbols/{names.get(code, code)}.svg", headers={"User-Agent": "ultra-mtg/1.0"})
        with urllib.request.urlopen(req, timeout=5) as r:
            svg = r.read(1 << 18)
        _symbols[code] = Image.open(io.BytesIO(cairosvg.svg2png(svg, output_width=160, output_height=160))).convert("RGBA")
    except Exception as ex:  # noqa: BLE001 - a letter in a circle still reads
        print(f"portal: symbol {code}: {ex!r}", file=sys.stderr, flush=True)
    return _symbols.get(code)


def _pip(img, d, x, y, symbol, size, shadow=False):
    icon = _symbol(symbol)
    if icon:
        if shadow:  # as in a printed mana cost
            d.ellipse((x - 1, y + 2, x + size - 1, y + size + 2), fill=(25, 22, 20))
        icon = icon.resize((size, size))
        return img.paste(icon, (int(x), int(y)), icon)
    d.ellipse((x, y, x + size, y + size), fill=PIP.get(symbol[0], (205, 200, 195)), outline=(40, 40, 40))
    d.text((x + size / 2, y + size / 2), symbol[:3], font=_font("-Bold", int(size * (0.35 if len(symbol) > 2 else 0.62))),
           fill=(20, 20, 20), anchor="mm")


def _wrap(d, text: str, font, width: int, pip: int) -> list:
    """Lines of words; a {X} symbol is as wide as a pip."""
    def size(s):
        return sum(pip if p.startswith("{") else d.textlength(p, font=font) for p in re.split(r"(\{[^}]*\})", s) if p)
    lines = []
    for paragraph in text.split("\n"):
        line = ""
        for word in paragraph.split():
            if line and size(f"{line} {word}") > width:
                lines.append(line)
                line = word
            else:
                line = f"{line} {word}".strip()
        lines.append(line)
    return lines


def _fit(d, text: str, style: str, size: int, width: int) -> tuple:
    """(text, font) that fit in width: a smaller font down to 14, then the text cut short with an ellipsis."""
    while size > 14 and d.textlength(text, font=_font(style, size)) > width:
        size -= 2
    font = _font(style, size)
    while len(text) > 1 and d.textlength(text, font=font) > width:
        text = text[:-2].rstrip() + "\u2026"
    return text, font


def render(card: dict, art: bytes) -> bytes:
    """The card as a 745x1040 JPEG. `art` is whatever ComfyUI saved."""
    from PIL import Image, ImageDraw, ImageOps
    Image.MAX_IMAGE_PIXELS = 4096 * 4096
    cost = re.findall(r"\{([^}]*)\}", card["mana_cost"])
    colours = [c for c in "WUBRG" if c in card["mana_cost"]]
    colour = FRAME["gold" if len(colours) > 1 else "".join(colours)]
    ink, paper = (25, 22, 20), (242, 238, 228)
    img = Image.new("RGB", (W, H), (18, 16, 16))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((22, 22, W - 22, H - 22), 26, fill=colour)
    img.paste(ImageOps.fit(Image.open(io.BytesIO(art)).convert("RGB"), (665, 500)), (40, 112))
    d.rectangle((40, 112, 704, 611), outline=ink, width=3)

    def bar(y):
        d.rounded_rectangle((40, y, W - 40, y + 60), 14, fill=paper, outline=ink, width=3)

    bar(44)
    x = W - 52
    for symbol in reversed(cost[:10]):
        x -= 40
        _pip(img, d, x, 55, symbol, 37, shadow=True)
    name, font = _fit(d, card["name"], "-Bold", 34, x - 66)
    d.text((56, 74), name, font=font, fill=ink, anchor="lm")
    bar(622)
    type_line, font = _fit(d, card["type_line"], "-Bold", 28, 630)
    d.text((56, 652), type_line, font=font, fill=ink, anchor="lm")

    d.rounded_rectangle((40, 692, W - 40, 990), 10, fill=paper, outline=ink, width=3)
    flavour = card.get("flavour", "")
    for size in range(28, 11, -2):
        font, italic, step, pip = _font("", size), _font("-Italic", size), int(size * 1.3), size + 2
        lines = [(line, font) for line in _wrap(d, card["text"], font, 630, pip)]
        if flavour:
            lines += [("", italic)] + [(line, italic) for line in _wrap(d, flavour, italic, 630, pip)]
        if len(lines) * step <= 268:
            break
    y = 704
    for line, face in lines[:268 // step]:
        x = 56
        for part in re.split(r"(\{[^}]*\})", line):
            if part.startswith("{") and len(part) > 2:
                _pip(img, d, x, y + 2, part[1:-1], size)
                x += pip
            elif part:
                d.text((x, y), part, font=face, fill=ink)
                x += d.textlength(part, font=face)
        y += step
    if card["pt"]:
        d.rounded_rectangle((565, 948, 718, 1008), 18, fill=paper, outline=ink, width=3)
        d.text((641, 978), card["pt"], font=_font("-Bold", 32), fill=ink, anchor="mm")
    d.text((44, 1000), card.get("foot", "ultra-mtg \u00b7 AI card \u00b7 not a real card"), font=_font("", 15), fill=ink)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=90)
    return out.getvalue()


def whole(picture: bytes) -> bytes:
    """A picture of a complete card, at the size of the drawn ones."""
    from PIL import Image, ImageOps
    out = io.BytesIO()
    ImageOps.fit(Image.open(io.BytesIO(picture)).convert("RGB"), (W, H)).save(out, "JPEG", quality=90)
    return out.getvalue()


# ── the page ────────────────────────────────────────────────────────────────

class CardMaker:
    def __init__(self, custom, cfg: dict):
        self.custom = custom
        self.cfg = cfg.get("cardMaker") or {}
        self.drafts = {}  # one preview per player, lost on restart
        self.busy = threading.Lock()  # one card at a time: the GPUs are shared
        self._seen = (0.0, False)  # (when, both services answered)

    def _key(self) -> str:
        # systemd LoadCredential (nix/card-maker.nix)
        path = os.path.join(os.environ.get("CREDENTIALS_DIRECTORY", "/nonexistent"), "llm-key")
        try:
            with open(path, encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            return ""

    def available(self) -> bool:
        """Do ComfyUI (started by hand, so often off) and the LLM gateway answer now? Cached 30 s."""
        when, ok = self._seen
        if time.monotonic() - when < 30:
            return ok
        key = self._key()
        try:
            _read(self.cfg["comfyUrl"].rstrip("/") + "/system_stats", MAX_REPLY, timeout=3)
            _read(self.cfg["llmUrl"].rstrip("/") + "/models", MAX_REPLY,
                  headers={"Authorization": f"Bearer {key}"} if key else None, timeout=3)
            ok = True
        except (OSError, MakerError):
            ok = False
        self._seen = (time.monotonic(), ok)
        return ok

    def status_tag(self) -> str:
        return "<span class=tag>available</span>" if self.available() else "<span class='tag off'>unavailable</span>"

    def generate(self, who: str, prompt: str) -> dict:
        prompt = prompt.strip()
        if not prompt or len(prompt) > MAX_PROMPT:
            raise MakerError(f"Describe your card in 1 to {MAX_PROMPT} characters.")
        if not self.busy.acquire(blocking=False):
            raise MakerError("Another card is being made. Try again in a minute.")
        try:
            try:
                _read(self.cfg["comfyUrl"].rstrip("/") + "/system_stats", MAX_REPLY, timeout=5)
            except OSError as ex:
                raise MakerError("The art machine is off. Ask an admin to start it, then try again.") from ex
            card = write_card(self.cfg, prompt, self._key())
            art = paint(self.cfg, card["art"] or card["name"])
            self.drafts[who] = {"id": secrets.token_hex(8), "prompt": prompt, "card": card, "art": art,
                                "image": render(card, art)}
            return self.drafts[who]
        except MakerError:
            raise
        except Exception as ex:  # noqa: BLE001 - service down or an odd answer: say so, keep the reason in the log
            print(f"portal: card maker: {ex!r}", file=sys.stderr, flush=True)
            raise MakerError("The card maker hit a problem. Try again, or tell an admin.") from ex
        finally:
            self.busy.release()

    def save(self, who: str, draft_id: str, name: str = "") -> dict:
        draft = self.drafts.get(who)
        if not draft or draft["id"] != draft_id:
            raise MakerError("That preview is gone. Make the card again.")
        card, image = draft["card"], draft["image"]
        name = " ".join(name.split())[:CAPS["name"]]
        if name and name != card["name"]:
            card = {**card, "name": name, "text": card["text"].replace(card["name"], name)}
            image = render(card, draft["art"])
        saved = self.custom.create_card(who, {**card, "set_code": SET_CODE}, image)
        self.drafts.pop(who, None)
        return saved

    def post(self, who: str, form: dict) -> tuple:
        try:
            if not self.cfg:
                return "err", "The card maker is not set up."
            if form.get("action") == "save":
                card = self.save(who, form.get("draft", ""), form.get("name", ""))
                return "ok", f"{card['name']} is in the shared set."
            self.generate(who, form.get("prompt", ""))
            return "ok", "Here is your card. Save it, or change the description and try again."
        except (MakerError, custom_cards.CardError) as ex:
            return "err", str(ex)

    def page(self, who: str) -> str:
        e, draft = html.escape, self.drafts.get(who)
        on, status = True, ""
        if self.cfg:
            on = self.available()
            status = f"<p>Card maker: {self.status_tag()}" + ("" if on else
                                                            ". The AI is off right now. Ask an admin to start it.") + "</p>"
        preview = "<p class=muted>Your card appears here. Nothing is shared until you save it.</p>"
        if draft:
            data = base64.b64encode(draft["image"]).decode()
            preview = (f"<img class=made src='data:image/jpeg;base64,{data}' alt='{e(draft['card']['name'])}'>"
                       "<form method=post action=/card-maker><input type=hidden name=action value=save>"
                       f"<input type=hidden name=draft value={draft['id']}><label>Name"
                       f"<input type=text name=name maxlength={CAPS['name']} value='{e(draft['card']['name'])}'></label>"
                       "<button>Save to the shared set</button></form>")
        return ("<h1>AI card maker</h1><p class=lead>Describe a silly card and get it written and drawn.</p>"
                f"<div class='work even' id=maker><section class=card>{status}<form method=post action=/card-maker data-slow>"
                f"<label for=prompt>What should the card be?</label><textarea id=prompt name=prompt rows=4 maxlength={MAX_PROMPT} "
                "placeholder='A goose who is very disappointed in your mana base' required>"
                f"{e(draft['prompt'] if draft else '')}</textarea><button{'' if on else ' disabled'}>Make it</button></form>"
                "<p class='muted small'>Takes a minute or two; leave the page open.</p></section>"
                f"<section class=card id=draft><h2>Preview</h2>{preview}</section></div>")
