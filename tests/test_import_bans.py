"""The one-time import of banned artists and tracks from Home Assistant's lists: a house without those lists (every
house but the first) is done once Home Assistant has answered, not asked again every half minute (a tester's HA log
filled with "todo.banned_artists" errors, 0.20); a Home Assistant not answering is asked again.

Run: python3 tests/test_import_bans.py (check.py runs it too)."""
import io
import os
import sys
import tempfile
import unittest
import urllib.error

os.environ["SOUNDSQUATCH_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402

ss.setup()


class ImportBans(unittest.TestCase):
    def setUp(self):
        ss.kv_set("bans_imported", False)
        ss.settings["features"]["home_assistant"] = True
        self.calls = []
        self.real = ss.ha_call

    def tearDown(self):
        ss.ha_call = self.real

    def test_missing_lists_are_done_once(self):
        def ha(path, data, timeout=30):
            self.calls.append(data["entity_id"])
            raise urllib.error.HTTPError(path, 400, "Referenced entities are missing", {}, io.BytesIO(b""))
        ss.ha_call = ha
        ss.import_bans()
        ss.import_bans()
        self.assertEqual(self.calls, ["todo.banned_artists", "todo.banned_tracks"])  # asked once, not again
        self.assertTrue(ss.kv_get("bans_imported"))

    def test_not_answering_is_tried_again(self):
        def ha(path, data, timeout=30):
            self.calls.append(data["entity_id"])
            raise urllib.error.URLError("timed out")
        ss.ha_call = ha
        ss.import_bans()
        ss.import_bans()
        self.assertEqual(len(self.calls), 2)
        self.assertFalse(ss.kv_get("bans_imported"))

    def test_one_list_there_one_not(self):
        def ha(path, data, timeout=30):
            if data["entity_id"] == "todo.banned_tracks":
                raise urllib.error.HTTPError(path, 400, "missing", {}, io.BytesIO(b""))
            return {"service_response": {"todo.banned_artists": {"items": [{"summary": "Nickelback"}]}}}
        ss.ha_call = ha
        ss.import_bans()
        self.assertEqual([b["label"] for b in ss.bans() if b["kind"] == "artist"], ["Nickelback"])
        self.assertTrue(ss.kv_get("bans_imported"))


if __name__ == "__main__":
    unittest.main()
