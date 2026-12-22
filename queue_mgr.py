"""The queue as albums: what each room will play, kept in album blocks, with the tools to manage it.

A queue is a list of songs, but people think in albums: a run of consecutive songs of one album is one block (a song of
no album, a block of one). Everything here works on blocks or on songs inside them: move an album next or to the end,
take it out whole, gather an album's scattered songs, sort albums (by artist, year, title, length), remove duplicates (the
same song under another edition counts), drop what the radio added, keep songs through all of that, swap an album for the
better copy the house has of it, copy or swap a queue between rooms. Every change that takes songs out or reorders them
first saves the queue as it was (put back with undo).

Lyrion is the queue: nothing is kept but those saved queues and the songs kept (kv). Pure logic over a Ctx of the server's
own functions, so tests/test_queue_manager.py runs it against a fake Lyrion.

State: state(ctx, player) -> {"cur", "time", "dur", "mode", "shuffle", "repeat", "total", "blocks": [...], "undo": [...]}.
Changes: do(ctx, req) -> state, or {"error": ...}. req["what"]: remove, remove_artist, move, sort, gather, dedupe,
drop_radio, keep, swap, clear, undo, to_playlist, copy_to, swap_with."""
import random
import re
import threading
import time

import match

LOCK = threading.Lock()
TAGS = "aAlKcdjJNtyeuiR"  # artist, album artist, album, artwork, cover, duration, track art, remote title, track no., year, album id, url, disc, rating (Ratings Light, 0-100)
KEEPS, UNDO, LOOSE = "queue-keeps", "queue-undo", "queue-loose"  # loose: songs of an album shown each on its own (split into songs)
UNDO_KEEP, UNDO_HOURS = 8, 24
SORTS = ("artist", "year", "title", "length", "random", "reverse")


class Ctx:
    """What the server lends: rpc(player, *cmd), kv_get(k, default), kv_set(k, v), albums() (the library's, best copy a
    title, each with its other versions), radio(player) (urls the radio added), why() ({url: its reason}), playlist_add(req)."""

    def __init__(self, rpc, kv_get, kv_set, albums=lambda: [], radio=lambda p: set(), why=lambda: {}, playlist_add=None, away=None):
        self.rpc, self.kv_get, self.kv_set, self.albums, self.radio, self.why, self.playlist_add = rpc, kv_get, kv_set, albums, radio, why, playlist_add
        self.away = away  # away(song, player): a streamed song's album, its songs in order ([{title, url}]), or []


# ───────────────────────── reading ─────────────────────────
def idx(t):
    return int(t.get("playlist index") or 0)


def num(x, default=0):
    try:
        return int(float(x))
    except (TypeError, ValueError):
        return default


def first_artist(s):
    return re.split(r",\s+| & | feat\.? | with ", s or "")[0].strip()


def loose_artist(t):
    return match.loose(first_artist(t.get("albumartist") or t.get("artist") or ""))


def song_key(t):
    """The song itself, whichever edition: its artist and title with the edition and asides set aside."""
    return (match.loose(first_artist(t.get("artist") or "")), match.title_word(match.bare(t.get("title") or "")))


def block_key(t):
    aid = str(t.get("album_id") or "")
    if aid not in ("", "0"):
        return "id:" + aid
    alb = (t.get("album") or "").strip()
    if not alb:
        return "one:%d" % idx(t)  # a song of no album: a block of its own
    return "n:" + match.copies(first_artist(t.get("albumartist") or t.get("artist") or ""), alb)


def library_maps(ctx):
    """version id → the library's best copy of that album; key → best copy (for songs queued from a service, which carry no id)."""
    by_id, by_key = {}, {}
    for e in ctx.albums():
        by_id[e[0]] = e
        for v in (e[10] if len(e) > 10 else []):
            by_id[v[0]] = e
        by_key[match.copies(e[2], e[1])] = e
    return by_id, by_key


