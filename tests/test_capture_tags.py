"""A capture's numbers keep it its own album: every song of a sided record carries the record's number of sides as the
disc total, so Lyrion's changes-only scan doesn't put it in a digital copy of the same title and artist in another
folder (Tortoise, Millions Now Living Will Never Die, 2 December 2026: every song twice). Titles from Discogs that end
in a tab come out without it.

Run: python3 tests/test_capture_tags.py (check.py runs it too)."""
import os
import sys
import tempfile
import unittest

os.environ["SOUNDSQUATCH_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402

ss.setup()


class CaptureTags(unittest.TestCase):
    def test_sides_as_disc_total(self):
        got = ss.vinyl_numbers("B3", 2)
        self.assertEqual((got["discnumber"], got["tracknumber"], got["disctotal"], got["totaldiscs"]), ("2", "3", "2", "2"))
        self.assertEqual(ss.vinyl_numbers("D1", 2)["disctotal"], "4")  # never fewer discs than the side it is on
        self.assertNotIn("disctotal", ss.vinyl_numbers("4", 2))  # no side, no disc
        self.assertNotIn("disctotal", ss.vinyl_numbers("A1"))  # sides not known: left out

    def test_record_sides(self):
        real = ss.discogs_release
        try:
            ss.discogs_release = lambda rid: {"tracks": [{"pos": "A1", "type": "track"}, {"pos": "", "type": "heading"},
                                                         {"pos": "B1", "type": "track"}, {"pos": "b2", "type": "track"}]}
            self.assertEqual(ss.record_sides(1), 2)
            ss.discogs_release = lambda rid: {"tracks": [{"pos": "1", "type": "track"}]}
            self.assertEqual(ss.record_sides(1), 0)
        finally:
            ss.discogs_release = real


if __name__ == "__main__":
    unittest.main()
