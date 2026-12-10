"""Whose album is it: album_people must put each album on artists' pages exactly as Lyrion does (and so Material):
Slim/Menu/BrowseLibrary/Releases.pm in Lyrion 9.1. Nothing more, nothing less.

Lyrion's rule, as its roles come in each song's credits:
  - an album is its album artists' own (ALBUMARTIST), each as Lyrion lists them: one tag naming several as one
    ("A & B") is one artist of that name;
  - with no album artist tagged, it is the own of every artist credited as its songs' artist (ARTIST), however few
    songs they are on;
  - anyone credited only as a track artist (TRACKARTIST: a song's artist on an album with an album artist) or as the
    band appears on it (Lyrion's Appearances);
  - an artist Lyrion doesn't credit on it (only named within a joined credit) is not on it at all.

Regressions this guards against: 0.15.0 (7d6c3d7) and 0.15.1 (2f6ed17, d4f81c7, a07eb33) each had a rule of their own
(half the songs, names taken apart); a tester found duet albums wrong after a rescan.

Run: python3 tests/test_album_people.py (check.py runs it too, and install.sh stops if it fails)."""
import os
import sys
import tempfile
import unittest

os.environ.setdefault("SOUNDSQUATCH_DATA", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402

PEOPLE = {"1": "Alpha", "2": "Beta", "3": "Alpha & Beta", "6": "Gamma"}


def songs(n, albumartist=(), artist=(), trackartist=(), band=()):
    """n songs of album 10, credited by role as Lyrion's titles list has them (tags:S)."""
    return [{"album_id": 10, "albumartist_ids": ",".join(albumartist), "artist_ids": ",".join(artist),
             "trackartist_ids": ",".join(trackartist), "band_ids": ",".join(band)} for _ in range(n)]


class AlbumPeople(unittest.TestCase):
    def check(self, shelf_artist, tracks, own, appears_on):
        real = ss.rpc
        self.addCleanup(setattr, ss, "rpc", real)  # put back: other tests use the real one
        ss.rpc = lambda player, *cmd, **kw: {"artists_loop": [{"id": int(i), "artist": n} for i, n in PEOPLE.items()]}
        joint, appears = ss.album_people([[10, "The Record", shelf_artist]], tracks)
        self.assertEqual(sorted(joint.get(10, [])), sorted(own), "whose own album it is besides the shelves' artist")
        self.assertEqual(sorted(w for w, ids in appears.items() if 10 in ids), sorted(ss.key(w) for w in appears_on), "who appears on it")

    # album artists tagged as separate values (a multi-valued tag, or split by Lyrion's split characters)
    def test_two_album_artists(self):
        self.check("Alpha", songs(10, albumartist=("1", "2"), trackartist=("1", "2")), own=["Beta"], appears_on=[])

    # the report: one album artist tag naming both. Lyrion's album artist is "Alpha & Beta"; Alpha and Beta, credited
    # as its songs' track artists, are under Appearances
    def test_joined_album_artist_with_separate_track_artists(self):
        self.check("Alpha & Beta", songs(10, albumartist=("3",), trackartist=("1", "2")), own=[], appears_on=["Alpha", "Beta"])

    # only the joined name credited anywhere: Lyrion puts it on neither Alpha's nor Beta's page
    def test_joined_credit_only(self):
        self.check("Alpha & Beta", songs(10, albumartist=("3",), artist=("3",)), own=[], appears_on=[])

    # a guest on every song of an album with an album artist: a track artist, under Appearances
    def test_guest_on_every_song(self):
        self.check("Alpha", songs(10, albumartist=("1",), trackartist=("6",)), own=[], appears_on=["Gamma"])

    def test_guest_on_one_song(self):
        self.check("Alpha", songs(9, albumartist=("1",)) + songs(1, albumartist=("1",), trackartist=("6",)), own=[], appears_on=["Gamma"])

    # no album artist: every artist credited as a song's artist has it as their own, on however few songs
    def test_untagged_every_song_artist_is_its_artist(self):
        self.check("Alpha", songs(9, artist=("1",)) + songs(1, artist=("2",)), own=["Beta"], appears_on=[])

    # the band: Lyrion's Band group, an appearance here
    def test_band(self):
        self.check("Alpha", songs(10, albumartist=("1",), band=("6",)), own=[], appears_on=["Gamma"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
