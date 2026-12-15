"""On this day: an album counts only on the day it first came out, never a reissue, live take or new recording of the
same name. Regression: on 2026-11-28 "Yoshimi Battles the Pink Robots" (2002) was "released on this day one year ago",
from the Flaming Lips' Record Store Day live album "Yoshimi Battles the Pink Robots (Live at the OKC Zoo…)".

Run: python3 tests/test_on_this_day.py (check.py runs it too)."""
import os
import sys
import tempfile
import unittest

os.environ.setdefault("SOUNDSQUATCH_DATA", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402

YOSHIMI = [1, "Yoshimi Battles the Pink Robots", "The Flaming Lips", 2002]
LIVE = {"title": "Yoshimi Battles the Pink Robots (Live at the OKC Zoo Amphitheatre, Aug. 30, 2024)", "date": "2025-11-28"}
ORIGINAL = {"title": "Yoshimi Battles the Pink Robots", "date": "2002-07-16"}
REISSUE_RG = {"title": "Yoshimi Battles the Pink Robots", "date": "2022-11-25"}  # a later release group of the very name


LUMINEERS = [2, "The Lumineers", "The Lumineers", 2012]
LUMINEERS_EP = {"title": "The Lumineers", "date": "2009-12-15", "type": "EP"}  # the EP their album was named after
LUMINEERS_LP = {"title": "The Lumineers", "date": "2012-04-03", "type": "Album"}


class OnThisDay(unittest.TestCase):
    def test_an_album_is_not_the_earlier_ep_of_its_name(self):  # "seventeen years ago today", 2026-12-15
        self.assertIsNone(ss.released_on(LUMINEERS, [LUMINEERS_EP, LUMINEERS_LP], "12-15"))
        self.assertEqual(ss.released_on(LUMINEERS, [LUMINEERS_EP, LUMINEERS_LP], "04-03"), "2012-04-03")

    def test_an_ep_on_the_shelves_is_the_ep(self):
        ss.library["types"] = {3: "ep"}
        try:
            self.assertEqual(ss.released_on([3, "The Lumineers", "The Lumineers", 2009], [LUMINEERS_EP, LUMINEERS_LP], "12-15"), "2009-12-15")
        finally:
            ss.library["types"] = {}

    def test_a_live_album_of_the_same_name_is_not_the_release(self):
        self.assertIsNone(ss.released_on(YOSHIMI, [LIVE], "11-28"))

    def test_the_original_counts_on_its_day(self):
        self.assertEqual(ss.released_on(YOSHIMI, [LIVE, ORIGINAL], "07-16"), "2002-07-16")

    def test_a_later_group_of_the_same_title_is_not_the_release(self):
        self.assertIsNone(ss.released_on(YOSHIMI, [REISSUE_RG], "11-25"))
        self.assertIsNone(ss.released_on(YOSHIMI, [ORIGINAL, REISSUE_RG], "11-25"))  # the earliest is the original

    def test_the_shelf_copys_edition_aside_is_let_go(self):
        deluxe = [2, "Yoshimi Battles the Pink Robots (Deluxe Edition)", "The Flaming Lips", 2002]
        self.assertEqual(ss.released_on(deluxe, [ORIGINAL], "07-16"), "2002-07-16")

    def test_a_live_album_on_the_shelves_has_its_own_day(self):
        live = [3, LIVE["title"], "The Flaming Lips", 2025]
        self.assertEqual(ss.released_on(live, [ORIGINAL, LIVE], "11-28"), "2025-11-28")

    def test_a_demo_of_the_same_name_is_not_the_release(self):  # Cigarettes After Sex: a 2011 demo, the 2017 album
        cas = [5, "Cigarettes After Sex", "Cigarettes After Sex", 2017]
        rgs = [{"title": "Cigarettes After Sex", "date": "2017-06-09", "extra": []}, {"title": "Cigarettes After Sex", "date": "2011-11-26", "extra": ["Demo"]}]
        self.assertEqual(ss.released_on(cas, rgs, "06-09"), "2017-06-09")
        self.assertIsNone(ss.released_on(cas, rgs, "11-26"))

    def test_tagged_a_year_early(self):  # the year it was recorded: The Anatomy of Sharks, tagged 1996, out 1997-01-15
        sharks = [6, "The Anatomy of Sharks", "June Of 44", 1996]
        self.assertEqual(ss.released_on(sharks, [{"title": "The Anatomy of Sharks", "date": "1997-01-15", "extra": []}], "01-15"), "1997-01-15")

    def test_no_year_on_the_shelves_still_takes_the_earliest(self):
        undated = [4, "Yoshimi Battles the Pink Robots", "The Flaming Lips", ""]
        self.assertIsNone(ss.released_on(undated, [ORIGINAL, REISSUE_RG], "11-25"))
        self.assertEqual(ss.released_on(undated, [ORIGINAL, REISSUE_RG], "07-16"), "2002-07-16")


if __name__ == "__main__":
    unittest.main(verbosity=1)
