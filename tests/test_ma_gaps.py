"""Music Assistant as the music server, where it fell short (2026-12-10): a command it refuses or never answers is said
so, never taken for done; the library's songs are found by search; bans reach what its autoplay adds; Save queue
saves; a song's number means the same song after a restart; what plays from outside its queue (Spotify Connect) is
shown, logged and steered; Your songs (favourites, and liked songs on no album here) is a playlist, and the playing
song can be kept there; a station's seeds and songs are found as Lyrion's are.

Run: python3 tests/test_ma_gaps.py (check.py runs it too)."""
import os
import sys
import tempfile
import unittest
from unittest import mock

os.environ["SOUNDSQUATCH_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402

ss.setup()
ma = ss.backend_ma
ROOM = "wiim_uuid:LIVING"


def track(i, name, artist="Placebo", album=None, prov="qobuz--x", fav=False, liked=False):
    return {"item_id": str(i), "name": name, "uri": f"{prov}://track/{i}", "artists": [{"name": artist}], "album": album, "favorite": fav,
            "duration": 200, "provider_mappings": [{"provider_domain": prov.split("--")[0], "provider_instance": prov, "available": True, "in_library": liked}]}


class Fake:
    """Music Assistant, as far as these need it: answers kept per command (a function of its arguments, or a value), and
    every call written down."""

    def __init__(self, **answers):
        self.answers, self.calls = answers, []

    def call(self, command, **args):
        self.calls.append((command, args))
        a = self.answers.get(command)
        if isinstance(a, Exception):
            raise a
        return a(**args) if callable(a) else a

    def sent(self, command):
        return [args for c, args in self.calls if c == command]


class Base(unittest.TestCase):
    def use(self, fake):
        ma.HAND.clear()
        ma._hand_loaded[0] = True
        ma._songs[:] = [0, []]
        ma._providers[:] = [9e12, [{"instance": "qobuz--x", "domain": "qobuz", "name": "Qobuz"}]]
        for p in (mock.patch.object(ma, "client", lambda: fake), mock.patch.object(ma, "ON", True), mock.patch.object(ma, "STORE", {"get": lambda k, d: d, "set": lambda k, v: None})):
            p.start()
            self.addCleanup(p.stop)
        return fake


class Refusals(Base):
    def test_refused_is_raised_with_its_reason(self):
        self.use(Fake(**{"players/cmd/set_members": ma.Refused("players/cmd/set_members: can not be grouped", "Den can not be grouped with Office")}))
        with self.assertRaises(ma.Trouble) as got:
            ss.rpc(ROOM, "sync", "den")
        self.assertEqual(got.exception.said, "Den can not be grouped with Office")

    def test_not_answering_is_raised(self):
        self.use(Fake(**{"players/all": OSError("refused")}))
        with self.assertRaises(ma.Trouble) as got:
            ss.rpc(ROOM, "status", "-", "1")
        self.assertEqual(got.exception.said, "")


class Search(Base):
    def test_songs_by_name(self):
        f = self.use(Fake(**{"music/tracks/library_items": [track(1, "A Winner Needs a Wand")]}))
        got = ss.rpc("", "titles", "0", "30", "search:wand", "tags:alJ")
        self.assertEqual([t["title"] for t in got["titles_loop"]], ["A Winner Needs a Wand"])
        self.assertEqual(f.sent("music/tracks/library_items")[0]["search"], "wand")


class Numbers(Base):
    def test_a_number_outlasts_a_restart(self):
        self.use(Fake())
        n = ma.song_id("qobuz--x://track/7")
        ma._uris.clear()  # the server started again
        self.assertEqual(ma.uri_of(n), "qobuz--x://track/7")
        self.assertEqual(ma.song_id("qobuz--x://track/7"), n)
        self.assertNotEqual(ma.song_id("qobuz--x://track/8"), n)


class Bans(Base):
    def queue(self, autoplay=True):
        items = [{"queue_item_id": q, "media_item": track(i, t, a)} for q, i, t, a in
                 (("h1", 1, "Mine", "Wilco"), ("h2", 2, "Also mine", "Helloween"), ("r1", 3, "Its", "Helloween"), ("r2", 4, "Its too", "Low"))]
        return Fake(**{"player_queues/get": {"dont_stop_the_music_enabled": autoplay, "items": 4, "current_index": 0, "state": "playing"},
                       "player_queues/items": lambda **a: items[a.get("offset", 0):a.get("offset", 0) + a.get("limit", 1000)]})

    def test_autoplays_songs_are_what_wasnt_put_on_by_hand(self):
        self.use(self.queue())
        ma.HAND[ROOM] = {"h1", "h2"}
        self.assertEqual(ma.autoplay_uris(ROOM), {"qobuz--x://track/3", "qobuz--x://track/4"})

    def test_no_autoplay_nothing_is_its(self):
        self.use(self.queue(autoplay=False))
        self.assertEqual(ma.autoplay_uris(ROOM), set())

    def test_put_on_by_hand_is_noted(self):
        ids = [["h1"], ["h1", "h2", "h3"]]
        f = self.use(Fake(**{"player_queues/play_media": None, "player_queues/items": lambda **a: [{"queue_item_id": q} for q in ids[0]]}))
        ma.enqueue(ROOM, "library://album/1", "replace")
        self.assertEqual(ma.HAND[ROOM], {"h1"})
        ids[0] = ids[1]
        ma.HAND[ROOM] = {"h1"}
        f.answers["player_queues/items"] = (lambda seq: lambda **a: [{"queue_item_id": q} for q in seq.pop(0)])([["h1"], ["h1", "h2", "h3"]])
        ma.enqueue(ROOM, "qobuz--x://track/9", "add")
        self.assertEqual(ma.HAND[ROOM], {"h1", "h2", "h3"})

    def test_the_sweep_takes_a_banned_artist_the_autoplay_added(self):
        st = {"mode": "play", "playlist_cur_index": 0, "playlist_loop": [
            {"playlist index": 0, "url": "a", "title": "Mine", "artist": "Wilco"},
            {"playlist index": 1, "url": "b", "title": "Also mine", "artist": "Helloween"},
            {"playlist index": 2, "url": "c", "title": "Its", "artist": "Helloween"}]}
        sent = []
        with ss.db_lock, ss.db() as c:
            c.execute("delete from bans")
            c.execute("insert into bans values ('artist', 'helloween', 'Helloween', 0)")
        with mock.patch.object(ss, "rpc", lambda p, *c, **k: st if c[0] == "status" else sent.append(c)):
            ss.sweep_room(ROOM, {"c"})
        self.assertEqual(sent, [("playlist", "delete", "2")])  # the one put on by hand plays


class SaveQueue(Base):
    def test_saved(self):
        f = self.use(Fake(**{"player_queues/items": [{"media_item": track(1, "x")}, {"media_item": track(2, "y")}],
                             "music/playlists/create_playlist": {"item_id": 12}, "music/playlists/add_playlist_tracks": None}))
        ss.rpc(ROOM, "playlist", "save", "Tuesday", "silent:1")
        self.assertEqual(f.sent("music/playlists/create_playlist")[0]["name"], "Tuesday")
        self.assertEqual(f.sent("music/playlists/add_playlist_tracks")[0]["uris"], ["qobuz--x://track/1", "qobuz--x://track/2"])


OUTSIDE = {"player_id": ROOM, "display_name": "Living Room", "active_source": "spotify_connect--abc", "playback_state": "playing", "powered": True,
           "current_media": {"uri": "spotify://track/xyz", "title": "Phalene III", "artist": "Placebo", "album": "Lost & Found", "duration": 543, "elapsed_time": 10,
                             "elapsed_time_last_updated": None, "image_url": "http://ma:8095/imageproxy/1"},
           "source_list": [{"id": "spotify_connect--abc", "name": "Spotify Connect", "can_seek": True, "can_next_previous": True}]}


class Outside(Base):
    def fake(self):
        return Fake(**{"players/all": [OUTSIDE], "player_queues/get": {"state": "idle", "items": 0}, "players/sleep_timer/get": 0, "player_queues/all": [{"queue_id": ROOM, "state": "idle"}],
                       "players/cmd/next": None, "players/cmd/pause": None, "player_queues/next": None})

    def test_shown(self):
        self.use(self.fake())
        st = ss.rpc(ROOM, "status", "-", "12")
        self.assertEqual((st["mode"], st["playlist_loop"][0]["title"], st["playlist_loop"][0]["through"]), ("play", "Phalene III", "Spotify Connect"))

    def test_logged(self):
        self.use(self.fake())
        self.assertEqual(ma.snapshot()[ROOM], ("play", "spotify://track/xyz"))

    def test_steered_by_the_players_own_buttons(self):
        f = self.use(self.fake())
        ss.rpc(ROOM, "playlist", "index", "+1")
        ss.rpc(ROOM, "pause", "1")
        self.assertEqual([c for c, _ in f.calls if c.startswith("players/cmd") or c.startswith("player_queues/n")], ["players/cmd/next", "players/cmd/pause"])

    def test_a_group_member_is_not_outside(self):
        lead = dict(OUTSIDE, player_id="lead", active_source="lead", current_media={"title": "x", "queue_item_id": "q"})
        member = dict(OUTSIDE, active_source="lead", synced_to="lead")
        self.assertIsNone(ma._outside(member, [lead, member]))


class YourSongs(Base):
    def fake(self):
        on_album = {"item_id": "5", "provider": "library"}
        lib = {"fav": [track(1, "Liked here", fav=True, album=on_album)],
               "qobuz--x": [track(2, "Liked on Qobuz", liked=True), track(3, "Liked, its album here too", album=on_album, liked=True), track(1, "Liked here", fav=True, album=on_album)]}
        return Fake(**{"music/tracks/library_items": lambda **a: (lib["fav"] if a.get("favorite") else lib.get(a.get("provider"), [])) if not a.get("offset") else [],
                       "music/playlists/library_items": [], "music/browse": [], "music/favorites/remove_item": None, "music/library/remove_item": None,
                       "music/item_by_uri": track(9, "Playing", fav=False), "music/favorites/add_item": None})

    def test_listed_first(self):
        self.use(self.fake())
        got = ss.rpc("", "playlists", "0", "500")["playlists_loop"]
        self.assertEqual((got[0]["id"], got[0]["count"]), ("songs", 3))
        self.assertEqual([t["title"] for t in ss.rpc("", "playlists", "tracks", "0", "100", "playlist_id:songs")["playlisttracks_loop"]], ["Liked here", "Liked on Qobuz", "Liked, its album here too"])

    def test_taken_out(self):
        f = self.use(self.fake())
        ss.rpc("", "playlists", "edit", "cmd:delete", "playlist_id:songs", "index:0")  # a favourite here: no longer one, its file left in the library
        self.assertEqual((len(f.sent("music/favorites/remove_item")), len(f.sent("music/library/remove_item"))), (1, 0))
        ma._songs[0] = 0
        ss.rpc("", "playlists", "edit", "cmd:delete", "playlist_id:songs", "index:1")  # liked on Qobuz: out of the library (and so off Qobuz's)
        self.assertEqual(f.sent("music/library/remove_item")[0]["library_item_id"], "2")

    def test_the_playing_song_kept(self):
        f = self.use(self.fake())
        got = ss.keep_from_log({"url": "qobuz--x://track/9", "player": ROOM, "via": "playing"})
        self.assertEqual((got["song"], got["result"]), ("Playing", "added"))
        self.assertEqual(f.sent("music/favorites/add_item")[0]["item"], "qobuz--x://track/9")


class Pages(unittest.TestCase):
    def test_a_service_playlist_and_your_songs_open(self):  # their pages asked for an int: a ValueError
        self.assertEqual([ss.playlist_ref(v) for v in ("songs", "s1a2b3c4d5e6", "12", "x'; --")], ["songs", "s1a2b3c4d5e6", 12, 0])


class Stations(Base):
    def test_seeds_and_their_songs(self):
        self.use(Fake(**{"music/search": {"artists": [{"item_id": "40", "provider": "library", "name": "Low"}]},
                         "music/artists/artist_tracks": [track(1, "Words", "Low", prov="library")]}))
        found = ss.rpc("", "artists", "0", "20", "search:Low")["artists_loop"]
        self.assertEqual(found, [{"id": 40, "artist": "Low"}])
        self.assertEqual([t["url"] for t in ss.rpc("", "titles", "0", "2000", "artist_id:40", "tags:ula")["titles_loop"]], ["library://track/1"])


if __name__ == "__main__":
    unittest.main()
