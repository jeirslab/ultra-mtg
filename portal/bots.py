"""The bot players (LAB-38, LAB-39): their accounts, from declared config, and the admins' controls over them.

A bot is a Cockatrice account plus the pseudo user of the same name in `accounts`, so the harness
(tools/bot) signs in with that name in X-Authentik-Username. Its password is a systemd credential bot-<name>.
An admin picks any player's deck (copied to the bot, the source is only read) and, optionally, a game; the
running harness takes that order and sits down.
"""
import os
import sys

import api
import portal as portal_


def names(portal) -> list:
    return portal.cfg.get("bots", [])


def migrate(store) -> None:
    store._q("ultra_mtg", "CREATE TABLE IF NOT EXISTS bot_orders ("
             " bot VARCHAR(35) PRIMARY KEY, game VARCHAR(100) NOT NULL, deck VARCHAR(50) NOT NULL)")


def provision(portal, folder=None) -> None:
    """Make each declared bot's account exist, linked, with the declared password. A name a person holds is left alone."""
    folder, store = folder or os.environ.get("CREDENTIALS_DIRECTORY", ""), portal.store
    for name in names(portal):
        try:
            with open(os.path.join(folder, "bot-" + name), encoding="utf-8") as f:
                password = f.read().strip()
        except OSError as ex:
            print(f"portal: bot {name}: no password: {ex}", file=sys.stderr, flush=True)
            continue
        linked = store.link_of(name)
        if (not portal_.valid_name(name) or len(password) < portal_.MIN_PW
                or store.owner_of(name) not in (None, name) or linked not in (None, name)):
            print(f"portal: bot {name}: bad name or password, or the name is a player's; skipped", file=sys.stderr, flush=True)
            continue
        have = store.user_hash(name)
        if have is None:
            store.create_user(name, portal_.compute_hash(password, portal_.gen_salt()), "")
        elif not portal_.check_password(password, have):
            store.set_hash(name, portal_.compute_hash(password, portal_.gen_salt()))
        if not linked:
            store.link(name, name)


def _admin(r) -> None:
    if not r.is_admin:
        raise api.ApiError(403, "Admins only.")


def get_bots(r) -> dict:
    _admin(r)
    orders = r.portal.store.orders()
    return {"bots": [{"name": n, "order": orders.get(n)} for n in names(r.portal)],
            "decks": [{"id": i, "owner": owner, "name": name} for i, owner, name in r.portal.store.all_decks()]}


def post_bot(r, bot: str) -> dict:
    _admin(r)
    deck, game = r.body.get("deck"), r.body.get("game", "")
    if bot not in names(r.portal):
        raise api.ApiError(404, "No such bot.")
    if type(deck) is not int or not isinstance(game, str) or len(game.strip()) > 100:
        raise api.ApiError(400, "Choose a deck, and a game name of at most 100 characters.")
    name = r.portal.store.copy_deck(deck, bot)
    if name is None:
        raise api.ApiError(404, "No such deck, or the bot has no account.")
    if not (game := game.strip()):
        return {"message": f"{bot} now has {name}."}
    r.portal.store.set_order(bot, game, name)
    return {"message": f"{bot} will join {game} with {name}."}


def post_order(r) -> dict:
    """The bot itself takes what it was asked to do (a POST: taking it removes it)."""
    if r.who not in names(r.portal):
        raise api.ApiError(403, "Bots only.")
    return {"order": r.portal.store.take_order(r.who)}
