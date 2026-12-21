"""Music sent "next" (queue_mgr.add_next) and a queue replaced (queue_mgr.save_before_replace), against the same fake
Lyrion as test_queue_manager.py.

QA 2026-12-20: an album's "Spin next" went in after the song playing, so it split the album playing (Tweez between
Spiderland's Washer and For Dinner…); a second "next" jumped ahead of the first; and Spin it, a song tapped or a card's
play button replaced a 23-song queue with nothing to put back.

Run: python3 tests/test_queue_next.py (check.py runs it too)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import queue_mgr as qm  # noqa: E402
from test_queue_manager import ME, Lyrion, ctx_for  # noqa: E402


def adder(lyr, *urls):
    return lambda: [lyr.rpc(ME, "playlist", "add", u) for u in urls]


def nxt(ctx, lyr, unit, *urls):
    return qm.add_next(ctx, ME, adder(lyr, *urls), unit, sleep=lambda s: None)


class Next(unittest.TestCase):
    def setUp(self):
        self.lyr = Lyrion()
        self.lyr.load(ME, ["f/a1", "f/a2", "f/a3", "f/c1", "f/c2"], cur=0)  # First playing, its first song; Third after it
        self.ctx = ctx_for(self.lyr)

    def test_an_album_goes_after_the_album_playing_not_into_it(self):
        r = nxt(self.ctx, self.lyr, "album", "f/b1", "f/b2")
        self.assertEqual(self.lyr.urls(ME), ["f/a1", "f/a2", "f/a3", "f/b1", "f/b2", "f/c1", "f/c2"])
        self.assertEqual(self.lyr.q[ME][self.lyr.cur[ME]], "f/a1")
        self.assertEqual(r["after"], "First")

    def test_a_song_goes_straight_after_the_song_playing(self):
        r = nxt(self.ctx, self.lyr, "song", "f/e1")
        self.assertEqual(self.lyr.urls(ME), ["f/a1", "f/e1", "f/a2", "f/a3", "f/c1", "f/c2"])
        self.assertEqual(r["after"], "")

    def test_what_is_sent_next_plays_in_the_order_it_was_sent(self):
        nxt(self.ctx, self.lyr, "album", "f/b1", "f/b2")
        r = nxt(self.ctx, self.lyr, "album", "f/d1")
        self.assertEqual(self.lyr.urls(ME), ["f/a1", "f/a2", "f/a3", "f/b1", "f/b2", "f/d1", "f/c1", "f/c2"])
        self.assertEqual(r["after"], "Second")
        nxt(self.ctx, self.lyr, "song", "f/e1")  # a song: after the song playing, never behind albums sent before it
        self.assertEqual(self.lyr.urls(ME)[:2], ["f/a1", "f/e1"])

    def test_an_album_after_a_song_sent_next_still_keeps_the_album_playing_whole(self):
        nxt(self.ctx, self.lyr, "song", "f/e1")
        nxt(self.ctx, self.lyr, "album", "f/b1", "f/b2")
        self.assertEqual(self.lyr.urls(ME), ["f/a1", "f/e1", "f/a2", "f/a3", "f/b1", "f/b2", "f/c1", "f/c2"])

    def test_once_played_a_next_no_longer_holds_its_place(self):
        nxt(self.ctx, self.lyr, "song", "f/e1")
        self.lyr.cur[ME] = 1  # f/e1 playing now
        nxt(self.ctx, self.lyr, "song", "f/d1")
        self.assertEqual(self.lyr.urls(ME)[:3], ["f/a1", "f/e1", "f/d1"])

    def test_at_the_end_of_the_queue_it_simply_follows(self):
        self.lyr.load(ME, ["f/a1", "f/a2"], cur=1)
        nxt(self.ctx, self.lyr, "album", "f/b1", "f/b2")
        self.assertEqual(self.lyr.urls(ME), ["f/a1", "f/a2", "f/b1", "f/b2"])

    def test_nothing_added_says_so(self):
        self.assertIn("error", qm.add_next(self.ctx, ME, lambda: None, "album", wait=0.6, sleep=lambda s: None))


class Replaced(unittest.TestCase):
    def test_a_queue_about_to_be_replaced_is_kept_and_comes_back(self):
        lyr = Lyrion()
        lyr.load(ME, ["f/a1", "f/a2", "f/b1", "f/b2"], cur=1, elapsed=40.0)
        ctx = ctx_for(lyr)
        sid = qm.save_before_replace(ctx, ME)
        lyr.load(ME, ["f/c1"], cur=0)  # Spin it: another album
        u = qm.undo_list(ctx, ME)[0]
        self.assertEqual((u["kind"], u["count"], u["names"]), ("replace", 4, ["First", "Second"]))
        qm.do(ctx, {"player": ME, "what": "undo", "id": sid})
        self.assertEqual(lyr.urls(ME), ["f/a1", "f/a2", "f/b1", "f/b2"])
        self.assertEqual((lyr.cur[ME], lyr.time[ME]), (1, 40.0))

    def test_a_single_song_is_nothing_to_keep(self):
        lyr = Lyrion()
        lyr.load(ME, ["f/a1"], cur=0)
        self.assertIsNone(qm.save_before_replace(ctx_for(lyr), ME))


if __name__ == "__main__":
    unittest.main()
