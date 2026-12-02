"""Gentle on MusicBrainz: once an artist's profile has their release groups (one browse, with each group's tags), an
album's genres come from them and its credits from a browse of its group's releases: no search for either (searches
are what MusicBrainz finds heaviest). An artist not yet profiled, or a profile kept before the groups carried tags,
still searches as before.

Run: python3 tests/test_mb_gentle.py (check.py runs it too)."""
import os
import sys
import tempfile
import unittest
from unittest import mock

os.environ["SOUNDSQUATCH_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402

RGS = [{"id": "rg-dig-comp", "title": "Dig", "date": "1975", "type": "Album", "extra": ["Compilation"], "tags": [["hard bop", 3]]},
       {"id": "rg-dig", "title": "Dig", "date": "1956-01", "type": "Album", "extra": [], "tags": [["jazz", 5], ["bebop", 2]]}]
ALBUM = [1, "Dig", "Miles Davis", 1956]


class Gentle(unittest.TestCase):
    def setUp(self):
        self.asked = []

        def fake(path, **q):
            self.asked.append((path, q))
            if path == "release":
                return {"releases": [{"id": "r-short", "status": "Official", "date": "1956", "media": [{"track-count": 5}]},
                                     {"id": "r-right", "status": "Official", "date": "1956", "media": [{"track-count": 7}]}]}
            return {"release-groups": [], "releases": [], "tags": []}
        self.p = mock.patch.object(ss, "mb_get", side_effect=fake)
        self.p.start()
        ss.profiles.clear()

    def tearDown(self):
        self.p.stop()
        ss.profiles.clear()

    def searches(self):
        return [a for a in self.asked if "query" in a[1]]

    def test_genres_from_the_profile(self):
        ss.profiles[ss.key("Miles Davis")] = ({"name": "Miles Davis", "rgs": RGS}, 0, 1)
        rg, known = ss.rg_of(ALBUM)
        self.assertTrue(known)
        self.assertEqual(rg["id"], "rg-dig")  # the year's, not the later compilation of the name
        ss.genres_for(ALBUM)
        self.assertEqual(self.searches(), [])

    def test_credits_release_by_browse(self):
        ss.profiles[ss.key("Miles Davis")] = ({"name": "Miles Davis", "rgs": RGS}, 0, 1)
        rel = ss.find_release("Miles Davis", "Dig", 7, None, ss.rg_of(ALBUM)[0])
        self.assertEqual(rel["id"], "r-right")  # the pressing with the album's number of tracks
        self.assertEqual(self.searches(), [])
        self.assertEqual(self.asked[0][1].get("release-group"), "rg-dig")

    def test_old_profile_still_searches(self):
        ss.profiles[ss.key("Miles Davis")] = ({"name": "Miles Davis", "rgs": [{k: v for k, v in g.items() if k != "tags"} for g in RGS]}, 0, 1)
        self.assertEqual(ss.rg_of(ALBUM), (None, False))
        ss.genres_for(ALBUM)
        self.assertEqual(len(self.searches()), 1)


if __name__ == "__main__":
    unittest.main()
