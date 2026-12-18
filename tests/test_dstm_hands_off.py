"""Squatchmix never takes Lyrion's Don't Stop the Music from a room on its own. 0.21.0 switched it off in every room that
had it on and ran Squatchmix there instead; a tester found his rooms changed after an automatic update (2026-12-18).
Those rooms get Lyrion's radio back as each is next seen, with Squatchmix off there, and nothing else is touched.

Run: python3 tests/test_dstm_hands_off.py (check.py runs it too)."""
import os
import sys
import tempfile
import unittest

os.environ.setdefault("SOUNDSQUATCH_DATA", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402

DEN, OFFICE, PATIO, KITCHEN = "00:00:00:00:00:01", "00:00:00:00:00:02", "00:00:00:00:00:03", "00:00:00:00:00:04"


class HandsOff(unittest.TestCase):
    def setUp(self):
        self.kv, self.prefs, self.online = {}, {}, [DEN, OFFICE, KITCHEN]
        self._get, self._set, self._rpc = ss.kv_get, ss.kv_set, ss.rpc
        ss.kv_get = lambda k, d=None: self.kv.get(k, d)
        ss.kv_set = lambda k, v: self.kv.__setitem__(k, v)

        def rpc(player, *cmd, **kw):
            if cmd[0] == "players":
                return {"players_loop": [{"playerid": p} for p in self.online]}
            if cmd[:2] == ("playerpref", ss.DSTM):
                if cmd[2] == "?":
                    return {"_p2": self.prefs.get(player, "0")}
                self.prefs[player] = cmd[2]
            return {}
        ss.rpc = rpc

    def tearDown(self):
        ss.kv_get, ss.kv_set, ss.rpc = self._get, self._set, self._rpc

    def test_taken_rooms_put_back(self):
        # 0.21.0 took the den and the patio (Random Mix, LastMix); the office was turned on by hand in Soundsquatch;
        # the kitchen has Lyrion's own radio and was never taken
        self.kv = {"autoplay_dstm_was": {DEN: "PLUGIN_RANDOM_TRACK", PATIO: "PLUGIN_LASTMIX_DSTM_ITEM"},
                   "autoplay_rooms": {DEN: True, PATIO: True, OFFICE: True}}
        self.prefs = {DEN: "0", OFFICE: "0", KITCHEN: "PLUGIN_RANDOM_ALBUM"}
        ss.ap_lyrion_radio()
        self.assertEqual(self.prefs[DEN], "PLUGIN_RANDOM_TRACK")
        self.assertEqual(self.prefs[KITCHEN], "PLUGIN_RANDOM_ALBUM")  # never touched
        self.assertEqual(self.prefs[OFFICE], "0")  # Squatchmix there by choice
        self.assertEqual(self.kv["autoplay_rooms"], {PATIO: True, OFFICE: True})
        self.assertEqual(self.kv["autoplay_dstm_was"], {PATIO: "PLUGIN_LASTMIX_DSTM_ITEM"})  # the patio when next seen
        self.online.append(PATIO)
        ss.ap_lyrion_radio()
        self.assertEqual(self.prefs[PATIO], "PLUGIN_LASTMIX_DSTM_ITEM")
        self.assertEqual(self.kv["autoplay_rooms"], {OFFICE: True})
        self.assertEqual(self.kv["autoplay_dstm_was"], {})

    def test_new_rooms_left_alone(self):
        # what 0.21.0 did every five minutes: a room with Lyrion's radio on was switched to Squatchmix
        self.kv = {"autoplay_rooms": {}}
        self.prefs = {KITCHEN: "PLUGIN_RANDOM_ALBUM"}
        for _ in range(3):
            ss.ap_lyrion_radio()
        self.assertEqual(self.prefs[KITCHEN], "PLUGIN_RANDOM_ALBUM")
        self.assertEqual(self.kv.get("autoplay_rooms"), {})

    def test_room_changed_since_kept(self):
        # a room taken by 0.21.0 whose owner has since chosen another Lyrion radio: theirs stays
        self.kv = {"autoplay_dstm_was": {DEN: "PLUGIN_LASTMIX_DSTM_ITEM"}, "autoplay_rooms": {DEN: True}}
        self.prefs = {DEN: "PLUGIN_RANDOM_TRACK"}
        ss.ap_lyrion_radio()
        self.assertEqual(self.prefs[DEN], "PLUGIN_RANDOM_TRACK")
        self.assertEqual(self.kv["autoplay_rooms"], {})  # never both
        self.assertEqual(self.kv["autoplay_dstm_was"], {})


if __name__ == "__main__":
    unittest.main()
