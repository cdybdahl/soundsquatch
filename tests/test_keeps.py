"""Keeps: an album added after Squatchmix brought its artist in is Squatchmix's find, noted with what led there, however
it was added; and the artists a station's listeners kept become that station's light seeds, their kin joining it.
Regression: Dakota Suite came on Chill "like Early Day Miners", was kept two minutes later, and the find said Discover
(2026-12-15).

Run: python3 tests/test_keeps.py (check.py runs it too)."""
import json
import os
import sys
import tempfile
import time
import unittest

os.environ.setdefault("SOUNDSQUATCH_DATA", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import autoplay as ap  # noqa: E402
import soundsquatch as ss  # noqa: E402

ss.setup()


class Keeps(unittest.TestCase):
    def setUp(self):
        with ss.db_lock, ss.db() as c:
            c.execute("delete from ap_picks"); c.execute("delete from ap_keeps"); c.execute("delete from found")
            c.execute("delete from stations")
            c.execute("insert into stations (key, name, blurb, seeds, pos, dig, beyond) values (?,?,?,?,?,?,?)", ("chill", "Chill", "", json.dumps(["Early Day Miners"]), 0, None, 1))
            c.execute("insert into ap_picks values (?,?,?,?,?,?,?)", (time.time() - 120, "dakota suite", "Dakota Suite", "chill", json.dumps(["Early Day Miners"]), json.dumps(["lb"]), 1))
        ss.ap_cache.pop("kept", None)

    def test_an_add_after_squatchmix_brought_them_is_its_find(self):
        ss.note_found("Dakota Suite", "An Almost Silent Life", {"via": "discover", "place": "Recent releases"})
        with ss.db() as c:
            self.assertEqual(c.execute("select via, place from found").fetchone(), ("squatchmix", "Chill"))
            self.assertEqual(c.execute("select station from ap_keeps").fetchone(), ("chill",))

    def test_an_add_squatchmix_had_nothing_to_do_with_is_as_before(self):
        ss.note_found("Low", "C'mon", {"via": "artist", "place": "Low"})
        with ss.db() as c:
            self.assertEqual(c.execute("select via from found").fetchone(), ("artist",))

    def test_a_keep_is_a_light_seed_of_its_station(self):
        ss.note_found("Dakota Suite", "An Almost Silent Life", {"via": "playing"})
        self.assertEqual(ss.ap_kept("chill"), ["Dakota Suite"])
        self.assertEqual(ss.ap_kept("funk"), [])
        lists = lambda name: {"Early Day Miners": {"lb": ["X"]}, "Dakota Suite": {"lb": ["Arab Strap"]}}.get(name, {})
        got = {x["name"]: x for x in ap.rank(["Early Day Miners"], lists, {}, dict(ap.DEFAULTS, agree=1), kept=ss.ap_kept("chill"))}
        self.assertIn("Arab Strap", got)  # the kept artist's kin come in
        self.assertLess(got["Arab Strap"]["score"], got["X"]["score"])  # lighter than the seeds' own
        self.assertNotIn("Dakota Suite", {x["name"] for x in ap.rank(["Early Day Miners"], lists, {}, dict(ap.DEFAULTS, agree=1), kept=["Dakota Suite"]) if x.get("seed")})


if __name__ == "__main__":
    unittest.main()
