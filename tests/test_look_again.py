"""Look again: an artist page that came back empty (no story, no records) asks again at once. The parts that came back
empty or failed are let go; what was found is kept; nothing while the artist is already being fetched.

Run: python3 tests/test_look_again.py (check.py runs it too)."""
import os
import sys
import tempfile
import unittest

os.environ.setdefault("SOUNDSQUATCH_DATA", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402


class LookAgain(unittest.TestCase):
    def setUp(self):
        self.put = []
        self._get, self._put = ss.get_profile, ss.put_profile
        ss.put_profile = lambda name, d, complete: self.put.append((d, complete))
        ss.building.clear()

    def tearDown(self):
        ss.get_profile, ss.put_profile = self._get, self._put
        ss.building.clear()

    def have(self, d):
        ss.get_profile = lambda name: (d, 0, 1)

    def test_empty_parts_are_let_go_found_ones_kept(self):
        self.have({"name": "Peter Bradley Adams", "qobuz": {"releases": [], "bio": ""}, "mb": {"mbid": "x"}, "wiki": {"extract": "His story."},
                   "rgs": [{"title": "Traces"}], "photos": [], "_tried": {"photos": 1}})
        ss.look_again("Peter Bradley Adams")
        d, complete = self.put[0]
        self.assertNotIn("qobuz", d)
        self.assertNotIn("_tried", d)
        self.assertEqual(d["wiki"], {"extract": "His story."})
        self.assertEqual(d["mb"], {"mbid": "x"})
        self.assertFalse(complete)

    def test_no_musicbrainz_entry_lets_its_story_and_groups_go_too(self):
        self.have({"name": "X", "qobuz": {"releases": [{"album": "A"}]}, "mb": {}, "wiki": None, "rgs": []})
        ss.look_again("X")
        d = self.put[0][0]
        self.assertEqual(d["qobuz"], {"releases": [{"album": "A"}]})
        for p in ("mb", "wiki", "rgs"):
            self.assertNotIn(p, d)

    def test_not_while_being_fetched(self):
        self.have({"name": "X"})
        ss.building.add(ss.key("X"))
        ss.look_again("X")
        self.assertEqual(self.put, [])


if __name__ == "__main__":
    unittest.main(verbosity=1)
