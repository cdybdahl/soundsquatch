"""Station ideas for you (station_ideas): artists in the library that no station plays yet, offered as stations.
  - around an artist with five or more kin on the shelves, none of them a seed: the artist and their kin;
  - a genre with six artists or more and no station: its artists, when they're like each other (not just filed together);
  - an artist already a seed, banned, or in another idea is left out; one turned down isn't offered again;
  - six a day, from a bigger pool: the same all day, others another day;
  - taking one makes a station with its seeds.

Run: python3 tests/test_station_ideas.py (check.py runs it too)."""
import os
import sys
import tempfile
import unittest

os.environ["SOUNDSQUATCH_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402

ss.setup()


def album(artist, genres, n=0):
    return [n, f"{artist} {n}", artist, 2000, f"/art/{artist}{n}", "", "", "", genres]


class Ideas(unittest.TestCase):
    def setUp(self):
        with ss.db_lock, ss.db() as c:
            c.execute("delete from stations")
            c.execute("delete from bans")
            c.execute("delete from kv where k = 'station_ideas_no'")
        ss.ap_cache.clear()
        ss.ap_plays = lambda days: []
        kin = ["Soundgarden", "Temple Of The Dog", "Stone Temple Pilots", "Candlebox", "Nirvana", "Alice In Chains"]
        self.albums = [album("Pearl Jam", ["Grunge & Garage"], i) for i in range(4)] + [album(n, ["Grunge & Garage"]) for n in kin]
        self.albums += [album(n, ["Metal"]) for n in ("Helloween", "TOOL", "Ministry", "Primus", "Tars", "Coffin Rites")]
        self.albums += [album("Slowdive", ["Shoegaze"], i) for i in range(5)]
        ss.profiles.clear()
        ss.profiles[ss.key("Pearl Jam")] = ({"qobuz": {"similar": [{"name": n} for n in kin + ["Not On Shelves"]]}}, 0, 1)
        metal = ["Helloween", "TOOL", "Ministry", "Primus", "Tars", "Coffin Rites"]
        with ss.db_lock, ss.db() as c:  # ListenBrainz's lists: the metal artists like each other
            c.execute("delete from similar")
            for i, n in enumerate(metal):
                c.execute("insert into similar values (?,?,?,0)", (f"mb{i}", n, ss.json.dumps([[m, ""] for m in metal if m != n])))
        self.chill = {"key": "chill", "name": "Chill", "seeds": ["Slowdive"]}

    def test_around_an_artist_and_a_genre(self):
        got = {x["id"]: x for x in ss.station_ideas(self.albums, [self.chill])}
        pj = got["artist:" + ss.match.squash(ss.match.fold("Pearl Jam"))]
        self.assertEqual(pj["seeds"][0], "Pearl Jam")
        self.assertEqual(len(pj["seeds"]), 7)
        self.assertNotIn("Not On Shelves", pj["seeds"])
        self.assertEqual(pj["genre"], "Grunge & Garage")  # what they share
        self.assertIn("genre:Metal", got)
        self.assertNotIn("genre:Shoegaze", got)
        self.assertNotIn("genre:Grunge & Garage", got)  # its artists are in Pearl Jam's idea already
        self.assertFalse(any("Slowdive" in x["seeds"] for x in got.values()))  # a seed already

    def test_banned_and_turned_down(self):
        with ss.db_lock, ss.db() as c:
            c.execute("insert or replace into bans values ('artist', ?, 'Soundgarden', 0)", (ss.key("Soundgarden"),))
        ss.station_edit({"what": "noidea", "id": "genre:Metal"})
        got = {x["id"]: x for x in ss.station_ideas(self.albums, [self.chill])}
        self.assertNotIn("genre:Metal", got)
        self.assertFalse(any("Soundgarden" in x["seeds"] for x in got.values()))

    def test_taken_makes_a_station_with_seeds(self):
        r = ss.station_edit({"what": "new", "name": "Grunge & Garage", "seeds": ["Pearl Jam", "Nirvana", "Pearl Jam"]})
        st = next(x for x in ss.station_rows() if x["key"] == r["key"])
        self.assertEqual(st["seeds"], ["Pearl Jam", "Nirvana"])
        got = ss.station_ideas(self.albums, ss.station_rows())
        self.assertFalse(any("Pearl Jam" in x["seeds"] for x in got))

    def test_six_a_day(self):
        albums, kin = [], {}
        for g in range(14):  # fourteen groups: an artist with two records and five kin, like each other
            names = [f"Band {g}-{i}" for i in range(6)]
            albums += [album(names[0], ["Rock"], i) for i in range(2)] + [album(n, ["Rock"]) for n in names[1:]]
            kin[names[0]] = names[1:]
        ss.profiles.clear()
        for a, ks in kin.items():
            ss.profiles[ss.key(a)] = ({"qobuz": {"similar": [{"name": n} for n in ks]}}, 0, 1)
        day = lambda d: [x["id"] for x in ss.station_ideas(albums, [self.chill], day=d)]
        self.assertEqual(len(day("2026-12-14")), 6)
        self.assertEqual(day("2026-12-14"), day("2026-12-14"))
        self.assertNotEqual(set(day("2026-12-14")), set(day("2026-12-15")))


if __name__ == "__main__":
    unittest.main()
