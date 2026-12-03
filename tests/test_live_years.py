"""A live album's year is its first official release, not a bootleg of the same show (Live at Knebworth 1990: 2021, not 2003)."""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from soundsquatch import official_year


class LiveYears(unittest.TestCase):
    def test_bootleg_ignored(self):
        rel = [{"date": "2003-05-29", "status": "Bootleg"}, {"date": "2021-04-30", "status": "Official"},
               {"date": "2025-09-09", "status": "Withdrawn"}, {"status": "Bootleg"}]
        self.assertEqual(official_year(rel), 2021)

    def test_none_official(self):
        self.assertEqual(official_year([{"date": "2003", "status": "Bootleg"}, {"status": "Official"}]), 0)


if __name__ == "__main__":
    unittest.main()
