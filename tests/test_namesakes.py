"""Squatchmix never plays a namesake's songs: an artist new to the house is looked up on the streaming service by name,
and where several share it (Hammock, Idaho, Spokane) the first was taken, maybe another band's. Now: with several of
the name and none of their records here, none of their songs; one of the name, or the house's own, as before. And an artist's plays in the log are theirs alone: Ida's favourite songs
were counted with Idaho's plays (a search for "%Ida%").

Run: python3 tests/test_namesakes.py (check.py runs it too)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import lms_qobuz as q  # noqa: E402


class Namesakes(unittest.TestCase):
    def setUp(self):
        self.rpc, self.top, self.shelved = q.rpc, q.top_songs, q.shelved
        q.top_songs = lambda name, player, n=3: [{"title": "a song", "url": "qobuz://1"}]

    def tearDown(self):
        q.rpc, q.top_songs, q.shelved = self.rpc, self.top, self.shelved

    def artists(self, *names):
        q.rpc = lambda player, *cmd, **kw: {"loop_loop": [{"name": n} for n in names]}

    def test_several_of_the_name_new_to_the_house_none(self):
        self.artists("Hammock", "Hammock", "Hammock & Friends")
        q.shelved = lambda name: set()
        self.assertEqual(q.top_songs_sure("Hammock", "p"), [])

    def test_one_of_the_name(self):
        self.artists("Hammock", "Hammock & Friends")
        q.shelved = lambda name: set()
        self.assertTrue(q.top_songs_sure("Hammock", "p"))

    def test_the_house_knows_which(self):  # its records say whose (artist_page's whose)
        self.artists("Low", "Low")
        q.shelved = lambda name: {"Things We Lost in the Fire"}
        self.assertTrue(q.top_songs_sure("Low", "p"))


class IdaIdaho(unittest.TestCase):
    def test_plays_are_theirs_alone(self):
        import sqlite3
        import tempfile
        os.environ.setdefault("SOUNDSQUATCH_DATA", tempfile.mkdtemp())
        import soundsquatch as ss
        path = os.path.join(tempfile.mkdtemp(), "log.db")
        c = sqlite3.connect(path)
        c.execute("create table plays (player, started, played, title, artist, album, outcome)")
        c.executemany("insert into plays values ('p', 0, 200, ?, ?, '', 'finished')",
                      [("Shrug", "Ida"), ("Ida's Song", "Ida & Low"), ("To Be the One", "Idaho"), ("Gulf", "Florida Ida")])
        c.commit()
        c.close()
        ss.LOG_DB = path
        self.assertEqual(sorted(t for t, _ in ss.plays_by("Ida")), ["Ida's Song", "Shrug"])
        self.assertEqual([t for t, _ in ss.plays_by("Idaho")], ["To Be the One"])


if __name__ == "__main__":
    unittest.main()
