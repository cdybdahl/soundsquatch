"""Autoplay: what plays when a station reaches beyond the shelves, or a room's queue runs out with its radio on.

Made to replace Lyrion's Don't Stop the Music with LastMix after Last.fm's API went Pro-only (December 2026). The house's
rules:
  1. the vibe is set by seeds (a station's seed artists; for a room's radio, what it has just played);
  2. what follows comes from the shelves and from beyond them: artists like the seeds;
  3. banned artists and songs never play; "less often" ones seldom do.
No hits for their own sake: artists that turn up as "like" almost everyone (the famous ones) count for less, and a new
artist starts with deeper cuts, not their biggest song. Nothing is fetched when a queue runs low: the similar-artist
lists are fetched ahead (when a station is saved, and by the fetcher in the background) and kept a month.

This module is the engine only (no Lyrion, no database): soundsquatch.py hands it the lists, the shelves and the
history, and puts what it picks in the queue.
"""
import json
import math
import random
import re
import time
import urllib.request

# ListenBrainz's similar artists (its labs API: no key, built from its listeners' sessions). Only a lookup: nothing of
# the house's listening goes to it.
LB_URL = "https://labs.api.listenbrainz.org/similar-artists/json"
LB_ALGO = "session_based_days_7500_session_300_contribution_5_threshold_10_limit_100_filter_True_skip_30"
KEEP = 30 * 86400  # a list is fetched again after a month
KEEP_EMPTY = 7 * 86400  # none found: asked again after a week

# the settings' own (Settings, Autoplay); soundsquatch.py keeps them with the rest
DEFAULTS = {
    "enabled": True,  # Squatchmix at all, for the house (Settings, Squatchmix); each room is turned on by itself too
    "outside": 35,  # percent of songs from beyond the shelves (0: the shelves only)
    "agree": 2,  # seeds that must agree on an artist from beyond the shelves before it plays (fewer seeds: all of them)
    "deep": True,  # an artist from beyond starts with deeper cuts: their biggest songs left out
    "bliss": False,  # the shelves' songs put in an order that flows, by Bliss Mixer (where Lyrion has it)
    "lb": True,  # sources: ListenBrainz's similar artists
    "qobuz": True,  # the streaming service's similar artists
    "members": True,  # members' other bands (MusicBrainz)
    "history": True,  # what the house plays weighs in
    "rest_days": 14,  # a song played through rests this long
    "spacing": 8,  # songs between one artist and the same artist again
    "day_cap": 4,  # songs by one artist in a day, in one room
    "xmas": "december",  # Christmas music: "never", "december" (only then) or "always"
}
SOURCE_WEIGHT = {"lb": 1.0, "qobuz": 0.8, "members": 0.5}
LIST_DEPTH = 30  # how far down each source's list counts: ListenBrainz gives 100, the service 12–24, so 30 keeps the whole of a
# service's list and the head of ListenBrainz's (its 100th counted as much as the service's 20th, 2026-12-15)
LESS, MORE = 0.25, 2.0  # a "less often" artist or song's chance, and a "more often" one's
EARLY = 45  # seconds: a skip inside this is a judgement on the song
SKIP_SONG, SKIP_ARTIST = 0.35, 0.85  # a song's chance after one early skip (two: 0.12…), its artist's
SKIP_FADE = 90 * 86400  # a skip counts half as much after this, a quarter after twice it
BURST = 3  # skips this many within a minute, in one room: someone running through the queue, not judging songs
XMAS_RULES = ("never", "december", "always")


def xmas_rule(v):
    """The Christmas rule; settings saved before it had three ways were a switch: on, December only; off, any time."""
    return v if v in XMAS_RULES else "december" if v is True or v is None else "always" if v is False else "december"


XMAS = re.compile(r"christmas|x-?mas\b|\bnoel\b|\bnavidad\b|\bsanta\b|sleigh|jingle bell|\bmistletoe\b|\byule", re.I)
HITS_SKIPPED = 2  # deeper cuts: the artist's best-known songs left out (of the service's top ten)


