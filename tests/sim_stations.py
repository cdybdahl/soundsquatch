#!/usr/bin/env python3
"""Stations played for days on end, simulated, and scored: how Squatchmix does over weeks, before a change reaches the
house. Not a unit test (check.py doesn't run it): it needs a Soundsquatch's data and its Lyrion, and runs inside a
container of it (a sandboxed copy of the house: never the house itself, as nothing played here may reach its log).

Each night a station is started as start_station starts it (three of its seed artists the shelves have, nine of their
tracks), then Squatchmix tops the queue up as ap_keep_once does (five at a time when two or fewer are left; the
station's seeds, the opening three as focus), for HOURS hours, every song heard through. The simulated plays feed the
house's rules (rest, spacing, the day's cap) on a simulated clock. An artist from beyond the shelves is played as the
house would once its records are known (ap_titles waited for: the house's fetcher has them ahead of need).

    docker cp tests/sim_stations.py <container>:/data/ && docker exec <container> python3 /data/sim_stations.py --station Chill --days 20 --out /data/sim-chill.json
    python3 tests/sim_stations.py --report /data/sim-chill.json          # the scorecard again, from a run kept

The scorecard (the house's targets, from LastMix's November in the listening log: half the plays from beyond the
shelves, nearly half of those artists never heard before, skipped no more than the house's own):
  new-to-you share of plays, new artists a night and in the last third of the run (discovery that doesn't dry up),
  songs repeated within 14 days, the top ten artists' share, artists on more than half the nights, seed share."""
import argparse
import json
import os
import random
import re
import statistics
import sys
import time
import unicodedata
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if not os.path.exists(os.path.join(HERE, "soundsquatch.py")):
    HERE = "/soundsquatch"  # copied into a container's data folder: the app as the image has it


