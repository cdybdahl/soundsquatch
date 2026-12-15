"""Born and died on this day: a band's member leads by how much they are the band (member_weight), from the band's
profile as kept. Regression: Steely Dan's backing singer Royce Jones led Discover on 2026-12-15, over a photo of Becker
and Fagen. MusicBrainz gives Steely Dan's members no years at all, so the band's story decides there; Mazzy Star's
touring players are marked "additional"; Mogwai's founders joined the year after MusicBrainz's start for the band.

Run: python3 tests/test_member_weight.py (check.py runs it too)."""
import os
import sys
import tempfile
import unittest

os.environ.setdefault("SOUNDSQUATCH_DATA", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402


def band(begin, end, ended, members, story):
    rels = [{"type": "member of band", "dir": "backward", "name": n, "mbid": n, "begin": b, "end": e, "attrs": a} for n, b, e, a in members]
    return {"mb": {"begin": begin, "end": end, "ended": ended, "rels": rels}, "wiki": {"extract": story}}


STEELY = band("1972", "2026", True, [("Walter Becker", "", "2017", ["bass"]), ("Donald Fagen", "", "", []), ("Royce Jones", "", "", [])],
              "Steely Dan is an American rock band founded in 1971 by Walter Becker and Donald Fagen.")
MOGWAI = band("1995", "", False, [("Stuart Braithwaite", "1996", "", []), ("Brendan O’Hare", "1997", "1998", [])], "Mogwai are a Scottish post-rock band.")
MAZZY = band("1988", "", False, [("Hope Sandoval", "1988", "", []), ("Suki Ewers", "1988", "", ["additional"])],
             "the partnership of guitarist David Roback and vocalist Hope Sandoval")
LOW = band("1993", "2023", True, [("Mimi Parker", "1993", "2022", ["drums (drum set)"]), ("Elizabeth Draper", "2021", "2022", ["bass guitar"])], "Low were a trio.")


class MemberWeight(unittest.TestCase):
    def w(self, b, name, credited=0):
        return ss.member_weight(b, name, name, credited)

    def test_the_story_decides_when_musicbrainz_has_no_years(self):
        self.assertGreater(self.w(STEELY, "Donald Fagen"), 0.8)
        self.assertLess(self.w(STEELY, "Royce Jones"), 0.35)

    def test_founders_count_fully(self):
        self.assertEqual(self.w(MOGWAI, "Stuart Braithwaite"), 1.0)
        self.assertLess(self.w(MOGWAI, "Brendan O’Hare"), 0.35)  # a year of the band's thirty

    def test_additional_members_hardly(self):
        self.assertEqual(self.w(MAZZY, "Hope Sandoval"), 1.0)
        self.assertLess(self.w(MAZZY, "Suki Ewers"), 0.35)  # in from the start, but MusicBrainz says additional

    def test_a_long_tenure_counts_a_short_one_little(self):
        self.assertEqual(self.w(LOW, "Mimi Parker"), 1.0)
        self.assertLess(self.w(LOW, "Elizabeth Draper"), 0.35)

    def test_credits_lift_one_nothing_else_says(self):
        self.assertGreater(self.w(STEELY, "Royce Jones", credited=3), 0.75)

    def test_a_solo_artist_is_themselves(self):
        self.assertEqual(ss.member_weight({"mb": {"rels": []}}, "x", "Tom Waits"), 1.0)


if __name__ == "__main__":
    unittest.main()
