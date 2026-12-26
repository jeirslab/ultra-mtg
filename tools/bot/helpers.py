"""Helpers for a bot in Webatrice. All are loaded as globals in `bot.py send`. See README.md."""
import os
import re
import time

DECK = """24 Mountain
4 Lightning Bolt
4 Monastery Swiftspear
4 Goblin Guide
4 Lava Spike
4 Rift Bolt
4 Shock
4 Raging Goblin
4 Hill Giant
4 Skewer the Critics
"""
DECK_NAME = "test mono red"


def init(page, base, here, user):
    global _page, _base, _here, _user
    _page, _base, _here, _user = page, base, here, user
    page.set_default_timeout(10000)


def _wait(ms=1000):
    _page.wait_for_timeout(ms)


def screenshot(name="now"):
    path = os.path.join(_here, "shots", f"{_user}-{name}.png")
    _page.screenshot(path=path)
    return path


# -- lobby ---------------------------------------------------------------

def login():
    """Load Webatrice (the portal header signs the bot in) and open the room. Reloading leaves any open game."""
    _page.goto(_base + "/web/")
    _page.get_by_role("button", name=_user, exact=True).wait_for()
    _wait(3000)
    open_room()


def open_room():
    """Show the room's game list (the room is auto-joined on login)."""
    tabs = _page.get_by_role("tablist").get_by_role("tab")
    room = tabs.filter(has_text="Closeted Magical Gays")
    if room.count():
        room.click()
    else:
        _page.get_by_role("button", name="Join").or_(_page.get_by_role("button", name="Open")).first.click()
    _page.get_by_role("heading", name="Games in").wait_for()


def games():
    """Rows of the room's game list, as text."""
    open_room()
    return [" | ".join(r.inner_text().split()) for r in _page.get_by_role("table").get_by_role("row").all()[1:]]


def create_game(name, players=2):
    open_room()
    _page.get_by_role("button", name="Create").click()
    d = _page.get_by_role("dialog")
    d.get_by_role("textbox", name="Description").fill(name)
    d.get_by_role("spinbutton", name="Max players").fill(str(players))
    d.get_by_role("button", name="Create").click()
    _page.get_by_role("button", name="Leave game").wait_for()


def join_game(name):
    # Row click selects, then the toolbar's Join.
    open_room()
    _page.get_by_role("table").get_by_role("row").filter(has_text=name).first.click()
    _page.get_by_role("button", name="Join", exact=True).click()
    _page.get_by_role("button", name="Leave game").wait_for()


def wait_for_opponent(timeout=600):
    """Block until no seat is empty (waiting room) -- TODO unverified with a real second player.
    The bot serves no other command meanwhile; use a short timeout and call again."""
    end = time.time() + timeout
    while _page.get_by_text("Waiting for player").count():
        if time.time() > end:
            return False
        _wait()
    return True


# -- decks and waiting room ----------------------------------------------

def import_deck(name=DECK_NAME, text=DECK, fmt="Modern"):
    """Save a text decklist to the bot's deck storage on the server (needed once)."""
    _page.get_by_role("button", name="Decks").click()
    _page.get_by_role("button", name="Import").click()
    d = _page.get_by_role("dialog")
    d.get_by_role("textbox", name="Deck name").fill(name)
    d.get_by_role("combobox").select_option(fmt)
    d.locator("textarea").fill(text)
    d.get_by_role("button", name="Next: check cards").click()
    d.get_by_role("button", name="Import ").click(timeout=60000)
    _wait(3000)


def choose_deck(name=DECK_NAME):
    _page.get_by_role("main").get_by_role("button", name=name).click()
    _wait(2000)


def ready():
    _page.get_by_role("button", name="Ready up").click()
    _wait(3000)


def leave():
    """Leave the game, from the waiting room or in play. A game whose players all leave is deleted."""
    b = _page.get_by_role("button", name="Leave game").or_(_page.get_by_role("button", name="Leave", exact=True))
    b.first.click()
    _wait()
    ok = _page.get_by_role("dialog").get_by_role("button", name="Leave")
    if ok.count():
        ok.click()
    _wait()


# -- in game -------------------------------------------------------------

def _cards(zone, name):
    # Own cards only: the bot's board is the one tied to the player id in its life box.
    me = _page.locator(f'[aria-label^="{_user} — life total"]').get_attribute("data-arrow-target-player-id")
    sel = f"[data-card][data-zone={zone}]" + ("" if zone == "hand" else f'[data-card-owner="{me}"]')
    return _page.locator(sel).filter(has=_page.get_by_title(name, exact=True))


