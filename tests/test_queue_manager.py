"""The queue as albums (queue_mgr.py), against a fake Lyrion that keeps a queue as Lyrion does (a move or delete keeps the
song playing where it is). Blocks, moving an album, sorting and gathering albums, duplicates by song, what the radio added,
kept songs, undo, the better copy, and queues between rooms.

Run: python3 tests/test_queue_manager.py (check.py runs it too)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import queue_mgr as qm  # noqa: E402

ME, YOU = "00:00:00:00:00:01", "00:00:00:00:00:02"


def song(url, title, artist, album, aid, n, year=2000, dur=200, disc=1):
    return {"url": url, "title": title, "artist": artist, "album": album, "album_id": aid, "tracknum": n, "year": year, "duration": dur, "disc": disc, "id": abs(hash(url)) % 10 ** 6}


CATALOG = [song("f/a1", "Opener", "Alpha", "First", 1, 1, 1999), song("f/a2", "Middle", "Alpha", "First", 1, 2, 1999), song("f/a3", "Closer", "Alpha", "First", 1, 3, 1999),
           song("f/b1", "Boxer", "Beta", "Second", 2, 1, 2010), song("f/b2", "Anthem", "Beta", "Second", 2, 2, 2010),
           song("f/c1", "Lone", "Gamma", "Third", 3, 1, 1985), song("f/c2", "Songs", "Gamma", "Third", 3, 2, 1985),
           song("f/d1", "Boxer (Remastered)", "Beta", "Greatest Hits", 4, 7, 2015),
           song("s/x1", "Opener", "Alpha", "First", 0, 1, 1999), song("s/x2", "Middle", "Alpha", "First", 0, 2, 1999),
           song("f/e1", "Single", "Delta", "", 0, 0, 2001)]
BY_URL = {t["url"]: t for t in CATALOG}


class Lyrion:
    def __init__(self):
        self.q = {ME: [], YOU: []}
        self.cur = {ME: 0, YOU: 0}
        self.time = {ME: 0.0, YOU: 0.0}
        self.mode = {ME: "play", YOU: "stop"}
        self.calls = []

    def load(self, player, urls, cur=0, mode="play", elapsed=0.0):
        self.q[player], self.cur[player], self.mode[player], self.time[player] = list(urls), cur, mode, elapsed

    def urls(self, player):
        return list(self.q[player])

    def rpc(self, player, *cmd, timeout=30):
        self.calls.append((player,) + cmd)
        c = [str(x) for x in cmd]
        q = self.q.get(player)
        if c[0] == "status":
            return {"playlist_loop": [dict(BY_URL[u], **{"playlist index": i}) for i, u in enumerate(q)], "playlist_cur_index": self.cur[player], "mode": self.mode[player],
                    "time": self.time[player], "duration": 200, "playlist shuffle": 0, "playlist repeat": 0}
        if c[0] == "titles":
            aid = int(next(x.split(":")[1] for x in c if x.startswith("album_id:")))
            return {"titles_loop": [t for t in CATALOG if t["album_id"] == aid]}
        if c[:2] == ["playlist", "move"]:
            a, b = int(c[2]), int(c[3])
            playing = q[self.cur[player]] if q else None
            q.insert(b, q.pop(a))
            if playing is not None:
                self.cur[player] = q.index(playing, 0) if q.count(playing) == 1 else self.cur[player]
        elif c[:2] == ["playlist", "delete"]:
            i = int(c[2])
            q.pop(i)
            if i < self.cur[player]:
                self.cur[player] -= 1
            self.cur[player] = max(0, min(self.cur[player], len(q) - 1))
        elif c[:2] == ["playlist", "add"]:
            q.append(c[2])
        elif c[:2] == ["playlist", "insert"]:
            q.insert(self.cur[player] + 1, c[2])
        elif c[:2] == ["playlist", "clear"]:
            q.clear()
            self.cur[player] = 0
        elif c[:2] == ["playlist", "index"]:
            self.cur[player], self.mode[player] = int(c[2]), "play"
        elif c[0] == "time":
            self.time[player] = float(c[1])
        elif c[0] == "pause":
            self.mode[player] = "pause"
        return {}


def ctx_for(lyr, albums=(), radio=(), why=None):
    kv = {}
    c = qm.Ctx(lyr.rpc, lambda k, d=None: kv.get(k, d), lambda k, v: kv.__setitem__(k, v), albums=lambda: list(albums), radio=lambda p: set(radio), why=lambda: why or {},
               playlist_add=lambda r: {"ok": True, "added": len(r["urls"])})
    c.kv = kv
    return c


def lib(aid, title, artist, year, source="local", versions=()):
    return [aid, title, artist, year, "", 0, "FLAC", 0, [], source, [list(v) for v in versions], 0]


class Blocks(unittest.TestCase):
    def test_runs_of_one_album(self):
        lyr = Lyrion()
        lyr.load(ME, ["f/a1", "f/a2", "f/a3", "f/b1", "f/b2", "f/e1"], cur=1)
        st = qm.state(ctx_for(lyr), ME)
        self.assertEqual([(b["album"], b["n"], b["state"]) for b in st["blocks"]], [("First", 3, "now"), ("Second", 2, "next"), ("", 1, "next")])
        self.assertEqual(st["blocks"][0]["dur"], 600)
        self.assertEqual([r["_state"] for r in st["blocks"][0]["rows"]], ["played", "now", "next"])

    def test_an_album_split_in_two_is_two_blocks_until_gathered(self):
        lyr = Lyrion()
        lyr.load(ME, ["f/a1", "f/b1", "f/a2", "f/b2", "f/a3"], cur=0)
        self.assertEqual(len(qm.state(ctx_for(lyr), ME)["blocks"]), 5)
        qm.do(ctx_for(lyr), {"player": ME, "what": "gather"})
        self.assertEqual(lyr.urls(ME), ["f/a1", "f/a2", "f/a3", "f/b1", "f/b2"])

    def test_radio_songs_and_why(self):
        lyr = Lyrion()
        lyr.load(ME, ["f/a1", "f/b1"], cur=0)
        st = qm.state(ctx_for(lyr, radio={"f/b1"}, why={"f/b1": "like Alpha"}), ME)
        r = st["blocks"][1]["rows"][0]
        self.assertEqual((r["_src"], r["_why"]), ("radio", "like Alpha"))
        self.assertEqual(st["blocks"][1]["radio"], 1)


class Moving(unittest.TestCase):
    def setUp(self):
        self.lyr = Lyrion()
        self.lyr.load(ME, ["f/a1", "f/a2", "f/b1", "f/b2", "f/c1", "f/c2"], cur=0)
        self.ctx = ctx_for(self.lyr)

    def test_an_album_next_keeps_the_song_playing(self):
        r = qm.do(self.ctx, {"player": ME, "what": "move", "indexes": [4, 5], "to": "next"})
        self.assertEqual(self.lyr.urls(ME), ["f/a1", "f/c1", "f/c2", "f/a2", "f/b1", "f/b2"])
        self.assertEqual(self.lyr.q[ME][self.lyr.cur[ME]], "f/a1")
        self.assertTrue(r["undo"])

    def test_to_the_end(self):
        qm.do(self.ctx, {"player": ME, "what": "move", "indexes": [2, 3], "to": "end"})
        self.assertEqual(self.lyr.urls(ME), ["f/a1", "f/a2", "f/c1", "f/c2", "f/b1", "f/b2"])

    def test_before_another_album(self):
        qm.do(self.ctx, {"player": ME, "what": "move", "indexes": [4, 5], "to": {"before": 2}})
        self.assertEqual(self.lyr.urls(ME), ["f/a1", "f/a2", "f/c1", "f/c2", "f/b1", "f/b2"])

    def test_the_playing_song_is_never_moved(self):
        r = qm.do(self.ctx, {"player": ME, "what": "move", "indexes": [0], "to": "end"})
        self.assertTrue(r.get("error"))
        self.assertEqual(self.lyr.urls(ME)[0], "f/a1")

    def test_remove_a_block_and_put_it_back(self):
        r = qm.do(self.ctx, {"player": ME, "what": "remove", "indexes": [2, 3]})
        self.assertEqual(self.lyr.urls(ME), ["f/a1", "f/a2", "f/c1", "f/c2"])
        self.assertEqual((r["n"], r["albums"]), (2, 1))
        qm.do(self.ctx, {"player": ME, "what": "undo", "id": r["undo"]})
        self.assertEqual(self.lyr.urls(ME), ["f/a1", "f/a2", "f/b1", "f/b2", "f/c1", "f/c2"])
        self.assertEqual(self.lyr.q[ME][self.lyr.cur[ME]], "f/a1")

    def test_remove_an_artist_not_banning_them(self):
        qm.do(self.ctx, {"player": ME, "what": "remove_artist", "artist": "Gamma"})
        self.assertEqual(self.lyr.urls(ME), ["f/a1", "f/a2", "f/b1", "f/b2"])


class Sorting(unittest.TestCase):
    def setUp(self):
        self.lyr = Lyrion()
        self.lyr.load(ME, ["f/a1", "f/a2", "f/b1", "f/b2", "f/c1", "f/c2"], cur=0)  # Alpha 1999, Beta 2010, Gamma 1985
        self.ctx = ctx_for(self.lyr)

    def test_albums_by_year_keep_their_songs_together_and_the_playing_album_leads(self):
        qm.do(self.ctx, {"player": ME, "what": "sort", "by": "year"})
        self.assertEqual(self.lyr.urls(ME), ["f/a1", "f/a2", "f/c1", "f/c2", "f/b1", "f/b2"])

    def test_by_artist_and_reverse(self):
        self.lyr.load(ME, ["f/c1", "f/c2", "f/b1", "f/b2", "f/a1", "f/a2"], cur=0)
        qm.do(self.ctx, {"player": ME, "what": "sort", "by": "artist"})
        self.assertEqual(self.lyr.urls(ME), ["f/c1", "f/c2", "f/a1", "f/a2", "f/b1", "f/b2"])
        qm.do(self.ctx, {"player": ME, "what": "sort", "by": "reverse"})
        self.assertEqual(self.lyr.urls(ME), ["f/c1", "f/c2", "f/b1", "f/b2", "f/a1", "f/a2"])

    def test_a_kept_album_holds_its_place(self):
        self.lyr.load(ME, ["f/c1", "f/a1", "f/a2", "f/b1", "f/b2", "f/c2"], cur=0)  # after Gamma: Alpha, Beta (kept), Gamma
        qm.do(self.ctx, {"player": ME, "what": "keep", "indexes": [3, 4], "on": True})
        qm.do(self.ctx, {"player": ME, "what": "sort", "by": "year"})
        # of the three albums after the song playing, Beta (kept) holds the middle place; the others sort around it by year
        self.assertEqual(self.lyr.urls(ME), ["f/c1", "f/c2", "f/b1", "f/b2", "f/a1", "f/a2"])

    def test_gather_puts_an_albums_songs_in_track_order(self):
        self.lyr.load(ME, ["f/c1", "f/a3", "f/b1", "f/a1", "f/b2", "f/a2"], cur=0)
        qm.do(self.ctx, {"player": ME, "what": "gather"})
        self.assertEqual(self.lyr.urls(ME), ["f/c1", "f/a1", "f/a2", "f/a3", "f/b1", "f/b2"])

    def test_nothing_to_do_says_so(self):
        r = qm.do(self.ctx, {"player": ME, "what": "gather"})
        self.assertTrue(r.get("same"))


class Duplicates(unittest.TestCase):
    def test_the_same_song_in_another_edition_goes(self):
        lyr = Lyrion()
        lyr.load(ME, ["f/b1", "f/a1", "f/d1", "f/c1", "f/b1"], cur=0)
        r = qm.do(ctx_for(lyr), {"player": ME, "what": "dedupe"})
        self.assertEqual(lyr.urls(ME), ["f/b1", "f/a1", "f/c1"])  # Boxer (Remastered) and the second Boxer
        self.assertEqual(r["n"], 2)

    def test_a_kept_duplicate_stays(self):
        lyr = Lyrion()
        ctx = ctx_for(lyr)
        lyr.load(ME, ["f/a1", "f/b1", "f/d1"], cur=0)
        qm.do(ctx, {"player": ME, "what": "keep", "indexes": [2], "on": True})
        qm.do(ctx, {"player": ME, "what": "dedupe"})
        self.assertEqual(lyr.urls(ME), ["f/a1", "f/b1", "f/d1"])

    def test_a_song_playing_counts(self):
        lyr = Lyrion()
        lyr.load(ME, ["f/b1", "f/d1"], cur=0)
        qm.do(ctx_for(lyr), {"player": ME, "what": "dedupe"})
        self.assertEqual(lyr.urls(ME), ["f/b1"])

    def test_drop_what_the_radio_added_not_what_was_kept(self):
        lyr = Lyrion()
        ctx = ctx_for(lyr, radio={"f/b1", "f/b2", "f/c1"})
        lyr.load(ME, ["f/a1", "f/b1", "f/b2", "f/c1", "f/c2"], cur=0)
        qm.do(ctx, {"player": ME, "what": "keep", "indexes": [3], "on": True})
        qm.do(ctx, {"player": ME, "what": "drop_radio"})
        self.assertEqual(lyr.urls(ME), ["f/a1", "f/c1", "f/c2"])


class Undo(unittest.TestCase):
    def test_a_cleared_queue_comes_back_at_the_song_and_place_it_was(self):
        lyr = Lyrion()
        lyr.load(ME, ["f/a1", "f/a2", "f/b1", "f/b2"], cur=2, mode="play", elapsed=97.0)
        ctx = ctx_for(lyr)
        r = qm.do(ctx, {"player": ME, "what": "clear"})
        self.assertEqual(lyr.urls(ME), [])
        qm.do(ctx, {"player": ME, "what": "undo", "id": r["undo"]})
        self.assertEqual(lyr.urls(ME), ["f/a1", "f/a2", "f/b1", "f/b2"])
        self.assertEqual((lyr.cur[ME], lyr.time[ME], lyr.mode[ME]), (2, 97.0, "play"))

    def test_a_paused_queue_comes_back_paused(self):
        lyr = Lyrion()
        lyr.load(ME, ["f/a1", "f/a2"], cur=1, mode="pause", elapsed=30.0)
        ctx = ctx_for(lyr)
        r = qm.do(ctx, {"player": ME, "what": "clear"})
        qm.do(ctx, {"player": ME, "what": "undo", "id": r["undo"]})
        self.assertEqual((lyr.cur[ME], lyr.mode[ME]), (1, "pause"))

    def test_a_sort_is_undone(self):
        lyr = Lyrion()
        lyr.load(ME, ["f/a1", "f/c1", "f/c2", "f/b1", "f/b2"], cur=0)
        ctx = ctx_for(lyr)
        r = qm.do(ctx, {"player": ME, "what": "sort", "by": "title"})
        self.assertNotEqual(lyr.urls(ME), ["f/a1", "f/c1", "f/c2", "f/b1", "f/b2"])
        qm.do(ctx, {"player": ME, "what": "undo", "id": r["undo"]})
        self.assertEqual(lyr.urls(ME), ["f/a1", "f/c1", "f/c2", "f/b1", "f/b2"])

    def test_listed_with_what_was_done_and_kept_to_eight(self):
        lyr = Lyrion()
        ctx = ctx_for(lyr)
        for i in range(10):
            lyr.load(ME, ["f/a1", "f/a2", "f/b1"], cur=0)
            qm.do(ctx, {"player": ME, "what": "remove", "indexes": [2]})
        s = qm.state(ctx, ME)["undo"]
        self.assertEqual(len(s), 8)
        self.assertEqual((s[0]["kind"], s[0]["n"]), ("remove", 1))

    def test_says_what_it_touched_by_name(self):
        lyr = Lyrion()
        ctx = ctx_for(lyr)
        lyr.load(ME, ["f/a1", "f/b1", "f/b2", "f/c1", "f/c2"], cur=0)
        r = qm.do(ctx, {"player": ME, "what": "move", "indexes": [1, 2, 4], "to": "end"})  # all of Second, one song of Third
        self.assertEqual(r["names"], ["Second", "Songs"])
        u = qm.state(ctx, ME)["undo"][0]
        self.assertEqual((u["kind"], u["names"]), ("move", ["Second", "Songs"]))
        r = qm.do(ctx, {"player": ME, "what": "remove", "indexes": [1]})
        self.assertEqual(r["names"], ["Lone"])

    def test_an_old_one_is_gone(self):
        lyr = Lyrion()
        ctx = ctx_for(lyr)
        lyr.load(ME, ["f/a1", "f/a2"], cur=0)
        r = qm.do(ctx, {"player": ME, "what": "remove", "indexes": [1]})
        r2 = qm.do(ctx, {"player": ME, "what": "undo", "id": "nope"})
        self.assertEqual(r2.get("error"), "gone")
        self.assertTrue(r["undo"])


class Better(unittest.TestCase):
    def test_a_streamed_album_with_a_copy_on_the_shelves_swaps(self):
        lyr = Lyrion()
        lyr.load(ME, ["f/b1", "s/x1", "s/x2", "f/c1"], cur=0)
        albums = [lib(1, "First", "Alpha", 1999, "local")]
        ctx = ctx_for(lyr, albums=albums)
        b = qm.state(ctx, ME)["blocks"]
        self.assertEqual(b[1]["better"]["id"], 1)
        qm.do(ctx, {"player": ME, "what": "swap", "indexes": [1, 2]})
        self.assertEqual(lyr.urls(ME), ["f/b1", "f/a1", "f/a2", "f/c1"])

    def test_an_older_version_of_an_album_swaps_to_the_best(self):
        lyr = Lyrion()
        lyr.load(ME, ["f/b1", "f/d1"], cur=0)
        albums = [lib(2, "Second", "Beta", 2010, "local", versions=[(4, "Greatest Hits", "MP3", 2015, "", "local", 0)])]
        ctx = ctx_for(lyr, albums=albums)
        self.assertEqual(qm.state(ctx, ME)["blocks"][0]["better"], None)

    def test_the_best_copy_already_queued_offers_nothing(self):
        lyr = Lyrion()
        lyr.load(ME, ["f/a1", "f/a2"], cur=0)
        ctx = ctx_for(lyr, albums=[lib(1, "First", "Alpha", 1999, "local")])
        self.assertIsNone(qm.state(ctx, ME)["blocks"][0]["better"])


class Rooms(unittest.TestCase):
    def test_copy_to_another_room(self):
        lyr = Lyrion()
        lyr.load(ME, ["f/a1", "f/a2", "f/b1"], cur=1, mode="play", elapsed=60)
        lyr.load(YOU, ["f/c1"], cur=0, mode="stop")
        qm.do(ctx_for(lyr), {"player": ME, "what": "copy_to", "to": YOU})
        self.assertEqual(lyr.urls(YOU), ["f/a1", "f/a2", "f/b1"])
        self.assertEqual((lyr.cur[YOU], lyr.time[YOU]), (1, 60.0))
        self.assertEqual(lyr.urls(ME), ["f/a1", "f/a2", "f/b1"])

    def test_swap_with_another_room(self):
        lyr = Lyrion()
        lyr.load(ME, ["f/a1", "f/a2"], cur=0, mode="play")
        lyr.load(YOU, ["f/c1", "f/c2", "f/b1"], cur=2, mode="stop")
        qm.do(ctx_for(lyr), {"player": ME, "what": "swap_with", "to": YOU})
        self.assertEqual((lyr.urls(ME), lyr.cur[ME]), (["f/c1", "f/c2", "f/b1"], 2))
        self.assertEqual(lyr.urls(YOU), ["f/a1", "f/a2"])
        self.assertEqual(lyr.mode[ME], "pause")  # it wasn't playing

    def test_not_to_itself(self):
        lyr = Lyrion()
        lyr.load(ME, ["f/a1"], cur=0)
        self.assertTrue(qm.do(ctx_for(lyr), {"player": ME, "what": "copy_to", "to": ME}).get("error"))


class Other(unittest.TestCase):
    def test_a_link_must_be_a_web_address(self):
        lyr = Lyrion()
        lyr.load(ME, ["f/a1"], cur=0)
        ctx = ctx_for(lyr)
        self.assertTrue(qm.do(ctx, {"player": ME, "what": "add_url", "url": "file:///etc/passwd"}).get("error"))
        self.assertTrue(qm.do(ctx, {"player": ME, "what": "add_url", "url": "javascript:alert(1)"}).get("error"))

    def test_songs_to_a_playlist_by_their_addresses(self):
        lyr = Lyrion()
        lyr.load(ME, ["f/a1", "f/a2", "f/b1"], cur=0)
        r = qm.do(ctx_for(lyr), {"player": ME, "what": "to_playlist", "indexes": [1, 2], "name": "Mix"})
        self.assertEqual(r["n"], 2)

    def test_kept_songs_are_forgotten_once_gone_from_the_queue(self):
        lyr = Lyrion()
        ctx = ctx_for(lyr)
        lyr.load(ME, ["f/a1", "f/a2", "f/b1"], cur=0)
        qm.do(ctx, {"player": ME, "what": "keep", "indexes": [2], "on": True})
        qm.do(ctx, {"player": ME, "what": "remove", "indexes": [2]})
        qm.do(ctx, {"player": ME, "what": "keep", "indexes": [1], "on": True})
        self.assertEqual(ctx.kv[qm.KEEPS][ME], ["f/a2"])


if __name__ == "__main__":
    unittest.main()
