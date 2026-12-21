"""A whole album Squatchblocked (soundsquatch.banned with kind "album"): its songs are kept out by its album artist or the
song's own, and nothing else of the artist's is. Chad, 2026-12-21: albums first-class, a Christmas record never played.

Run: python3 tests/test_album_ban.py (check.py runs it too)."""
import os
import sys
import tempfile
import unittest

os.environ["SOUNDSQUATCH_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402

KEYS = {("album", ss.ban_key("album", "Low", "Christmas"))}


class AlbumBan(unittest.TestCase):
    def test_its_songs_are_kept_out(self):
        self.assertTrue(ss.banned({"artist": "Low", "title": "Just Like Christmas", "album": "Christmas"}, KEYS))

    def test_by_its_album_artist_when_the_song_has_a_guest(self):
        self.assertTrue(ss.banned({"artist": "Low & Friends", "albumartist": "Low", "title": "Blue Christmas", "album": "Christmas"}, KEYS))

    def test_the_artists_other_records_still_play(self):
        self.assertFalse(ss.banned({"artist": "Low", "title": "Sunflower", "album": "Things We Lost in the Fire"}, KEYS))

    def test_another_artists_album_of_that_name_still_plays(self):
        self.assertFalse(ss.banned({"artist": "Sufjan Stevens", "title": "Come On! Let's Boogey", "album": "Christmas"}, KEYS))


if __name__ == "__main__":
    unittest.main()
