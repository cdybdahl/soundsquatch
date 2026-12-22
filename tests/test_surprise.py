"""Squatchmix's surprise slot (#4): about one song in ten comes from further out than the station reaches, kin of its
nearest kin that neither the seeds nor the station's own kin name, said as "Further out: two big feet away from <seed>"."""
import os, random, sys, tempfile, unittest

os.environ["SOUNDSQUATCH_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import autoplay as ap  # noqa: E402

OPTS = dict(ap.DEFAULTS, spacing=0, day_cap=500)
SHELF = {ap.fold(n): n for n in ("Slint", "June of 44", "Rodan", "Tortoise", "Codeine")}
LISTS = {"Slint": ["June of 44", "Rodan"], "June of 44": ["Slint", "Rodan", "Shipping News", "Rachel's"], "Rodan": ["June of 44", "Rachel's", "Shipping News", "Refused"]}


def songs(a, n=30):
    return [{"title": f"{a} {i}", "artist": a, "url": f"x://{a}{i}"} for i in range(n)]


class Surprise(unittest.TestCase):
    def ranked(self):
        return ap.rank(["Slint"], lambda n: {"lb": LISTS.get(n, [])}, SHELF, OPTS, further=True)

    def test_two_steps_out(self):
        far = {a["name"]: a for a in self.ranked() if a.get("further")}
        self.assertEqual(set(far), {"Shipping News", "Rachel's"})  # not Slint's own kin, nor Slint; not Refused (only Rodan names them)
        self.assertEqual(far["Shipping News"]["why"], ["Slint"])
        self.assertIn(far["Shipping News"]["via"], ("June of 44", "Rodan"))
        self.assertFalse(any(a.get("further") for a in ap.rank(["Slint"], lambda n: {"lb": LISTS.get(n, [])}, SHELF, OPTS)))  # only when asked

    def test_about_one_in_ten_and_said_so(self):
        rules = ap.Rules(OPTS, [], "p")
        got = ap.pick(self.ranked(), 400, dict(OPTS, deep=False), rules, songs, songs, rng=random.Random(4))
        far = [s for s in got if s.get("further")]
        self.assertTrue(0.05 < len(far) / len(got) < 0.15, len(far) / len(got))
        self.assertEqual(far[0]["why"], "Further out: two big feet away from Slint")
        self.assertTrue(all(s["outside"] for s in far))  # neither is on the shelves
        self.assertFalse([s for s in got if not s.get("further") and s["artist"] in ("Shipping News", "Rachel's")])

    def test_one_seed_leads_to_six_at_most(self):
        many = [f"Far {i}" for i in range(20)]
        lists = {"Slint": ["June of 44", "Rodan"], "June of 44": many, "Rodan": many}
        far = [a for a in ap.rank(["Slint"], lambda n: {"lb": lists.get(n, [])}, SHELF, OPTS, further=True) if a.get("further")]
        self.assertEqual(len(far), ap.FURTHER_PER_SEED)

    def test_banned_never(self):
        r = ap.rank(["Slint"], lambda n: {"lb": LISTS.get(n, [])}, SHELF, OPTS, bans={ap.fold("Rachel's")}, further=True)
        self.assertEqual({a["name"] for a in r if a.get("further")}, {"Shipping News"})

    def test_shelves_only_station_stays_on_the_shelves(self):
        mine = [a for a in self.ranked() if a["mine"]]  # outside off: the house drops all from beyond before pick
        got = ap.pick(mine + [{"name": "Codeine", "score": 1, "agree": 1, "why": ["Slint"], "sources": ["further"], "mine": True, "further": True}],
                      200, OPTS, ap.Rules(OPTS, [], "p"), songs, lambda a: self.fail("no service asked"), rng=random.Random(5))
        self.assertTrue(any(s.get("further") and s["artist"] == "Codeine" and not s["outside"] for s in got))


class DeepDive(unittest.TestCase):  # #5: a station set to dive deep favours the least known, and those never heard
    def test_least_known_first(self):
        lists = {"Slint": ["Big Name", "Small Name", "Heard Name"], "June of 44": ["Big Name", "Small Name", "Heard Name"]}
        known = {"big name": (0, 40000), "small name": (0, 60), "heard name": (40, 60)}
        rank = lambda o: [a["name"] for a in ap.rank(["Slint", "June of 44"], lambda n: {"lb": lists.get(n, [])}, {}, o, known=lambda k: known[k]) if not a.get("seed")]
        self.assertEqual(rank(OPTS)[0], "Big Name")  # by likeness alone, the list's first
        self.assertEqual(rank(dict(OPTS, obscure=True)), ["Small Name", "Heard Name", "Big Name"])
        big = next(a for a in ap.rank(["Slint", "June of 44"], lambda n: {"lb": lists.get(n, [])}, {}, dict(OPTS, obscure=True), known=lambda k: known[k]) if a["name"] == "Big Name")
        self.assertFalse(big["left"])  # 40k listeners: last, but still there, so a deep squatch never runs dry

    def test_obscurity(self):
        self.assertAlmostEqual(ap.obscurity(None), 1.0)
        self.assertGreater(ap.obscurity(30), 2.5)
        self.assertLess(ap.obscurity(100000), 0.25)
        self.assertEqual(ap.obscurity(30, heard=3), ap.obscurity(30) / 2)


if __name__ == "__main__":
    unittest.main()
