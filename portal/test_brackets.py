"""brackets.estimate against small lists, and what api.py makes of a deck with and without a site's bracket."""
import hashlib
import json
import os
import tempfile
import types
import unittest

import api
import brackets
import moxfield

KNOWN = {"game_changers": ["rhystic study", "cyclonic rift", "smothering tithe", "the one ring"], "land_denial": ["armageddon"],
         "extra_turns": ["time warp", "temporal manipulation", "nexus of fate"],
         "combos": [["demonic consultation", "thassa's oracle", True], ["exquisite blood", "sanguine bond", False]]}


def cod(main, fmt="commander", side=()):
    text = "Deck\n" + "\n".join(main) + "\n\nSideboard\n" + "\n".join(side)
    return moxfield.cod(text, "D", fmt, "", {})


class Estimate(unittest.TestCase):
    def level(self, *names): return brackets.estimate(names, KNOWN)[0]

    def test_levels(self):
        self.assertEqual(self.level("Island", "Time Warp", "Nexus of Fate", "Exquisite Blood"), 2)
        self.assertEqual(self.level("Rhystic Study", "Cyclonic Rift", "The One Ring"), 3)
        self.assertEqual(self.level("Exquisite Blood", "Sanguine Bond"), 3)
        self.assertEqual(self.level("Rhystic Study", "Cyclonic Rift", "The One Ring", "Smothering Tithe"), 4)
        self.assertEqual(self.level("Armageddon // Back"), 4)
        self.assertEqual(self.level("Time Warp", "Nexus of Fate", "Temporal Manipulation"), 4)
        self.assertEqual(brackets.estimate(["Thassa's Oracle", "Demonic Consultation"], KNOWN),
                         (4, "early two-card combo (Demonic Consultation + Thassa's Oracle)"))


class Summary(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        with open(os.path.join(self.dir, "brackets.json"), "w") as f:
            json.dump(KNOWN, f)

    def summary(self, content, given=None, folder=None):
        r = types.SimpleNamespace(portal=types.SimpleNamespace(cfg={"feedDir": folder or self.dir}))
        d = api._summary(r, (1, "D", "2026-12-27 00:00:00", content, None), {1: given} if given else {})
        return d["commander"], d["format"], d.get("bracket"), d.get("bracketEstimated")

    def test_the_sites_bracket_until_the_deck_is_edited(self):
        deck = cod(["1 Armageddon", "98 Plains"])
        given = (hashlib.sha256(deck.encode()).hexdigest(), 1)
        self.assertEqual(self.summary(deck, given), (True, "Commander", 1, False))
        self.assertEqual(self.summary(deck.replace("Plains", "Swamp"), given), (True, "Commander", 4, True))
        self.assertEqual(self.summary(deck), (True, "Commander", 4, True))
        self.assertEqual(self.summary(deck, folder="/nonexistent"), (True, "Commander", None, None))

    def test_which_decks_are_commander(self):
        self.assertEqual(self.summary(cod(["1 Armageddon", "59 Plains"], "modern")), (False, "Modern", None, None))
        self.assertEqual(self.summary(cod(["60 Plains"], "", ["1 Armageddon"])), (False, "Casual", None, None))
        self.assertEqual(self.summary(cod(["99 Plains"], "", ["1 Rhystic Study"])), (True, "Commander", 3, True))
        self.assertEqual(self.summary(cod(["100 Plains"], "brawl")), (True, "Brawl", None, None))
        self.assertEqual(self.summary(cod(["99 Plains", "1 Island"], "commander", ["9 Armageddon"])), (True, "Commander", 2, True))
        self.assertEqual(self.summary("not a deck"), (False, "", None, None))


if __name__ == "__main__":
    unittest.main()