def fold(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"^the\s+", "", s.strip())
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def simulate(station, days, hours, room, seed, seeds_only=None, deep=False):
    sys.path.insert(0, HERE)
    import soundsquatch as ss
    import autoplay
    import threading
    threading.current_thread().name = "autoplay_fetcher"  # MusicBrainz asked as the house's fetcher asks: busy, it waits and asks again
    ss.load_settings(); ss.setup(); ss.reach_lms(); ss.detect()
    ss.load_library(force=True)
    assert ss.library_ready(), "no library"
    if seeds_only:
        st = {"name": "radio: " + ", ".join(seeds_only), "seeds": seeds_only, "key": "", "beyond": True, "dig": None}
    else:
        st = next(x for x in ss.station_rows() if x["name"].lower() == station.lower())
    random.seed(seed)
    with ss.db() as c:
        ban_keys = {(kd, kk) for kd, kk in c.execute("select kind, k from bans")}
    now = [time.time()]
    real = ss.ap_plays(60)
    sim = []
    ss.ap_plays = lambda d: [p for p in real + sim if p["started"] > now[0] - d * 86400]
    heard0 = {fold(k) for k, n in ss.ap_heard().items() if n}  # your scrobbles (the scrobble server's chart) and the house's year
    titles_of = ss.ap_titles
    ss.ap_titles = lambda mbid, wait=False: titles_of(mbid, wait=True)  # as the house's fetcher has them, ahead of need
    if hasattr(ss, "ap_alias_names"):
        ss.ap_alias_names(wait=True)  # people's other names, as the fetcher has them
    shelf = {k: a["name"] for k, a in ss.library["artists"].items()}
    if deep:  # the station as a deep dive, without touching the copy's own setting
        rows = ss.station_rows
        ss.station_rows = lambda: [dict(r, deep=True) if r["key"] == st["key"] else r for r in rows()]

    def choose(seeds, n, upcoming, focus):
        if "now" in ss.ap_choose.__code__.co_varnames:  # the house's own, on the simulated clock
            for a in [x for x in ss.ap_resolve_wanted]:  # what the fetcher would have looked up ahead of need
                try:
                    ss.ap_resolve(a)
                except Exception:
                    pass
            ss.ap_resolve_wanted.clear()
            if ss.ap_fame_wanted:
                ss.ap_fame_fetch(); ss.ap_fame_wanted.clear(); ss.ap_cache.pop("fame", None)
            return ss.ap_choose(seeds, n, room, upcoming=upcoming, focus=focus, now=now[0], station=st["key"] if deep else None)[1]
        o = ss.ap_opts()
        with ss.db() as c:
            bans = {(kd, kk) for kd, kk in c.execute("select kind, k from bans")}
            leans = {(kd, kk): w for kd, kk, w in c.execute("select kind, k, way from leans")}
        lean_of = lambda w: autoplay.MORE if w > 0 else autoplay.LESS
        ranked = autoplay.rank(seeds, ss.ap_lists, shelf, o, {kk for kd, kk in bans if kd == "artist"},
                               {kk: lean_of(w) for (kd, kk), w in leans.items() if kd == "artist"}, ss.ap_history() if o["history"] else {}, ss.ap_hubs(), ss.ap_known(), focus)
        mbids = ss.ap_mbids()
        for a in ranked:
            if not a["mine"] and not a.get("left") and autoplay.fold(a["name"]) not in mbids:
                a["left"] = "unknown"
        if not o["outside"] or not ss.svc():
            ranked = [a for a in ranked if a["mine"]]
        rules = autoplay.Rules(o, ss.ap_plays(60), room, upcoming, now=now[0])

        def weight(s):
            if ss.banned(s, bans):
                return 0
            w = leans.get(("track", ss.ban_key("track", s["artist"], s.get("title") or "")))
            return 1.0 if w is None else lean_of(w)
        return autoplay.pick(ranked, n, o, rules, lambda a: ss.best_tracks(a, 8, random.Random(random.random()), full=True), lambda a: ss.ap_service_songs(a, room), weight, random.Random(random.random()))

    def opening():
        if hasattr(ss, "station_opening") and not os.environ.get("OLD_OPENING"):  # the house's own opening
            return ss.station_opening(st, ban_keys, plays=ss.ap_plays(60), room=room, now=now[0], rng=random.Random(random.random()))
        names = [n for n in st["seeds"] if ("artist", ss.ban_key("artist", n)) not in ban_keys]
        random.shuffle(names)
        picked, urls, by = [], [], {}
        for n in names:
            got = ss.tracks_by(n, ss.kv_get("exclude_albums", []), ban_keys)
            if got:
                picked.append(n); urls += got; by.update({u: n for u in got})
            if len(picked) == ss.STATION_SEEDS:
                break
        return picked, ss.spread_artists(random.sample(urls, min(ss.STATION_TRACKS, len(urls))), lambda u: by.get(u, u)), by

    def song_of(u, by):
        t = ss.rpc("", "songinfo", "0", "100", f"track_id:{u[6:]}" if u.startswith("track:") else f"url:{u}", "tags:atld").get("songinfo_loop") or []
        d = {k: v for x in t for k, v in x.items()}
        return {"artist": d.get("artist") or by.get(u, ""), "title": d.get("title") or u.rsplit("/", 1)[-1], "album": d.get("album") or "",
                "duration": float(d.get("duration") or 240), "why": "A seed", "outside": False}

    start, nights = time.time(), []
    for day in range(days):
        t0 = time.mktime(time.localtime(start + day * 86400)[:3] + (18, 0, 0, 0, 0, -1))
        now[0] = t0
        focus, first, by = opening()
        queue, played = [song_of(u, by) for u in first], []
        while now[0] < t0 + hours * 3600:
            if len(queue) <= ss.AP_LOW + 1:
                for attempt in range(4):  # a network hiccup (a timed-out handshake) asked again, as the house's keeper would in twenty seconds
                    try:
                        got = choose(st["seeds"], ss.AP_FILL, [{"artist": s["artist"], "title": s["title"]} for s in queue], focus)
                        break
                    except Exception as e:
                        print(f"  (asked again: {type(e).__name__}: {str(e)[:80]})", flush=True)
                        time.sleep(20)
                else:
                    got = []
                if not got and not queue:
                    break
                queue += [dict(s, duration=float(s.get("duration") or 240)) for s in got]
            if not queue:
                break
            s = queue.pop(0)
            sim.append({"player": room, "started": now[0], "played": s["duration"], "title": s["title"], "artist": s["artist"], "album": s.get("album") or "", "outcome": "finished"})
            played.append({"artist": s["artist"], "title": s["title"], "why": s.get("why") or "", "outside": bool(s.get("outside")), "at": now[0]})
            now[0] += s["duration"]
        nights.append({"night": day + 1, "focus": focus, "songs": played})
        print(f"{st['name']}: night {day + 1}, {len(played)} songs, opened with {', '.join(focus)}", flush=True)
    return {"station": st["name"], "seeds": st["seeds"], "nights": nights, "heard_before": sorted(heard0), "shelf": sorted(shelf.values()), "seed": seed}


