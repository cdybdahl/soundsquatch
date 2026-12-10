"""Several artists of one name on the streaming service (Qobuz lists three Placebos: the London band first, Marc
Moulin's Belgian jazz-funk band among the others): the artist page, its story, photo, similar artists and top songs
are the house's one, the one whose records are on the shelves (or the MusicBrainz artist the house chose); nothing of
theirs on the shelves, the service's first. Both through Lyrion's Qobuz and through Music Assistant.

Run: python3 tests/test_namesake_artist.py (check.py runs it too)."""
import os
import sys
import tempfile
import unittest
from unittest import mock

os.environ["SOUNDSQUATCH_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402

lq, ma = ss.lms_qobuz, ss.backend_ma
PAGES = {0: ["Placebo - Without You I'm Nothing", "Placebo - Meds", "Placebo - Never Let Me Go"],
         1: ["Placebo - Ball of Eyes", "Placebo - 1973", "Placebo - Lost & Found"],
         2: ["Placebo - Some Single"]}


def rpc(player, *cmd):
    item = next(c for c in cmd if str(c).startswith("item_id:"))[8:]
    if item == "0.0.1":
        return {"loop_loop": [{"name": "Placebo", "image": "london.jpg"}, {"name": "Placebo"}, {"name": "Placebo"}, {"name": "Placebo Effect"}]}
    parts = item.split(".")
    if len(parts) == 4:
        return {"loop_loop": [{"name": s} for s in ("Releases", "Songs", "Biography", "Similar Artists")]}
    if len(parts) == 5 and parts[4] == "0":
        return {"loop_loop": [{"id": f"r{k}", "name": n} for k, n in enumerate(PAGES[int(parts[3])])]}
    if len(parts) == 5 and parts[4] == "2":  # Qobuz gives the Belgian band the London band's story, word for word
        return {"loop_loop": [{"name": "Placebo is an alternative rock band from London."}]}
    if len(parts) == 5 and parts[4] == "3":  # made by the name: mostly the same artists, in another order (as Qobuz has them)
        return {"loop_loop": [{"name": n} for n in (["Muse", "Suede", "Garbage", "Ash"] if parts[3] == "0" else ["Suede", "Ash", "Muse", "Hole"])]}
    return {"loop_loop": []}


class Qobuz(unittest.TestCase):
    def page(self, shelves, chosen=set()):
        with mock.patch.object(lq, "rpc", rpc), mock.patch.object(lq, "shelved", lambda n: shelves), mock.patch.object(lq, "chosen", lambda n: chosen):
            return lq.artist_page("Placebo", "aa:bb:cc:dd:ee:ff")

    def test_the_shelves_say_which(self):
        self.assertEqual(self.page(lq.sides("Lost & Found") | lq.sides("Ball of Eyes"))[0], 1)  # Marc Moulin's, not the London band

    def test_a_namesakes_copied_story_left_out(self):
        shelves = lq.sides("Lost & Found")
        with mock.patch.object(lq, "rpc", rpc), mock.patch.object(lq, "shelved", lambda n: shelves), mock.patch.object(lq, "chosen", lambda n: set()):
            got = lq.artist_sheet("Placebo", "aa:bb:cc:dd:ee:ff")
        self.assertEqual((got["bio"], got["similar"]), ("", []))
        self.assertEqual([r["album"] for r in got["releases"]], ["Ball of Eyes", "1973", "Lost & Found"])
        with mock.patch.object(lq, "rpc", rpc), mock.patch.object(lq, "shelved", lambda n: set()), mock.patch.object(lq, "chosen", lambda n: set()):
            got = lq.artist_sheet("Placebo", "aa:bb:cc:dd:ee:ff")  # the London band's own page keeps them
        self.assertEqual((got["bio"][:7], len(got["similar"])), ("Placebo", 4))

    def test_the_house_chose(self):
        self.assertEqual(self.page(set(), lq.sides("Some Single"))[0], 2)

    def test_nothing_of_theirs_the_first(self):
        page = self.page(set())
        self.assertEqual((page[0], page[2]), (0, "london.jpg"))


class Assistant(unittest.TestCase):
    def test_the_shelves_say_which(self):
        albums = {"uk": ["Meds", "Sleeping with Ghosts"], "be": ["Ball of Eyes", "Lost & Found"]}

        class Fake:
            def call(self, command, **a):
                if command == "music/search":
                    return {"artists": [{"name": "Placebo", "item_id": "uk", "provider": "spotify--x", "provider_mappings": []},
                                        {"name": "Placebo", "item_id": "be", "provider": "spotify--x", "provider_mappings": []}]}
                if command == "music/artists/artist_albums":
                    return [{"name": n} for n in albums[a["item_id"]]]
                raise AssertionError(command)
        with mock.patch.object(ma, "client", lambda: Fake()), mock.patch.object(ma, "streaming_providers", lambda: [{"instance": "spotify--x"}]), \
                mock.patch.object(lq, "shelved", lambda n: lq.sides("Lost & Found")), mock.patch.object(lq, "chosen", lambda n: set()):
            self.assertEqual(ma.Service()._streaming_artist("Placebo")[0], "be")

    def test_the_library_link_first(self):
        class Fake:
            def call(self, command, **a):
                assert command == "music/search", command
                return {"artists": [{"name": "Placebo", "item_id": "uk", "provider": "spotify--x", "provider_mappings": []},
                                    {"name": "Placebo", "item_id": "7", "provider": "library", "provider_mappings": [{"item_id": "be", "provider_instance": "spotify--x"}]}]}
        with mock.patch.object(ma, "client", lambda: Fake()), mock.patch.object(ma, "streaming_providers", lambda: [{"instance": "spotify--x"}]):
            self.assertEqual(ma.Service()._streaming_artist("Placebo")[0], "be")


if __name__ == "__main__":
    unittest.main()
