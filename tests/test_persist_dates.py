"""Recently added by Lyrion's own added dates (soundsquatch.persist_added, album_firsts): persist.db keeps when each song
first came, by the md5 of its address, through every Clear and Rescan; the API's addedTime is the library's, reset by them.
Each local album takes its oldest song's date, as New Music does. mikes, 2026-12-21: after a rebuild the older albums came
out in reverse folder order.

Run: python3 tests/test_persist_dates.py (check.py runs it too)."""
import hashlib
import os
import sqlite3
import sys
import tempfile
import unittest

os.environ["SOUNDSQUATCH_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402

md5 = lambda u: hashlib.md5(u.encode("utf-8")).hexdigest()
A1, A2, S = "file:///m/Low/Secret%20Name/01.flac", "file:///m/Low/Secret%20Name/02.flac", "qobuz://123.flac"


class PersistDates(unittest.TestCase):
    def test_an_albums_date_is_its_oldest_songs(self):
        perm = {md5(A1): 1_600_000_000, md5(A2): 1_700_000_000}
        got = ss.album_firsts([{"url": A1, "album_id": 7}, {"url": A2, "album_id": 7}, {"url": S, "album_id": 9}], perm)
        self.assertEqual(got, {"7": 1_600_000_000})  # the streamed album keeps the library's date

    def test_read_from_lyrions_prefs_folder(self):
        d = tempfile.mkdtemp()
        c = sqlite3.connect(os.path.join(d, "persist.db"))
        c.execute("create table tracks_persistent (urlmd5 text, added integer)")
        c.execute("insert into tracks_persistent values (?, ?)", (md5(A1), 1_600_000_000))
        c.commit()
        c.close()
        was = ss.LYRION_PREFS
        ss.LYRION_PREFS = (d,)
        try:
            self.assertEqual(ss.persist_added(), {md5(A1): 1_600_000_000})
        finally:
            ss.LYRION_PREFS = was

    def test_none_to_be_found_changes_nothing(self):
        was = ss.LYRION_PREFS
        ss.LYRION_PREFS = (tempfile.mkdtemp(),)
        try:
            self.assertEqual(ss.persist_added(), {})
        finally:
            ss.LYRION_PREFS = was


if __name__ == "__main__":
    unittest.main()