def read(ctx, player):
    st = ctx.rpc(player, "status", "0", "1000", "tags:" + TAGS)
    loop = sorted(st.get("playlist_loop") or [], key=idx)
    return st, loop


def keeps(ctx, player):
    return set((ctx.kv_get(KEEPS, {}) or {}).get(player) or [])


def loose(ctx, player):
    return set((ctx.kv_get(LOOSE, {}) or {}).get(player) or [])


def blocks_of(ctx, loop, cur, player, with_better=True):
    radio, why, kept, apart = ctx.radio(player), ctx.why(), keeps(ctx, player), loose(ctx, player)
    by_id, by_key = library_maps(ctx) if with_better else ({}, {})
    out, last = [], None
    for t in loop:
        t = dict(t)
        u = t.get("url") or ""
        t["_src"] = "radio" if u in radio else "you"
        if why.get(u):
            t["_why"] = why[u]
        t["_keep"] = u in kept
        t["_state"] = "played" if idx(t) < cur else "now" if idx(t) == cur else "next"
        k = "one:%d" % idx(t) if u in apart else block_key(t)  # split into songs: each its own, where it stands
        if not out or out[-1]["key"] != k or last is None:
            out.append({"key": k, "rows": []})
        out[-1]["rows"].append(t)
        last = t
    for b in out:
        rows = b["rows"]
        names = {loose_artist(r) for r in rows}
        b["album"] = rows[0].get("album") or ""
        b["artist"] = (next((r["albumartist"] for r in rows if r.get("albumartist")), "") or min((r.get("artist") or "" for r in rows), key=len)) if len(names) == 1 else "Various Artists"
        b["year"] = max((num(r.get("year")) for r in rows), default=0)
        b["art"] = rows[0]
        b["start"], b["end"], b["n"] = idx(rows[0]), idx(rows[-1]), len(rows)
        b["dur"] = round(sum(float(r.get("duration") or 0) for r in rows))
        b["keep"] = all(r["_keep"] for r in rows)
        b["loose"] = len(rows) == 1 and (rows[0].get("url") or "") in apart
        b["radio"] = sum(1 for r in rows if r["_src"] == "radio")
        b["state"] = "played" if b["end"] < cur else "now" if b["start"] <= cur <= b["end"] else "next"
        b["lib"], b["better"] = 0, None
        if with_better and b["album"]:
            aid = num(rows[0].get("album_id"))
            e = by_id.get(aid) if aid else by_key.get(match.copies(rows[0].get("albumartist") or rows[0].get("artist") or "", b["album"]))
            if e:
                b["lib"] = e[0]
                local_now = bool(aid)
                if (aid and aid != e[0]) or (not aid and len(e) > 9 and e[9] == "local" and not local_now):
                    b["better"] = {"id": e[0], "words": e[6] if len(e) > 6 else "", "source": e[9] if len(e) > 9 else "local"}
    return out


def state(ctx, player):
    st, loop = read(ctx, player)
    cur = num(st.get("playlist_cur_index"))
    return {"player": player, "cur": cur, "mode": st.get("mode") or "stop", "time": float(st.get("time") or 0), "dur": float(st.get("duration") or 0),
            "shuffle": num(st.get("playlist shuffle")), "repeat": num(st.get("playlist repeat")), "total": len(loop),
            "blocks": blocks_of(ctx, loop, cur, player), "undo": undo_list(ctx, player), "at": time.time()}


# ───────────────────────── saved queues (undo) ─────────────────────────
def names_of(loop, ixs):
    """What a change touched, as people would say it: an album of several songs taken whole by its title, else each
    song by its own (the first 20)."""
    ixs, out, run, last = set(ixs), [], [], None
    def flush(run):
        got = [t for t in run if idx(t) in ixs]
        if not got:
            return
        if len(run) > 1 and len(got) == len(run) and (run[0].get("album") or ""):
            out.append(run[0]["album"])
        else:
            out.extend(t.get("title") or "" for t in got)
    for t in loop:
        k = block_key(t)
        if run and k != last:
            flush(run)
            run = []
        run.append(t)
        last = k
    flush(run)
    return [x for x in out if x][:20]



