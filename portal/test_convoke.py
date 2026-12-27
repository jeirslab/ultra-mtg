"""Convoke tables on the Play page, over HTTP, against SQLite standing in for MariaDB."""
import unittest

import convoke
import test_friends


class Convoke(test_friends.Server):
    def setUp(self):
        super().setUp()
        convoke.migrate(self.s)
        self.s.db.execute("DROP TABLE ultra_mtg.moxfield_decks")
        self.s.db.execute("CREATE TABLE ultra_mtg.moxfield_decks (authentik_user TEXT, file_id INTEGER, public_id TEXT)")
        self.s.add_player("eve", "Eve1", decks=[(1, "zoo"), (2, "Angels"), (3, "Only here")])
        self.s.add_player("bob", "Bob1")

    def test_a_table_is_listed_replaced_and_taken_down(self):
        post = lambda url, who="eve": self.call("POST", "/api/convoke", {"url": url}, who=who)[0]  # noqa: E731
        tables = lambda: self.call("GET", "/api/convoke", who="bob")[1]["tables"]  # noqa: E731
        self.assertEqual(post("https://www.convoke.games/zh-cn/play/abc-123/?ref=x"), 200)
        self.assertEqual([(t["name"], t["you"], t["url"]) for t in tables()], [("Eve1", False, "https://convoke.games/en/play/abc-123")])
        self.assertEqual(post(" https://convoke.games/play/second "), 200)
        self.assertEqual([t["url"][-6:] for t in tables()], ["second"])
        self.call("DELETE", "/api/convoke", {}, who="bob")  # only one's own
        self.assertEqual(len(tables()), 1)
        self.assertEqual(self.call("DELETE", "/api/convoke", {})[0], 200)
        self.assertEqual(tables(), [])

    def test_only_convoke_games(self):
        for bad in (None, "", 7, "javascript:alert(1)", "http://convoke.games/en/play/abc-123", "https://convoke.games/en/lobby",
                    "https://convoke.games.evil.example/en/play/abc-123", "https://evil.example/https://convoke.games/en/play/abc-123",
                    "https://convoke.games/en/play/abc-123/\"onclick=x", "https://convoke.games@evil.example/en/play/abcd"):
            self.assertEqual(self.call("POST", "/api/convoke", {"url": bad})[0], 400, bad)
        self.assertEqual(self.call("POST", "/api/convoke", {"url": "https://convoke.games/en/play/abcd"},
                                   headers={"Origin": "https://evil.example"})[0], 403)

    def test_an_old_table_is_gone(self):
        self.call("POST", "/api/convoke", {"url": "https://convoke.games/en/play/abc-123"})
        self.s.db.execute("UPDATE convoke_tables SET opened=opened-?", (convoke.OPEN,))
        self.assertEqual(self.call("GET", "/api/convoke")[1]["tables"], [])

    def test_decks_are_the_synced_ones_with_their_site_link(self):
        self.s.db.executemany("INSERT INTO moxfield_decks VALUES (?,?,?)", [("eve", 1, "Jsq2o"), ("eve", 2, "archidekt:42"), ("bob", 3, "x")])
        self.assertEqual(self.call("GET", "/api/convoke")[1]["decks"], [
            {"name": "Angels", "url": "https://archidekt.com/decks/42"}, {"name": "zoo", "url": "https://moxfield.com/decks/Jsq2o"}])


if __name__ == "__main__":
    unittest.main()
