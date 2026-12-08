"""Playlists with Music Assistant: its library's, then each streaming service's own that aren't in the library (a
tester's Spotify playlists never showed: whether a service's playlists come into the library is that service's setting
in Music Assistant). A service's own lists by name and source, its tracks read from the service, and plays by its address."""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import backend_ma

SPOT = "spotify--abc"


class Fake:
    def __init__(self):
        self.played = []

    def call(self, command, **args):
        if command == "providers":
            return [{"type": "music", "domain": "spotify", "instance_id": SPOT, "name": "Spotify", "supported_features": ["artist_albums"]},
                    {"type": "music", "domain": "filesystem_smb", "instance_id": "fs", "name": "Files", "supported_features": ["artist_albums"]}]
        if command == "music/playlists/library_items":
            return [{"item_id": "3", "name": "cabin", "provider": "library", "provider_mappings": [{"provider_domain": "qobuz"}]}]
        if command == "music/browse":
            assert args["path"] == SPOT + "://playlists", args
            return [{"name": "..", "path": "root"},
                    {"media_type": "playlist", "name": "Road trip", "uri": SPOT + "://playlist/37i9", "item_id": "37i9", "provider": SPOT},
                    {"media_type": "playlist", "name": "Synced one", "uri": "library://playlist/3", "item_id": "3", "provider": "library"}]
        if command == "music/playlists/playlist_tracks":
            assert (args["item_id"], args["provider_instance_id_or_domain"]) == ("37i9", SPOT), args
            return [{"uri": SPOT + "://track/1", "name": "Song", "duration": 200, "artists": [{"name": "Band"}], "album": {"name": "LP"}}]
        if command == "player_queues/play_media":
            self.played.append(args["media"])
            return None
        if command == "player_queues/play_index":
            return None
        raise AssertionError(command)


class SourcePlaylists(unittest.TestCase):
    def setUp(self):
        self.was, self.fake = backend_ma.client, Fake()
        backend_ma.client = lambda: self.fake
        backend_ma._providers[:] = [0, []]
        backend_ma._source_pls[:] = [0, {}]

    def tearDown(self):
        backend_ma.client = self.was

    def test_listed_read_and_played(self):
        got = backend_ma.lms("", ["playlists", "0", "500"])["playlists_loop"]
        self.assertEqual([(p["playlist"], p.get("source", "")) for p in got], [("cabin", ""), ("Road trip", "Spotify")])  # the synced one once
        sid = got[1]["id"]
        tracks = backend_ma.lms("", ["playlists", "tracks", "0", "12", f"playlist_id:{sid}"])["playlisttracks_loop"]
        self.assertEqual([t["title"] for t in tracks], ["Song"])
        backend_ma.lms("aa:bb:cc:dd:ee:ff", ["playlistcontrol", "cmd:load", f"playlist_id:{sid}", "play_index:0"])
        self.assertEqual(self.fake.played, [SPOT + "://playlist/37i9"])

    def test_not_changed_here(self):
        sid = backend_ma.lms("", ["playlists", "0", "500"])["playlists_loop"][1]["id"]
        self.assertEqual(backend_ma.lms("", ["playlists", "delete", f"playlist_id:{sid}"]), {})  # nothing asked of Music Assistant


if __name__ == "__main__":
    unittest.main()
