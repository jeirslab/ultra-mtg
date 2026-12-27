import io
import json
import unittest
import urllib.error

import ai

COD = ('<?xml version="1.0"?><cockatrice_deck version="1"><deckname>Elves</deckname><format>commander</format>'
       '<zone name="main"><card number="98" name="Forest"/><card number="1" name="Delver of Secrets"/></zone>'
       '<zone name="side"><card number="1" name="Ezuri, Renegade Leader"/></zone>'
       '<zone name="maybe"><card number="1" name="Shock"/></zone></cockatrice_deck>')
FULL = "Delver of Secrets // Insectile Aberration"


class Fake:
    def __init__(self):
        self.decks, self.puts = {}, 0

    def __call__(self, req, timeout):
        path = req.full_url.removeprefix("http://ai")
        assert req.get_header("Remote-user") == "alex"
        if path == "/data/cards.json":
            out = [{"n": "Sol Ring"}, {"n": FULL}, {"n": "Forest"}, {"n": "Ezuri, Renegade Leader"}]
        elif path == "/api/arts":
            assert req.get_header("Content-type") == "image/jpeg"
            out = {"url": f"arts/{req.data.decode()}.jpg"}
        elif req.get_method() == "PUT":
            out = self.decks[path] = json.loads(req.data)
            self.puts += 1
        elif path in self.decks:
            out = self.decks[path]
        else:
            raise urllib.error.HTTPError(req.full_url, 404, "no", {}, None)
        return io.BytesIO(json.dumps(out).encode())


class TestAi(unittest.TestCase):
    def test_convert(self):
        d = ai.cod_to_deck(COD, "x", {"Delver of Secrets": FULL})
        self.assertEqual(d["commanders"], ["Ezuri, Renegade Leader"])
        self.assertEqual(d["main"], {"Forest": 98, FULL: 1})
        self.assertEqual((d["side"], d["count"], d["format"]), ({}, 100, "commander"))

    def test_webatrice_commander_mark(self):
        d = ai.cod_to_deck('<cockatrice_deck><format>commander</format><zone name="main">'
                           '<card number="1" name="Sefris" commander="1"/><card number="2" name="Island"/></zone></cockatrice_deck>', "x", {})
        self.assertEqual((d["commanders"], d["main"], d["name"]), (["Sefris"], {"Island": 2}, "x"))

    def test_rejects(self):
        for bad in ("", "<x", '<!DOCTYPE a [<!ENTITY b "c">]><a/>', "<cockatrice_deck/>"):
            self.assertIsNone(ai.cod_to_deck(bad, "x", {}))

    def test_sync_only_writes_changes(self):
        fake = Fake()
        table = ai.Table("http://ai", "alex", fake)
        rows = [(1, "Elves", COD), (2, "empty", "<cockatrice_deck/>"), (3, "custom", COD.replace("Forest", "Late Goblin"))]
        self.assertEqual(ai.sync(table, "alex", rows), 1)
        self.assertEqual(ai.sync(table, "alex", rows), 0)
        self.assertEqual(fake.puts, 1)
        (path,) = fake.decks
        self.assertRegex(path, r"^/api/decks/[a-z0-9-]{8,40}$")

    def test_artwork_follows_cockatrice(self):
        fake = Fake()
        table, own = ai.Table("http://ai", "alex", fake), 'uuid="c057a47e-0000-4000-8000-00000000000a"'

        def visit(attrs):
            cod = f'<cockatrice_deck><zone name="main"><card number="1" name="Sol Ring" {attrs}/><card number="9" name="Forest"/></zone></cockatrice_deck>'
            written = ai.sync(table, "alex", [(1, "D", cod)], lambda art: art.encode())
            (deck,) = fake.decks.values()
            return written, deck["prints"], deck["art"]
        real = 'setShortName="CMM" collectorNumber="703" uuid="u1"'
        want = {"Sol Ring": {"id": "u1", "set": "CMM", "cn": "703"}}
        self.assertEqual(visit(real), (1, want, {}))
        self.assertEqual(visit(real)[0], 0)
        next(iter(fake.decks.values()))["art"] = {"Sol Ring": "arts/mine.jpg", "Forest": "arts/f.jpg"}  # chosen in Grimório
        self.assertEqual(visit(real), (0, want, {"Sol Ring": "arts/mine.jpg", "Forest": "arts/f.jpg"}))
        self.assertEqual(visit(own), (1, {"Sol Ring": {"own": "00000000000a"}}, {"Sol Ring": "arts/00000000000a.jpg", "Forest": "arts/f.jpg"}))
        self.assertEqual(visit(own)[0], 0)
        self.assertEqual(visit(""), (1, {}, {"Forest": "arts/f.jpg"}))
        self.assertEqual(visit(own)[0], 1)
        self.assertEqual(visit(real), (1, want, {"Forest": "arts/f.jpg"}))

    def test_open_table(self):
        class Portal:
            cfg = {}
        self.assertEqual(ai.open_table(Portal(), "alex")[0], "")
        self.assertEqual(ai.card({}), "")


if __name__ == "__main__":
    unittest.main()
