"""Played songs a queue keeps (Settings, House: soundsquatch.trim_history): the oldest beyond the limit leave from the top,
the song playing and what's to come untouched; 0 keeps them all. Chad, 2026-12-21.

Run: python3 tests/test_trim_history.py (check.py runs it too)."""
import os
import sys
import tempfile
import unittest

os.environ["SOUNDSQUATCH_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402


class Trim(unittest.TestCase):
    def setUp(self):
        self.q, self.cur, self.real, self.was = list(range(40)), 30, ss.rpc, ss.settings["house"].get("queue_history")

        def rpc(player, *cmd, timeout=30):
            if cmd[0] == "status":
                return {"playlist_cur_index": self.cur, "playlist_tracks": len(self.q)}
            if cmd[:2] == ("playlist", "delete"):
                self.q.pop(int(cmd[2]))
                self.cur -= 1
            return {}
        ss.rpc = rpc

    def tearDown(self):
        ss.rpc = self.real
        ss.settings["house"]["queue_history"] = self.was

    def test_keeps_the_last_ten_played(self):
        ss.settings["house"]["queue_history"] = 10
        self.assertEqual(ss.trim_history("p"), 20)
        self.assertEqual(self.q[:11], list(range(20, 31)))  # ten played, then the song playing (30)
        self.assertEqual(self.q[self.cur], 30)

    def test_all_keeps_everything(self):
        ss.settings["house"]["queue_history"] = 0
        self.assertEqual(ss.trim_history("p"), 0)
        self.assertEqual(len(self.q), 40)

    def test_fewer_played_than_the_limit_leaves_it(self):
        ss.settings["house"]["queue_history"] = 50
        self.assertEqual(ss.trim_history("p"), 0)


if __name__ == "__main__":
    unittest.main()