def undo_list(ctx, player):
    now = time.time()
    return [{"id": s["id"], "kind": s.get("kind", ""), "n": s.get("n", 0), "albums": s.get("albums", 0), "names": s.get("names") or [], "at": s["at"], "count": len(s["urls"])} for s in reversed((ctx.kv_get(UNDO, {}) or {}).get(player) or []) if now - s["at"] < UNDO_HOURS * 3600]


def snapshot(ctx, player, kind, n=0, albums=0, st=None, loop=None, names=()):
    if st is None:
        st, loop = read(ctx, player)
    urls = [t.get("url") for t in loop]
    if not urls or not all(urls):
        return None
    snaps = ctx.kv_get(UNDO, {}) or {}
    now = time.time()
    mine = [s for s in (snaps.get(player) or []) if now - s["at"] < UNDO_HOURS * 3600]
    snap = {"id": "%d" % (now * 1000), "at": now, "kind": kind, "n": n, "albums": albums, "names": list(names)[:20], "cur": num(st.get("playlist_cur_index")), "time": float(st.get("time") or 0),
            "mode": st.get("mode") or "stop", "urls": urls}
    snaps[player] = (mine + [snap])[-UNDO_KEEP:]
    ctx.kv_set(UNDO, snaps)
    return snap["id"]


def restore(ctx, player, sid):
    snaps = (ctx.kv_get(UNDO, {}) or {}).get(player) or []
    snap = next((s for s in snaps if s["id"] == sid), None)
    if not snap:
        return {"error": "gone"}
    st, loop = read(ctx, player)
    cur = num(st.get("playlist_cur_index"))
    live_now = next((t.get("url") for t in loop if idx(t) == cur), None)
    urls, scur = snap["urls"], snap["cur"]
    if live_now and live_now == urls[scur]:  # the song playing is still the one: what follows it is put back, the song plays on
        for t in sorted(loop, key=lambda t: -idx(t)):
            if idx(t) > cur:
                ctx.rpc(player, "playlist", "delete", str(idx(t)))
        for u in urls[scur + 1:]:
            ctx.rpc(player, "playlist", "add", u)
    elif live_now and live_now in urls:  # the music has moved on to another song of that queue: it comes back around the song
        # playing, which plays on. Rewinding to where the queue stood when it was kept replayed High Hopes (2026-12-21)
        j = min((n for n, u in enumerate(urls) if u == live_now), key=lambda n: abs(n - scur))
        for t in sorted(loop, key=lambda t: -idx(t)):
            if idx(t) > cur:
                ctx.rpc(player, "playlist", "delete", str(idx(t)))
        for _ in range(cur):
            ctx.rpc(player, "playlist", "delete", "0")
        for u in urls[:j] + urls[j + 1:]:
            ctx.rpc(player, "playlist", "add", u)
        apply_order(ctx, player, list(range(1, j + 1)) + [0] + list(range(j + 1, len(urls))))
    else:  # the queue as it was, the song at the place it had reached
        ctx.rpc(player, "playlist", "clear")
        for u in urls:
            ctx.rpc(player, "playlist", "add", u)
        if snap["mode"] == "play" or snap["time"] > 1:
            ctx.rpc(player, "playlist", "index", str(scur))
            if snap["time"] > 3:
                ctx.rpc(player, "time", str(int(snap["time"])))
            if snap["mode"] != "play":
                ctx.rpc(player, "pause", "1")
    return {"ok": True}


# ───────────────────────── reordering ─────────────────────────
def apply_order(ctx, player, order):
    """order: the old indexes in the order they should now stand (all of them). As few moves as it takes."""
    work = list(range(len(order)))
    for t, want in enumerate(order):
        if work[t] != want:
            s = work.index(want, t)
            ctx.rpc(player, "playlist", "move", str(s), str(t))
            work.insert(t, work.pop(s))


