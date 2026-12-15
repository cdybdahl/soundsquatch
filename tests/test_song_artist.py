"""Who a song of an artist's own album is by, in Squatchmix's queue and its reasons: a credit that only lists the band's
members is the band's. Regression: MONO's songs came as "Tamaki-Yasunori Takada-Yoda-Takaakira "Taka" Gore" (2026-12-15).

Run: python3 tests/test_song_artist.py (check.py runs it too)."""
import os
import sys
import tempfile
import unittest

os.environ.setdefault("SOUNDSQUATCH_DATA", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402


class SongArtist(unittest.TestCase):
    def setUp(self):
        ss.library["artists"] = {"mono": {"name": "MONO"}, "low": {"name": "Low"}, "the national": {"name": "The National"}}

    def test_members_credit_is_the_band(self):
        self.assertEqual(ss.song_artist('Tamaki-Yasunori Takada-Yoda-Takaakira "Taka" Gore', "MONO"), "MONO")

    def test_their_own_credit_stays(self):
        self.assertEqual(ss.song_artist("Low feat. Someone", "Low"), "Low feat. Someone")

    def test_a_guest_on_the_shelves_stays(self):
        self.assertEqual(ss.song_artist("The National", "Low"), "The National")

    def test_no_credit_is_the_album_artist(self):
        self.assertEqual(ss.song_artist("", "Low"), "Low")


if __name__ == "__main__":
    unittest.main()
