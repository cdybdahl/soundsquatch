"""kin(): who's alike, as Discover's Beyond your library, a genre's and an artist's pages list them, by Squatchmix's rules.
Regressions from the QA pass of 2026-12-15:
  - Panda Bear's page led with Nile Rodgers, Todd Edwards and Daft Punk (ListenBrainz's sessions around one song):
    for one seed, ListenBrainz alone must be backed by the artist's close kin on the shelves
  - Jeff Tweedy came as "new to you" beside Wilco: one who belongs to an artist on the shelves is said to be theirs
  - "Carissa’s Wierd" (a curly apostrophe) came as new though "Carissa's Wierd" is on the shelves
  - Not for me: never suggested again

Run: python3 tests/test_kin.py (check.py runs it too)."""
import os
import sys
import tempfile
import unittest

os.environ.setdefault("SOUNDSQUATCH_DATA", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402

ss.setup()
LISTS = {
    "Panda Bear": {"lb": ["Nile Rodgers", "Todd Edwards", "Atlas Sound", "Deerhunter", "Real Estate"], "qobuz": ["Atlas Sound"]},
    "Atlas Sound": {"lb": ["Deerhunter", "Real Estate"]},
    "Deerhunter": {"lb": ["Atlas Sound", "Real Estate"]},
    "Low": {"qobuz": ["Jeff Tweedy", "Carissa’s Wierd", "Woodbine"]},
}


class Kin(unittest.TestCase):
    def setUp(self):
        self.saved = {n: getattr(ss, n) for n in ("ap_lists", "ap_ties", "ap_faces", "ap_hubs", "ap_known", "ap_history", "ap_needs", "get_profile", "ap_members")}
        ss.ap_lists = lambda name: LISTS.get(name, {})
        ss.ap_ties = lambda: {"jeff tweedy": {"kind": "member", "of": "Wilco"}}
        ss.ap_faces = lambda: {}
        ss.ap_hubs = lambda: {}
        ss.ap_known = lambda: (lambda k: (0, None))
        ss.ap_history = lambda: {}
        ss.ap_needs = lambda name: False
        with ss.lib_lock:
            ss.library["artists"] = {ss.key(n): {"name": n} for n in ("Panda Bear", "Atlas Sound", "Deerhunter", "Low", "Wilco", "Carissa's Wierd")}
        with ss.db_lock, ss.db() as c:
            c.execute("delete from leans")

    def tearDown(self):
        for n, f in self.saved.items():
            setattr(ss, n, f)

    def names(self, seed, **kw):
        return {x["name"]: x for x in ss.kin([seed], 24, agree=1, mine=True, familiar=True, **kw)}

    def test_listenbrainz_alone_needs_the_kin_behind_it(self):
        got = self.names("Panda Bear")
        self.assertNotIn("Nile Rodgers", got)
        self.assertNotIn("Todd Edwards", got)
        self.assertIn("Real Estate", got)  # Atlas Sound's and Deerhunter's lists name them too

    def test_whose_they_are_is_said(self):
        self.assertEqual(self.names("Low")["Jeff Tweedy"]["tie"], {"kind": "member", "of": "Wilco"})

    def test_names_matched_loosely(self):
        got = self.names("Low")
        self.assertIn("Carissa's Wierd", got)
        self.assertTrue(got["Carissa's Wierd"]["mine"])
        self.assertNotIn("Carissa’s Wierd", got)

    def test_not_for_me_is_never_suggested(self):
        ss.lean({"kind": "artist", "artist": "Woodbine", "way": "less"})
        self.assertNotIn("Woodbine", {x["name"] for x in ss.kin(["Low"], 24, agree=1)})

    def test_a_persons_other_name_is_theirs(self):  # Pajo came as a discovery "like Papa M" (David Pajo both), 2026-12-15
        ss.profiles["papa m"] = ({"name": "Papa M", "mb": {"type": "Person", "rels": [{"type": "is person", "dir": "backward", "name": "David Pajo", "mbid": "pajo-id"}]}}, 0, 1)
        with ss.lib_lock:
            ss.library["artists"]["papa m"] = {"name": "Papa M"}
        ss.kv_set("aliases:pajo-id", ["Papa M", "Pajo", "Aerial M"])
        ss.ap_cache.pop("ties", None)
        ties = self.saved["ap_ties"]()
        self.assertEqual(ties.get("pajo"), {"kind": "alias", "of": "Papa M"})
        self.assertEqual(ties.get("aerial m"), {"kind": "alias", "of": "Papa M"})
        self.assertNotIn("papa m", ties)  # on the shelves: themselves

    def test_the_lists_spell_the_houses_artists_as_the_house_does(self):  # Squatchmix took "Carissa’s Wierd" for someone new
        ss.ap_lists = self.saved["ap_lists"]
        ss.get_profile = lambda name: ({"name": name, "qobuz": {"similar": [{"name": "Carissa’s Wierd"}, {"name": "Spain"}]}, "mb": {}}, 0, 1)
        ss.ap_members = lambda d: []
        ss.ap_cache.pop("shelf-spellings", None)
        got = ss.ap_lists("Low")["qobuz"]
        self.assertEqual(got, ["Carissa's Wierd", "Spain"])


if __name__ == "__main__":
    unittest.main()
