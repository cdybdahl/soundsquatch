"""Music Assistant's sleep timer through Lyrion's sleep command: set, cleared with 0, and read back with the room's
status as seconds to go (the app's sleep button shows the minutes left)."""
import os, sys, time, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import backend_ma


class Fake:
    def __init__(self):
        self.calls, self.ends = [], 0

    def call(self, command, **args):
        self.calls.append((command, args))
        if command == "players/sleep_timer/set":
            self.ends = time.time() + args["seconds"]
            return self.ends
        if command == "players/sleep_timer/clear":
            self.ends = 0
            return None
        if command == "players/sleep_timer/get":
            return self.ends
        if command == "player_queues/get":
            return {"state": "playing", "items": 0}
        if command == "players/all":
            return [{"player_id": "p1", "state": "playing", "powered": True, "display_name": "Office"}]
        return None


class Sleep(unittest.TestCase):
    def test_set_read_clear(self):
        fake, was = Fake(), backend_ma.client
        backend_ma.client = lambda: fake
        try:
            backend_ma.lms("p1", ["sleep", "900"])
            self.assertIn(("players/sleep_timer/set", {"player_id": "p1", "seconds": 900}), fake.calls)
            st = backend_ma.status("p1", "-", 1)
            self.assertTrue(895 <= st["will_sleep_in"] <= 900)
            backend_ma.lms("p1", ["sleep", "0"])
            self.assertIn(("players/sleep_timer/clear", {"player_id": "p1"}), fake.calls)
            self.assertNotIn("sleep", backend_ma.status("p1", "-", 1))
        finally:
            backend_ma.client = was


if __name__ == "__main__":
    unittest.main()
