"""Autoplay, Soundsquatch's own radio (autoplay.py), in place of Lyrion's Don't Stop the Music with LastMix (dead since
Last.fm's API went Pro-only). The house's rules, each checked here:
  - an artist from beyond the shelves plays only when the seeds agree on them;
  - the famous ("like" everyone) count for less, and a new artist starts with deeper cuts, not their biggest songs;
  - banned artists and songs never play; "less often" ones seldom do;
  - a song played through rests (14 days), one skipped early twice is held, an artist waits its turn (spacing, a day's cap);
  - Christmas music never, only in December, or any time (the house's choice);
  - a room with its radio on is topped up when two songs or fewer are left, the songs marked as the radio's (bans sweep
    them) with why each came; Lyrion's own radio is handed over, and put back when autoplay is off.

Run: python3 tests/test_autoplay.py (check.py runs it too)."""
import os
import random
import sys
import tempfile
import time
import unittest

os.environ["SOUNDSQUATCH_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import autoplay as ap  # noqa: E402
import soundsquatch as ss  # noqa: E402

ss.setup()
P = "02:5a:00:00:00:02"
OPTS = dict(ap.DEFAULTS)


def lists(table):
    return lambda name: {"lb": table.get(name, [])}


class Rank(unittest.TestCase):
    def test_famous_in_one_source_count_little_there(self):  # Gorillaz in Chill's queue, 2026-12-14
        lb = [["Gorillaz", f"x{i}"] for i in range(60)] + [[f"y{i}", "Kin"] for i in range(2)] + [[f"z{i}"] for i in range(50)]
        qobuz = [[f"q{i}", f"r{i}"] for i in range(1400)] + [["Gorillaz"]] * 20
        per = {"lb": ap.hub_weights(lb), "qobuz": ap.hub_weights(qobuz)}
        flat = ap.hub_weights(lb + qobuz)
        self.assertGreater(flat.get(ap.fold("Gorillaz"), 1), 0.2)  # counted together, they looked ordinary
        seeds = [f"S{i}" for i in range(20)]
        table = {s: ["Gorillaz"] + (["Kin"] if i < 3 else []) for i, s in enumerate(seeds)}
        got = {x["name"]: x["score"] for x in ap.rank(seeds, lists(table), {}, OPTS, hubs=per) if not x.get("seed")}
        self.assertLess(got.get("Gorillaz", 0), got["Kin"])  # twenty loose votes from a hub under three real ones

    def test_beyond_needs_agreement(self):
        table = {"A": ["Mine", "Lonely", "Shared"], "B": ["Shared", "Other"]}
        got = {x["name"]: x for x in ap.rank(["A", "B"], lists(table), {"mine": "Mine", "a": "A", "b": "B"}, OPTS)}
        self.assertIn("Mine", got)  # on the shelves: one seed is enough
        self.assertIn("Shared", got)  # beyond, but both seeds agree
        self.assertNotIn("Lonely", got)  # beyond, one seed only
        self.assertTrue(got["A"].get("seed") and got["B"].get("seed"))  # the seeds play too

    def test_a_long_lists_tail_doesnt_count(self):  # ListenBrainz's 100 for Do Make Say Think ended in The Decemberists (2026-12-15)
        long = ["Kin %d" % i for i in range(99)] + ["The Decemberists"]
        got = [a["name"] for a in ap.rank(["Do Make Say Think"], lists({"Do Make Say Think": long}), {}, dict(OPTS, agree=1))]
        self.assertNotIn("The Decemberists", got)
        self.assertIn("Kin 0", got)

    def test_one_seed_is_enough_alone(self):
        got = [x["name"] for x in ap.rank(["A"], lists({"A": ["Far"]}), {}, OPTS)]
        self.assertIn("Far", got)

    def test_bans_and_leans(self):
        table = {"A": ["X", "Y", "Z"], "B": ["X", "Y", "Z"]}
        got = {x["name"]: x for x in ap.rank(["A", "B"], lists(table), {}, OPTS, bans={ap.fold("Y")}, leans={ap.fold("X"): ap.LESS})}
        self.assertNotIn("Y", got)
        self.assertLess(got["X"]["score"], got["Z"]["score"])  # X was top of both lists; less often puts it under Z

    def test_famous_count_for_less(self):
        # forty lists: "Famous" is in every one, "Kin" in two; in A's and B's lists Famous comes first
        hubs = ap.hub_weights([["Famous", f"n{i}"] for i in range(38)] + [["Famous", "Kin"], ["Famous", "Kin"]])
        self.assertLess(hubs[ap.fold("Famous")], 0.3)
        self.assertGreater(hubs.get(ap.fold("Kin"), 1), 0.9)  # in two lists of forty: hardly marked down
        table = {"A": ["Famous", "Kin"], "B": ["Famous", "Kin"]}
        got = [x["name"] for x in ap.rank(["A", "B"], lists(table), {}, OPTS, hubs=hubs) if not x.get("seed")]
        self.assertEqual(got[0], "Kin")


def songs(artist, n):
    return [{"title": f"{artist} {i}", "artist": artist, "url": f"qobuz://{artist}{i}"} for i in range(n)]


class Pick(unittest.TestCase):
    def ranked(self, *names, mine=False):
        return [{"name": n, "score": 1.0, "agree": 2, "why": ["A", "B"], "sources": ["lb"], "mine": mine} for n in names]

    def test_deeper_cuts(self):
        rules = ap.Rules(dict(OPTS, spacing=0, day_cap=50), [], P)
        got = ap.pick(self.ranked("New"), 20, OPTS, rules, lambda a: [], lambda a: songs(a, 10), rng=random.Random(1))
        titles = {s["title"] for s in got}
        self.assertTrue(titles)
        self.assertFalse(titles & {"New 0", "New 1"})  # the two best-known left out
        self.assertTrue(all(s["outside"] and s["why"].startswith("New to you") for s in got))

    def test_banned_song_never(self):
        rules = ap.Rules(dict(OPTS, spacing=0, day_cap=50), [], P)
        got = ap.pick(self.ranked("New"), 20, dict(OPTS, deep=False), rules, lambda a: [], lambda a: songs(a, 3),
                      song_weight=lambda s: 0 if s["title"] == "New 1" else 1, rng=random.Random(2))
        self.assertNotIn("New 1", [s["title"] for s in got])

    def test_rest_hold_and_spacing(self):
        now = time.time()
        plays = [{"player": P, "started": now - 3 * 86400, "played": 200, "title": "Mine 0", "artist": "Mine", "outcome": "finished"},
                 {"player": P, "started": now - 20 * 86400, "played": 10, "title": "Mine 1", "artist": "Mine", "outcome": "skipped"},
                 {"player": P, "started": now - 10 * 86400, "played": 12, "title": "Mine 1", "artist": "Mine", "outcome": "skipped"}]
        rules = ap.Rules(dict(OPTS, spacing=0, day_cap=50), plays, P)
        self.assertFalse(rules.song_ok("Mine", "Mine 0"))  # played through three days ago: resting
        self.assertTrue(rules.song_ok("Mine", "Mine 1"))  # skipped early twice: still allowed (never a ban)…
        self.assertLess(rules.song_factor("Mine", "Mine 1"), 0.2)  # …but much less likely
        self.assertEqual(rules.song_factor("Mine", "Mine 2"), 1)
        self.assertLess(rules.artist_factor("Mine"), 1)  # and its artist a little less
        spaced = ap.Rules(dict(OPTS, spacing=2), [], P, upcoming=[{"artist": "Mine", "title": "x"}])
        self.assertFalse(spaced.artist_ok("Mine"))  # still to play: too soon for another
        self.assertTrue(spaced.artist_ok("Other"))

    def test_christmas_only_in_december(self):
        rules = ap.Rules(OPTS, [], P)
        self.assertFalse(rules.song_ok("Band", "Merry Christmas Everyone", month=7))
        self.assertTrue(rules.song_ok("Band", "Merry Christmas Everyone", month=12))
        self.assertTrue(rules.song_ok("Band", "Holiday", month=7))  # Green Day's isn't one

    def test_christmas_never_or_any_time(self):
        never = ap.Rules(dict(OPTS, xmas="never"), [], P)
        self.assertFalse(never.song_ok("Band", "Merry Christmas Everyone", month=12))  # not even in December
        self.assertTrue(never.song_ok("Band", "Holiday", month=12))
        self.assertTrue(ap.Rules(dict(OPTS, xmas="always"), [], P).song_ok("Band", "Jingle Bell Rock", month=7))
        self.assertFalse(ap.Rules(dict(OPTS, xmas=True), [], P).song_ok("Band", "Jingle Bell Rock", month=7))  # an old switch: December only

    def test_shelves_only_when_nothing_beyond(self):
        rules = ap.Rules(dict(OPTS, spacing=0, day_cap=50), [], P)
        got = ap.pick(self.ranked("Mine", mine=True), 4, OPTS, rules, lambda a: songs(a, 6), lambda a: self.fail("no service asked"), rng=random.Random(3))
        self.assertEqual(len(got), 4)
        self.assertTrue(all(not s["outside"] for s in got))


class Skips(unittest.TestCase):
    def test_skips_fade(self):
        now = time.time()
        fresh = ap.Rules(OPTS, [{"player": P, "started": now - 86400, "played": 5, "title": "S", "artist": "A", "outcome": "skipped"}], P)
        old = ap.Rules(OPTS, [{"player": P, "started": now - 270 * 86400, "played": 5, "title": "S", "artist": "A", "outcome": "skipped"}], P)
        self.assertLess(fresh.song_factor("A", "S"), old.song_factor("A", "S"))
        self.assertGreater(old.song_factor("A", "S"), 0.85)  # nine months on: nearly forgiven

    def test_late_skip_and_burst_dont_count(self):
        now = time.time()
        late = ap.Rules(OPTS, [{"player": P, "started": now - 86400, "played": 200, "title": "S", "artist": "A", "outcome": "skipped"}], P)
        self.assertEqual(late.song_factor("A", "S"), 1)  # heard most of it: not a judgement
        run = [{"player": P, "started": now - 100 + i * 5, "played": 3, "title": f"S{i}", "artist": "A", "outcome": "skipped"} for i in range(4)]
        flick = ap.Rules(OPTS, run, P)
        self.assertEqual(flick.song_factor("A", "S0"), 1)  # four in twenty seconds: running through the queue
        self.assertEqual(flick.artist_factor("A"), 1)


class Room:
    """A pretend Lyrion room: its queue, its radio pref."""

    def __init__(self, n, cur):
        self.q = [{"playlist index": i, "artist": "Seed", "title": f"Seed song {i}", "url": f"file:///seed{i}"} for i in range(n)]
        self.cur, self.pref, self.added = cur, "PLUGIN_LASTMIX_DSTM_ITEM", []

    def rpc(self, player, *cmd, **kw):
        if cmd[:1] == ("players",):
            return {"players_loop": [{"playerid": P}]}
        if cmd[:2] == ("playerpref", ss.DSTM):
            if cmd[2] == "?":
                return {"_p2": self.pref}
            self.pref = cmd[2]
            return {}
        if cmd[:1] == ("status",):
            start = 0 if cmd[1] == "-" else int(cmd[1])
            return {"mode": "play", "playlist_tracks": len(self.q), "playlist_cur_index": self.cur, "playlist_loop": self.q[start:start + int(cmd[2])]}
        if cmd[:2] == ("playlistcontrol", "cmd:add"):
            tid = cmd[2].split(":")[1]
            self.added.append(tid)
            self.q.append({"playlist index": len(self.q), "artist": "Mine", "title": tid, "url": f"file:///{tid}"})
        if cmd[:2] == ("playlist", "add"):
            self.added.append(cmd[2])
            self.q.append({"playlist index": len(self.q), "artist": "New", "title": cmd[2], "url": cmd[2]})
        return {}


class Keeper(unittest.TestCase):
    def setUp(self):
        real = {k: getattr(ss, k) for k in ("rpc", "best_tracks", "ap_service_songs", "ap_lists", "svc", "ap_plays")}
        self.addCleanup(lambda: [setattr(ss, k, v) for k, v in real.items()])
        self.room = Room(6, 4)  # one song left after the one playing
        ss.rpc = self.room.rpc
        ss.svc = lambda: True
        ss.ap_plays = lambda days: []
        ss.ap_lists = lambda name: {"lb": ["Mine", "New"]} if name == "Seed" else {}
        ss.best_tracks = lambda a, n, rng, not_from=(), full=False: [{"track_id": 100 + i, "title": f"Mine {i}", "artist": a} for i in range(6)] if a == "Mine" else []
        ss.ap_service_songs = lambda a, player="": songs(a, 6) if a == "New" else []
        with ss.lib_lock:
            self.shelf = dict(ss.library.get("artists") or {})
            ss.library["artists"] = {"mine": {"name": "Mine"}, "seed": {"name": "Seed"}}; ss.library["albums"] = [[1, "Theirs", "Mine", 2000, "", 0, "CD", 0, [], "local", [], 0]]  # loaded: Squatchmix waits for it
        self.addCleanup(lambda: ss.library.__setitem__("artists", self.shelf))
        ss.settings["autoplay"] = dict(ap.DEFAULTS, spacing=0, day_cap=50)
        ss.autoplay_sessions.clear()
        ss.shelf_sessions.clear()
        ss.radio_added.clear()
        ss.kv_set("autoplay_rooms", {})
        ss.kv_set("autoplay_dstm_was", {})

    def test_lyrion_radio_left_alone(self):
        ss.ap_lyrion_radio()  # the room's own radio stays (tests/test_dstm_hands_off.py has the put-back)
        self.assertEqual(self.room.pref, "PLUGIN_LASTMIX_DSTM_ITEM")
        self.assertFalse(ss.ap_rooms().get(P))

    def test_tops_up_a_room_with_radio_on(self):
        ss.kv_set("autoplay_rooms", {P: True})
        ss.ap_keep_once()
        self.assertEqual(len(self.room.added), ss.AP_FILL)
        why = ss.kv_get("autoplay_why", {})
        new = [t["url"] for t in self.room.q[6:]]
        self.assertTrue(all(u in ss.radio_added[P] for u in new))  # the radio's: bans sweep them
        self.assertTrue(all(why.get(u) for u in new))
        ss.ap_keep_once()  # now plenty left: nothing more
        self.assertEqual(len(self.room.added), ss.AP_FILL)

    def test_banned_artist_never_added(self):
        ss.kv_set("autoplay_rooms", {P: True})
        with ss.db_lock, ss.db() as c:
            c.execute("insert or replace into bans values ('artist', ?, 'New', 0)", (ss.ban_key("artist", "New"),))
        self.addCleanup(lambda: ss.db().execute("delete from bans").connection.commit())
        ss.ap_keep_once()
        self.assertFalse([a for a in self.room.added if "New" in a])

    def test_history_says_why(self):
        ss.kv_set("autoplay_rooms", {P: True})
        ss.ap_keep_once()
        new = self.room.q[6]
        log = os.path.join(tempfile.mkdtemp(), "log.db")
        import sqlite3
        c = sqlite3.connect(log)
        c.execute("create table plays (started real, room text, title text, artist text, album text, outcome text, played real, duration real, who text, library integer, url text)")
        now = time.time()
        c.execute("insert into plays values (?, 'Den', ?, ?, '', 'finished', 200, 200, '', 0, ?)", (now + 60, new["title"], new["artist"], new["url"]))
        c.execute("insert into plays values (?, 'Den', 'Seed song 1', 'Seed', '', 'finished', 200, 200, '', 1, 'file:///seed1')", (now + 400,))
        c.execute("insert into plays values (?, 'Den', ?, ?, '', 'finished', 200, 200, '', 0, ?)", (now - 3 * 86400, new["title"], new["artist"], new["url"]))  # before autoplay chose it
        c.commit(); c.close()
        real = ss.LOG_DB
        ss.LOG_DB = log
        self.addCleanup(lambda: setattr(ss, "LOG_DB", real))
        plays = {(p["title"], p["t"] > now - 86400): p["why"] for p in ss.history(7)["plays"]}
        self.assertTrue(plays[(new["title"], True)])  # autoplay's: why it came
        self.assertEqual(plays[("Seed song 1", True)], "")  # chosen by a person
        self.assertEqual(plays[(new["title"], False)], "")  # the same song, played days before autoplay chose it

    def test_radio_off_leaves_the_queue(self):
        ss.ap_keep_once()
        self.assertEqual(self.room.added, [])

    def test_less_often_is_remembered(self):
        out = ss.lean({"kind": "artist", "artist": "New", "way": "less"})
        self.assertEqual(out["leans"][0]["way"], "less")
        ss.lean({"kind": "artist", "artist": "New", "way": "none"})
        self.assertEqual(ss.leans_list(), [])


class Holes(unittest.TestCase):
    """2026-12-14, the office: Parquet Courts twice four songs apart, and Chill drifting to The Strokes."""
    def test_playing_song_counts_as_heard(self):  # the log has it only once it ends
        rules = ap.Rules(OPTS, [], P, upcoming=[{"artist": "Parquet Courts", "title": "Tenderness"}])
        self.assertFalse(rules.artist_ok("Parquet Courts"))
        src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "soundsquatch.py")).read()
        self.assertIn("played, upcoming = ap_queue_split(st)", src[src.index("def ap_keep_once("):])
        self.assertEqual([t["artist"] for t in ss.ap_queue_split({"playlist_cur_index": "1", "playlist_loop": [
            {"playlist index": 0, "artist": "A"}, {"playlist index": 1, "artist": "Parquet Courts"}]})[1]], ["Parquet Courts"])

    def test_song_just_ended_counts_before_the_log_has_it(self):
        """2026-12-16, the living room: Just for Us ended, a refill a second later (the log not written yet) queued
        Francis and the Lights again six songs on."""
        st = {"playlist_cur_index": "10", "playlist_loop": [{"playlist index": i, "artist": a, "title": a} for i, a in enumerate(
            ["Mogwai", "Tortoise", "Bon Iver", "Lush", "S. Carey", "Neil Halstead", "The Jesus & Mary Chain", "Damon & Naomi", "Foxygen",
             "Francis and the Lights", "Fridge", "Bowery Electric", "sleepmakeswaves", "Mogwai", "Helios"])]}
        played, upcoming = ss.ap_queue_split(st)
        self.assertEqual([t["artist"] for t in upcoming][:1], ["Fridge"])
        log = [{"player": P, "started": time.time() - 3000 + i * 200, "played": 200, "title": a, "artist": a, "album": "", "outcome": "finished"}
               for i, a in enumerate(["Mogwai", "Tortoise", "Bon Iver", "Lush", "S. Carey", "Neil Halstead", "The Jesus & Mary Chain", "Damon & Naomi", "Foxygen"])]
        rules = ap.Rules(OPTS, log, P, upcoming, played=played)
        self.assertFalse(rules.artist_ok("Francis and the Lights"))
        self.assertFalse(rules.song_ok("Francis and the Lights", "Francis and the Lights"))  # nor the song itself
        self.assertEqual(rules.today.get(ap.fold("Foxygen")), 1)  # the log counts the day; the queue only spaces

    def test_room_radio_seeded_by_what_someone_put_on(self):
        ss.radio_added[P] = {"qobuz://strokes", "qobuz://gorillaz"}
        st = {"playlist_cur_index": "3", "playlist_loop": [
            {"playlist index": 0, "artist": "Acetone", "url": "file:///acetone"},
            {"playlist index": 1, "artist": "Luna", "url": "file:///luna"},
            {"playlist index": 2, "artist": "The Strokes", "url": "qobuz://strokes"},
            {"playlist index": 3, "artist": "Gorillaz", "url": "qobuz://gorillaz"}]}
        self.assertEqual(ss.ap_room_seeds(st, P), ["Luna", "Acetone"])
        ss.radio_added[P] = {"file:///acetone", "file:///luna", "qobuz://strokes", "qobuz://gorillaz"}
        self.assertEqual(ss.ap_room_seeds(st, P)[0], "Gorillaz")  # all the radio's: its own, as before
        ss.radio_added.pop(P)

    def test_station_survives_a_restart(self):
        ss.autoplay_sessions[P] = {"station": "chill", "seeds": ["Acetone"], "at": 1}
        ss.sessions_keep()
        ss.autoplay_sessions.clear()
        ss.sessions_load()
        self.assertEqual(ss.autoplay_sessions[P]["station"], "chill")
        ss.autoplay_sessions.clear()


