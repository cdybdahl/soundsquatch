"""Podcasts from Music Assistant: a show's episodes newest first (its feed order isn't), where you stopped in seconds,
a heard one marked, its description as plain text."""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import backend_ma


class Fake:
    def call(self, command, **args):
        if command == "music/podcasts/get":
            return {"item_id": "1", "provider": "library", "name": "Show", "publisher": "NPR", "metadata": {"description": "<p>About &amp; more</p>"}}
        if command == "music/podcasts/podcast_episodes":
            return [{"uri": "x://ep/old", "name": "Old", "position": 1, "duration": 600, "metadata": {"release_date": "2026-11-01T05:00:00+00:00"}},
                    {"uri": "x://ep/new", "name": "New", "position": 3, "duration": 1200, "resume_position_ms": 300500, "metadata": {"release_date": "2026-12-04T05:00:00+00:00", "description": "<b>Hi</b>"}},
                    {"uri": "x://ep/mid", "name": "Mid", "position": 2, "duration": 900, "fully_played": True, "metadata": {"release_date": "2026-11-20T05:00:00+00:00"}}]
        raise AssertionError(command)


class Spoken(unittest.TestCase):
    def test_podcast(self):
        was = backend_ma.client
        backend_ma.client = lambda: Fake()
        try:
            p = backend_ma.podcast("1")
        finally:
            backend_ma.client = was
        self.assertEqual(p["about"], "About & more")
        self.assertEqual([e["name"] for e in p["episodes"]], ["New", "Mid", "Old"])
        new, mid = p["episodes"][0], p["episodes"][1]
        self.assertEqual((new["date"], new["position"], new["done"], new["about"], new["show"]), ("2026-12-04", 300, False, "Hi", "Show"))
        self.assertTrue(mid["done"])


if __name__ == "__main__":
    unittest.main()
