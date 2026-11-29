"""Whose album is it: album_people, which puts each album on the pages of the artists Lyrion credits on it.

The rule is Lyrion's (what Material shows), nothing guessed:
  - album artists tagged: the album is theirs, each as Lyrion lists them (one tag naming several as one, "A & B", is
    one artist of that name); everyone else credited on it appears on it;
  - no album artist tagged: it is the artist's on half its songs or more; anyone on fewer appears on it;
  - every artist credited on an album is one or the other, so it is the house's on their page, never shown as the
    streaming service's (the QOBUZ copy);
  - a credit joining artists Lyrion also lists on their own ("Brian Eno & Jon Hassell" on the album and every song):
    each appears on it, else their page would show the house's record as the service's.

Regressions this guards against:
  - 0.15.0 (7d6c3d7): an album by two artists showed as the house's under one and QOBUZ under the other.
  - 0.15.1 (2f6ed17): a guest on every song of an album with an album artist tagged is not its artist.
  - 0.15.1 again (reported after a wipe and rescan): a duet album tagged "A & B" was QOBUZ on B's page.

Run: python3 tests/test_album_people.py (check.py runs it too)."""
import os
import sys
import tempfile
import unittest

os.environ.setdefault("SOUNDSQUATCH_DATA", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402

PEOPLE = {"1": "Alpha", "2": "Beta", "3": "Alpha & Beta", "4": "Alpha, Beta", "5": "Alpha feat. Beta", "6": "Gamma", "7": "Gamma & Delta"}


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
        self.assertEqual(sorted(w for w, ids in appears.items() if 10 in ids), sorted(ss.key(w) for w in appears_on), "who appears on it")
        # never QOBUZ: every artist credited on it, other than the shelves' own, is its artist or appears on it
        credited = {PEOPLE[i] for t in tracks for i in (t["artist_ids"] + "," + t["albumartist_ids"]).split(",") if i}
        for who in credited - {shelf_artist}:
            self.assertTrue(who in by or ss.key(who) in [ss.key(w) for w in appears_on], f"{who} is credited on it but it isn't on their page")

    # album artists tagged as Lyrion lists them (a multi-valued tag, or split by Lyrion's split characters)
    def test_two_album_artists_tagged(self):
        self.check("Alpha", songs(10, 10, artist=("1", "2"), albumartist=("1", "2")), by=["Beta"])

    # the report: one album artist tag naming both. Lyrion's artist is "Alpha & Beta"; Alpha and Beta appear on it
    # (owned on their pages, under Appears on), as Material shows it
    def test_album_artist_joined_with_ampersand(self):
        self.check("Alpha & Beta", songs(10, 10, artist=("1", "2"), albumartist=("3",)), by=[], appears_on=["Alpha", "Beta"])

    def test_album_artist_joined_with_comma(self):
        self.check("Alpha, Beta", songs(10, 10, artist=("1", "2"), albumartist=("4",)), by=[], appears_on=["Alpha", "Beta"])

    def test_album_artist_joined_with_feat(self):
        self.check("Alpha feat. Beta", songs(10, 10, artist=("1", "2"), albumartist=("5",)), by=[], appears_on=["Alpha", "Beta"])

    # 0.15.1's rule: a guest on every song of an album with its album artist tagged appears on it, it isn't theirs
    def test_guest_on_every_song_of_a_tagged_album(self):
        self.check("Alpha", songs(10, 10, artist=("1", "6"), albumartist=("1",)), by=[], appears_on=["Gamma"])

    def test_guest_on_a_few_songs_of_a_tagged_album(self):
        self.check("Alpha", songs(10, 8, artist=("1",), albumartist=("1",)) + songs(10, 2, artist=("2",), albumartist=("1",)), by=[], appears_on=["Beta"])

    # the joined credit, nobody credited apart: each appears on it (0.15.0's QOBUZ under the other name)
    def test_joined_credit_only(self):
        self.check("Alpha & Beta", songs(10, 10, artist=("3",), albumartist=("3",)), by=[], appears_on=["Alpha", "Beta"])

    def test_joined_credit_of_someone_unknown_alone(self):  # "Gamma & Delta": Delta isn't an artist of their own here
        self.check("Gamma & Delta", songs(10, 10, artist=("7",), albumartist=("7",)), by=[], appears_on=[])

    # no album artist tagged: the artist on half its songs or more is its artist; fewer, a guest
    def test_untagged_half_the_songs(self):
        self.check("Alpha", songs(10, 5, artist=("1",)) + songs(10, 5, artist=("2",)), by=["Beta"])

    def test_untagged_guest(self):
        self.check("Alpha", songs(10, 9, artist=("1",)) + songs(10, 1, artist=("1", "6")), by=[], appears_on=["Gamma"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
