"""Repeat plays (2026-12-23): a record captured before, played again, keeps its new takes beside the library's (in the
takes folder, outside the library) until the house chooses; the choice puts one in the library and sets the others
aside in music-removed. Nothing is deleted."""
import os, sys, tempfile, unittest
os.environ["SOUNDSQUATCH_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402

ss.setup()


class Takes(unittest.TestCase):
    def setUp(self):
        root = tempfile.mkdtemp()
        self.lib = os.path.join(root, "music", "From vinyl", "Tortoise - Millions Now Living Will Never Die")
        os.makedirs(self.lib)
        ss.CAPTURE_DIR = os.path.join(root, "music", "From vinyl")
        os.environ["REMOVED_DIR"] = ss.REMOVED_DIR = os.path.join(root, "music-removed")  # as the house sets it: looked up again on every capture_dir()
        held = os.path.join(ss.takes_dir(), "Tortoise - Millions Now Living Will Never Die")
        os.makedirs(held)
        for n in ("B1 Glass Museum.flac", "B2 A Survey.flac"):
            open(os.path.join(self.lib, n), "w").write("old")
        self.held = []
        for n in ("B1 Glass Museum (take 2026-12-23 20.00).flac", "B2 A Survey (take 2026-12-23 20.00).flac"):
            p = os.path.join(held, n); open(p, "w").write("new"); self.held.append(p)
        ss.kv_set("tt_takes", [{"rec": 7, "artist": "Tortoise", "album": "Millions Now Living Will Never Die", "side": "B", "pos": p.split("/")[-1][:2],
                                "title": "x", "path": p, "at": 500, "day": "2026-12-23", "setup": "Ortofon 2M Blue"} for p in self.held])
        ss.rpc = lambda *a, **k: {}

    def test_takes_wait_outside_the_library(self):
        self.assertFalse(ss.takes_dir().startswith(os.path.dirname(ss.CAPTURE_DIR) + os.sep))
        self.assertTrue(ss.takes_dir().endswith("music-takes"))

    def test_keeping_the_new_play_swaps_it_in(self):
        self.assertEqual(ss.takes_choose({"rec": 7, "side": "B", "keep": "500"})["into_library"], 2)
        self.assertEqual(open(os.path.join(self.lib, "B1 Glass Museum.flac")).read(), "new")
        aside = os.path.join(ss.REMOVED_DIR, "turntable other takes", "Tortoise - Millions Now Living Will Never Die")
        self.assertEqual(len(os.listdir(aside)), 2)  # the old ones, kept
        self.assertEqual(ss.kv_get("tt_takes"), [])

    def test_keeping_the_library_s_sets_the_new_aside(self):
        ss.takes_choose({"rec": 7, "side": "B", "keep": "library"})
        self.assertEqual(open(os.path.join(self.lib, "B1 Glass Museum.flac")).read(), "old")
        self.assertFalse(any(os.path.exists(p) for p in self.held))
        self.assertEqual(len(os.listdir(os.path.join(ss.REMOVED_DIR, "turntable other takes", "Tortoise - Millions Now Living Will Never Die"))), 2)


if __name__ == "__main__":
    unittest.main()
