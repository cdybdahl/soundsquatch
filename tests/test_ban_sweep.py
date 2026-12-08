"""Banned music the radio brought: taken out of the queue, and skipped when it's already playing, even after Soundsquatch
restarted with the queue still going (the record of what the radio added was in memory only, so after a restart nothing
was swept: Helloween played in the living room, 2026-12-08). Music put on by hand still plays whole.

Run: python3 tests/test_ban_sweep.py (check.py runs it too)."""
import os
import sys
import tempfile
import time
import unittest

os.environ["SOUNDSQUATCH_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402

ss.setup()
P = "c0:f5:35:04:67:32"
QUEUE = [{"playlist index": 0, "artist": "HELLOWEEN", "title": "How Many Tears", "url": "file:///m/hmt.mp3"},
         {"playlist index": 1, "artist": "Local Natives", "title": "Three Months", "url": "qobuz://1.flac"},
         {"playlist index": 2, "artist": "Helloween", "title": "Dr. Stein", "url": "qobuz://2.flac"},
         {"playlist index": 3, "artist": "Helloween", "title": "I Want Out", "url": "file:///m/iwo.mp3"}]  # put on by hand


class BanSweep(unittest.TestCase):
    def setUp(self):
        with ss.db_lock, ss.db() as c:
            c.execute("delete from bans")
            c.execute("insert into bans values ('artist', 'helloween', 'Helloween', ?)", (time.time(),))
        self.sent, self.real = [], ss.rpc
        ss.rpc = lambda player, *cmd, **kw: {"playlist_cur_index": "0", "mode": "play", "playlist_loop": QUEUE} if cmd[0] == "status" else self.sent.append(cmd) or {}
        ss.radio_added.clear()
        ss.radio_loaded.clear()

    def tearDown(self):
        ss.rpc = self.real

    def test_record_survives_a_restart(self):
        ss.radio_added[P] = {"file:///m/hmt.mp3", "qobuz://1.flac", "qobuz://2.flac"}
        ss.radio_keep()
        ss.radio_added.clear()  # Soundsquatch restarted
        ss.radio_load()
        self.assertEqual(ss.radio_added[P], {"file:///m/hmt.mp3", "qobuz://1.flac", "qobuz://2.flac"})

    def test_banned_taken_out_and_playing_one_skipped(self):
        ss.radio_added[P] = {"file:///m/hmt.mp3", "qobuz://1.flac", "qobuz://2.flac"}
        self.assertEqual(ss.sweep_room(P), 2)
        self.assertIn(("playlist", "delete", "2"), self.sent)  # the radio's Dr. Stein
        self.assertNotIn(("playlist", "delete", "3"), self.sent)  # I Want Out, put on by hand, stays
        self.assertIn(("playlist", "index", "+1"), self.sent)  # How Many Tears, playing, skipped


if __name__ == "__main__":
    unittest.main()
