"""Credits from tags: the record's own artist is listed when a song names others besides them (a leader filed under
their name, the songs by their trio), and left out when they are the songs' only artist. Fred Hersch, the album artist
of Sunday at the Village Vanguard, was missing from Now Playing's credits, which head with the song's artist (Fred
Hersch Trio), so he could be reached from nowhere there (2026-12-27).

Run: python3 tests/test_tag_leader.py (check.py runs it too)."""
import os
import sys
import tempfile
import unittest

os.environ["SOUNDSQUATCH_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402

TRIO = {"albumartist": "Fred Hersch", "albumartist_ids": "7",
        "trackartist": "Fred Hersch Trio, Fred Hersch, John Hébert, Eric McPherson", "trackartist_ids": "8,7,9,10"}
SOLO = {"artist": "Big Thief", "artist_ids": "3"}


def run(rows, artist):
    real_rpc, real_row = ss.rpc, ss.album_row
    ss.rpc = lambda *a, **k: {"titles_loop": [dict(r, tracknum=i + 1, title=f"T{i}") for i, r in enumerate(rows)]}
    ss.album_row = lambda i: [i, "Album", artist]
    try:
        return {role: [p["name"] for p in people] for role, people in ss.tag_credits(1)["roles"]}
    finally:
        ss.rpc, ss.album_row = real_rpc, real_row


class TagLeader(unittest.TestCase):
    def test_leader_listed_first(self):
        got = run([TRIO, TRIO], "Fred Hersch")
        self.assertEqual(list(got)[0], "albumartist")
        self.assertEqual(got["albumartist"], ["Fred Hersch"])
        self.assertEqual(got["trackartist"], ["Fred Hersch Trio", "John Hébert", "Eric McPherson"])

    def test_leader_not_among_the_songs_artists(self):
        got = run([{"albumartist": "Fred Hersch", "albumartist_ids": "7", "trackartist": "Fred Hersch Trio", "trackartist_ids": "8"}], "Fred Hersch")
        self.assertEqual(got["albumartist"], ["Fred Hersch"])

    def test_sole_artist_left_out(self):
        self.assertEqual(run([SOLO, SOLO], "Big Thief"), {})

    def test_various_artists_never_a_leader(self):
        got = run([{"albumartist": "Various Artists", "albumartist_ids": "2", "trackartist": "Nina Simone", "trackartist_ids": "5"}], "Various Artists")
        self.assertNotIn("albumartist", got)
        self.assertNotIn("albumartist", run([{"albumartist": "Various", "albumartist_ids": "2", "trackartist": "The Byrds", "trackartist_ids": "5"}], "Various"))


if __name__ == "__main__":
    unittest.main()
