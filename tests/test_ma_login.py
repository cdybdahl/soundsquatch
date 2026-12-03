"""A failed Music Assistant login mustn't stick: the connection was kept after a refused auth (Music Assistant
restarting), so every ask answered "Authentication is required" until Soundsquatch restarted; the token was fine."""
import json, os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import backend_ma


class FakeWS:
    logins = []  # what each new connection's login answers: True, False

    def __init__(self):
        self.ok, self.out = FakeWS.logins.pop(0), []

    def recv(self):
        return self.out.pop(0) if self.out else json.dumps({"server_version": "2.10"})

    def send(self, s):
        m = json.loads(s)
        if m["command"] == "auth":
            r = {"result": {"authenticated": True}} if self.ok else {"error_code": 20, "details": "Authentication failed"}
        elif not self.ok:
            r = {"error_code": 20, "details": "Authentication is required."}
        else:
            r = {"result": ["a player"]}
        self.out.append(json.dumps(dict(r, message_id=m["message_id"])))

    def close(self):
        pass


class Login(unittest.TestCase):
    def setUp(self):
        self.was = backend_ma.websocket.create_connection
        backend_ma.websocket.create_connection = lambda *a, **k: FakeWS()

    def tearDown(self):
        backend_ma.websocket.create_connection = self.was

    def test_refused_login_not_kept(self):
        FakeWS.logins = [False, True]
        c = backend_ma.Client("http://ma:8095", "tok")
        with self.assertRaises(RuntimeError):
            c.call("players/all")  # Music Assistant restarting: refused
        self.assertEqual(c.call("players/all"), ["a player"])  # back: logs in again, and is let in


if __name__ == "__main__":
    unittest.main()
