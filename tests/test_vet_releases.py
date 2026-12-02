"""An artist page's streaming records kept to the artist's own (vet_releases): on a page shared with others of the
name, records MusicBrainz knows as another's go, and so do unknown ones where most of the page isn't known theirs; on a
page MusicBrainz knows one artist for, unknown records stay (new singles, records with a band: Ted Leo and the
Pharmacists); a page MusicBrainz can't place stays whole; MusicBrainz not answering, nothing is marked, so it's done
again; each identity once.

Run: python3 tests/test_vet_releases.py (check.py runs it too)."""
import os
import sys
import tempfile
import unittest
from unittest import mock

os.environ["SOUNDSQUATCH_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402

side = lambda *ts: set().union(*[ss.lms_qobuz.sides(t) for t in ts])
MONO = [("band", "post-rock band from Japan", side("Hymn to the Immortal Wind", "Pilgrimage of the Soul", "OATH", "Nowhere Now Here")),
        ("duo", "trip-hop duo from the UK", side("Formica Blues", "Life in Mono"))]


def page(*titles):
    return {"name": "MONO", "mb": {"mbid": "band"}, "qobuz": {"releases": [{"i": i, "album": t} for i, t in enumerate(titles)]}}


def kept(d):
    return [r["album"] for r in d["qobuz"]["releases"]]


class VetReleases(unittest.TestCase):
    def setUp(self):
        ss.library["albums"] = [[1, "Hymn to the Immortal Wind (Remastered)", "MONO", 2009, "", 0, 0, 0, 0, "local", []]]

    def test_mixed_page(self):
        d = page("Hymn to the Immortal Wind", "Pilgrimage of the Soul", "Formica Blues", "미녀와 야수", "파도", "Like a Star", "OATH (Deluxe Edition)")
        with mock.patch.object(ss.lms_qobuz, "mb_releases", return_value=MONO):
            self.assertTrue(ss.vet_releases("MONO", d))
        self.assertEqual(kept(d), ["Hymn to the Immortal Wind", "Pilgrimage of the Soul", "OATH (Deluxe Edition)"])
        self.assertTrue(d["qobuz"]["shared"])

    def test_mostly_theirs_keeps_the_new(self):
        d = page("Hymn to the Immortal Wind", "Pilgrimage of the Soul", "OATH", "Nowhere Now Here", "A New Single", "Formica Blues")
        with mock.patch.object(ss.lms_qobuz, "mb_releases", return_value=MONO):
            ss.vet_releases("MONO", d)
        self.assertEqual(kept(d), ["Hymn to the Immortal Wind", "Pilgrimage of the Soul", "OATH", "Nowhere Now Here", "A New Single"])  # the duo's goes

    def test_one_artist_of_the_name_keeps_unknown(self):
        d = page("Hymn to the Immortal Wind", "Pilgrimage of the Soul", "Shake the Sheets", "The Tyranny of Distance", "Sharkbite Sessions")
        with mock.patch.object(ss.lms_qobuz, "mb_releases", return_value=MONO[:1]):
            self.assertFalse(ss.vet_releases("MONO", d))
        self.assertEqual(len(kept(d)), 5)

    def test_cannot_place_keeps_all(self):
        d = page("Formica Blues", "미녀와 야수", "파도")
        with mock.patch.object(ss.lms_qobuz, "mb_releases", return_value=MONO):
            self.assertFalse(ss.vet_releases("MONO", d))
        self.assertEqual(len(kept(d)), 3)

    def test_busy_marks_nothing_and_once_per_identity(self):
        d = page("Hymn to the Immortal Wind", "Pilgrimage of the Soul", "Formica Blues", "파도")
        with mock.patch.object(ss.lms_qobuz, "mb_releases", side_effect=RuntimeError("503")):
            self.assertFalse(ss.vet_releases("MONO", d))
        self.assertNotIn("vetted_for", d["qobuz"])
        with mock.patch.object(ss.lms_qobuz, "mb_releases", return_value=MONO) as asked:
            ss.vet_releases("MONO", d)
            ss.vet_releases("MONO", d)
            self.assertEqual(asked.call_count, 1)
        self.assertEqual(d["qobuz"]["vetted_for"], "band")

    def test_kept_only_never_asks(self):
        d = page("Hymn to the Immortal Wind", "Pilgrimage of the Soul", "파도")
        with mock.patch.object(ss.lms_qobuz, "mb_get", side_effect=AssertionError("asked MusicBrainz")):
            with mock.patch.object(ss.lms_qobuz, "MB_CACHE", tempfile.mkdtemp()):
                self.assertFalse(ss.vet_releases("MONO", d, kept_only=True))
        self.assertNotIn("vetted_for", d["qobuz"])


if __name__ == "__main__":
    unittest.main()
