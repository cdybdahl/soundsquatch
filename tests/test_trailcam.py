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


class Updates(unittest.TestCase):
    """Settings' Update: offered only to a screen on an older release's firmware, when this release has one (never to a
    screen built from source, "dev": the ready-built firmware would replace a house's own extras); asked once."""
    def setUp(self):
        ss.kv_set(ss.TRAILCAMS, {CAM: {"name": "Trail Cam", "seen": 1}})
        ss.CAM_FW.clear()
        ss.CAM_FW.update(v=ss.fw_version(), bin=b"x" * 200000, md5="abc")

    def tearDown(self):
        ss.CAM_FW.clear()

    def test_older_release_gets_it_dev_never(self):
        self.assertTrue(ss.cam_can_update({"v": "0.0.1"}))
        self.assertFalse(ss.cam_can_update({"v": ss.fw_version()}))
        self.assertFalse(ss.cam_can_update({"v": "dev"}))
        self.assertFalse(ss.cam_can_update({}))

    def test_no_firmware_no_update(self):
        ss.CAM_FW.clear()
        ss.CAM_FW["tried"] = 9e12  # asked, none there
        self.assertFalse(ss.cam_can_update({"v": "0.0.1"}))

    def test_asked_once_then_done_when_the_firmware_changes(self):
        ss.cam_seen(CAM, "Trail Cam", "0.0.1")
        self.assertEqual(ss.trailcam_set({"cam": CAM, "update": True}), {"ok": True})
        real, ss.screen_for = ss.screen_for, lambda cam, rooms: {"on": False}
        try:
            self.assertTrue(ss.screen("", CAM, "Trail Cam", "0.0.1").get("update"))
            self.assertFalse(ss.screen("", CAM, "Trail Cam", "0.0.1").get("update"))  # once
            ss.cam_seen(CAM, "Trail Cam", ss.fw_version())
            self.assertNotIn("updating", ss.cams()[CAM])
        finally:
            ss.screen_for = real
