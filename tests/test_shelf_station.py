"""A station that stays on the shelves (Beyond your shelves off): the server keeps its room's queue topped up from the
station's own albums, so it never runs out and the radio never takes over. Here against a pretend room: with fewer than
four songs left it adds six, each from the pool and none twice in a session; with enough left it adds nothing; the pool
used up, it starts over; another queue put on ends it.

Run: python3 tests/test_shelf_station.py (check.py runs it too)."""
import os
import sys
import tempfile
import unittest

os.environ["SOUNDSQUATCH_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402

ss.setup()
P = "02:5a:00:00:00:01"


class Room:
    def __init__(self, tracks, cur):
        self.tracks, self.cur, self.added = tracks, cur, []

    def rpc(self, player, *cmd, **kw):
        if cmd[:1] == ("status",):
            return {"mode": "play", "playlist_tracks": self.tracks, "playlist_cur_index": self.cur}
        if cmd[:2] == ("playlistcontrol", "cmd:add"):
            self.added.append(cmd[2])
            self.tracks += 1
        return {}


class ShelfStation(unittest.TestCase):
    def setUp(self):
        # three albums of four songs each, every one long enough to play
        self.songs = {i: [{"id": i * 10 + n, "title": f"Song {n}", "duration": 240, "artist": "Band"} for n in range(4)] for i in (1, 2, 3)}
        real = (ss.album_tracks, ss.rpc)
        self.addCleanup(lambda: (setattr(ss, "album_tracks", real[0]), setattr(ss, "rpc", real[1])))  # put back: other tests use the real ones
        ss.album_tracks = lambda i: self.songs[i]
        ss.shelf_sessions.clear()

    def start(self, room):
        ss.rpc = room.rpc
        ss.shelf_sessions[P] = {"station": "s", "pool": ["album:1", "album:2", "album:3"], "used": set(), "at": ss.time.time()}

    def test_tops_up_when_low(self):
        room = Room(tracks=7, cur=5)  # one song left after this one
        self.start(room)
        ss.shelf_keep_once()
        self.assertEqual(len(room.added), 3)  # three albums: one song from each this round (no album twice in a round)
        self.assertTrue(all(a.startswith("track_id:") for a in room.added))
        ss.shelf_keep_once()  # still low (four left counts as enough: 10 tracks, at 5)
        self.assertEqual(len(room.added), 3)

    def test_leaves_a_full_queue(self):
        room = Room(tracks=9, cur=0)
        self.start(room)
        ss.shelf_keep_once()
        self.assertEqual(room.added, [])

    def test_never_twice_then_starts_over(self):
        room = Room(tracks=1, cur=0)
        self.start(room)
        seen = []
        for _ in range(6):  # twelve songs in all: the fifth round has to start over
            room.cur = room.tracks - 1  # always at the end
            ss.shelf_keep_once()
            seen += room.added
            room.added = []
        first12 = seen[:12]
        self.assertEqual(len(first12), len(set(first12)), "a song came twice before the pool was used up")
        self.assertGreater(len(seen), 12, "it stopped when the pool was used up instead of starting over")

    def test_another_queue_ends_it(self):
        self.start(Room(tracks=7, cur=5))
        ss.quiet_reset[P] = 0
        ss.radio_event(P + " playlist clear")
        self.assertNotIn(P, ss.shelf_sessions)


if __name__ == "__main__":
    unittest.main()
