"""The squatch's finds: an album added from something Soundsquatch showed (Discover, an artist's page, the listening
log…) is noted with when and where; one added from a search, Lyrion's menus or a repair isn't; the first find stands;
the list comes newest first, and a backup carries it.

Run: python3 tests/test_found.py (check.py runs it too)."""
import os
import sys
import tempfile
import unittest

os.environ["SOUNDSQUATCH_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402

ss.setup()


class Found(unittest.TestCase):
    def setUp(self):
        with ss.db_lock, ss.db() as c:
            c.execute("delete from found")

    def test_noted_only_from_the_squatch(self):
        ss.note_found("Fridge", "Happiness (Anniversary Edition)", {"via": "discover", "place": "Sounds like what you've been playing"})
        ss.note_found("Jim O'Rourke", "Eureka", {"via": "artist", "place": "Jim O'Rourke"})
        ss.note_found("Mogwai", "Young Team", {})  # a search
        ss.note_found("Mogwai", "Come On Die Young", {"via": "search"})
        ss.note_found("Mogwai", "Rave Tapes", {"via": "lms"})
        ss.note_found("Low", "", {"via": "discover"})
        got = ss.found_list()["found"]
        self.assertEqual(sorted(r[2] for r in got), ["Eureka", "Happiness (Anniversary Edition)"])
        fridge = next(r for r in got if r[1] == "Fridge")
        self.assertEqual(fridge[0], ss.copies("Fridge", "Happiness (Anniversary Edition)"))  # the key the app finds it by
        self.assertEqual((fridge[4], fridge[5]), ("discover", "Sounds like what you've been playing"))

    def test_first_find_stands_and_newest_first(self):
        ss.note_found("Fridge", "Happiness", {"via": "discover", "place": "Lately"})
        with ss.db_lock, ss.db() as c:
            c.execute("update found set at = 1")
        ss.note_found("Fridge", "Happiness (Anniversary Edition)", {"via": "log"})  # the same record by its key: not again
        ss.note_found("Loren Connors", "Are You Going to Stop... In Bern?", {"via": "log"})
        got = ss.found_list()["found"]
        self.assertEqual([r[1] for r in got], ["Loren Connors", "Fridge"])
        self.assertEqual(got[1][4:], ["discover", "Lately"])

    def test_backup_carries_them(self):
        ss.note_found("Fridge", "Happiness", {"via": "discover"})
        dump = ss.export()
        self.assertTrue(any(r[2] == "Happiness" for r in dump["found"]))


if __name__ == "__main__":
    unittest.main()