class Familiar(unittest.TestCase):
    """Discovery isn't the famous you've passed on: Gorillaz (395k listeners, 19 of your scrobbles in fifteen years),
    Mumford & Sons, Coldplay came in as "new to you" in Chill (2026-12-14)."""
    KNOWN = {"gorillaz": (19, 395188), "coldplay": (0, 452334), "hammock": (5, 66767), "ray lamontagne": (49, 117682), "szjerdene": (0, 2854)}

    def test_who_is_new(self):
        self.assertEqual(ap.familiar(19, 395188), "passed")
        self.assertEqual(ap.familiar(0, 452334), "avoided")
        self.assertEqual(ap.familiar(0, 2854), "new")
        self.assertEqual(ap.familiar(5, 66767), "heard")  # not famous: a few plays aren't a verdict
        self.assertEqual(ap.familiar(49, 117682), "heard")
        self.assertEqual(ap.familiar(0, None), "new")  # fame unknown: no judgement
        self.assertEqual(ap.familiar(0, 135658), "avoided")  # Ed Sheeran, in Chill as "new to you" (2026-12-14)

    def test_passed_on_never_picked(self):
        names = ["Gorillaz", "Coldplay", "Hammock", "Ray LaMontagne", "Szjerdene"]
        table = {"A": names, "B": names}
        known = lambda k: self.KNOWN.get(k, (0, None))
        ranked = ap.rank(["A", "B"], lists(table), {"a": "A", "b": "B"}, dict(OPTS, outside=100), known=known)
        left = {x["name"] for x in ranked if x.get("left")}
        self.assertEqual(left, {"Gorillaz", "Coldplay"})
        rules = ap.Rules(dict(OPTS, day_cap=99, spacing=0), [], P)
        songs = lambda a: [{"url": f"q://{a}/{i}", "title": f"{a} {i}"} for i in range(6)]
        got = ap.pick(ranked, 30, dict(OPTS, outside=100, deep=False), rules, lambda a: [], songs, rng=random.Random(1))
        self.assertFalse({s["artist"] for s in got} & left)
        heard = next(s for s in got if s["artist"] == "Ray LaMontagne")
        self.assertTrue(heard["why"].startswith("Heard before"))


