"""A channel that dies partway through a side (a loose plug at the capture device: Millions Now Living Will Never Die's
right channel went at 19 minutes, 2026-12) is caught from that one side, said with the time, the songs it hit are
marked so the next take replaces them, and it never feeds the cartridge's balance advice."""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from turntable import channel_dropout
from soundsquatch import dropout_in, tt_judge

MUSIC, DEAD, QUIET = (-16.0, -17.0), (-15.0, -70.0), (-60.0, -61.0)


class Dropout(unittest.TestCase):
    def test_dies_and_stays_out(self):
        side = [MUSIC] * 1159 + [DEAD] * 92 + [QUIET] * 20
        d = channel_dropout(side)
        self.assertEqual((d["ch"], d["at"], d["until"], d["to_end"]), ("right", 1159, 1250, True))

    def test_gaps_and_leaks_dont_break_it(self):
        side = [MUSIC] * 60 + ([DEAD] * 40 + [QUIET] * 4 + [(-14.0, -30.0)] * 2) * 3 + [MUSIC] * 100
        d = channel_dropout(side)
        self.assertEqual((d["at"], d["to_end"]), (60, False))
        self.assertEqual(d["seconds"], 120)

    def test_left_too(self):
        self.assertEqual(channel_dropout([(-70.0, -15.0)] * 40)["ch"], "left")

    def test_clean_side_and_short_blips(self):
        self.assertIsNone(channel_dropout([MUSIC] * 600 + [QUIET] * 30))
        self.assertIsNone(channel_dropout([MUSIC] * 100 + [DEAD] * 20 + [MUSIC] * 100))  # a hard-panned moment
        self.assertIsNone(channel_dropout([(-15.0, -32.0)] * 300))  # mixed to one side, but the other still plays
        self.assertIsNone(channel_dropout([]))

    def test_songs_it_hit(self):
        d = {"ch": "right", "at": 1159, "until": 1250}
        self.assertEqual(dropout_in(d, 900, 1251), "right channel dropped out")
        self.assertEqual(dropout_in(d, 0, 1162), "")  # a few seconds' overlap at the edge
        self.assertEqual(dropout_in(None, 0, 100), "")

    def test_said_from_one_side(self):
        now = {"at": 1, "title": "Millions Now Living Will Never Die", "side": "A", "balance": -0.1,
               "dropout": {"ch": "right", "at": 1159, "until": 1251, "to_end": True}}
        a = [x for x in tt_judge([now], now) if x["key"].startswith("dropout")]
        self.assertEqual(a[0]["title"], "The right channel dropped out")
        self.assertIn("about 19 minutes in and stayed out to the end of the side", a[0]["text"])
        self.assertIn("capture device", a[0]["text"])

    def test_not_blamed_on_the_cartridge(self):
        bad = {"balance": 54.0, "dropout": {"ch": "right", "at": 0, "until": 300, "to_end": True}}
        hist = [dict(bad, at=i) for i in range(10)]
        self.assertFalse([x for x in tt_judge(hist, {"at": 99}) if x["key"] == "balance"])
        far = [{"balance": 20.0, "at": i} for i in range(10)]  # no stretch dead, but far louder: still a connection
        self.assertIn("connection", next(x for x in tt_judge(far, {"at": 99}) if x["key"] == "balance")["text"])


if __name__ == "__main__":
    unittest.main()