def snapshot_state(log_lines=15):
    """Phase, life and zone counts per player, every visible card, and the tail of the game log.
    TODO unverified with an opponent: their card owner id, life box and zone counts."""
    s = _page.evaluate("""() => ({
      phase: [...document.querySelectorAll('[data-phase]')].filter(e => e.className.includes('opacity-100'))
               .map(e => e.innerText.trim()),
      life: [...document.querySelectorAll('[aria-label*="life total"]')].map(e => ({
               player: e.getAttribute('aria-label').split(' — ')[0], id: e.dataset.arrowTargetPlayerId,
               life: e.innerText.trim().split('\\n').pop()})),
      zones: [...document.querySelectorAll('[title^="Library — "],[title^="Graveyard — "],[title^="Exile — "]')]
               .map(e => e.title),
      cards: [...document.querySelectorAll('[data-card]')].map(e => ({
               zone: e.dataset.zone, name: e.querySelector('[title]')?.title ?? '(face down)',
               owner: e.dataset.cardOwner, id: e.dataset.cardId,
               tapped: e.style.transform.includes('rotate(90deg)')}))
    })""")
    log = _page.get_by_test_id("game-log")
    s["log"] = log.inner_text().replace("]\n", "] ").split("\n")[2:-1][-log_lines:] if log.count() else []
    return s


def draw(n=1):
    if n == 1:
        _page.keyboard.press("Control+d")
    else:
        _page.keyboard.press("Control+e")
        d = _page.get_by_role("dialog")
        d.get_by_role("textbox").fill(str(n))
        d.get_by_role("button", name="OK").click()
    _wait()


def mulligan():
    """Shuffle the hand back and draw the same number (Ctrl+Shift+M)."""
    _page.keyboard.press("Control+Shift+m")
    _wait(2000)


def play_card(name):
    """Double-click a card in hand: a land enters the battlefield, anything else goes to the stack."""
    _cards("hand", name).first.dblclick()
    _wait()


def resolve(name):
    """Double-click a card on the stack: permanent to the battlefield, instant/sorcery to the graveyard."""
    _cards("stack", name).first.dblclick()
    _wait()


def tap(name, index=0):
    """Toggle tapped on the bot's index-th battlefield card of that name."""
    _cards("battlefield", name).nth(index).dblclick()
    _wait()


def card_menu(name, *path, zone="battlefield"):
    """Right-click a card and follow menu entries, e.g. card_menu('Goblin Guide', 'Move to', 'Graveyard')."""
    _cards(zone, name).first.click(button="right")
    menu = _page.locator("[data-card-context-menu]")
    menu.wait_for()
    for i, label in enumerate(path):
        item = _page.get_by_text(label, exact=True).last  # submenus render outside the menu
        item.hover() if i < len(path) - 1 else item.click()
        _wait(500)


def life(delta):
    """Change the bot's life by clicking its life box: left +1, right -1."""
    box = _page.locator(f'[aria-label^="{_user} — life total"]')
    for _ in range(abs(delta)):
        box.click(button="left" if delta > 0 else "right")
        _wait(200)


def next_phase():
    _page.keyboard.press("Tab")
    _wait()


def pass_turn():
    _page.keyboard.press("Control+Enter")
    _wait()


def untap_all():
    _page.keyboard.press("Control+u")
    _wait()


def say(text):
    """Game chat (waiting room and in play)."""
    box = _page.get_by_role("textbox", name="game chat input")
    box.fill(text)
    box.press("Enter")  # leaves focus in the box, so blur: keyboard shortcuts are ignored while typing
    box.blur()
    _wait()


def import_url(url, fmt="Commander"):
    """Import a Moxfield/Archidekt deck link into the bot's deck storage (portal /web/deck-import)."""
    _page.keyboard.press("Escape")
    _page.get_by_role("button", name="Decks").click()
    _page.get_by_role("button", name="Import").click()
    d = _page.get_by_role("dialog")
    _page.get_by_placeholder("Or a deck link", exact=False).fill(url)
    _page.get_by_role("button", name="Import from URL").click()
    _wait(6000)
    _page.get_by_role("combobox").first.select_option(fmt)
    name = _page.locator("input").nth(0).input_value()
    _page.get_by_role("button", name="Next: check cards").click()
    _wait(3000)
    screenshot("import-check")
    _page.get_by_role("button", name=re.compile(r"^Import \d+ cards")).click(timeout=60000)
    _wait(3000)
    return name
