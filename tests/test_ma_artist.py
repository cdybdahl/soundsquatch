"""Music Assistant: the service is a provider that lists an artist's albums (never a podcast or radio one, whatever
the order), and a story comes as plain paragraphs."""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import backend_ma


class Fake:
    def call(self, command, **args):
        assert command == "providers"
        return [{"type": "music", "domain": "podcast_index", "instance_id": "podcast_index", "name": "Podcast Index", "supported_features": ["search", "browse"]},
                {"type": "music", "domain": "tunein", "instance_id": "tunein", "name": "TuneIn", "supported_features": ["library_radios"]},
                {"type": "metadata", "domain": "lastfm_recommendations", "instance_id": "lastfm", "name": "Last.fm", "supported_features": ["similar_artists"]},
                {"type": "music", "domain": "spotify", "instance_id": "spotify--x", "name": "Spotify", "supported_features": ["artist_albums", "search"]}]


class Artist(unittest.TestCase):
    def test_service_lists_albums(self):
        was = backend_ma.client
        backend_ma.client, backend_ma._providers[:] = (lambda: Fake()), [0, []]
        try:
            self.assertEqual([p["name"] for p in backend_ma.streaming_providers()], ["Spotify"])
            self.assertEqual(backend_ma.Service().label, "Spotify")
        finally:
            backend_ma.client, backend_ma._providers[:] = was, [0, []]

    def test_scrobblers(self):
        class F:
            def call(self, command, **args):
                return [{"domain": "lastfm_scrobble", "name": "LastFM Scrobbler"}, {"domain": "lastfm_recommendations", "name": "Last.fm"}, {"domain": "qobuz", "name": "Qobuz"}]
        was = backend_ma.client
        backend_ma.client = lambda: F()
        try:
            self.assertEqual(backend_ma.scrobblers(), ["LastFM Scrobbler"])  # Last.fm's similar artists aren't scrobbling
        finally:
            backend_ma.client = was

    def test_plain_story(self):
        got = backend_ma.plain_text("<p>Tortoise &amp; friends.<em>Pitchfork</em> says so.</p><p>Second.</p>")
        self.assertEqual(got, "Tortoise & friends.Pitchfork says so.\n\nSecond.")


if __name__ == "__main__":
    unittest.main()