def place(n, cur, movers, to):
    """The full order (old indexes) with movers (in their own order) placed: 'next' (after the playing song), 'end', or
    {'before': index} (before that song, which stays where it is)."""
    movers = [i for i in sorted(set(movers)) if i != cur and 0 <= i < n]
    rest = [i for i in range(n) if i not in set(movers)]
    if to == "end":
        pos = len(rest)
    elif isinstance(to, dict) and "before" in to:
        b = num(to["before"], -1)
        while b in movers:
            b += 1
        pos = rest.index(b) if b in rest else len(rest)
    else:  # next
        pos = rest.index(cur) + 1 if cur in rest else 0
    return rest[:pos] + movers + rest[pos:]


def units(loop, cur):
    """The upcoming songs (after the playing one) as blocks: [[old indexes]], the album playing leading as one that holds its place."""
    out, last = [], None
    for t in loop:
        if idx(t) <= cur:
            continue
        k = block_key(t)
        if not out or last != k:
            out.append([])
        out[-1].append(idx(t))
        last = k
    return out


def track_order(t):
    return (num(t.get("disc")) or 1, num(t.get("tracknum")) or 9999, idx(t))


def sort_key(by, t, rows):
    """A block's place under one of the sorts: by its first song's artist, the album's year, its title, or its length."""
    r = rows[0]
    art = match.loose(re.sub(r"^the ", "", first_artist(r.get("albumartist") or r.get("artist") or "").lower()))
    if by == "year":
        return (max([num(x.get("year")) for x in rows] or [0]) or 9999, art, (r.get("album") or "").lower())
    if by == "title":
        return ((r.get("album") or r.get("title") or "").lower(), art)
    if by == "length":
        return (sum(float(x.get("duration") or 0) for x in rows), art)
    return (art, max([num(x.get("year")) for x in rows] or [0]) or 9999, (r.get("album") or "").lower())


# ───────────────────────── the changes ─────────────────────────
def delete_all(ctx, player, indexes):
    for i in sorted(set(indexes), reverse=True):
        ctx.rpc(player, "playlist", "delete", str(i))


def do(ctx, req):
    player, what = req.get("player") or "", req.get("what") or ""
    with LOCK:
        try:
            out = run(ctx, player, what, req)
        except Exception as e:  # Lyrion not answering, or refusing: said, the queue as far as it got
            out = {"error": "%s: %s" % (type(e).__name__, e)}
    if out.get("error"):
        return out
    out.update(state=state(ctx, player))
    return out


