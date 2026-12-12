"""Search finds songs on the streaming service, not only records and artists (2026-12-12: a song not in the library
found nothing): Qobuz's Songs section ("Title by Artist from Album"), TIDAL's ("Title\\nArtist"), Music Assistant's
search of the services (its library's songs are Lyrion's own song search's). One of each title by each artist, none
Qobuz won't stream, none banned.

Run: python3 tests/test_song_search.py (check.py runs it too)."""
import os
import sys
import tempfile
import time
import unittest

os.environ["SOUNDSQUATCH_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402
import backend_ma  # noqa: E402
import lms_qobuz  # noqa: E402
import streaming  # noqa: E402

ss.setup()
P = "cc:cc:20:c6:6a:2d"
IMG = "/imageproxy/https%3A%2F%2Fstatic.qobuz.com%2Fimages%2Fcovers%2F70%2F29%2F0603497922970_600.jpg/image.jpg"
QOBUZ = [{"name": "Silver Springs (2004 Remaster) by Fleetwood Mac from Rumours", "url": "qobuz://9670442.flac", "image": IMG},
         {"name": "Silver Springs by Fleetwood Mac from Fleetwood Mac 1975 to 1987", "url": "qobuz://2.flac", "image": IMG},  # the same song
         {"name": "* Silver Springs by Stevie Nicks from Rare", "url": "qobuz://3.flac"},  # won't stream
         {"name": "Silver Springs by Matt Berninger from Serpentine Prison", "url": "qobuz://4.flac", "image": IMG}]


class SongSearch(unittest.TestCase):
    def setUp(self):
        self.real = lms_qobuz.rpc, streaming.rpc, backend_ma.client
        self.addCleanup(self.restore)

    def restore(self):
        lms_qobuz.rpc, streaming.rpc, backend_ma.client = self.real

    def test_qobuz(self):
        asked = []
        lms_qobuz.rpc = lambda player, *cmd, **kw: asked.append(cmd) or {"loop_loop": QOBUZ}
        got = lms_qobuz.songs("Silver Springs", P)
        self.assertIn("item_id:0.0.2", asked[0])
        self.assertEqual([(x["title"], x["artist"], x["album"]) for x in got],
                         [("Silver Springs (2004 Remaster)", "Fleetwood Mac", "Rumours"), ("Silver Springs", "Matt Berninger", "Serpentine Prison")])
        self.assertEqual(got[0]["url"], "qobuz://9670442.flac")
        self.assertTrue(got[0]["cover"].startswith("https://static.qobuz.com/"))

    def test_tidal(self):
        streaming.rpc = lambda player, *cmd, **kw: {"item_loop": [
            {"text": "Silver Springs (2004 Remaster)\nFleetwood Mac", "presetParams": {"favorites_url": "tidal://2050144.flc"}},
            {"text": "Silver Springs\nFleetwood Mac", "presetParams": {"favorites_url": "tidal://439008358.mp4"}},  # the same song
            {"text": "Rumours\nFleetwood Mac", "presetParams": {"favorites_url": "tidal://album:77"}}]}  # not a song
        got = streaming.Tidal().songs("Silver Springs", P)
        self.assertEqual([(x["title"], x["artist"], x["url"]) for x in got], [("Silver Springs (2004 Remaster)", "Fleetwood Mac", "tidal://2050144.flc")])

    def test_music_assistant_leaves_the_library_to_lyrions_search(self):
        class Fake:
            def call(self, cmd, **kw):
                return {"tracks": [{"name": "Silver Springs", "provider": "library", "uri": "library://track/1", "artists": [{"name": "Fleetwood Mac"}]},
                                   {"name": "Silver Springs", "provider": "qobuz", "uri": "qobuz://track/9", "artists": [{"name": "Fleetwood Mac"}], "album": {"name": "Rumours"}}]}
        backend_ma.client = lambda: Fake()
        got = backend_ma.Service().songs("Silver Springs")
        self.assertEqual([(x["url"], x["album"]) for x in got], [("qobuz://track/9", "Rumours")])

    def test_banned_left_out(self):
        with ss.db_lock, ss.db() as c:
            c.execute("delete from bans")
            c.execute("insert into bans values ('artist', ?, 'Matt Berninger', ?)", (ss.ban_key("artist", "Matt Berninger"), time.time()))
        lms_qobuz.rpc = lambda player, *cmd, **kw: {"loop_loop": QOBUZ}
        real_svc = ss.svc
        ss.svc = lambda: streaming.Qobuz()
        self.addCleanup(lambda: setattr(ss, "svc", real_svc))
        got = ss.qobuz({"action": "songs", "term": "Silver Springs", "player": P})
        self.assertEqual([x["artist"] for x in got["songs"]], ["Fleetwood Mac"])


if __name__ == "__main__":
    unittest.main()
