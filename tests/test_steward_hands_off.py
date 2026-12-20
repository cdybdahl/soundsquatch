"""The steward prunes only Don't Stop the Music's batches, never what a person or an app put on by hand.

Lyrion carries out an album put on as "playlistcontrol cmd:add album_id:N", then a "playlist addtracks listRef ... index:M"
of its own: the very form the radio's batch has. The steward took every such line for the radio's, and pruned an album
added to the Living Room by its radio rules (same artist twice running, heard in the last 14 days): XO's six songs
came to one, a minute after they went in (2026-12-20). A batch straight after an add command is that add.

Run: python3 tests/test_steward_hands_off.py (check.py runs it too)."""
import os
import sys
import tempfile
import threading
import time
import unittest

ME, OTHER = "c0:f5:35:04:67:32", "00:04:20:27:2d:5c"
os.environ["LISTENING_DB"] = os.path.join(tempfile.mkdtemp(), "log.db")
os.environ["STEWARD_PLAYERS"] = ME
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import listening as L  # noqa: E402

BATCH = "playlist addtracks listRef ARRAY(0x5bd447d1eff8) index:34"


class Steward(unittest.TestCase):
    def setUp(self):
        self.timers = []
        timers = self.timers
        self._timer = threading.Timer

        class FakeTimer:
            def __init__(self, interval, fn, args=()):
                timers.append((interval, fn, args))

            def start(self):
                pass
        threading.Timer = FakeTimer
        getattr(L, "added", {}).clear()
        L.quiet.clear()
        L.players.clear()

    def tearDown(self):
        threading.Timer = self._timer

    def line(self, player, rest):
        L.handle(f"{player} {rest}")

    def test_the_radios_batch_is_looked_at(self):
        self.line(ME, BATCH)
        self.assertEqual(len(self.timers), 1)
        self.assertEqual(self.timers[0][2], (ME, 34))

    def test_an_album_put_on_by_hand_is_left_whole(self):
        self.line(ME, "playlistcontrol cmd:add album_id:1861 count:6")
        self.line(ME, BATCH)
        self.assertEqual(self.timers, [])

    def test_every_way_of_adding_by_hand(self):
        for rest in ("playlistcontrol cmd:add album_id:1861 count:6", "playlistcontrol cmd:insert artist_id:5 count:12", "playlistcontrol cmd:load genre_id:3",
                     "playlistcontrol cmd:play playlist_id:9", "playlist add file:///x.flac", "playlist insert file:///x.flac", "playlist loadtracks album.id=4",
                     "playlist playalbum 0 0 0", "playlist inserttracks listRef"):
            getattr(L, "added", {}).clear()
            self.line(ME, rest)
            self.line(ME, BATCH)
        self.assertEqual(self.timers, [])

    def test_a_batch_well_after_an_add_is_the_radios(self):
        self.line(ME, "playlistcontrol cmd:add album_id:1861 count:6")
        if hasattr(L, "added"):
            L.added[ME] = time.time() - 10
        self.line(ME, BATCH)
        self.assertEqual(len(self.timers), 1)

    def test_one_players_add_doesnt_shield_anothers_batch(self):
        L.players.clear()
        self.line(OTHER, "playlistcontrol cmd:add album_id:1861 count:6")
        self.line(ME, BATCH)
        self.assertEqual(len(self.timers), 1)

    def test_other_commands_arent_adds(self):
        self.line(ME, "playlist delete 5")
        self.line(ME, "playlist move 3 4")
        self.line(ME, "playlistcontrol cmd:delete album_id:1")
        self.line(ME, BATCH)
        self.assertEqual(len(self.timers), 1)


if __name__ == "__main__":
    unittest.main()
