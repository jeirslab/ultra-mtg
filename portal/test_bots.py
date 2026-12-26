import os
import tempfile
import unittest

import api
import bots
import portal
from test_portal import CFG, FakeStore


class Store(FakeStore):
    def __init__(self):
        super().__init__()
        self.orders_, self.copied = {}, []

    def all_decks(self): return [(7, "eve1", "Goblins")]

    def copy_deck(self, deck_id, to):
        if deck_id != 7:
            return None
        self.copied.append((deck_id, to))
        return "Goblins (eve1)"

    def set_order(self, bot, game, deck): self.orders_[bot] = {"game": game, "deck": deck}
    def orders(self): return dict(self.orders_)
    def take_order(self, bot): return self.orders_.pop(bot, None)


class Bots(unittest.TestCase):
    def setUp(self):
        self.s = Store()
        self.p = portal.Portal(self.s, {**CFG, "bots": ["ultra-bot", "ultra-bot-2"]})
        self.dir = tempfile.mkdtemp()
        for name in bots.names(self.p):
            with open(os.path.join(self.dir, "bot-" + name), "w") as f:
                f.write("s3cret-password\n")

    def test_provision_is_idempotent_and_spares_players(self):
        self.s.create_user("ultra-bot-2", "a-players-hash", "")
        self.s.link("mallory", "ultra-bot-2")
        bots.provision(self.p, self.dir)
        first = self.s.user_hash("ultra-bot")
        self.assertTrue(portal.check_password("s3cret-password", first))
        self.assertEqual(self.s.link_of("ultra-bot"), "ultra-bot")
        self.assertEqual(self.s.user_hash("ultra-bot-2"), "a-players-hash")
        bots.provision(self.p, self.dir)
        self.assertEqual(self.s.user_hash("ultra-bot"), first)

    def call(self, fn, *args, who="boss", admin=True, **body):
        return fn(api.Req(self.p, who, "", "", admin, {}, body), *args)

    def test_admin_only(self):
        for fn, args in ((bots.get_bots, ()), (bots.post_bot, ("ultra-bot",))):
            with self.assertRaises(api.ApiError) as e:
                self.call(fn, *args, admin=False, deck=7)
            self.assertEqual(e.exception.code, 403)
        self.assertEqual(self.s.copied, [])

    def test_send_and_take(self):
        for body, code in (({"deck": "7"}, 400), ({"deck": 8}, 404)):
            with self.assertRaises(api.ApiError) as e:
                self.call(bots.post_bot, "ultra-bot", **body)
            self.assertEqual(e.exception.code, code)
        with self.assertRaises(api.ApiError):
            self.call(bots.post_bot, "eve1", deck=7)
        self.call(bots.post_bot, "ultra-bot", deck=7, game=" friday ")
        with self.assertRaises(api.ApiError):
            self.call(bots.post_order, who="eve", admin=True)
        order = self.call(bots.post_order, who="ultra-bot", admin=False)["order"]
        self.assertEqual(order, {"game": "friday", "deck": "Goblins (eve1)"})
        self.assertIsNone(self.call(bots.post_order, who="ultra-bot", admin=False)["order"])


if __name__ == "__main__":
    unittest.main()
