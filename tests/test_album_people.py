"""Whose album is it: album_people, the rule that puts an album shared by several artists on each one's shelf.

Regressions this guards against:
  - 0.15.0 (7d6c3d7): an album by "A & B" showed as the house's under A and as QOBUZ under B.
  - 0.15.1 (2f6ed17): when album artists are tagged, only they are its artists; a guest on every song is under
    Appears on, not the album's artist.
  - 0.15.1 again (reported after a wipe and rescan): one album artist tag naming several ("A & B", "A, B",
    "A feat. B") with each song tagged A and B was A's alone again, B's a record they only appear on.

Run: python3 tests/test_album_people.py (check.py runs it too)."""
import os
import sys
import tempfile
import unittest

os.environ.setdefault("SOUNDSQUATCH_DATA", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402

PEOPLE = {"1": "Alpha", "2": "Beta", "3": "Alpha & Beta", "4": "Alpha, Beta", "5": "Alpha feat. Beta", "6": "Gamma"}


def songs(album, n, artist=(), albumartist=()):
    """n songs of an album, each tagged with these artist and album artist ids, as Lyrion's titles list has them."""
    return [{"album_id": album, "artist_ids": ",".join(artist), "albumartist_ids": ",".join(albumartist)} for _ in range(n)]


def people(albums, tracks):
    ss.rpc = lambda player, *cmd, **kw: {"artists_loop": [{"id": int(i), "artist": n} for i, n in PEOPLE.items()]}
    return ss.album_people(albums, tracks)


class AlbumPeople(unittest.TestCase):
    def check(self, shelf_artist, tracks, by, appears_on=()):
        joint, appears = people([[10, "The Record", shelf_artist]], tracks)
        self.assertEqual(sorted(joint.get(10, [])), sorted(by), "whose album it is besides the shelves' artist")
        for who in appears_on:
            self.assertIn(10, appears.get(ss.key(who), []), f"{who} should appear on it")
        for who in by:
            self.assertNotIn(10, appears.get(ss.key(who), []), f"{who} should not be under Appears on: it is theirs")

    # the report: one album artist tag naming both, each song tagged with both
    def test_album_artist_joined_with_ampersand(self):
        self.check("Alpha", songs(10, 10, artist=("1", "2"), albumartist=("3",)), by=["Beta", "Alpha & Beta"])

    def test_album_artist_joined_with_comma(self):
        self.check("Alpha", songs(10, 10, artist=("1", "2"), albumartist=("4",)), by=["Beta", "Alpha, Beta"])

    def test_album_artist_joined_with_feat(self):
        self.check("Alpha", songs(10, 10, artist=("1", "2"), albumartist=("5",)), by=["Beta", "Alpha feat. Beta"])

    def test_shelf_artist_is_the_joined_name(self):  # the shelves file it under "Alpha & Beta": both have it
        self.check("Alpha & Beta", songs(10, 10, artist=("1", "2"), albumartist=("3",)), by=["Alpha", "Beta"])

    def test_two_album_artists_tagged(self):  # Lyrion split the album artists itself
        self.check("Alpha", songs(10, 10, artist=("1", "2"), albumartist=("1", "2")), by=["Beta"])

    # 0.15.1's rule kept: album artist tagged as one artist, a guest on every song is not its artist
    def test_guest_on_every_song_of_a_tagged_album(self):
        self.check("Alpha", songs(10, 10, artist=("1", "6"), albumartist=("1",)), by=[], appears_on=["Gamma"])

    def test_guest_not_named_by_a_joined_tag(self):  # "Alpha & Beta" tagged; Gamma plays on it all, but isn't named
        self.check("Alpha", songs(10, 10, artist=("1", "2", "6"), albumartist=("3",)), by=["Beta", "Alpha & Beta"], appears_on=["Gamma"])

    def test_named_artist_on_few_songs_appears(self):  # named in the tag but on 2 of 10 songs: half the songs it takes
        self.check("Alpha", songs(10, 8, artist=("1",), albumartist=("3",)) + songs(10, 2, artist=("2",), albumartist=("3",)),
                   by=["Alpha & Beta"], appears_on=["Beta"])

    # no album artist tagged: anyone on half its songs is its artist; fewer, a guest
    def test_untagged_half_the_songs(self):
        self.check("Alpha", songs(10, 5, artist=("1",)) + songs(10, 5, artist=("2",)), by=["Beta"])

    def test_untagged_guest(self):
        self.check("Alpha", songs(10, 9, artist=("1",)) + songs(10, 1, artist=("1", "6")), by=[], appears_on=["Gamma"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