def run(ctx, player, what, req):
    if what == "undo":
        r = restore(ctx, player, str(req.get("id") or ""))
        return r
    st, loop = read(ctx, player)
    cur = num(st.get("playlist_cur_index"))
    n = len(loop)
    by_i = {idx(t): t for t in loop}
    blocks = blocks_of(ctx, loop, cur, player, with_better=what == "swap")
    kept = keeps(ctx, player)
    pinned = {idx(t) for t in loop if t.get("url") in kept}
    wanted = sorted({num(i, -1) for i in (req.get("indexes") or []) if 0 <= num(i, -1) < n})
    made = None  # (label, songs changed)

    def snap(kind, n_=0, albums=0, ixs=()):
        return snapshot(ctx, player, kind, n_, albums, st, loop, names_of(loop, ixs))

    def albums_in(ixs):
        return len({block_key(by_i[i]) for i in ixs if i in by_i})

    if what == "remove":
        if not wanted:
            return {"error": "nothing chosen"}
        sid = snap("remove", len(wanted), albums_in(wanted), wanted)
        delete_all(ctx, player, wanted)
        return {"ok": True, "undo": sid, "n": len(wanted), "albums": albums_in(wanted), "names": names_of(loop, wanted)}
    if what == "remove_artist":
        who = match.loose(first_artist(req.get("artist") or ""))
        gone = [idx(t) for t in loop if idx(t) > cur and idx(t) not in pinned and who in (loose_artist(t), match.loose(first_artist(t.get("artist") or "")))]
        if not gone:
            return {"error": "none of theirs to come"}
        sid = snap("remove_artist", len(gone), 0, gone)
        delete_all(ctx, player, gone)
        return {"ok": True, "undo": sid, "n": len(gone)}
    if what == "clear":
        sid = snap("clear", n, len({b["key"] for b in blocks}))
        ctx.rpc(player, "playlist", "clear")
        return {"ok": True, "undo": sid, "n": n}
    if what == "move":
        movers = [i for i in wanted if i != cur]
        if not movers:
            return {"error": "nothing to move"}
        to = req.get("to")
        if to == "end":  # the end of what you chose: before the radio's picks yet to play
            tail = radio_tail(loop, cur, ctx.radio(player), set(movers))
            if tail is not None:
                to = {"before": tail}
        order = place(n, cur, movers, to if to in ("next", "end") or isinstance(to, dict) else "next")
        if order == list(range(n)):
            return {"ok": True}
        sid = snap("move", len(movers), albums_in(movers), movers)
        apply_order(ctx, player, order)
        return {"ok": True, "undo": sid, "n": len(movers), "albums": albums_in(movers), "names": names_of(loop, movers)}
    if what in ("sort", "gather"):
        us = units(loop, cur)
        if len(us) < 2 and what == "sort":
            return {"error": "nothing to sort"}
        if what == "gather":
            order_in = req.get("album_order", True)
            seen, groups = {}, []
            if cur in by_i and not block_key(by_i[cur]).startswith("one:"):  # the album playing: its songs still to come come first
                seen[block_key(by_i[cur])] = []
                groups.append(seen[block_key(by_i[cur])])
            for u in us:
                k = block_key(by_i[u[0]])
                if k.startswith("one:"):
                    groups.append(list(u))
                elif k in seen:
                    seen[k].extend(u)
                else:
                    seen[k] = list(u)
                    groups.append(seen[k])
            if order_in:
                for g in groups:
                    if len(g) > 1 and not block_key(by_i[g[0]]).startswith("one:"):
                        pins = [i for i in g if i in pinned]
                        if not pins:
                            g.sort(key=lambda i: track_order(by_i[i]))
            new_units = [g for g in groups if g]
        else:
            by = req.get("by") if req.get("by") in SORTS else "artist"
            lead = us[0] if us and cur in by_i and block_key(by_i[us[0][0]]) == block_key(by_i[cur]) else None
            body = us[1:] if lead else us
            fixed = [any(i in pinned for i in u) for u in body]
            free = [u for u, f in zip(body, fixed) if not f]  # a block with a kept song holds its place
            if by == "reverse":
                free.reverse()
            elif by == "random":
                random.shuffle(free)
            else:
                free.sort(key=lambda u: sort_key(by, by_i[u[0]], [by_i[i] for i in u]))
            order_units = free
            it = iter(order_units)
            placed = [u if f else next(it) for u, f in zip(body, fixed)]
            new_units = ([lead] if lead else []) + placed
        order = list(range(cur + 1)) + [i for u in new_units for i in u]
        if sorted(order) != list(range(n)):
            return {"error": "couldn't sort that"}
        if order == list(range(n)):
            return {"ok": True, "same": True}
        sid = snap("gather" if what == "gather" else "sort")
        apply_order(ctx, player, order)
        return {"ok": True, "undo": sid}
    if what == "dedupe":
        seen, gone = {song_key(by_i[cur])} if cur in by_i else set(), []
        for t in loop:
            if idx(t) <= cur:
                continue
            k = song_key(t)
            if k in seen and idx(t) not in pinned:
                gone.append(idx(t))
            seen.add(k)
        if not gone:
            return {"ok": True, "n": 0}
        sid = snap("dedupe", len(gone), 0, gone)
        delete_all(ctx, player, gone)
        return {"ok": True, "undo": sid, "n": len(gone)}
    if what == "drop_radio":
        radio = ctx.radio(player)
        gone = [idx(t) for t in loop if idx(t) > cur and (t.get("url") in radio) and idx(t) not in pinned]
        if not gone:
            return {"ok": True, "n": 0}
        sid = snap("drop_radio", len(gone), 0, gone)
        delete_all(ctx, player, gone)
        return {"ok": True, "undo": sid, "n": len(gone)}
    if what == "keep":
        allk = ctx.kv_get(KEEPS, {}) or {}
        urls = {by_i[i].get("url") for i in wanted if by_i[i].get("url")}
        mine = set(allk.get(player) or [])
        mine = (mine | urls) if req.get("on") else (mine - urls)
        mine &= {t.get("url") for t in loop}  # only what is in the queue: the list never grows past it
        allk[player] = sorted(mine)
        ctx.kv_set(KEEPS, allk)
        return {"ok": True}
    if what == "swap":
        done, rows = 0, [t for t in loop if idx(t) in set(wanted)]
        if not rows:
            return {"error": "nothing chosen"}
        sid = snap("swap")
        groups = {}
        for b in blocks:
            if b["better"]:
                for r in b["rows"]:
                    groups[idx(r)] = b["better"]["id"]
        cache = {}
        for i in sorted((i for i in wanted if i in groups and i != cur), reverse=True):
            aid = groups[i]
            if aid not in cache:
                cache[aid] = ctx.rpc("", "titles", "0", "300", "album_id:%d" % aid, "sort:tracknum", "tags:uatit").get("titles_loop") or []
            hit = swap_match(by_i[i], cache[aid])
            if not hit or not hit.get("url"):
                continue
            ctx.rpc(player, "playlist", "add", hit["url"])
            ctx.rpc(player, "playlist", "move", str(len(loop)), str(i + 1))  # the one just added, at the end, to just after the old
            ctx.rpc(player, "playlist", "delete", str(i))
            done += 1
        return {"ok": True, "undo": sid, "n": done}
    if what == "loose":  # an album split into its songs (on), or its songs together again (off): nothing moves
        allk = ctx.kv_get(LOOSE, {}) or {}
        mine = set(allk.get(player) or [])
        if req.get("on"):
            urls = {by_i[i].get("url") for i in wanted if by_i[i].get("url")}
        else:  # the run of this song's album around it, split before, together again
            t = by_i.get(wanted[0]) if wanted else None
            k = block_key(t) if t else None
            urls = {x.get("url") for x in loop if k and block_key(x) == k}
        mine = (mine | urls) if req.get("on") else (mine - urls)
        mine &= {t.get("url") for t in loop}  # only what is in the queue
        allk[player] = sorted(mine)
        ctx.kv_set(LOOSE, allk)
        return {"ok": True, "n": len(urls), "on": bool(req.get("on"))}
    if what == "to_album":  # a song swapped for its whole album, where it stands; a song playing plays on inside it
        i = num(req.get("index"), -1)
        t = by_i.get(i)
        aid = (num(t.get("album_id")) or num(req.get("album_id"))) if t else 0  # a streamed song: the library's copy of its album, when the app names it
        if aid:
            songs = sorted(ctx.rpc("", "titles", "0", "500", "album_id:%d" % aid, "tags:uti").get("titles_loop") or [], key=track_order)
        elif t and t.get("album") and ctx.away:  # a streamed song: its album from the service
            songs = ctx.away(t, player) or []
        else:
            return {"error": "no album for this song"}
        b = next(x for x in blocks if x["start"] <= i <= x["end"])  # the run of its album it stands in, filled out whole
        s0, e0 = b["start"], b["end"]
        urls = [x.get("url") for x in songs if x.get("url")]
        if len(urls) < 2:
            return {"error": "it's the album's only song"}
        play_url = by_i[cur].get("url") if s0 <= cur <= e0 and cur in by_i else None
        if play_url and play_url not in urls:  # another copy playing (a streamed one): it stands in its own place in the album
            want = match.title_word(match.bare(by_i[cur].get("title") or ""))
            at = next((n for n, x in enumerate(songs) if x.get("url") and match.title_word(match.bare(x.get("title") or "")) == want), None)
            urls = [play_url if n == at else u for n, u in enumerate(urls)] if at is not None else [play_url] + urls
        sid = snap("to_album", e0 - s0 + 1, 1, list(range(s0, e0 + 1)))
        delete_all(ctx, player, [x for x in range(s0, e0 + 1) if x != cur or not play_url])
        adds = [u for u in urls if u != play_url]
        for u in adds:
            ctx.rpc(player, "playlist", "add", u)
        n2 = n - (e0 - s0 + 1) + (1 if play_url else 0) + len(adds)
        base = list(range(n2 - len(adds)))
        added = iter(range(n2 - len(adds), n2))
        pfx, sfx = base[:s0], base[s0 + (1 if play_url else 0):]
        mid = [s0 if (play_url and u == play_url) else next(added) for u in urls]
        apply_order(ctx, player, pfx + mid + sfx)
        return {"ok": True, "undo": sid, "n": len(urls), "names": [t.get("album") or ""]}
    if what == "to_playlist":
        urls = [by_i[i].get("url") for i in wanted if by_i[i].get("url")]
        if not urls or not ctx.playlist_add:
            return {"error": "nothing chosen"}
        r = ctx.playlist_add({"urls": urls, "playlist_id": req.get("playlist_id"), "name": req.get("name")})
        return r if r.get("error") else {"ok": True, "n": r.get("added", len(urls))}
    if what in ("copy_to", "swap_with"):
        other = req.get("to") or ""
        if not other or other == player:
            return {"error": "pick another room"}
        ost, oloop = read(ctx, other)
        sid, osid = snap(what), snapshot(ctx, other, "from_room", len(oloop), 0, ost, oloop)
        mine = {"urls": [t.get("url") for t in loop], "cur": cur, "time": float(st.get("time") or 0), "mode": st.get("mode") or "stop"}
        theirs = {"urls": [t.get("url") for t in oloop], "cur": num(ost.get("playlist_cur_index")), "time": float(ost.get("time") or 0), "mode": ost.get("mode") or "stop"}
        put(ctx, other, mine)
        if what == "swap_with":
            put(ctx, player, theirs)
        return {"ok": True, "undo": sid}
    return {"error": "unknown: %s" % what}