def report(d, quiet=False):
    heard0, shelf, seeds = set(d["heard_before"]), {fold(x) for x in d["shelf"]}, {fold(x) for x in d["seeds"]}

    def who(a):  # the whole credit when it's a known name (Iron & Wine), else its lead artist
        a = a or ""
        if fold(a) in shelf or fold(a) in heard0:
            return fold(a)
        parts = re.split(r"\s*,\s*|\s+(?:feat\.?|ft\.?|featuring|with|x)\s+|\s+&\s+", a, flags=re.I)
        hit = next((x for x in parts if fold(x) in shelf or fold(x) in heard0), None)
        return fold(hit if hit else parts[0] if "," in a else a)
    plays, found, artist_nights, song_at = [], {}, defaultdict(set), defaultdict(list)
    per = []
    for n in d["nights"]:
        new = 0
        for s in n["songs"]:
            a = who(s["artist"])
            fresh = a not in shelf and a not in heard0  # an artist's other projects count: the house wants to find them too
            if fresh and a not in found:
                found[a] = n["night"]; new += 1
            plays.append((n["night"], a, fresh, s))
            artist_nights[a].add(n["night"])
            song_at[a + "|" + fold(re.sub(r"^\d+\.?\s*", "", s["title"]))].append(s["at"])
        per.append(new)
    N, nights = len(plays), len(d["nights"])
    third = max(1, nights // 3)
    repeats14 = sum(1 for ts in song_at.values() for x, y in zip(sorted(ts), sorted(ts)[1:]) if y - x < 14 * 86400)
    ac = Counter(a for _, a, _, _ in plays)
    card = {
        "station": d["station"], "nights": nights, "plays": N,
        "beyond_share": round(sum(1 for *_, s in plays if s["outside"]) / max(1, N), 3),
        "new_to_you_share": round(sum(1 for _, _, f, _ in plays if f) / max(1, N), 3),
        "new_artists_per_night": round(statistics.mean(per), 2) if per else 0,
        "new_artists_last_third": round(statistics.mean(per[-third:]), 2) if per else 0,
        "repeats_within_14d": repeats14,
        "top10_share": round(sum(c for _, c in ac.most_common(10)) / max(1, N), 3),
        "artists_over_half_the_nights": sorted(a for a, v in artist_nights.items() if len(v) > nights / 2 and nights >= 4),
        "further_share": round(sum(1 for *_, s in plays if (s.get("why") or "").startswith("Further out")) / max(1, N), 3),
        "seed_share": round(sum(1 for _, a, _, _ in plays if a in seeds) / max(1, N), 3),
        "artists": len(ac), "discovered": sorted(found, key=found.get),
    }
    if not quiet:
        for k, v in card.items():
            print(f"  {k}: {v}")
    return card


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--station", default="Chill")
    ap.add_argument("--radio", help="an artist radio instead of a station: seed artists, comma-separated")
    ap.add_argument("--days", type=int, default=20)
    ap.add_argument("--hours", type=float, default=3)
    ap.add_argument("--room", default="c0:f5:35:04:67:32")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out")
    ap.add_argument("--report", help="score a run kept before")
    ap.add_argument("--deep", action="store_true", help="the station as a deep dive")
    ap.add_argument("--no-surprise", action="store_true", help="without the surprise slot (one in ten from further out), to compare")
    a = ap.parse_args()
    if a.report:
        report(json.load(open(a.report)))
        sys.exit(0)
    if a.no_surprise:
        sys.path.insert(0, HERE)
        import autoplay
        autoplay.SURPRISE = 0
    d = simulate(a.station, a.days, a.hours, a.room, a.seed, [x.strip() for x in a.radio.split(",")] if a.radio else None, a.deep)
    if a.out:
        json.dump(d, open(a.out, "w"), ensure_ascii=False)
    print(json.dumps(report(d, quiet=True), ensure_ascii=False))
