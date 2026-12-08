"""A streaming service's playlist the server keeps a copy of: known by its address (Lyrion's Qobuz, TIDAL and Spotty
plugins import them as "Qobuz: name"), shown by its own name and marked From Qobuz; the house's own left alone; Music
Assistant's says its service itself. Only Qobuz's were known before (by name, in the app)."""
import os, sys, tempfile, unittest
os.environ["SOUNDSQUATCH_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402


class PlaylistSource(unittest.TestCase):
    def test_sources(self):
        f = ss.playlist_source
        self.assertEqual(f({"playlist": "Qobuz: cabin", "url": "qobuz://6944857.qbz"}), ("Qobuz", "cabin"))
        self.assertEqual(f({"playlist": "TIDAL: Road trip", "url": "tidal://playlist:9f1c-22"}), ("TIDAL", "Road trip"))
        self.assertEqual(f({"playlist": "Spotify: Mix: Summer", "url": "spotify:playlist:37i9"}), ("Spotify", "Mix: Summer"))
        self.assertEqual(f({"playlist": "Qobuz: kept by hand", "url": "file:///playlists/x.m3u"}), ("", "Qobuz: kept by hand"))
        self.assertEqual(f({"playlist": "Road trip", "source": "Spotify"}), ("Spotify", "Road trip"))


    def test_what_may_be_done(self):
        self.assertEqual(ss.playlist_can({"playlist": "Mine"}, ""), ["add", "remove", "move", "rename", "delete"])
        self.assertEqual(ss.playlist_can({"playlist": "Qobuz: cabin"}, "Qobuz"), [])  # Lyrion's copy: the next import would undo it
        self.assertEqual(ss.playlist_can({"playlist": "Road trip", "can": ["add", "remove"]}, "Spotify"), ["add", "remove"])  # Music Assistant says


if __name__ == "__main__":
    unittest.main()