class Sprawl(unittest.TestCase):
    """A big station (Chill: 34 seeds) brought the broad middle: Mumford & Sons, The Lumineers, loosely like many seeds."""
    def test_close_to_a_few_beats_loosely_like_many(self):
        seeds = [f"S{i}" for i in range(20)]
        filler = [f"f{j}" for j in range(8)]
        table = {s: filler + ["Middle"] for s in seeds}  # at the foot of twenty lists
        table["S0"] = ["Mood"] + filler
        table["S1"] = ["Mood"] + filler
        got = [x["name"] for x in ap.rank(seeds, lists(table), {}, OPTS) if x["name"] in ("Mood", "Middle")]
        self.assertEqual(got[0], "Mood")

    def test_the_session_seeds_count_double(self):
        table = {"A": ["X", "Y"], "B": ["X", "Y"], "C": ["Y", "X"], "D": ["Y", "X"]}
        plain = [x["name"] for x in ap.rank(list(table), lists(table), {}, OPTS) if x["name"] in "XY"]
        lean = [x["name"] for x in ap.rank(list(table), lists(table), {}, OPTS, focus=["C", "D"]) if x["name"] in "XY"]
        self.assertEqual(lean[0], "Y")
        self.assertEqual(set(plain), {"X", "Y"})

    def test_a_big_stations_other_seeds_rest(self):  # Chill's 34 seeds were 60% of every simulated night (2026-12-15)
        table = {"A": ["X"], "B": ["X"], "C": ["X"]}
        got = {x["name"]: x["score"] for x in ap.rank(list(table), lists(table), {"a": "A", "b": "B", "c": "C"}, OPTS, focus=["A"])}
        self.assertAlmostEqual(got["B"], got["A"] * ap.SEED_REST, places=3)
        plain = {x["name"]: x["score"] for x in ap.rank(list(table), lists(table), {"a": "A", "b": "B", "c": "C"}, OPTS)}
        self.assertEqual(plain["A"], plain["B"])  # a room's radio (no opening seeds): all alike

    def test_an_artist_tires_with_each_night_heard(self):  # Idaho on 15 of 20 simulated nights
        now = time.time()
        plays = [{"player": P, "started": now - d * 86400, "artist": "Idaho", "title": f"song {d}", "outcome": "finished", "played": 200} for d in (1, 2, 3, 4)]
        r = ap.Rules(OPTS, plays, P, now=now)
        self.assertAlmostEqual(r.artist_factor("Idaho"), ap.FATIGUE ** 4, places=4)
        self.assertEqual(r.artist_factor("Low"), 1.0)

    def test_the_unheard_are_fresh(self):
        now = time.time()
        r = ap.Rules(OPTS, [{"player": P, "started": now - 86400, "artist": "Spain", "title": "x", "outcome": "finished", "played": 200}], P, now=now)
        self.assertTrue(r.fresh({"name": "Goldmund", "heard": 0}))
        self.assertFalse(r.fresh({"name": "Spain", "heard": 0}))  # heard here lately
        self.assertFalse(r.fresh({"name": "Mazzy Star", "heard": 2}))  # in your scrobbles

    def test_wide_takes_the_ones_one_seed_names_at_half(self):  # 236 of Chill's were never asked (2026-12-15)
        table = {"A": ["X", "Far"], "B": ["X"]}
        narrow = {x["name"] for x in ap.rank(list(table), lists(table), {}, dict(OPTS, agree=2))}
        self.assertNotIn("Far", narrow)
        got = {x["name"]: x for x in ap.rank(list(table), lists(table), {}, dict(OPTS, agree=2), wide=True)}
        self.assertTrue(got["Far"].get("wide"))
        self.assertLess(got["Far"]["score"], got["X"]["score"])
        self.assertFalse(got["X"].get("wide"))

    def test_an_outside_slot_without_songs_stays_outside(self):
        ranked = [{"name": "Mine", "score": 1, "mine": True, "why": [], "agree": 1},
                  {"name": "NoSongs", "score": 5, "mine": False, "why": ["A"], "agree": 1},
                  {"name": "Out", "score": 1, "mine": False, "why": ["A"], "agree": 1}]
        rules = ap.Rules(dict(OPTS, spacing=0, day_cap=99), [], P)
        service = lambda name: [] if name == "NoSongs" else [{"title": f"{name} {i}"} for i in range(9)]
        shelf_songs = lambda name: [{"title": f"m {i}", "track_id": i} for i in range(30)]
        outs = 0
        for k in range(200):
            got = ap.pick(ranked, 1, dict(OPTS, outside=50, deep=False), ap.Rules(dict(OPTS, spacing=0, day_cap=99), [], P), shelf_songs, service, rng=random.Random(k))
            outs += sum(1 for x in got if x["outside"])
        self.assertGreater(outs, 80)  # about half, not shrunk by the artist who has none

    def test_a_seed_whose_lists_disagree_adds_nobody_far(self):  # Phat Phunktion: ListenBrainz said blues rock, Qobuz funk
        lists2 = lambda name: {"A": {"lb": ["Blues1", "Blues2"], "qobuz": ["Funk1", "Funk2"]}, "B": {"lb": ["X", "Y"], "qobuz": ["X", "Y"]}}[name]
        got = {x["name"] for x in ap.rank(["A", "B"], lists2, {}, dict(OPTS, agree=2), wide=True)}
        self.assertNotIn("Blues1", got)
        self.assertNotIn("Funk1", got)
        self.assertIn("X", got)


