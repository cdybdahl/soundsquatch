"""Needs fixing: the library's own data put right (the house's rule: fix the data, not the logic). What the page offers
is read from the titles as they are; an album's edit moves what the house keeps under its name.

Run: python3 tests/test_fixes.py (check.py runs it too)."""
import os
import sys
import tempfile
import unittest

os.environ.setdefault("SOUNDSQUATCH_DATA", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402

ss.setup()


class TitleYear(unittest.TestCase):
    def test_dates_titles_state(self):  # the house's undated live tapes, 2026-12-15
        self.assertEqual(ss.title_year("1998-10-10 Schubas Tavern, Chicago, IL"), 1998)
        self.assertEqual(ss.title_year("05/10/97"), 1997)
        self.assertEqual(ss.title_year("Winter Residency Night 1-2/15/08"), 2008)
        self.assertEqual(ss.title_year("Unknown Album (5/7/2007 12:27:36 PM)"), 2007)
        self.assertEqual(ss.title_year("02/23/2005"), 2005)

    def test_no_date_no_year(self):
        self.assertEqual(ss.title_year("Emergency & I"), 0)
        self.assertEqual(ss.title_year("Symphony No. 5"), 0)


class DiscMark(unittest.TestCase):
    def check(self, title, base, n):
        m = ss.DISC_MARK.search(title)
        self.assertTrue(m, title)
        self.assertEqual((title[:m.start()].strip(" -,:(["), int(m.group(1))), (base, n))

    def test_the_houses_disc_titles(self):
        self.check("The Wall - Disc 2", "The Wall", 2)
        self.check("The Beatles [White Album] CD2", "The Beatles [White Album]", 2)
        self.check("Symphony No. 5 (disc 2)", "Symphony No. 5", 2)
        self.check("Secret World Live  (CD 2)", "Secret World Live", 2)
        self.check("And Their Refinement of the Decline [CD2]", "And Their Refinement of the Decline", 2)
        self.check("The Columbia Years (1962-1968) Disk 3", "The Columbia Years (1962-1968)", 3)

    def test_not_a_disc(self):
        for t in ("CD:DISCO!", "Discovery", "Music in twelve parts", "Disco 2000"):
            self.assertIsNone(ss.DISC_MARK.search(t), t)


class Pick(unittest.TestCase):
    def test_a_few_votes_dont_outweigh_many(self):  # Let It Be came out a blues record, 2026-12-15
        import genres
        lib = [["rock", 19], ["pop rock", 6], ["pop", 4], ["blues rock", 2], ["beat music", 1], ["blues", 1]]
        self.assertEqual(genres.pick(lib)[0], "Rock")

    def test_a_stray_vote_isnt_a_second_genre(self):  # Duran Duran's Astronaut was post-rock, 2026-12-15
        import genres
        tags = [["pop", 3], ["electronic", 2], ["new wave", 2], ["pop rock", 2], ["rock", 2], ["alternative", 1], ["post-rock", 1], ["synth-pop", 1]]
        self.assertNotIn("Post-Rock", genres.pick(tags))

    def test_the_particular_with_support_still_leads(self):
        import genres
        self.assertEqual(genres.pick([["rock", 10], ["post-rock", 6]])[0], "Post-Rock")


class Overlay(unittest.TestCase):
    def test_streamed_spelling_shown_as_the_houses(self):  # Qobuz's "rex" beside the house's "Rex", 2026-12-15
        ss.load_library = lambda force=False: None
        self.assertTrue(ss.name_overlay({"name": "rex", "as": "Rex"}).get("ok"))
        albums = [[1, "Waltz", "rex", 1997], [2, "C", "Rex", 1996]]
        artists = {"rex": {"name": "rex"}}
        ss.name_overlays(albums, artists)
        self.assertEqual([a[2] for a in albums], ["Rex", "Rex"])
        self.assertEqual(artists["rex"]["name"], "Rex")
        self.assertEqual(ss.copies("rex", "Waltz"), ss.copies("Rex", "Waltz"))  # what's kept under the album stays found

    def test_a_reissues_streamed_year_shown_as_the_records(self):  # Karate's Some Boots: Qobuz's 2021 reissue, the files' 2002
        ss.load_library = lambda force=False: None
        k = ss.copies("Karate", "Some Boots") + "|qobuz"
        self.assertTrue(ss.year_overlay({"keys": [k], "year": 2002}).get("ok"))
        albums = [[1, "Some Boots", "Karate", 2021, "", 0, "", 0, [], "qobuz"], [2, "Some Boots", "Karate", 2002, "", 0, "", 0, [], "local"]]
        ss.name_overlays(albums, {})
        self.assertEqual([a[3] for a in albums], [2002, 2002])
        ss.year_overlay({"undo": k})

    def test_only_a_spelling(self):
        self.assertIn("error", ss.name_overlay({"name": "Low", "as": "Ida"}))

    def test_put_back(self):
        ss.load_library = lambda force=False: None
        ss.name_overlay({"name": "HELLOWEEN", "as": "Helloween"})
        ss.name_overlay({"undo": "HELLOWEEN"})
        self.assertNotIn("HELLOWEEN", ss.kv_get("name-overlays", {}))


class AlbumMoves(unittest.TestCase):
    def test_what_is_kept_follows_the_album(self):
        old, new = ss.copies("Pink Floyd", "The Wall - Disc 2"), ss.copies("Pink Floyd", "The Wall")
        self.assertNotEqual(old, new)
        with ss.db_lock, ss.db() as c:
            c.execute("insert or replace into album_genres values (?,?,?,?)", (old, '["Art Rock & Prog"]', "album", 0))
            c.execute("insert or replace into marks values (?,?,?,?,?,?)", ("album", old, 1, 5, "", 0))
            c.execute("insert or replace into marks values (?,?,?,?,?,?)", ("track", old + "|comfortably numb", 1, 0, "", 0))
        ss.album_moves(old, new)
        with ss.db() as c:
            self.assertEqual(c.execute("select genres from album_genres where k = ?", (new,)).fetchone(), ('["Art Rock & Prog"]',))
            self.assertEqual(c.execute("select heart from marks where kind = 'album' and k = ?", (new,)).fetchone(), (1,))
            self.assertEqual(c.execute("select heart from marks where kind = 'track' and k = ?", (new + "|comfortably numb",)).fetchone(), (1,))
            self.assertIsNone(c.execute("select 1 from marks where k = ?", (old,)).fetchone())


if __name__ == "__main__":
    unittest.main()