def _fold(s):
    """A name as autoplay compares it: case, accents and "The" let go. soundsquatch.py puts its own key() in its place
    (fold below), so bans and marks match as everywhere else."""
    import unicodedata
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"^the\s+|,\s*the$", "", s.strip())
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


fold = _fold


def fetch_lb(mbid, timeout=20):
    """ListenBrainz's artists like this one (by MusicBrainz id), most alike first: [(name, mbid)]. Raises on a failure
    (the caller keeps the old list and tries again later)."""
    url = f"{LB_URL}?artist_mbids={mbid}&algorithm={LB_ALGO}"
    req = urllib.request.Request(url, headers={"User-Agent": "Soundsquatch autoplay"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.load(r)
    if isinstance(data, list) and data and isinstance(data[-1], dict) and "data" in data[-1]:
        data = data[-1]["data"]  # the older shape: [{type: index…}, {data: […]}]
    return [(x.get("name") or "", x.get("artist_mbid") or "") for x in data if isinstance(x, dict) and x.get("name") and x.get("artist_mbid") != mbid]


def hub_weights(lists, strength=2.0):
    """How much an artist counts by how many lists they're in: one in a great many (the famous: the Beatles, Pixies, the
    Strokes) is "like" everyone and says little; one in few is a real likeness. As a search engine weighs words ("the" in
    every page tells nothing): log(lists / lists with them), against the most a likeness can say, to the power strength.
    lists: iterable of name lists. {folded name: factor 0.03…1}; with too few lists to tell, nobody is marked down."""
    lists = [set(fold(n) for n in ls) for ls in lists if ls]
    n = len(lists)
    if n < 20:
        return {}
    df = {}
    for ls in lists:
        for k in ls:
            df[k] = df.get(k, 0) + 1
    top = math.log((n + 1) / 3)  # in two lists: a likeness at full weight
    out = {}
    for k, d in df.items():
        f = (math.log((n + 1) / (d + 1)) / top) ** strength
        if f < 1:
            out[k] = max(0.03, f)
    return out


FAMOUS, PASSED_UNDER = 100000, 25  # ListenBrainz listeners (about its top 1,500 artists); your scrobbles
LISTED_FAMOUS, SPREAD_FAMOUS = 15, 0.5  # famous, whatever ListenBrainz counts (it leans indie: Billie Eilish has 29k there), when
# named by the seeds of half the house's stations or more (Billie: seven of twelve, Americana to post-punk); a genre's own
# classics are named by its own few (Shuggie Otis: four, Bill Withers: two) and stay finds. No stations: fifteen lists


def familiar(heard, users):
    """An artist from beyond the shelves, by your scrobbles (heard: how many) and how famous they are (users: ListenBrainz's
    listener count, None unknown): "new" (truly new to you), "heard" (played often enough: known, and fine), "passed"
    (famous, and in all your years only a few plays: sampled and left, as Gorillaz's 19 or Coldplay's 10) or "avoided"
    (famous and never played once: Ed Sheeran's 136k listeners, or John Mayer's; ListenBrainz leans indie, so its
    pop stars count no higher than The Album Leaf). The last two are never brought in: discovery isn't the famous you
    passed on."""
    if heard >= PASSED_UNDER:
        return "heard"
    if users and users >= FAMOUS:
        return "passed" if heard else "avoided"
    return "heard" if heard else "new"


CLOSEST, FOCUS = 3, 2.0  # an artist's score: its best three seeds' likeness; the session's own seeds count double
SEED_REST = 0.5  # a station's seeds other than tonight's opening three: half the best kin's score (Chill's 34 seeds were 60% of every night)
FATIGUE, FATIGUE_DAYS = 0.85, 14  # each night an artist was heard in the last two weeks makes them less likely (Idaho on 15 nights of 20)
FRESH = 1.6  # one from beyond the shelves you've never heard, nor heard lately: more likely (discovery dried up by the third week)
DISAGREE = 0.6  # a seed whose two lists hardly agree (under two of their first thirty in common) counts this much, and adds
# nobody to the wide ring: Phat Phunktion's ListenBrainz list was blues-rock guitarists, its Qobuz one funk (2026-12-15)
WIDE, OUT_WINDOW = 0.5, 120  # from beyond, the ones only one seed names come too (at half), and the choice is among 120, not 40:
# a station's agreed few were used up in a few nights while 236 more stood unasked (a simulated Chill, 2026-12-15)


SURPRISE, FURTHER_VIA, FURTHER = 0.1, 15, 40  # a slot in ten from further out: kin of the station's nearest fifteen kin (not
# the seeds'), forty of them at most, so a station that only drifts toward its middle meets something two steps away
DEEP_OUTSIDE, DEEP_SURPRISE, DEEP_KNOWN, DEEP_CAP = 70, 0.25, 20000, 2  # a deep squatch: most of it from beyond the shelves, a quarter
# of that further out, and the well known last (not famous: ListenBrainz leans indie, so The Divine Comedy's 97k and
# Cap'n Jazz's 32k are names a fan of the station already knows; a deep squatch is for the ones they don't); and two songs
# an artist a night, so it spreads over the little known instead of playing its favourite few (a simulated Late Night)
FURTHER_AGREE, FURTHER_PER_SEED = 2, 6  # one further out needs two of the station's kin naming them (two steps out of Karate
# alone reached Refused and Kings of Convenience), and no seed leads to more than six (Karate's long lists led to most)


def obscurity(users, heard=0):
    """A deep dive's lean toward the least known, by ListenBrainz's listener count: a few dozen listeners count about
    three times, a few thousand about once, the tens of thousands a third; not yet known, once. One you've heard counts
    half: the dive is for what you haven't."""
    f = 1.0 if users is None else min(3.0, max(0.35, (3000 / (users + 300)) ** 0.5))
    if users and users > DEEP_KNOWN:
        f *= 0.2 / 0.35  # the well known come last, a fifth, but come: left out, a station ran dry by night seven (their
        # few songs rested, nothing behind them: a simulated Late Night, 2026-12-22)
    return f * (0.5 if heard else 1.0)


KEPT = 0.6  # an artist the house kept after this station brought them in: a light seed of the station's (their kin join it)


def rank(seeds, lists_for, shelf, opts, bans=(), leans=None, plays=None, hubs=None, known=None, focus=(), wide=False, kept=(), further=False):
    """Artists for the seeds, best first: [{name, score, agree, why (seeds), sources, mine (on the shelves)}].
    seeds: names. lists_for(name) → {source: [names, most alike first]}. shelf: {folded name: name} of the shelves'
    artists. bans: folded names never played. leans: {folded name: factor} (less often, more often). plays: {folded
    name: (finished, early skips)} of the house's listening. hubs: hub_weights' factors, one table for all, or one for
    each source ({source: factors}): an artist in half of ListenBrainz's lists (Gorillaz, "like" Tycho and Fugazi and
    Miles Davis alike) is marked down there, though the service's fifteen hundred lists hardly name them. known(folded
    name) → (your scrobbles, ListenBrainz listeners or None): one from beyond is marked "left" (familiar's passed or
    avoided) and "heard" (scrobbles), for pick to leave out and the preview to show. An artist's score is how like its
    closest three seeds it is, not all of them: in a big station (Chill's 34 seeds) an artist loosely like twenty seeds
    is the broad middle (stomp-clap folk), and one truly like three is the mood. focus: the seeds this session opened
    with, which count double, so a session has a centre."""
    leans, plays, hubs = leans or {}, plays or {}, hubs or {}
    per_source = any(isinstance(v, dict) for v in hubs.values())
    hub = (lambda src, k: (hubs.get(src) or {}).get(k, 1.0)) if per_source else (lambda src, k: 1.0)
    seeds = [s for s in dict.fromkeys(seeds) if s and fold(s) not in bans]
    seed_keys = {fold(s) for s in seeds}
    found = {}  # folded → {name, per seed best weight, sources}
    light = [x for x in dict.fromkeys(kept) if x and fold(x) not in seed_keys and fold(x) not in bans]  # kept: kin of a keep come in, at KEPT
    for s in seeds + light:
        soft = KEPT if s in light else 1.0
        lists = lists_for(s) or {}
        best = {}
        heads = [{fold(n) for n in names[:LIST_DEPTH] if n} for src, names in lists.items() if names and opts.get(src, True) and src in SOURCE_WEIGHT and src != "members"]
        trusted = len(heads) < 2 or len(heads[0] & heads[1]) >= 2  # two lists that hardly agree: neither is trusted far
        doubt = 1.0 if trusted else DISAGREE
        for src, names in lists.items():
            if not opts.get(src, True) or src not in SOURCE_WEIGHT:
                continue
            names = [n for n in names if n][:LIST_DEPTH]  # a long list's tail is noise: ListenBrainz's 100th for Do Make Say Think was The Decemberists
            for i, n in enumerate(names):
                k = fold(n)
                if not k or k in seed_keys or k in bans:
                    continue
                w = SOURCE_WEIGHT[src] * (1 - 0.7 * i / max(len(names), 1)) * hub(src, k) * doubt * soft  # the top of a list counts most; the famous, little
                f = found.setdefault(k, {"name": shelf.get(k, n), "seeds": {}, "sources": set(), "trusted": False})
                f["sources"].add(src)
                f["trusted"] = f["trusted"] or trusted
                best[k] = max(best.get(k, 0), w)
        lean_in = FOCUS if fold(s) in {fold(x) for x in focus} else 1.0
        for k, w in best.items():
            found[k]["seeds"][s] = w * lean_in
    need = max(1, min(int(opts.get("agree", 2)), len(seeds)))
    out = []
    for k, f in found.items():
        mine = k in shelf
        far = not mine and len(f["seeds"]) < need
        if far and (not wide or not f["trusted"]):
            continue  # from beyond the shelves: only one the seeds agree on (wide: the rest too, at WIDE, marked)
        # only the closest seeds count: a famous name loosely "like" twenty of a big station's seeds must not outweigh
        # one truly like three of them
        score = sum(sorted(f["seeds"].values())[-CLOSEST:]) * (1.0 if per_source else hubs.get(k, 1.0)) * leans.get(k, 1.0) * (WIDE if far else 1.0)
        if opts.get("history", True) and k in plays:
            fin, _ = plays[k]
            score *= 1 + 0.1 * math.log1p(fin)  # skips weigh in through Rules (fading with time)
        a = {"name": f["name"], "score": round(score, 4), "agree": len(f["seeds"]), "why": sorted(f["seeds"], key=lambda s: -f["seeds"][s]),
             "sources": sorted(f["sources"]), "mine": mine}
        if far:
            a["wide"] = True
        if not mine and known:
            heard, users = known(k)
            kind = familiar(heard or 0, users)
            a.update(heard=heard or 0, users=users, left=kind if kind in ("passed", "avoided") else "")
            if opts.get("obscure"):
                a["score"] = round(a["score"] * obscurity(users, heard), 4)
        out.append(a)
    out.sort(key=lambda x: -x["score"])
    top = out[0]["score"] if out else 1.0
    if further:  # two steps out: kin of the nearest kin, that neither the seeds nor the station's own kin reach
        taken = set(found) | seed_keys | set(bans)
        far = {}
        for v in out[:FURTHER_VIA]:
            for src, names in (lists_for(v["name"]) or {}).items():
                if not opts.get(src, True) or src not in SOURCE_WEIGHT or src == "members":
                    continue
                names = [n for n in names if n][:LIST_DEPTH]
                for i, n in enumerate(names):
                    k = fold(n)
                    if not k or k in taken:
                        continue
                    w = v["score"] * SOURCE_WEIGHT[src] * (1 - 0.7 * i / max(len(names), 1)) * leans.get(k, 1.0)
                    f = far.setdefault(k, {"w": 0, "vias": {}})
                    f["vias"][fold(v["name"])] = max(f["vias"].get(fold(v["name"]), 0), w)
                    if w >= max(f["vias"].values()):
                        f.update(n=n, v=v)
        per_seed, kept_far = {}, []
        for k, f in sorted(far.items(), key=lambda x: -sum(x[1]["vias"].values())):
            if len(f["vias"]) < FURTHER_AGREE:
                continue
            seed = (f["v"]["why"] or [f["v"]["name"]])[0]
            if per_seed.get(seed, 0) >= FURTHER_PER_SEED:
                continue
            per_seed[seed] = per_seed.get(seed, 0) + 1
            kept_far.append((k, (sum(f["vias"].values()), f["n"], f["v"])))
        for k, (w, n, v) in kept_far[:FURTHER]:
            a = {"name": shelf.get(k, n), "score": round(w, 4), "agree": 1, "why": (v["why"] or [v["name"]])[:1], "via": v["name"], "sources": ["further"],
                 "mine": k in shelf, "further": True}
            if not a["mine"] and known:
                heard, users = known(k)
                kind = familiar(heard or 0, users)
                a.update(heard=heard or 0, users=users, left=kind if kind in ("passed", "avoided") else "")
                if opts.get("obscure"):
                    a["score"] = round(a["score"] * obscurity(users, heard), 4)
            out.append(a)
    focus_keys = {fold(x) for x in focus}
    for s in seeds:  # the seeds themselves play too: tonight's opening ones as much as the best of their kin, the rest of a
        k = fold(s)  # station's at half (SEED_REST), so a big station's seed list doesn't fill every night
        rest = SEED_REST if focus_keys and k not in focus_keys else 1.0
        out.append({"name": shelf.get(k, s), "score": round(top * rest * leans.get(k, 1.0), 4), "agree": len(seeds), "why": [], "sources": ["seed"], "mine": k in shelf, "seed": True})
    out.sort(key=lambda x: -x["score"])
    return out


class Rules:
    """What may play now in a room, and how likely: songs resting (played through lately), artists heard too lately or too
    often today; songs and artists skipped early made less likely (never banned: each skip counts for less as it ages).
    Built from the house's listening (rows of plays) and the queue ahead."""

    def __init__(self, opts, plays, room, upcoming=(), now=None, played=()):
        now = now or time.time()
        self.opts, self.rested, self.today, self.recent, self.song_skips, self.artist_skips = opts, set(), {}, [], {}, {}
        self.nights = {}  # artist → the days before today they were heard through on (FATIGUE)
        rest = opts.get("rest_days", 14) * 86400
        lt = time.localtime(now)
        day_start = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))  # today, from midnight
        plays = sorted(plays, key=lambda p: p["started"])
        early = [p for p in plays if p.get("outcome") == "skipped" and (p.get("played") or 0) < EARLY]
        burst = set()
        for i, p in enumerate(early):  # a run of skips in a minute in one room: flicking through, not judging
            run = [q for q in early[max(0, i - BURST + 1):i + BURST] if q.get("player") == p.get("player") and abs(q["started"] - p["started"]) < 60]
            if len(run) >= BURST:
                burst.add(id(p))
        for p in plays:
            a, t = fold(p.get("artist")), fold(p.get("title"))
            if p.get("outcome") == "finished" and now - p["started"] < rest:
                self.rested.add((t, a))
            if p in early and id(p) not in burst:
                w = 0.5 ** ((now - p["started"]) / SKIP_FADE)
                self.song_skips[(t, a)] = self.song_skips.get((t, a), 0) + w
                self.artist_skips[a] = self.artist_skips.get(a, 0) + w
            if p.get("outcome") == "finished" and day_start - FATIGUE_DAYS * 86400 < p["started"] < day_start:
                self.nights.setdefault(a, set()).add(time.strftime("%Y-%m-%d", time.localtime(p["started"])))
            if p.get("player") == room:
                if p["started"] > day_start:
                    self.today[a] = self.today.get(a, 0) + 1
                self.recent.append(a)
        self.recent = self.keep(self.recent)
        # the room's queue before the song playing, oldest first: heard just now, whether or not the log has it yet (it
        # writes a song once it ends: a refill a second after Francis and the Lights' Just for Us ended took it for
        # unheard and queued them again six songs on, 2026-12-16). The song rests too. Not the day's count: the log has that
        for t in played:
            self.recent = self.keep(self.recent + [fold(t.get("artist"))])
            self.rested.add((fold(t.get("title")), fold(t.get("artist"))))
        for t in upcoming:  # what's still to play counts as heard (it will be)
            self.add(t.get("artist"), t.get("title"))

    def add(self, artist, title):
        a = fold(artist)
        self.recent = self.keep(self.recent + [a])
        self.today[a] = self.today.get(a, 0) + 1
        self.rested.add((fold(title), a))

    def keep(self, recent):  # the last few artists (spacing 0: none; [-0:] would be all of them)
        n = self.opts.get("spacing", 8)
        return recent[-n:] if n > 0 else []

    def artist_ok(self, artist):
        a = fold(artist)
        return a not in self.recent and self.today.get(a, 0) < self.opts.get("day_cap", 4)

    def artist_factor(self, artist):
        a = fold(artist)
        return SKIP_ARTIST ** self.artist_skips.get(a, 0) * FATIGUE ** len(self.nights.get(a, ()))

    def fresh(self, a):
        """One from beyond the shelves never heard (your scrobbles) nor heard lately here: discovery's bonus."""
        return not a.get("heard") and not self.nights.get(fold(a["name"])) and not self.today.get(fold(a["name"]))

    def song_factor(self, artist, title):
        return SKIP_SONG ** self.song_skips.get((fold(title), fold(artist)), 0)

    def song_ok(self, artist, title, album="", month=None):
        if (fold(title), fold(artist)) in self.rested:
            return False
        x = xmas_rule(self.opts.get("xmas", "december"))
        if x != "always" and (x == "never" or (month or time.localtime().tm_mon) != 12) and (XMAS.search(title or "") or XMAS.search(album or "")):
            return False
        return True


