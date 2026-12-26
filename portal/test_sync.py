import json
import tempfile
import unittest

import portal
import sync
from test_portal import CFG, FakeStore


class SyncStore(FakeStore):
    def __init__(self):
        super().__init__()
        self.state = {}

    def sync_state(self, who): return self.state.get(who, (None, False))
    def set_sync_state(self, who, pending, disabled): self.state[who] = (pending, disabled)
    def unlink_name(self, name): self.links = {w: n for w, n in self.links.items() if n != name}

    def set_flag(self, name, col, val):  # like MariaDB: the number of rows changed
        i = 1 if col == "admin" else 2
        if name not in self.users_ or self.users_[name][i] == val: return 0
        self.users_[name][i] = val; return 1


def h(pw): return portal.compute_hash(pw, "A" * 16)


class Sync(unittest.TestCase):
    def setUp(self):
        self.s = SyncStore()
        self.p = portal.Portal(self.s, {**CFG, "bots": ["botty"]})

    def go(self, user, **kw): return sync.apply(self.p, {"user": user, **kw})

    def test_member_signs_up_then_changes_password(self):
        self.assertEqual(self.go("nia", hash=h("first-pw"), member=True, active=True)["name"], "nia")
        self.go("nia", hash=h("second-pw"), member=True)
        self.assertEqual(self.s.user_hash("nia"), h("second-pw"))

    def test_password_before_mtg_is_held(self):
        self.go("ola", hash=h("held-pw1"), keep=True, active=False)
        self.assertIsNone(self.s.user_hash("ola"))
        self.go("ola", member=True, active=True)
        self.assertEqual(self.s.user_hash("ola"), h("held-pw1"))
        self.assertEqual(self.s.state["ola"], (None, False))

    def test_not_in_mtg_is_not_kept(self):
        self.go("admin1", hash=h("homelab-pw"), active=True)
        self.assertEqual(self.s.state["admin1"], (None, False))

    def test_never_takes_an_existing_account(self):
        self.s.create_user("Rox", h("theirs-1"), "")
        self.assertFalse(self.go("Rox", check=True)["free"])
        self.assertFalse(self.go("Rox", hash=h("mine-pw1"), member=True)["linked"])
        self.assertEqual(self.s.user_hash("Rox"), h("theirs-1"))

    def test_linked_name_may_differ(self):
        self.s.create_user("Abhu", h("old-pw12"), "")
        self.s.link("JeirRox", "Abhu")
        self.go("JeirRox", hash=h("new-pw12"))
        self.assertEqual(self.s.user_hash("Abhu"), h("new-pw12"))

    def test_disable_and_enable_keeps_a_portal_ban(self):
        self.go("pat", hash=h("pat-pw12"), member=True)
        self.go("pat", active=False)
        self.assertEqual(self.s.users_["pat"][2], 0)
        self.go("pat", active=True)
        self.assertEqual(self.s.users_["pat"][2], 1)
        self.s.set_flag("pat", "active", 0)  # banned in the portal
        self.go("pat", active=False)
        self.go("pat", active=True)
        self.assertEqual(self.s.users_["pat"][2], 0)

    def test_delete_disables_and_unlinks(self):
        self.go("quin", hash=h("quin-pw1"), member=True)
        self.go("quin", deleted=True)
        self.assertEqual((self.s.users_["quin"][2], self.s.link_of("quin")), (0, None))

    def test_bots_are_left_alone(self):
        self.go("botty", hash=h("botty-pw"), member=True)
        self.assertIsNone(self.s.user_hash("botty"))

    def test_endpoint_needs_the_secret(self):
        with tempfile.NamedTemporaryFile("w", delete=False) as f:
            f.write("s3cret\n")
        self.p.cfg["syncSecretFile"] = f.name
        body = json.dumps({"user": "rex", "check": True}).encode()
        self.assertEqual(sync.handle(self.p, "Bearer nope", body)[0], 401)
        self.assertEqual(sync.handle(self.p, "Bearer s3cret", body)[:2], (200, b'{"free": true}'))
        self.assertEqual(sync.handle(self.p, "Bearer s3cret", b'{"user": "rex", "hash": "x"}')[0], 400)

    def test_portal_no_longer_sets_passwords_beside_authentik(self):
        self.p.cfg["accountUrl"] = "https://auth.example/change"
        pw = {"name": "sam", "password": "password1", "confirm": "password1"}
        self.assertEqual(self.p.account_post("/account/create", "sam", "", pw)[0], "err")
        self.go("sam", hash=h("sam-pw12"), member=True)
        self.assertEqual(self.p.account_post("/account/password", "sam", "", pw)[0], "err")
        self.assertEqual(self.p.admin_post({"action": "setpw", "name": "sam", "password": "password1"})[0], "err")
        self.assertEqual(self.s.user_hash("sam"), h("sam-pw12"))


if __name__ == "__main__":
    unittest.main()
