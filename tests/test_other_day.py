"""On this day: an album whose own write-up names another release day that year isn't told as "released today"
(soundsquatch.says_other_day). QA 2026-12-20: Christopher Cross, "Forty-seven years ago today" on December 20 (MusicBrainz),
over Wikipedia's "released on December 27, 1979".

Run: python3 tests/test_other_day.py (check.py runs it too)."""
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
src = open(os.path.join(HERE, "soundsquatch.py")).read()
ns = {"re": re}
exec(re.search(r"^MONTHS = .*?(?=^def cover_stories)", src, re.S | re.M).group(0), ns)
says_other_day = ns["says_other_day"]


class OtherDay(unittest.TestCase):
    def test_another_day_that_year(self):
        self.assertTrue(says_other_day("Christopher Cross is the debut studio album by American singer-songwriter Christopher Cross, released on December 27, 1979, by Warner Bros. Records.", "1979-12-20"))

    def test_the_same_day_either_way_round(self):
        self.assertFalse(says_other_day("It was released on December 20, 1979.", "1979-12-20"))
        self.assertFalse(says_other_day("Released 20 December 1979 in the UK.", "1979-12-20"))

    def test_other_years_and_no_dates_say_nothing(self):
        self.assertFalse(says_other_day("Reissued on March 3, 2005, with bonus tracks.", "1979-12-20"))
        self.assertFalse(says_other_day("A fine record.", "1979-12-20"))
        self.assertFalse(says_other_day("", "1979-12-20"))

    def test_both_days_named_is_still_this_day(self):
        self.assertFalse(says_other_day("Released in the US on December 20, 1979 and in Europe on December 27, 1979.", "1979-12-20"))


if __name__ == "__main__":
    unittest.main()
