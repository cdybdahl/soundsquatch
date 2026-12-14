"""A song that won't open stops the room: Lyrion stops there rather than going on. Acetone's How Sweet I Roamed (a
streaming song, qobuz://313197893.mp3) failed at 1:56 on 2026-12-14 and the Living Room sat silent on Chill with four
songs still queued. Now Squatchmix's keeper sees a room on a station stopped on a song not begun, right after the one
before finished, and goes on to the next. A stop pressed mid-song is left alone.

Run: python3 tests/test_stalled.py (check.py runs it too)."""
import os
import sys
import tempfile
import unittest

os.environ["SOUNDSQUATCH_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402

ss.setup()
P = "c0:f5:35:04:67:32"
T = 1797281835.0  # 13:57:15, Ben Howard's Esmerelda finishing


def status(mode="stop", cur=49, total=53, at=0):
    return {"mode": mode, "playlist_cur_index": str(cur), "playlist_tracks": total, "time": at}


def played(outcome="finished", ends=T):
    return [{"player": P, "started": ends - 285, "played": 285, "outcome": outcome},
            {"player": "elsewhere", "started": ends + 60, "played": 10, "outcome": "finished"}]


class Stalled(unittest.TestCase):
    def test_a_song_that_wont_open(self):
        self.assertTrue(ss.ap_stalled(status(), played(), P, now=T + 20))

    def test_a_stop_pressed_is_left_alone(self):
        self.assertFalse(ss.ap_stalled(status(), played("skipped"), P, now=T + 20))  # stopped mid-song
        self.assertFalse(ss.ap_stalled(status(at=31.5), played(), P, now=T + 60))  # stopped once the next had begun
        self.assertFalse(ss.ap_stalled(status(), played(), P, now=T + 3600))  # long ago: someone's choice by now
        self.assertFalse(ss.ap_stalled(status("pause"), played(), P, now=T + 20))
        self.assertFalse(ss.ap_stalled(status(cur=52), played(), P, now=T + 20))  # nothing after it

    def test_the_keeper_goes_on(self):
        sent = []

        def rpc(player, *cmd, **kw):
            sent.append([str(c) for c in cmd])
            return status() if cmd[0] == "status" else {}
        old = ss.rpc, ss.ap_plays, ss.library_ready, ss.ap_rooms, dict(ss.autoplay_sessions), ss.time.time
        try:
            ss.rpc, ss.ap_plays, ss.library_ready, ss.ap_rooms = rpc, lambda days: played(), lambda: True, lambda: {}
            ss.time.time = lambda: T + 20
            ss.autoplay_sessions.clear()
            ss.autoplay_sessions[P] = {"seeds": ["Low"], "at": T - 3600}
            ss.ap_keep_once()
        finally:
            ss.rpc, ss.ap_plays, ss.library_ready, ss.ap_rooms = old[:4]
            ss.autoplay_sessions.clear()
            ss.autoplay_sessions.update(old[4])
            ss.time.time = old[5]
        self.assertIn(["playlist", "index", "50"], sent)


if __name__ == "__main__":
    unittest.main()
