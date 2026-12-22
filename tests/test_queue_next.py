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



class ToAlbum(unittest.TestCase):
    """A song in the queue swapped for its whole album where it stands (Chad, 2026-12-20)."""

    def test_a_song_to_come_becomes_its_album_in_its_place(self):
        lyr = Lyrion()
        lyr.load(ME, ["f/c1", "f/a2", "f/b1"], cur=0)
        ctx = ctx_for(lyr)
        r = qm.do(ctx, {"player": ME, "what": "to_album", "index": 1})
        self.assertEqual(lyr.urls(ME), ["f/c1", "f/a1", "f/a2", "f/a3", "f/b1"])
        self.assertEqual(lyr.q[ME][lyr.cur[ME]], "f/c1")
        self.assertTrue(r["undo"])
        qm.do(ctx, {"player": ME, "what": "undo", "id": r["undo"]})
        self.assertEqual(lyr.urls(ME), ["f/c1", "f/a2", "f/b1"])

    def test_the_song_playing_plays_on_inside_its_album(self):
        lyr = Lyrion()
        lyr.load(ME, ["f/c1", "f/a2", "f/b1"], cur=1)
        qm.do(ctx_for(lyr), {"player": ME, "what": "to_album", "index": 1})
        self.assertEqual(lyr.urls(ME), ["f/c1", "f/a1", "f/a2", "f/a3", "f/b1"])
        self.assertEqual(lyr.q[ME][lyr.cur[ME]], "f/a2")

    def test_part_of_an_album_is_filled_out_not_doubled(self):
        lyr = Lyrion()
        lyr.load(ME, ["f/c1", "f/a3", "f/a1", "f/b1"], cur=0)
        qm.do(ctx_for(lyr), {"player": ME, "what": "to_album", "index": 2})
        self.assertEqual(lyr.urls(ME), ["f/c1", "f/a1", "f/a2", "f/a3", "f/b1"])

    def test_a_streamed_song_playing_takes_its_place_in_the_librarys_album(self):
        lyr = Lyrion()
        lyr.load(ME, ["f/c1", "s/x2", "f/b1"], cur=1)  # the service's "Middle" playing; the library has First
        qm.do(ctx_for(lyr), {"player": ME, "what": "to_album", "index": 1, "album_id": 1})
        self.assertEqual(lyr.urls(ME), ["f/c1", "f/a1", "s/x2", "f/a3", "f/b1"])
        self.assertEqual(lyr.q[ME][lyr.cur[ME]], "s/x2")

    def test_a_streamed_song_becomes_its_streamed_album(self):  # Chad, 2026-12-22: streamed is treated like the library
        lyr = Lyrion()
        lyr.load(ME, ["f/c1", "s/x2", "f/b1"], cur=1)
        ctx = ctx_for(lyr)
        ctx.away = lambda t, p: [{"title": "Opener", "url": "s/x1"}, {"title": "Middle", "url": "s/x2"}]
        r = qm.do(ctx, {"player": ME, "what": "to_album", "index": 1})
        self.assertTrue(r.get("ok"), r)
        self.assertEqual(lyr.urls(ME), ["f/c1", "s/x1", "s/x2", "f/b1"])
        self.assertEqual(lyr.q[ME][lyr.cur[ME]], "s/x2")

    def test_a_song_of_no_album_says_so(self):
        lyr = Lyrion()
        lyr.load(ME, ["f/c1", "f/e1"], cur=0)
        self.assertIn("error", qm.do(ctx_for(lyr), {"player": ME, "what": "to_album", "index": 1}))


class Loose(unittest.TestCase):
    """An album in the queue split into its songs, each where it stands, and back (Chad, 2026-12-20)."""

    def test_split_into_songs_then_together_again(self):
        lyr = Lyrion()
        lyr.load(ME, ["f/c1", "f/a1", "f/a2", "f/a3", "f/b1"], cur=0)
        ctx = ctx_for(lyr)
        self.assertEqual([b["n"] for b in qm.state(ctx, ME)["blocks"]], [1, 3, 1])
        qm.do(ctx, {"player": ME, "what": "loose", "indexes": [1, 2, 3], "on": True})
        st = qm.state(ctx, ME)
        self.assertEqual([b["n"] for b in st["blocks"]], [1, 1, 1, 1, 1])
        self.assertTrue(st["blocks"][2]["loose"])
        self.assertEqual(lyr.urls(ME), ["f/c1", "f/a1", "f/a2", "f/a3", "f/b1"])  # nothing moved
        qm.do(ctx, {"player": ME, "what": "loose", "indexes": [2], "on": False})
        self.assertEqual([b["n"] for b in qm.state(ctx, ME)["blocks"]], [1, 3, 1])

    def test_a_song_split_off_moves_on_its_own(self):
        lyr = Lyrion()
        lyr.load(ME, ["f/c1", "f/a1", "f/a2", "f/a3", "f/b1"], cur=0)
        ctx = ctx_for(lyr)
        qm.do(ctx, {"player": ME, "what": "loose", "indexes": [1, 2, 3], "on": True})
        qm.do(ctx, {"player": ME, "what": "move", "indexes": [3], "to": "end"})
        self.assertEqual(lyr.urls(ME), ["f/c1", "f/a1", "f/a2", "f/b1", "f/a3"])


