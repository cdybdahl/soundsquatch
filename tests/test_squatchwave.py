"""Capture notes (2026-12-22): the turntable setup is written once, when it changes, and every side after carries it;
a side's own notes and setup are kept with its signal check row; Squatchwave says so plainly when a side wasn't kept."""
import os, sys, tempfile, unittest
os.environ["SOUNDSQUATCH_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402

ss.setup()


class Notes(unittest.TestCase):
    def setUp(self):
        ss.kv_set("tt_setup", {}); ss.kv_set("tt_setups", [])
        ss.kv_set("tt_signal", [{"at": 100, "title": "Millions Now Living Will Never Die", "side": "B"}])

    def test_setup_kept_with_its_history(self):
        ss.turntable_setup({"text": "Nagaoka MP-200"})
        ss.turntable_setup({"text": "Nagaoka MP-200"})  # unchanged: not a new one
        ss.turntable_setup({"text": "Ortofon 2M Blue · new headshell"})
        self.assertEqual(ss.kv_get("tt_setup")["text"], "Ortofon 2M Blue · new headshell")
        self.assertEqual([x["text"] for x in ss.kv_get("tt_setups")], ["Nagaoka MP-200", "Ortofon 2M Blue · new headshell"])

    def test_editing_a_setup_changes_it_everywhere(self):  # Chad, 2026-12-23: add the tracking force afterwards
        ss.turntable_setup({"text": "Ortofon 2M Blue · new headshell"})
        ss.turntable_side_note({"at": 100, "setup": "Ortofon 2M Blue · new headshell"})
        r = ss.turntable_setup({"rename": "Ortofon 2M Blue · new headshell", "text": "Ortofon 2M Blue · new headshell · 1.8 g"})
        self.assertEqual(r["setup"]["text"], "Ortofon 2M Blue · new headshell · 1.8 g")
        self.assertEqual(ss.kv_get("tt_signal")[0]["setup"], "Ortofon 2M Blue · new headshell · 1.8 g")
        self.assertEqual(r["setups"], ["Ortofon 2M Blue · new headshell · 1.8 g"])

    def test_several_sides_removed_at_once(self):
        ss.kv_set("tt_signal", [{"at": 100}, {"at": 200}, {"at": 300}])
        self.assertEqual(ss.turntable_side_note({"remove": True, "ats": [100, 300]})["n"], 2)
        self.assertEqual([x["at"] for x in ss.kv_get("tt_signal")], [200])

    def test_a_side_s_notes_and_setup(self):
        self.assertEqual(ss.turntable_side_note({"at": 100, "notes": "popping in A Survey", "setup": "2M Blue"}), {"ok": True})
        h = ss.kv_get("tt_signal")[0]
        self.assertEqual((h["notes"], h["setup"]), ("popping in A Survey", "2M Blue"))
        self.assertIn("error", ss.turntable_side_note({"at": 999, "notes": "x"}))

    def test_a_side_not_kept_says_so(self):
        w = ss.squatchwave(100)
        self.assertFalse(w["kept"])
        self.assertEqual(w["title"], "Millions Now Living Will Never Die")

    def test_removing_a_row_keeps_its_recording(self):  # Chad, 2026-12-23: the row goes, the recording stays
        import time as _t
        d = os.path.join(ss.DATA, "turntable", "sides"); os.makedirs(d, exist_ok=True)
        at = int(_t.mktime(_t.strptime("2026-12-22 16.18.00", "%Y-%m-%d %H.%M.%S")))
        for ext in (".flac", ".json", ".wave.json"):
            open(os.path.join(d, "2026-12-22 16.18.56" + ext), "w").close()
        ss.kv_set("tt_signal", [{"at": at, "title": "Millions Now Living Will Never Die", "side": "B"}])
        self.assertEqual(ss.turntable_side_note({"at": at, "remove": True}), {"ok": True})
        self.assertEqual(len(os.listdir(d)), 3)
        self.assertEqual(ss.kv_get("tt_signal"), [])


if __name__ == "__main__":
    unittest.main()