def put(ctx, player, q):
    """A queue set into a room: its songs, the song it had reached, and where in it (paused if it wasn't playing)."""
    ctx.rpc(player, "playlist", "clear")
    for u in q["urls"]:
        if u:
            ctx.rpc(player, "playlist", "add", u)
    if q["urls"]:
        ctx.rpc(player, "playlist", "index", str(q["cur"]))
        if q["time"] > 3:
            ctx.rpc(player, "time", str(int(q["time"])))
        if q["mode"] != "play":
            ctx.rpc(player, "pause", "1")


def swap_match(t, songs):
    """The better copy's song for one of the queue's: by its title; else one title the start of the other (a service's
    copy adds the subtitles: "Come On! Feel the Illinoise! Part I: The World's Columbian Exposition…" for the file's
    "Come On! Feel The Illinoise!"); else the same disc and track number. Three of Illinois's 22 stayed behind on the title
    alone, the album in pieces (2026-12-21)."""
    word = lambda x: match.title_word(match.bare(x.get("title") or ""))
    want = word(t)
    hit = next((x for x in songs if word(x) == want), None)
    if not hit and len(want) >= 6:
        hit = next((x for x in songs if word(x).startswith(want) or (len(word(x)) >= 6 and want.startswith(word(x)))), None)
    if not hit and num(t.get("tracknum")):
        hit = next((x for x in songs if num(x.get("tracknum")) == num(t.get("tracknum")) and (num(x.get("disc")) or 1) == (num(t.get("disc")) or 1)), None)
    return hit