class SwapMatch(unittest.TestCase):
    """A queued album swapped for the library's better copy: each song found there even when its title differs (2026-12-21:
    three of Illinois's songs, their titles carrying subtitles on the service, stayed behind and split the album)."""

    def test_by_title_then_by_its_start_then_by_track_number(self):
        best = [{"title": "Come On! Feel the Illinoise! Part I: The World's Columbian Exposition", "tracknum": 3, "url": "q/3"},
                {"title": "Chicago", "tracknum": 9, "url": "q/9"},
                {"title": "Das Lied (Remastered 2005)", "tracknum": 11, "url": "q/11"}]
        self.assertEqual(qm.swap_match({"title": "Chicago", "tracknum": 9}, best)["url"], "q/9")
        self.assertEqual(qm.swap_match({"title": "Come On! Feel The Illinoise!", "tracknum": 3}, best)["url"], "q/3")
        self.assertEqual(qm.swap_match({"title": "A Song by Another Name", "tracknum": 11}, best)["url"], "q/11")
        self.assertIsNone(qm.swap_match({"title": "Nowhere", "tracknum": 30}, best))


class PutBackKeepsPlaying(unittest.TestCase):
    """Put back while the music has moved on: the earlier queue comes back around the song playing, which plays on; it
    used to rewind to where the queue stood when it was kept (High Hopes replayed from the middle, 2026-12-21)."""

    def test_the_song_playing_plays_on(self):
        lyr = Lyrion()
        lyr.load(ME, ["f/a1", "f/a2", "f/a3", "f/b1", "f/b2"], cur=1, elapsed=50.0)
        ctx = ctx_for(lyr)
        r = qm.do(ctx, {"player": ME, "what": "move", "indexes": [3], "to": "next"})  # b1 next; kept at a2, 50 s in
        self.assertEqual(lyr.urls(ME), ["f/a1", "f/a2", "f/b1", "f/a3", "f/b2"])
        lyr.cur[ME], lyr.time[ME] = 3, 7.0  # the music moves on, to a3
        qm.do(ctx, {"player": ME, "what": "undo", "id": r["undo"]})
        self.assertEqual(lyr.urls(ME), ["f/a1", "f/a2", "f/a3", "f/b1", "f/b2"])
        self.assertEqual(lyr.q[ME][lyr.cur[ME]], "f/a3")
        self.assertEqual(lyr.time[ME], 7.0)  # not rewound to a2 at 50 s

    def test_a_replaced_queue_still_comes_back_where_it_was(self):
        lyr = Lyrion()
        lyr.load(ME, ["f/a1", "f/a2", "f/b1"], cur=1, elapsed=40.0)
        ctx = ctx_for(lyr)
        sid = qm.save_before_replace(ctx, ME)
        lyr.load(ME, ["f/c1", "f/c2"], cur=0)
        qm.do(ctx, {"player": ME, "what": "undo", "id": sid})
        self.assertEqual((lyr.urls(ME), lyr.q[ME][lyr.cur[ME]], lyr.time[ME]), (["f/a1", "f/a2", "f/b1"], "f/a2", 40.0))


class EndBeforeTheRadio(unittest.TestCase):
    """Music sent to the end of the queue goes before the radio's picks yet to play: what you chose ahead of what the squatch
    chose (2026-12-21: a Maybeshewill album landed behind five Squatchmix songs added while it was being looked for)."""

    def setUp(self):
        self.lyr = Lyrion()
        self.lyr.load(ME, ["f/a1", "f/a2", "f/c1", "f/c2"], cur=0)  # First playing; Third the radio's, still to come
        self.ctx = ctx_for(self.lyr, radio={"f/c1", "f/c2"})

    def test_an_album_added_goes_before_the_radios_picks(self):
        qm.add_next(self.ctx, ME, adder(self.lyr, "f/b1", "f/b2"), "end", sleep=lambda s: None)
        self.assertEqual(self.lyr.urls(ME), ["f/a1", "f/a2", "f/b1", "f/b2", "f/c1", "f/c2"])

    def test_with_no_radio_picks_it_simply_goes_last(self):
        lyr = Lyrion()
        lyr.load(ME, ["f/a1", "f/a2"], cur=0)
        qm.add_next(ctx_for(lyr), ME, adder(lyr, "f/b1"), "end", sleep=lambda s: None)
        self.assertEqual(lyr.urls(ME), ["f/a1", "f/a2", "f/b1"])

    def test_moved_to_the_end_lands_before_them_too(self):
        self.lyr.load(ME, ["f/a1", "f/b1", "f/a2", "f/c1", "f/c2"], cur=0)
        qm.do(self.ctx, {"player": ME, "what": "move", "indexes": [1], "to": "end"})
        self.assertEqual(self.lyr.urls(ME), ["f/a1", "f/a2", "f/b1", "f/c1", "f/c2"])

    def test_a_pick_already_playing_is_not_waited_behind(self):
        self.lyr.load(ME, ["f/a1", "f/c1", "f/c2"], cur=1)  # the radio's first pick playing
        qm.add_next(self.ctx, ME, adder(self.lyr, "f/b1"), "end", sleep=lambda s: None)
        self.assertEqual(self.lyr.urls(ME), ["f/a1", "f/c1", "f/b1", "f/c2"])


if __name__ == "__main__":
    unittest.main()