def pick(ranked, n, opts, rules, shelf_songs, service_songs, song_weight=None, rng=None):
    """n songs for the queue: [{url or track_id, artist, title, album, why, outside}]. ranked: rank's artists. The share
    from beyond the shelves is opts outside; an artist chosen by score, a little chance in it, never one heard too
    lately; its song: from the shelves (shelf_songs(name) → songs, best first) or the service (service_songs(name) →
    songs, best-known first; deeper cuts unless opts deep is off). song_weight(song) → its chance (0: banned; less often,
    more often). Fewer than n when the rules leave too little."""
    rng = rng or random.Random()
    song_weight = song_weight or (lambda s: 1.0)
    mine = [a for a in ranked if a["mine"] and not a.get("further")]
    beyond = [a for a in ranked if not a["mine"] and not a.get("left") and not a.get("further")]  # never the famous you passed on
    further = [a for a in ranked if a.get("further") and not a.get("left")]  # (from beyond only when the house lets the station reach there: it drops the rest first)
    out, tried = [], set()
    share = max(0, min(100, opts.get("outside", 35))) / 100
    owe = False  # an outside slot whose artist had no song to give stays outside (it went back to the coin: 24% of 35%)
    for _ in range(n * 8):
        if len(out) >= n:
            break
        far = [a for a in further if (a["name"], "far") not in tried and rules.artist_ok(a["name"])] if not owe and rng.random() < opts.get("surprise", SURPRISE) else []
        if far:  # the surprise slot: from its own songs (the shelves or the service), said as further out
            a = weighted(far[:OUT_WINDOW], rng, rules.artist_factor)
            tried.add((a["name"], "far"))
            got = song_for(a, not a["mine"], opts, rules, shelf_songs, service_songs, song_weight, rng)
            if got:
                out.append(dict(got, why=why(a, not a["mine"]), outside=not a["mine"], like=a["why"][:1], sources=["further"], fresh=not a["mine"] and not a.get("heard"), further=True))
                tried.discard((a["name"], "far"))  # may come again later in a long fill (the rules space it)
                continue
        go_out = bool(beyond) and (owe or not mine or rng.random() < share)
        pool = [a for a in (beyond if go_out else mine) if (a["name"], go_out) not in tried and rules.artist_ok(a["name"])]
        if not pool:
            pool = [a for a in (mine if go_out else beyond) if (a["name"], not go_out) not in tried and rules.artist_ok(a["name"])]
            go_out = not go_out
            if not pool:
                break
        a = weighted(pool[:OUT_WINDOW if go_out else 40], rng, (lambda name, by={x["name"]: x for x in pool}: rules.artist_factor(name) * (FRESH if rules.fresh(by[name]) else 1.0)) if go_out else rules.artist_factor)
        tried.add((a["name"], go_out))
        owe = go_out
        s = song_for(a, go_out, opts, rules, shelf_songs, service_songs, song_weight, rng)
        if not s:
            continue
        owe = False
        out.append(dict(s, why=why(a, go_out), outside=go_out, like=a.get("why", [])[:3], sources=a.get("sources", []), fresh=go_out and not a.get("heard")))
        tried.discard((a["name"], go_out))  # may come again later in a long fill (the rules space it)
    return out


