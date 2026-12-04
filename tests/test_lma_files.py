"""A Live Music Archive show plays from one format of its files, every song once, in order: a show with both 16- and
24-bit FLAC played each song twice; one with no FLAC plays its MP3s."""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss


def files(fake):
    was = ss.get_json
    ss.get_json, ss.lma_files_cache = (lambda url, timeout=15: {"files": fake}), {}
    try:
        return ss.lma_files("show1")
    finally:
        ss.get_json = was


class LmaFiles(unittest.TestCase):
    def test_one_format(self):
        fake = [{"name": f"t0{i}.flac", "format": "Flac", "source": "original", "title": f"Song {i}", "track": str(i)} for i in (2, 1, 3)]
        fake += [{"name": f"t0{i}-24.flac", "format": "24bit Flac", "source": "original", "title": f"Song {i}", "track": str(i)} for i in (1, 2)]
        fake += [{"name": f"t0{i}.mp3", "format": "VBR MP3", "source": "derivative", "title": f"Song {i}", "track": str(i)} for i in (1, 2, 3)]
        got = files(fake)
        self.assertEqual([g["title"] for g in got], ["Song 1", "Song 2", "Song 3"])
        self.assertTrue(all(g["url"].endswith(".flac") and "-24" not in g["url"] for g in got))

    def test_mp3_when_no_flac(self):
        fake = [{"name": "a.shn", "format": "Shorten", "source": "original"}, {"name": "a.mp3", "format": "VBR MP3", "source": "derivative", "title": "Same"},
                {"name": "b.mp3", "format": "VBR MP3", "source": "derivative", "title": "Same"}]
        self.assertEqual(len(files(fake)), 2)  # two files with one title are still two songs


if __name__ == "__main__":
    unittest.main()
