"""A side's songs the naming missed get their place from the tracklist (2026-12-22): Rex's Farther Along (the last song,
1:01) was cut off at New Dirge's length and lost; Shift's Current (no lengths on Discogs) ran on inside No Avail."""
import os, sys, tempfile, unittest
os.environ["SOUNDSQUATCH_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402

REC = [1, "C", "Rex"]
mark = lambda pos, title: {"rec": REC, "pos": pos, "title": title}
REX = [("D1", "All Waves"), ("D2", "Porcelain"), ("D3", "New Dirge"), ("D4", "Farther Along")]
REX_LEN = {"D1": 358, "D2": 133, "D3": 496, "D4": 61}


class Fill(unittest.TestCase):
    def test_the_missed_last_song_gets_the_rest_of_the_side(self):
        songs = [(0, mark("D1", "All Waves")), (360, mark("D2", "Porcelain")), (495, mark("D3", "New Dirge"))]
        gaps = [(358, 360), (493, 495), (991, 993.5)]
        out = ss.fill_unnamed(songs, 0, 1056, gaps, REX, REX_LEN)
        self.assertEqual([m["pos"] for _, m in out], ["D1", "D2", "D3", "D4"])
        self.assertAlmostEqual(out[3][0], 993.2, places=1)  # at the quiet moment after New Dirge, not at its length

    def test_no_lengths_the_clearest_quiet_parts_them(self):
        tracks = [("A4", "Division"), ("A5", "No Avail"), ("A6", "Current")]
        songs = [(0, mark("A4", "Division")), (220, mark("A5", "No Avail"))]
        gaps = [(219, 220), (300, 300.4), (410, 413), (540, 540.6)]  # a short dip inside No Avail; the real gap at 413
        out = ss.fill_unnamed(songs, 0, 640, gaps, tracks, {})
        self.assertEqual([m["pos"] for _, m in out], ["A4", "A5", "A6"])
        self.assertAlmostEqual(out[2][0], 412.7, places=1)

    def test_two_missed_in_the_middle(self):
        songs = [(0, mark("D1", "All Waves")), (990, mark("D4", "Farther Along"))]
        out = ss.fill_unnamed(songs, 0, 1056, [], REX, REX_LEN)
        self.assertEqual([(round(t), m["pos"]) for t, m in out], [(0, "D1"), (358, "D2"), (491, "D3"), (990, "D4")])

    def test_nothing_missed_nothing_added(self):
        songs = [(0, mark("D3", "New Dirge")), (497, mark("D4", "Farther Along"))]
        self.assertEqual(ss.fill_unnamed(songs, 0, 560, [], REX, REX_LEN), songs)

    def test_the_arm_lifted_before_the_last_song(self):
        songs = [(0, mark("D3", "New Dirge"))]
        self.assertEqual(len(ss.fill_unnamed(songs, 0, 500, [], REX, REX_LEN)), 1)  # 4 s after New Dirge's length: not a song

    def test_never_across_sides_or_backwards(self):
        tracks = [("A1", "One"), ("A2", "Two"), ("B1", "Three"), ("B2", "Four")]
        songs = [(0, mark("A2", "Two")), (200, mark("A1", "One"))]  # the needle set back: the next one named comes before it
        self.assertEqual(ss.fill_unnamed(songs, 0, 400, [], tracks, {"A1": 180, "A2": 180}), songs)
        side_end = [(0, mark("A2", "Two"))]
        self.assertEqual(ss.fill_unnamed(side_end, 0, 400, [], tracks, {"A2": 180}), side_end)  # B1 is the other side


if __name__ == "__main__":
    unittest.main()


class Plan(unittest.TestCase):
    """side_plan keeps to the record on the side: Tortoise's side A (Djed, one 21-minute song) after Rex's side D, whose
    namings were still in the 15-minute look-back, was planned with Rex's tracklist and split into Djed and "Ride Home"
    (2026-12-22)."""
    def setUp(self):
        self.saved = ss.discogs_release, ss.tt_lengths, ss.physical_now
        rex = {"tracks": [{"pos": p, "title": t, "type": "track"} for p, t in [("A1", "Morning"), ("A2", "Ride Home"), ("D3", "New Dirge"), ("D4", "Farther Along")]]}
        tortoise = {"tracks": [{"pos": "A1", "title": "Djed", "type": "track"}, {"pos": "B1", "title": "Glass Museum", "type": "track"}]}
        ss.discogs_release = lambda rid: rex if rid == 25616887 else tortoise
        ss.tt_lengths = lambda rec: {"A1": 420, "A2": 297, "D3": 496, "D4": 61} if rec[0] == 25616887 else {"A1": 1257, "B1": 328}
        ss.physical_now = lambda: (None, [])

    def tearDown(self):
        ss.discogs_release, ss.tt_lengths, ss.physical_now = self.saved

    def test_the_record_before_doesn_t_plan_this_side(self):
        REX, TORT = [25616887, "C", "Rex"], [8092429, "Millions Now Living Will Never Die", "Tortoise"]
        marks = [{"start": -871.3, "title": "New Dirge", "pos": "D3", "rec": REX}, {"start": -373.4, "title": "Farther Along", "pos": "D4", "rec": REX},
                 {"start": 2.7, "title": "Djed", "pos": "A1", "rec": TORT}]
        plan = ss.side_plan(0, 1269, [], marks)
        self.assertEqual([(m or {}).get("title") for _, _, m, _ in plan], ["Djed"])
        self.assertGreater(plan[0][1] - plan[0][0], 1200)  # one song, the whole side
