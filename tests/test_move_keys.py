"""The one-time move of stored keys to match.py's (move_keys): what was kept under an accented album's old key (its
genres, credits, review, place on the Gone list, heart and stars) and an accented song's (heart and stars) is found
under the new key afterwards; a plain-ASCII album's rows are left exactly as they were; where the new key already
holds something it stays; the Gone list's watch is left with no orphan to call gone; and it happens once.

Run: python3 tests/test_fold_keys.py (check.py runs it too)."""
import json
import os
import sys
import tempfile
import unittest

os.environ["SOUNDSQUATCH_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402

ss.setup()

ROWS = lambda c, t: dict(c.execute(f"select k, 1 from {t}").fetchall())


class FoldKeys(unittest.TestCase):
    def setUp(self):
        with ss.db_lock, ss.db() as c:
            for t in ("album_genres", "credits", "albums", "shelf_seen", "marks", "tracks", "kv"):
                c.execute(f"delete from {t}")
        # an accented album, its accented copy, a Japanese one, a plain one
        ss.library["albums"] = [[1, "Ágætis Byrjun", "Sigur Rós", 1999, "", 0, 0, 0, 0, "local", [[1, "Ágætis Byrjun"], [7, "Agaetis byrjun"]]],
                                [2, "千のナイフ", "坂本龍一", 1978, "", 0, 0, 0, 0, "local", []],
                                [3, "Wish You Were Here", "Pink Floyd", 1975, "", 0, 0, 0, 0, "local", []]]
        self.old_sigur, self.new_sigur = ss.old_copies("Sigur Rós", "Ágætis Byrjun"), ss.copies("Sigur Rós", "Ágætis Byrjun")
        self.old_jp, self.new_jp = ss.old_copies("坂本龍一", "千のナイフ"), ss.copies("坂本龍一", "千のナイフ")
        self.plain = ss.copies("Pink Floyd", "Wish You Were Here")
        song_old = self.old_sigur + "|" + ss.old_track_word("Hoppípolla")
        self.song_new = self.new_sigur + "|" + ss.track_word("Hoppípolla")
        with ss.db_lock, ss.db() as c:
            for k in (self.old_sigur, self.old_jp, self.plain):
                c.execute("insert into album_genres values (?,?,?,?)", (k, json.dumps(["Post-rock" if k != self.old_jp else "Electronic"]), "album", 1))
                c.execute("insert into credits values (?,?,?)", (k, json.dumps({"release": "r-" + k}), 1))
                c.execute("insert into marks values (?,?,?,?,?,?)", ("album", k, 1, 100, "[]", 1))
            c.execute("insert into marks values (?,?,?,?,?,?)", ("track", song_old, 1, 80, "[]", 1))
            c.execute("insert into tracks values (?,?,?)", (1, "s", json.dumps([{"title": "Hoppípolla", "artist": "Sigur Rós", "album": "Ágætis Byrjun"}])))

    def test_moved_once(self):
        self.assertEqual(self.old_jp, "|")  # what the old key made of a Japanese album: nothing
        self.assertGreater(ss.move_keys(), 0)
        with ss.db() as c:
            for t in ("album_genres", "credits"):
                rows = ROWS(c, t)
                self.assertIn(self.new_sigur, rows, t)
                self.assertNotIn(self.old_sigur, rows, t)
                self.assertIn(self.new_jp, rows, t)
                self.assertIn(self.plain, rows, t)  # plain ASCII: as it was
            marks = dict(((k, kind), r) for kind, k, r in c.execute("select kind, k, rating from marks"))
            self.assertEqual(marks.get((self.new_sigur, "album")), 100)
            self.assertEqual(marks.get((self.song_new, "track")), 80)
            self.assertEqual(marks.get((self.plain, "album")), 100)
            self.assertEqual(json.loads(c.execute("select genres from album_genres where k = ?", (self.new_jp,)).fetchone()[0]), ["Electronic"])
        self.assertEqual(ss.move_keys(), 0)  # once

    def test_new_key_already_filled_stays(self):
        with ss.db_lock, ss.db() as c:
            c.execute("insert into album_genres values (?,?,?,?)", (self.new_sigur, json.dumps(["Ambient"]), "edited", 2))
        ss.move_keys()
        with ss.db() as c:
            self.assertEqual(json.loads(c.execute("select genres from album_genres where k = ?", (self.new_sigur,)).fetchone()[0]), ["Ambient"])

    def test_gone_list_has_no_orphan(self):
        # the shelves read just before the move: a streamed album's row under both keys; the old one would turn up "gone"
        with ss.db_lock, ss.db() as c:
            for k in (self.old_sigur, self.new_sigur):
                c.execute("insert into shelf_seen (k, artist, title, year, art, source, last, gone) values (?,?,?,?,?,?,?,0)", (k, "Sigur Rós", "Ágætis Byrjun", 1999, "", "qobuz", 1))
        ss.move_keys()
        with ss.db() as c:
            self.assertEqual(sorted(k for (k,) in c.execute("select k from shelf_seen")), [self.new_sigur])

    def test_waits_for_the_shelves(self):
        ss.library["albums"] = []
        self.assertEqual(ss.move_keys(), 0)
        self.assertFalse(ss.kv_get("keys-folded"))


if __name__ == "__main__":
    unittest.main()
