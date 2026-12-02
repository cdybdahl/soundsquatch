"""People in search: MusicBrainz's untyped artists count as people (most who only appear in credits are never typed).
Regression: "Jim Minor" (of Compound Red) found nothing, the search asking only for type:person. A busy MusicBrainz keeps
what it did find, says so, and keeps nothing.

Run: python3 tests/test_mb_search.py (check.py runs it too)."""
import os
import sys
import tempfile
import unittest

os.environ.setdefault("SOUNDSQUATCH_DATA", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402

ARTISTS = {"artists": [{"id": "1", "name": "Jim Minor", "score": 100},
                       {"id": "2", "name": "Jim Minor", "score": 95, "type": "Person", "disambiguation": "drummer"},
                       {"id": "3", "name": "Jim Minor", "score": 92, "type": "Group"},
                       {"id": "4", "name": "Jim Minors", "score": 60}]}


class MbSearch(unittest.TestCase):
    def setUp(self):
        self._get = ss.mb_get
        ss.MB_FOUND.clear()

    def tearDown(self):
        ss.mb_get = self._get
        ss.MB_FOUND.clear()

    def test_untyped_artists_are_people_groups_are_not(self):
        ss.mb_get = lambda what, **kw: ARTISTS if what == "artist" else {"labels": []}
        r = ss.mb_search("Jim Minor")
        self.assertEqual([p["mbid"] for p in r["people"]], ["1", "2"])
        self.assertNotIn("error", r)

    def test_busy_keeps_what_it_found_and_keeps_nothing(self):
        def get(what, **kw):
            if what == "label":
                raise RuntimeError("503")
            return ARTISTS
        ss.mb_get = get
        r = ss.mb_search("Jim Minor")
        self.assertEqual(r["error"], "busy")
        self.assertEqual(len(r["people"]), 2)
        self.assertNotIn(ss.key("Jim Minor"), ss.MB_FOUND)


class FirstNames(unittest.TestCase):
    def test_a_short_first_name_asks_for_the_long_one_too(self):
        self.assertEqual(ss.name_forms("Jim Minor"), ["Jim Minor", "James Minor", "Jimmy Minor"])
        self.assertEqual(ss.name_forms("Spoon"), ["Spoon"])
        self.assertEqual(ss.name_forms("Jimmy Eat World")[0], "Jimmy Eat World")


class ShelfTies(unittest.TestCase):
    def test_the_one_in_a_band_on_the_shelves_comes_first_and_says_so(self):
        saved, get = dict(ss.profiles), ss.mb_get
        try:
            ss.profiles["compound red"] = ({"name": "Compound Red", "mb": {"rels": [{"type": "member of band", "name": "James Minor", "mbid": "jm", "attrs": ["guitar"]}]}}, 0, 1)
            ss.mb_get = lambda what, **kw: {"artists": [{"id": "x", "name": "Jim Minor", "score": 100}, {"id": "jm", "name": "James Minor", "score": 95, "type": "Person"}]} if what == "artist" else {"labels": []}
            ss.MB_FOUND.clear()
            r = ss.mb_search("Jim Minor")
            first = {k: v for k, v in r["people"][0].items() if k != "photo"}  # a portrait, when the house's people table has one (a real server always has the table)
            self.assertEqual(first, {"name": "James Minor", "mbid": "jm", "what": "guitar, Compound Red"})
        finally:
            ss.profiles.clear(); ss.profiles.update(saved); ss.mb_get = get; ss.MB_FOUND.clear()


if __name__ == "__main__":
    unittest.main(verbosity=1)
