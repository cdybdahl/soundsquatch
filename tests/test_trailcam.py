"""Trail Cam (#12): a small screen's rooms come from Settings (its room, then the rooms after it), or a room chosen on
the screen, or the rooms its own firmware names (the house's screens before Settings had them); its Next line names
the next album when the one playing goes on, the next song when what's next is a song on its own."""
import os, sys, tempfile, unittest
os.environ["SOUNDSQUATCH_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402

ss.setup()
OFFICE, LR, PATIO = "cc:cc:20:c6:6a:2d", "c0:f5:35:04:67:32", "c0:f5:35:6b:fd:f4"
CAM = "30eda0aabbcc"


def song(title, album, artist="Slint"):
    return {"title": title, "album": album, "artist": artist}


class Next(unittest.TestCase):
    def test_the_next_album_not_the_next_song_of_this_one(self):
        loop = [song("Washer", "Spiderland"), song("For Dinner...", "Spiderland"), song("Ron", "Tweez"), song("Nan Ding", "Tweez")]
        self.assertEqual(ss.next_line(loop), "Next: Tweez · Slint")

    def test_a_song_on_its_own(self):
        loop = [song("Washer", "Spiderland"), song("Wolf", "Two Hands", "Big Thief"), song("Ron", "Tweez")]
        self.assertEqual(ss.next_line(loop), "Next: Wolf · Big Thief")

    def test_nothing_after(self):
        self.assertEqual(ss.next_line([song("Washer", "Spiderland")]), "")
        self.assertEqual(ss.next_line([song("Washer", "Spiderland"), song("Good Morning, Captain", "Spiderland")]), "")


class Rooms(unittest.TestCase):
    def setUp(self):
        ss.kv_set(ss.TRAILCAMS, {CAM: {"name": "Office Screen", "seen": 1}})

    def test_the_firmware_s_rooms_until_settings_say(self):
        self.assertEqual(ss.cam_rooms(CAM, f"{OFFICE},{LR}"), ([OFFICE, LR], True, False))

    def test_settings_room_then_the_rest(self):
        ss.trailcam_set({"cam": CAM, "room": OFFICE, "then": [LR, PATIO, OFFICE]})
        self.assertEqual(ss.cam_rooms(CAM, f"{PATIO}"), ([OFFICE, LR, PATIO], True, False))

    def test_a_room_alone_fills_from_any_room_playing(self):
        ss.trailcam_set({"cam": CAM, "room": OFFICE, "then": []})
        self.assertEqual(ss.cam_rooms(CAM, ""), ([OFFICE], True, True))

    def test_a_room_chosen_on_the_screen_wins_until_let_go(self):
        ss.trailcam_set({"cam": CAM, "room": OFFICE, "then": [LR]})
        ss.screen_do({"cam": CAM, "do": "room", "room": PATIO})
        self.assertEqual(ss.cam_rooms(CAM, ""), ([PATIO], False, False))
        ss.screen_do({"cam": CAM, "do": "room", "room": ""})
        self.assertEqual(ss.cam_rooms(CAM, ""), ([OFFICE, LR], True, False))

    def test_unknown_cams_and_bad_rooms(self):
        self.assertIn("error", ss.trailcam_set({"cam": "000000000000", "room": OFFICE}))
        self.assertIn("error", ss.trailcam_set({"cam": CAM, "room": "the den"}))
        self.assertIn("error", ss.screen_do({"cam": CAM, "do": "room", "room": "nowhere"}))

    def test_forget(self):
        ss.trailcam_set({"cam": CAM, "forget": True})
        self.assertNotIn(CAM, ss.cams())


if __name__ == "__main__":
    unittest.main()
