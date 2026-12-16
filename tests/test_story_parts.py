"""A story about several artists of one name (Last.fm's "There are at least 2 bands named Whale Fall.") comes in pieces,
one per artist, so the house can keep its own; a story that isn't one, or whose pieces can't be told apart, stays whole.
The house's choice is known again by its piece's opening words.

Run: python3 tests/test_story_parts.py (check.py runs it too)."""
import os
import sys
import tempfile
import unittest

os.environ.setdefault("SOUNDSQUATCH_DATA", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402

TAIL = "\n\n(Read more on Last.fm. User-contributed text is available under the Creative Commons By-SA License; additional terms may apply.)"
WHALE_FALL = ("There are at least 2 bands named Whale Fall.\n\nWhale Fall is an instrumental rock band based in Los Angeles, California. Formed in 2008.\n\n"
              "Whale Fall are an instrumental rock band originating from Tainan, Taiwan." + TAIL)


class StoryParts(unittest.TestCase):
    def setUp(self):
        self.kv = {}
        self._get, self._set = ss.kv_get, ss.kv_set
        ss.kv_get = lambda k, d=None: self.kv.get(k, d)
        ss.kv_set = lambda k, v: self.kv.__setitem__(k, v)

    def tearDown(self):
        ss.kv_get, ss.kv_set = self._get, self._set

    def test_paragraph_per_band(self):
        lead, parts = ss.story_parts(WHALE_FALL)
        self.assertEqual(lead, "There are at least 2 bands named Whale Fall.")
        self.assertEqual(len(parts), 2)
        self.assertTrue(parts[0].startswith("Whale Fall is an instrumental rock band based in Los Angeles"))
        self.assertNotIn("Read more", parts[1])

    def test_numbered(self):
        lead, parts = ss.story_parts("There are multiple artists named Low: 1) An American slowcore band from Duluth. 2) A punk band from Tokyo." + TAIL)
        self.assertEqual(parts, [])  # "multiple" gives no count: whole
        lead, parts = ss.story_parts("There are at least 3 artists named Low: 1) An American slowcore band. 2) A punk band from Tokyo. 3) A rapper." + TAIL)
        self.assertEqual(len(parts), 3)
        self.assertTrue(parts[1].startswith("A punk band"))

    def test_not_one_or_unclear_stays_whole(self):
        self.assertEqual(ss.story_parts("Whale Fall is an instrumental rock band." + TAIL), ("", []))
        self.assertEqual(ss.story_parts("There are at least 3 bands named X.\n\nOne.\n\nTwo." + TAIL), ("", []))  # 3 said, 2 found

    def test_choice_kept_and_undone(self):
        lead, parts = ss.story_parts(WHALE_FALL)
        self.assertIsNone(ss.story_reply("Whale Fall", WHALE_FALL, "")["pick"])
        ss.story_pick({"name": "Whale Fall", "part": parts[0]})
        self.assertEqual(ss.story_reply("whale fall", WHALE_FALL, "")["pick"], 0)
        ss.story_pick({"name": "Whale Fall", "undo": True})
        self.assertIsNone(ss.story_reply("Whale Fall", WHALE_FALL, "")["pick"])


if __name__ == "__main__":
    unittest.main()
