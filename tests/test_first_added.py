"""A second copy of an album already on the shelves (the FLAC of Tortoise's first record bought beside the old 128k MP3,
2026-12-11) is added today, not on the old copy's date: both were remembered by one name and source, so the new copy
took the MP3's 2019 date and was buried in Recently added. A service's re-import still keeps the earliest date. And
when the old copy is then removed (2026-12-14), the new one keeps its own date: alone under the name again, it took the
MP3's date a second time.

Run: python3 tests/test_first_added.py (check.py runs it too)."""
import os
import sys
import tempfile
import unittest

os.environ["SOUNDSQUATCH_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402

OLD, NEW = 1552256241, 1796924000


def remembering(firsts):
    def first_added(k, ts):  # as load_library's: the earliest date ever seen under a key
        if ts and (not firsts.get(k) or ts < firsts[k]):
            firsts[k] = ts
        return firsts.get(k, ts)
    return first_added


class FirstAdded(unittest.TestCase):
    def test_new_copy_beside_an_old_one_is_new(self):
        firsts = {ss.copies("Tortoise", "Tortoise") + "|local": OLD}  # what was remembered for the MP3
        got = ss.first_dates("Tortoise", [(4813, "Tortoise", "CD", "local"), (2426, "Tortoise", "MP3 128", "local")],
                             {"4813": NEW, "2426": OLD}, remembering(firsts))
        self.assertEqual(got, {2426: OLD, 4813: NEW})

    def test_reimport_keeps_the_earliest(self):
        k = ss.copies("Tortoise", "Touch") + "|qobuz"
        got = ss.first_dates("Tortoise", [(4536, "Touch", "24/44.1", "qobuz")], {"4536": NEW}, remembering({k: OLD}))
        self.assertEqual(got, {4536: OLD})

    def test_two_copies_stay_apart_after_another_build(self):
        firsts = {}
        rows = [(4813, "Tortoise", "CD", "local"), (2426, "Tortoise", "MP3 128", "local")]
        for _ in range(2):
            got = ss.first_dates("Tortoise", rows, {"4813": NEW, "2426": OLD}, remembering(firsts))
        self.assertEqual(got, {2426: OLD, 4813: NEW})

    def test_new_copy_keeps_its_date_once_the_old_one_is_removed(self):
        firsts = {}
        both = [(4813, "Tortoise", "CD", "local"), (2426, "Tortoise", "MP3 128", "local")]
        ss.first_dates("Tortoise", both, {"4813": NEW, "2426": OLD}, remembering(firsts))
        got = ss.first_dates("Tortoise", both[:1], {"4813": NEW}, remembering(firsts))  # the MP3 removed
        self.assertEqual(got, {4813: NEW})

    def test_house_dates_from_before(self):  # as the house had them: the MP3's under the name, the CD's under its quality
        firsts = {ss.copies("Tortoise", "Tortoise") + "|local": OLD, ss.copies("Tortoise", "Tortoise") + "|local|CD": NEW}
        got = ss.first_dates("Tortoise", [(4813, "Tortoise", "CD", "local")], {"4813": NEW + 500}, remembering(firsts))
        self.assertEqual(got, {4813: NEW})


if __name__ == "__main__":
    unittest.main()
