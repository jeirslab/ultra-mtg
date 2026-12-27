"""feed.sync against a fake download: version skip, bad files rejected, old files kept on failure."""
import json
import lzma
import os
import tempfile
import unittest

import feed


class Fake:
    def __init__(self, version="1", cards=None, tokens=b"<tokens/>"):
        self.version, self.cards, self.tokens, self.calls, self.no_combos = version, cards, tokens, [], False

    def __call__(self, url, dest):
        self.calls.append(url.rsplit("/", 1)[1])
        if "spellbook" in url:
            if self.no_combos:
                raise OSError("down")
            use = lambda *names: [{"card": {"name": n}} for n in names]  # noqa: E731
            page = {"results": [{"uses": use("Thoracle", "Consult // Back"), "bracketTag": "R"}, {"uses": use("Twin", "Twin"), "bracketTag": "R"},
                                {"uses": use("Blood", "Bond"), "bracketTag": "S"}], "next": None}
            with open(dest, "w") as f:
                json.dump(page, f)
            return
        if "scryfall" in url:
            page = {"data": [{"name": "Esika // Bridge"}]} if url.endswith("p2") else {
                "data": [{"name": "Atraxa"}], "next_page": "https://api.scryfall.com/p2"}
            with open(dest, "w") as f:
                json.dump(page, f)
            return
        body = {"Meta.json": json.dumps({"data": {"version": self.version}}).encode(),
                "tokens.xml": self.tokens,
                "AllPrintings.json.xz": self.cards if self.cards is not None else lzma.compress(b'{"data":{}}')}[url.rsplit("/", 1)[1]]
        if body is OSError:
            raise OSError("network down")
        with open(dest, "wb") as f:
            f.write(body)


class Sync(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def read(self, name):
        with open(os.path.join(self.d, name), "rb") as f:
            return f.read()

    def test_first_run_then_skip_until_version_changes(self):
        f = Fake("1")
        self.assertIn("none -> 1", feed.sync(self.d, f, now=lambda: 5))
        self.assertEqual(json.loads(self.read("meta.json")), {"version": "1", "updated": 5})
        self.assertEqual(self.read("commanders.txt"), b"Atraxa\nEsika // Bridge\n")
        self.assertEqual(json.loads(self.read("brackets.json")), {
            **{k: ["atraxa", "esika"] for k in ("game_changers", "land_denial", "extra_turns")}, "combos": [["consult", "thoracle", True], ["blood", "bond", False]]})
        old, f.no_combos = self.read("brackets.json"), True  # these lists failing must not hold up the cards
        f.calls.clear()
        self.assertIn("current", feed.sync(self.d, f))
        self.assertNotIn("AllPrintings.json.xz", f.calls)
        f.version = "2"
        self.assertIn("1 -> 2", feed.sync(self.d, f))
        self.assertEqual(self.read("brackets.json"), old)

    def test_bad_download_keeps_the_old_files(self):
        feed.sync(self.d, Fake("1"))
        old = self.read("AllPrintings.json.xz")
        with self.assertRaises(OSError):
            feed.sync(self.d, Fake("2", cards=b"<html>rate limited</html>"))
        self.assertEqual(self.read("AllPrintings.json.xz"), old)
        self.assertEqual(json.loads(self.read("meta.json"))["version"], "1")
        self.assertEqual(sorted(os.listdir(self.d)), ["AllPrintings.json.xz", "brackets.json", "commanders.txt", "meta.json", "tokens.xml"])  # no .part left
        with self.assertRaises(OSError):
            feed.sync(self.d, Fake("2", tokens=OSError))


if __name__ == "__main__":
    unittest.main()