# ───────────────────────── a queue replaced, kept first ─────────────────────────
def save_before_replace(ctx, player):
    """Before music replaces a room's queue (Spin it, a song tapped, a station, a playlist): the queue as it was, kept
    among its earlier queues to put back. Only one worth keeping: two songs or more. Its id, or None."""
    st, loop = read(ctx, player)
    if len(loop) < 2:
        return None
    return snapshot(ctx, player, "replace", len(loop), len({block_key(t) for t in loop}), st, loop, names_of(loop, [idx(t) for t in loop]))


# ───────────────────────── next: after the album playing, after what was sent next before ─────────────────────────
NEXTS = "queue-nexts"  # player → the addresses sent "next" that haven't played yet (each later one goes after them)


def next_spot(loop, cur, movers, unit, nexts):
    """Where songs sent "next" go, as the index (in loop) they go before, or None for the end. After the song playing;
    for an album (unit "album"), after the rest of the album playing too, so it isn't split. Either way after what was
    sent next before and hasn't played (first sent, first played)."""
    by_i = {idx(t): t for t in loop}
    playing = by_i.get(cur)
    here = block_key(playing) if playing else None
    i = cur + 1
    while i in by_i:
        t = by_i[i]
        if i in movers or (t.get("url") in nexts) or (unit == "album" and here and block_key(t) == here):
            i += 1
            continue
        break
    return i if i in by_i else None