class HouseSwitch(unittest.TestCase):
    """Squatchmix on and off for the house is a setting (Settings, Squatchmix), not the compose file; a house that had
    turned it off there (SOUNDSQUATCH_AUTOPLAY=0, before 0.21.1) starts with it off, once."""
    def setUp(self):
        import json, tempfile
        self.json = json
        self.file = tempfile.mktemp()
        real = (ss.SETTINGS_FILE, ss.apply_settings, ss.read_music_dirs, json.loads(json.dumps(ss.settings)), os.environ.get("SOUNDSQUATCH_AUTOPLAY"))
        def back():
            ss.SETTINGS_FILE, ss.apply_settings, ss.read_music_dirs = real[:3]
            ss.settings.clear(); ss.settings.update(real[3])
            os.environ.pop("SOUNDSQUATCH_AUTOPLAY", None)
            if real[4] is not None:
                os.environ["SOUNDSQUATCH_AUTOPLAY"] = real[4]
        self.addCleanup(back)
        ss.SETTINGS_FILE, ss.apply_settings, ss.read_music_dirs = self.file, lambda: None, lambda: None

    def load(self, saved, env=None):
        with open(self.file, "w") as f:
            self.json.dump(saved, f)
        os.environ.pop("SOUNDSQUATCH_AUTOPLAY", None)
        if env is not None:
            os.environ["SOUNDSQUATCH_AUTOPLAY"] = env
        ss.load_settings()
        return ss.ap_enabled()

    def test_on_by_default(self):
        self.assertTrue(self.load({}))
        self.assertTrue(self.load({"autoplay": {"outside": 20}}, env="1"))

    def test_compose_off_carried_over_once(self):
        self.assertFalse(self.load({"autoplay": {"outside": 20}}, env="0"))
        self.assertTrue(self.load({"autoplay": {"enabled": True}}, env="0"))  # turned on in Settings since: the setting wins

    def test_switched_in_settings(self):
        real = (ss.rpc, ss.check_settings, ss.ma_guess)
        self.addCleanup(lambda: setattr(ss, "rpc", real[0]) or setattr(ss, "check_settings", real[1]) or setattr(ss, "ma_guess", real[2]))
        ss.rpc, ss.check_settings, ss.ma_guess = (lambda *a, **k: {}), (lambda: {}), (lambda: "")
        self.load({})
        ss.save_settings({"autoplay": {"enabled": False}})
        self.assertFalse(ss.ap_enabled())
        self.assertEqual(ss.settings_for_app()["autoplay"]["on"], False)
        ss.load_settings()  # kept
        self.assertFalse(ss.ap_enabled())
        ss.save_settings({"autoplay": {"enabled": "no"}})  # only a true or false
        self.assertFalse(ss.ap_enabled())


if __name__ == "__main__":
    unittest.main()