def song_for(a, go_out, opts, rules, shelf_songs, service_songs, song_weight, rng):
    """One of an artist's songs the rules allow (from the shelves, or the service's deeper cuts), counted as heard; None
    when none is."""
    songs = (service_songs if go_out else shelf_songs)(a["name"]) or []
    if go_out and opts.get("deep", True) and len(songs) > HITS_SKIPPED:
        songs = songs[HITS_SKIPPED:]
    songs = [dict(s, artist=s.get("artist") or a["name"]) for s in songs]
    songs = [(i, s, song_weight(s) * rules.song_factor(s["artist"], s.get("title"))) for i, s in enumerate(songs) if rules.song_ok(s["artist"], s.get("title"), s.get("album"))]
    songs = [(i, s, w) for i, s, w in songs if w > 0]
    if not songs:
        return None
    s = rng.choices([s for _, s, _ in songs], [w / (1 + i * 0.3) for i, s, w in songs])[0]
    rules.add(s.get("artist") or a["name"], s.get("title"))
    return s


def weighted(pool, rng, factor=lambda name: 1.0):
    scores = [max(a["score"], 0.001) * factor(a["name"]) for a in pool]
    x = rng.random() * sum(scores)
    for a, w in zip(pool, scores):
        x -= w
        if x <= 0:
            return a
    return pool[-1]


def why(a, outside):
    """The queue's line on why a song came: "New to you: like Mogwai and Caspian" and the like."""
    if a.get("seed"):
        return "A seed"
    if a.get("further"):
        return f"Further out: two big feet away from {a['why'][0]}" if a.get("why") else "Further out"
    like = a["why"][:2]
    words = " and ".join(like) if like else ""
    head = ("Heard before" if a.get("heard") else "New to you") if outside else "From your library"
    if outside and a.get("tie"):  # one of the house's own under another name, or their band: worth finding, and said whose
        return f"{head}: {a['tie']}"
    if a["agree"] > 2:
        return f"{head}: like {words} and {a['agree'] - 2} more of the seeds"
    return f"{head}: like {words}" if words else head