def radio_tail(loop, cur, radio, skip=()):
    """Where the queue's trailing run of the radio's picks yet to play begins (the index), or None: music added to the end
    goes before it, what you chose ahead of what the squatch chose (Chad, 2026-12-21)."""
    start = None
    for t in sorted(loop, key=idx, reverse=True):
        i = idx(t)
        if i in skip:
            continue
        if i <= cur or t.get("url") not in radio:
            break
        start = i
    return start


def add_next(ctx, player, add, unit="song", wait=10.0, sleep=time.sleep):
    """Music sent "next": added at the end by add() (Lyrion's, a plugin's), then moved to its place (next_spot). A
    plugin may add its songs a moment later, so the queue is read until it stops growing. {"ok", "n", "after"}:
    after is the album the songs were placed after ("" when straight after the song playing)."""
    with LOCK:
        st, loop = read(ctx, player)
        n0 = len(loop)
        add()
        waited, n1, still = 0.0, n0, 0
        while waited < wait:
            st, loop = read(ctx, player)
            if len(loop) > n1:
                n1, still = len(loop), 0
            elif len(loop) > n0:
                still += 1
                if still >= 2:
                    break
            sleep(0.3)
            waited += 0.3
        if len(loop) <= n0:
            return {"error": "nothing was added"}
        cur = num(st.get("playlist_cur_index"))
        movers = list(range(n0, len(loop)))
        allk = ctx.kv_get(NEXTS, {}) or {}
        upcoming = {t.get("url") for t in loop if idx(t) > cur}
        nexts = [u for u in (allk.get(player) or []) if u in upcoming]  # what played, or went, is forgotten
        before = radio_tail(loop, cur, ctx.radio(player), set(movers)) if unit == "end" else next_spot(loop, cur, set(movers), unit, set(nexts))
        if before is not None:
            rest = [i for i in range(len(loop)) if i not in set(movers)]
            pos = rest.index(before)
            apply_order(ctx, player, rest[:pos] + movers + rest[pos:])
        by_i = {idx(t): t for t in loop}
        if unit != "end":  # only what was sent next holds its place for the next one sent
            allk[player] = (nexts + [by_i[i].get("url") for i in movers if by_i[i].get("url")])[-300:]
            ctx.kv_set(NEXTS, allk)
        prev = by_i.get((before if before is not None else n0) - 1)  # what plays just before them
        playing = by_i.get(cur)
        if not prev or idx(prev) == cur:
            after = ""
        elif playing and block_key(prev) == block_key(playing) and (playing.get("album") or ""):
            after = playing["album"]
        else:
            after = prev.get("album") if not block_key(prev).startswith("one:") and prev.get("album") else (prev.get("title") or "")
        return {"ok": True, "n": len(movers), "after": after}
