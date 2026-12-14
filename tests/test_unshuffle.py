"""A room Squatchmix keeps going plays its queue in order. With the room's shuffle left on (a station turned it on),
Lyrion reshuffled the whole queue each time songs were added, songs already played among them: Acetone's Shaker, a
seed song at 9:14, played again at 9:33 (2026-12-14). Now a station starts with shuffle off (its opening songs mixed by
Soundsquatch, never one artist twice running: the opening nine had played Acetone twice and Imogen Heap three times
running), and before Squatchmix adds songs, a room's shuffle is turned off with what has played taken out first.

Run: python3 tests/test_unshuffle.py (check.py runs it too)."""
import os
import random
import sys
import tempfile
import unittest

os.environ["SOUNDSQUATCH_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402

ss.setup()
P = "cc:cc:20:c6:6a:2d"


class FakeLyrion:
    """One room's queue as Lyrion keeps it: the songs in the order added, and, with shuffle on, an order of play over
    them (its status and its indexes follow that order)."""
    def __init__(self, urls, shuffle=True, seed=3):
        self.urls, self.shuffle = list(urls), shuffle
        self.order = list(range(len(urls)))
        if shuffle:
            random.Random(seed).shuffle(self.order)
        self.cur = 0

    def playing(self):
        return self.urls[self.order[self.cur]] if self.shuffle else self.urls[self.cur]

    def rpc(self, player, *cmd, **kw):
        cmd = [str(c) for c in cmd]
        seq = [self.urls[i] for i in self.order] if self.shuffle else self.urls
        if cmd[0] == "status":
            return {"playlist shuffle": int(self.shuffle), "playlist_cur_index": str(self.cur), "playlist_tracks": len(self.urls),
                    "playlist_loop": [{"playlist index": i, "url": u} for i, u in enumerate(seq)]}
        if cmd[:3] == ["playlist", "shuffle", "0"] and self.shuffle:
            now = self.order[self.cur]
            self.shuffle, self.cur = False, now  # Lyrion: the song playing plays on, at its place in the added order
        elif cmd[:2] == ["playlist", "delete"]:
            i = int(cmd[2])
            gone = self.order[i] if self.shuffle else i
            playing = self.order[self.cur] if self.shuffle else self.cur
            del self.urls[gone]
            if self.shuffle:
                self.order = [j - (j > gone) for j in self.order if j != gone]
            self.cur -= (i < self.cur)
            assert gone != playing
        elif cmd[:2] == ["playlist", "add"]:
            self.urls.append(cmd[2])
            self.order.append(len(self.urls) - 1)
        return {}


class Unshuffle(unittest.TestCase):
    def test_what_played_never_comes_round_again(self):
        songs = [f"qobuz://{n}.flac" for n in range(9)]  # the station's nine opening songs
        lyr = FakeLyrion(songs)
        ss.rpc = lyr.rpc
        lyr.cur = 4  # four played, the fifth playing
        played = [lyr.urls[i] for i in lyr.order[:4]]
        now = lyr.playing()
        self.assertTrue(ss.ap_unshuffle(P))
        self.assertFalse(lyr.shuffle)
        self.assertEqual(lyr.playing(), now)  # the song playing plays on
        upcoming = lyr.urls[lyr.cur + 1:]
        self.assertFalse(set(played) & set(upcoming), "a song already played is queued again")
        self.assertFalse(set(played) & set(lyr.urls))

    def test_in_order_already_is_left_alone(self):
        lyr = FakeLyrion([f"file:///{n}.flac" for n in range(5)], shuffle=False)
        ss.rpc = lyr.rpc
        lyr.cur = 2
        self.assertFalse(ss.ap_unshuffle(P))
        self.assertEqual(len(lyr.urls), 5)

    def test_a_station_starts_in_order(self):
        src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "soundsquatch.py")).read()
        body = src[src.index("def start_station("):src.index("def like_on_shelves(")]
        self.assertNotIn('"playlist", "shuffle", "1"', body)
        self.assertIn('"playlist", "shuffle", "0"', body)

    def test_opening_songs_never_one_artist_twice_running(self):
        songs = [(a, i) for a in ("Acetone", "Imogen Heap", "Unknown Mortal Orchestra") for i in range(3)]
        for seed in range(200):
            got = ss.spread_artists(songs, lambda x: x[0], random.Random(seed))
            self.assertEqual(sorted(got), sorted(songs))
            self.assertFalse(any(a[0] == b[0] for a, b in zip(got, got[1:])), got)

    def test_spacing_where_it_cant_be_helped(self):  # one artist's five and another's one: as spread as it goes
        songs = [("A", i) for i in range(5)] + [("B", 0)]
        got = ss.spread_artists(songs, lambda x: x[0], random.Random(1))
        self.assertEqual(len(got), 6)


if __name__ == "__main__":
    unittest.main()
