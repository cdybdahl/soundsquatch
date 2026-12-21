"""What a queue keeps of what played (Settings, House: soundsquatch.trim_history), counted as people would: a whole album
one, a song on its own one; the oldest beyond the limit leave, whole albums only, the album playing and what's to come
untouched; 0 keeps it all. Chad, 2026-12-21.

Run: python3 tests/test_trim_history.py (check.py runs it too)."""
import os
import sys
import tempfile
import unittest

os.environ["SOUNDSQUATCH_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402


def song(n, album):
    return {"url": f"f/{n}", "title": f"s{n}", "album": album, "album_id": album and abs(hash(album)) % 1000 + 1, "artist": "X"}


class Trim(unittest.TestCase):
    def setUp(self):
        # three albums of four played, two songs on their own, then the album playing (two of it played) and more to come
        self.q = [song(i, "A") for i in range(4)] + [song(i, "B") for i in range(4, 8)] + [song(8, ""), song(9, "")] + \
                 [song(i, "C") for i in range(10, 14)] + [song(14, "D"), song(15, "D")]
        self.cur, self.real, self.was = 12, ss.rpc, ss.settings["house"].get("queue_history")

        def rpc(player, *cmd, timeout=30):
            if cmd[0] == "status":
                return {"playlist_cur_index": self.cur, "playlist_loop": [dict(t, **{"playlist index": i}) for i, t in enumerate(self.q)]}
            if cmd[:2] == ("playlist", "delete"):
                i = int(cmd[2])
                self.q.pop(i)
                if i < self.cur:
                    self.cur -= 1
            return {}
        ss.rpc = rpc

    def tearDown(self):
        ss.rpc = self.real
        ss.settings["house"]["queue_history"] = self.was

    def titles(self):
        return [t["title"] for t in self.q]

    def test_keeps_the_last_two_whole(self):
        ss.settings["house"]["queue_history"] = 2  # the two songs on their own; albums A and B go whole
        ss.trim_history("p")
        self.assertEqual(self.titles()[:2], ["s8", "s9"])
        self.assertEqual(self.q[self.cur]["title"], "s12")  # the album playing, its played songs kept

    def test_an_album_counts_once(self):
        ss.settings["house"]["queue_history"] = 3  # B whole, and the two songs: A goes
        ss.trim_history("p")
        self.assertEqual(self.titles()[:6], ["s4", "s5", "s6", "s7", "s8", "s9"])

    def test_all_keeps_everything(self):
        ss.settings["house"]["queue_history"] = 0
        self.assertEqual(ss.trim_history("p"), 0)
        self.assertEqual(len(self.q), 16)


if __name__ == "__main__":
    unittest.main()
