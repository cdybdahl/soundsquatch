"""Squatchmix by the album (soundsquatch.ap_album_fill): a whole record at a time, the first pick whose record can be found
and wasn't heard or added lately; never a live record or a best-of; the library's by its id, a service's by its release.
Chad, 2026-12-21.

Run: python3 tests/test_ap_albums.py (check.py runs it too)."""
import os
import re
import time
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
src = open(os.path.join(HERE, "soundsquatch.py")).read()
BLOCK = re.search(r"^AP_ALBUM_REST = .*?(?=^def ap_add_album)", src, re.S | re.M).group(0)


def copies(a, b):
    return (a.lower() + "|" + b.lower())


def fill(picks, plays=(), added=(), pages=None, queue=()):
    kv, calls, added_albums = {"autoplay_albums": {"P": [list(x) for x in added]}}, [], []

    class Svc:
        def play_release(self, term, i, track, how, player, qid=None):
            calls.append(("service", term, i, how))
    ns = {"re": re, "time": time, "copies": copies, "kv_get": lambda k, d=None: kv.get(k, d), "kv_set": kv.__setitem__,
          "ap_choose": lambda *a, **k: ([], picks), "ap_plays": lambda days: [{"artist": a, "album": b} for a, b in plays],
          "away_album": lambda who, alb, p: (pages or {}).get(alb, {"error": "not on Qobuz"}), "svc": lambda: Svc(),
          "rpc": lambda p, *c: calls.append(("lyrion",) + c)}
    exec(BLOCK, ns)
    ns["ap_add_album"] = lambda p, add, s: (add(), added_albums.append(s["album"]), True)[2]
    got = ns["ap_album_fill"]("P", ["Mogwai"], list(queue), [])
    return got, added_albums, calls, kv["autoplay_albums"]["P"]


def pick(artist, album, album_id=None):
    return {"artist": artist, "album": album, "album_id": album_id, "why": "New to you: like Mogwai", "outside": not album_id}


class AlbumFill(unittest.TestCase):
    def test_a_library_record_goes_in_whole_by_its_id(self):
        ok, albums, calls, kept = fill([pick("Slint", "Spiderland", 70)])
        self.assertTrue(ok)
        self.assertEqual(calls, [("lyrion", "playlistcontrol", "cmd:add", "album_id:70")])
        self.assertEqual(kept[-1][1], "slint|spiderland")

    def test_a_service_record_by_its_release(self):
        ok, albums, calls, _ = fill([pick("Unwound", "Leaves Turn Inside You")], pages={"Leaves Turn Inside You": {"term": "unwound", "i": 2}})
        self.assertTrue(ok)
        self.assertEqual(calls, [("service", "unwound", 2, "add")])

    def test_live_records_and_best_ofs_are_passed_over(self):
        ok, albums, _, _ = fill([pick("Mogwai", "Special Moves (Live)", 1), pick("Slint", "The Best of Slint", 2), pick("Tortoise", "TNT", 3)])
        self.assertEqual(albums, ["TNT"])

    def test_heard_lately_queued_or_added_lately_are_passed_over(self):
        ok, albums, _, _ = fill([pick("Slint", "Spiderland", 70), pick("Slint", "Tweez", 72), pick("Tortoise", "TNT", 3), pick("Low", "Things We Lost in the Fire", 4)],
                                plays=[("Slint", "Spiderland")], added=[(time.time() - 3600, "slint|tweez")], queue=[{"artist": "Tortoise", "album": "TNT"}])
        self.assertEqual(albums, ["Things We Lost in the Fire"])

    def test_one_not_found_anywhere_is_passed_over(self):
        ok, albums, _, _ = fill([pick("Nobody", "Nothing"), pick("Low", "Secret Name", 9)])
        self.assertEqual(albums, ["Secret Name"])

    def test_nothing_fit_says_so(self):
        ok, albums, _, _ = fill([pick("Mogwai", "Live at All Tomorrow's Parties", 5)])
        self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main()
