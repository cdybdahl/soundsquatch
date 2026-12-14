"""One identity for each artist: the house's MusicBrainz id for the name. Names alone kept being taken for one another,
each case mended where it showed: Kramer the producer as a French dance act, Idaho's plays as Ida's, and then a
namesake's 2024 dance single, "WHATEVER (Altmayer Remix)", filed under Ida (the Brooklyn band, 1992-2008), played by
Squatchmix as one of Ida's seed songs (2026-12-14). Now an album filed under a name is doubted only on evidence it's
another's (MusicBrainz lists it under a namesake, or its own songs credit Ida Tangjerd), never for its year alone (the
first try doubted Miles Davis's Dark Magus and Fugazi's Live Series), a kin list's entry is known by its id, and a name
lists give two ids to is nobody's.

Run: python3 tests/test_identity.py (check.py runs it too)."""
import os
import random
import sys
import tempfile
import time
import unittest

os.environ["SOUNDSQUATCH_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402

ss.setup()
IDA, OTHER_IDA, LOW = "19c960a1-703e-48e4-8286-37b3aee7a09c", "00000000-0000-0000-0000-00000000da7a", "42faad37-8aaa-42e4-a300-5a7dae79ed24"


def album(i, title, artist, year):
    return [i, title, artist, year, "", 0, "CD", 0, [], "local", [], 0]


class Identity(unittest.TestCase):
    def setUp(self):
        self.songs = {4587: [{"artist": "Ida, WAYOUT, Altmayer", "title": "WHATEVER"}, {"artist": "Ida Tangjerd", "title": "WHATEVER"}]}
        self.tracks_was = ss.album_tracks
        ss.album_tracks = lambda i: [dict(t, id=i * 10 + n, duration=240) for n, t in enumerate(self.songs.get(i) or [{"artist": "x", "title": f"Song {i}-{n}"} for n in range(3)])]
        ss.library["artists"] = {ss.key("Ida"): {"name": "Ida"}, ss.key("Low"): {"name": "Low"}, ss.key("Miles Davis"): {"name": "Miles Davis"}}
        ss.ap_cache.clear()
        ss.profiles.clear()
        ss.profiles[ss.key("Ida")] = ({"name": "Ida", "mb": {"mbid": IDA, "begin": "1992", "end": "2008", "disambiguation": "Brooklyn indie rock band"},
                                       "rgs": [{"title": "Lovers Prayers"}, {"title": "Will You Find Me"}]}, time.time(), 1)
        ss.profiles[ss.key("Low")] = ({"name": "Low", "mb": {"mbid": LOW, "begin": "1993", "end": "2023"}, "rgs": []}, time.time(), 1)
        ss.kv_set("mb-titles:" + IDA, [time.time(), sorted({ss.ap_title_key(t) for t in ("Lovers Prayers", "Will You Find Me", "Rarities: Who Were You Then", "Ten Small Paces")})])
        ss.kv_set("misfiled_ok", [])
        self.kept = ss.lms_qobuz.mb_releases
        ss.lms_qobuz.mb_releases = lambda name, kept_only=False: []

    def tearDown(self):
        ss.lms_qobuz.mb_releases = self.kept
        ss.album_tracks = self.tracks_was

    def test_a_namesakes_single_isnt_theirs(self):
        self.assertEqual(ss.album_doubt(album(4587, "WHATEVER (Altmayer Remix)", "Ida", 2024)), ("credited", "Ida Tangjerd"))

    def test_years_alone_are_no_evidence(self):
        ss.profiles[ss.key("Miles Davis")] = ({"name": "Miles Davis", "mb": {"mbid": "561d854a", "begin": "1926", "end": "1991"}, "rgs": []}, time.time(), 1)
        self.songs[9] = [{"artist": "Miles Davis", "title": "Hannibal"}, {"artist": "Miles Davis Quintet", "title": "Tutu"}]
        self.assertIsNone(ss.album_doubt(album(9, "Merci Miles! Live at Vienne", "Miles Davis", 2021)))  # long after, his band credited: his

    def test_their_own_records_are(self):
        self.assertIsNone(ss.album_doubt(album(1, "Lovers Prayers", "Ida", 2008)))
        self.assertIsNone(ss.album_doubt(album(2, "Will You Find Me (Remastered)", "Ida", 2021)))  # a reissue, years on: in their list
        self.assertIsNone(ss.album_doubt(album(3, "Ten Small Paces", "Ida", 2011)))  # MusicBrainz's whole list, not only the profile's
        self.assertIsNone(ss.album_doubt(album(4, "A Tape Nobody Listed", "Ida", 2016)))  # unknown, years on: nothing says it's another's
        self.assertIsNone(ss.album_doubt(album(5, "Anything", "Nobody Known", 2024)))  # no identity: nothing doubted

    def test_by_a_namesake_on_musicbrainz(self):
        ss.lms_qobuz.mb_releases = lambda name, kept_only=False: [(IDA, "Brooklyn indie rock band", {"loversprayers"}), (OTHER_IDA, "Norwegian singer", {"whatever"})]
        self.songs[4588] = [{"artist": "Ida", "title": "Whatever"}]
        self.assertEqual(ss.album_doubt(album(4588, "WHATEVER", "Ida", 2006)), ("namesake", "Norwegian singer"))

    def test_you_can_say_its_theirs(self):
        a = album(4587, "WHATEVER (Altmayer Remix)", "Ida", 2024)
        ss.library["albums"] = [a]
        self.assertTrue(ss.misfiled_ok({"id": 4587}).get("ok"))
        self.assertIsNone(ss.album_doubt(a))

    def test_misfiled_lists_it(self):
        ss.library["albums"] = [album(4587, "WHATEVER (Altmayer Remix)", "Ida", 2024), album(1, "Lovers Prayers", "Ida", 2008)]
        got = ss.misfiled_scan()
        self.assertEqual([x["id"] for x in got], [4587])

    def test_seed_songs_leave_it_out(self):
        ss.library["albums"] = [album(4587, "WHATEVER (Altmayer Remix)", "Ida", 2024), album(1, "Lovers Prayers", "Ida", 2008)]
        old = ss.plays_by
        try:
            ss.plays_by = lambda a: []
            got = ss.best_tracks("Ida", 5, random.Random(1), full=True)
        finally:
            ss.plays_by = old
        self.assertTrue(got)
        self.assertEqual({t["album"] for t in got}, {"Lovers Prayers"})

    def test_a_kin_list_namesake_isnt_the_house_artist(self):
        with ss.db_lock, ss.db() as c:
            c.execute("insert or replace into similar values (?,?,?,?)", (LOW, "Low", '[["Ida", "%s"], ["Ida", "%s"], ["Codeine", "c0de"]]' % (OTHER_IDA, IDA), time.time()))
        self.assertEqual(ss.ap_lists("Low")["lb"], ["Ida", "Codeine"])  # only the house's Ida

    def test_a_name_with_two_ids_is_nobodys(self):
        with ss.db_lock, ss.db() as c:
            c.execute("insert or replace into similar values (?,?,?,?)", ("a", "A", '[["Kramer", "k1"], ["Hammock", "h1"], ["Ida", "%s"]]' % OTHER_IDA, time.time()))
            c.execute("insert or replace into similar values (?,?,?,?)", ("b", "B", '[["Kramer", "k2"], ["Hammock", "h1"]]', time.time()))
        ids = ss.ap_mbids()
        self.assertNotIn("kramer", ids)
        self.assertEqual(ids.get("hammock"), "h1")
        self.assertEqual(ids.get("ida"), IDA)  # the house's, whatever a list says


if __name__ == "__main__":
    unittest.main()
