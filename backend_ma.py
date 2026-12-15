"""Music Assistant as Soundsquatch's music server, spoken to as if it were Lyrion (a trial: branch music-assistant).

Soundsquatch asks Lyrion everything through its JSON-RPC (the server's rpc(), the app's /jsonrpc.js). With MA_URL set,
those asks come here instead, and the few Lyrion commands the app and the shelves rely on are answered from Music
Assistant's websocket API (ws://host:8095/ws, a token from its Settings → Profile) in Lyrion's own shapes:
  players, status, playlistcontrol (an album or a track: load, add, insert), playlist (next, previous, a place, clear,
  shuffle), play, pause, stop, mixer volume, time (seek), titles album_id:N (its songs), serverstatus.
Anything else answers {} (as Lyrion does for a plugin that isn't there), so Lyrion-only features stay hidden.

Music Assistant's ids aren't Lyrion's numbers: an album keeps its library number; a song gets a number of our own,
made from its uri and kept on disk (song_id).

A command Music Assistant refuses (a room it can't group with this one) or can't be asked (not answering, a token it
won't take) is said so: Trouble, with its own words when it gave them, never an empty answer taken for done.
"""
import hashlib
import json
import os
import re
import threading
import time
import urllib.parse

import match
import websocket  # websocket-client

MA_URL = os.environ.get("MA_URL", "").rstrip("/")  # http://host:8095 (or set in Settings: configure())
MA_TOKEN_FILE = os.environ.get("MA_TOKEN_FILE", "")
ON = bool(MA_URL)


def configure(url, token_file):
    """Music Assistant's address and token file, from the house's settings: set, it is the music server; empty, Lyrion is."""
    global MA_URL, MA_TOKEN_FILE, ON, _client
    url = (url or "").strip().rstrip("/")
    if url and not url.startswith("http"):
        url = "http://" + url
    if url and not url.split("//", 1)[1].count(":"):
        url += ":8095"
    if (url, token_file) != (MA_URL, MA_TOKEN_FILE):
        _client = None  # asked again with the new address or token
    MA_URL, MA_TOKEN_FILE, ON = url, token_file, bool(url)


class Refused(RuntimeError):
    """Music Assistant answered, and said no: said is its own reason ("Player X can not be grouped with Y")."""

    def __init__(self, text, said):
        super().__init__(text)
        self.said = said


class Trouble(Exception):
    """A command that wasn't carried out: refused (said, Music Assistant's reason) or never answered (said empty)."""

    def __init__(self, text, said=""):
        super().__init__(text)
        self.said = said


class Client:
    """One connection, asks one at a time (a reply is matched by its message id; events in between are passed over)."""

    def __init__(self, url, token):
        self.url, self.token, self.ws, self.n = url, token, None, 0
        self.lock = threading.Lock()

    def _open(self):
        ws = websocket.create_connection(self.url.replace("http", "ws", 1) + "/ws", timeout=30)
        ws.recv()  # the server's hello
        self.ws = ws
        try:
            got = self._ask("auth", token=self.token)
        except Exception:
            self.ws = None
            raise
        if got.get("error_code") or not (got.get("result") or {}).get("authenticated", True):
            # kept only once logged in: a connection held after a failed login (Music Assistant restarting, say)
            # answered "Authentication is required" to everything until Soundsquatch itself restarted
            self.ws = None
            try:
                ws.close()
            except Exception:
                pass
            raise RuntimeError("Music Assistant refused the token")

    def _ask(self, command, **args):
        self.n += 1
        mid = str(self.n)
        self.ws.send(json.dumps({"message_id": mid, "command": command, "args": args}))
        while True:
            got = json.loads(self.ws.recv())
            if got.get("message_id") == mid:
                return got

    def call(self, command, **args):
        with self.lock:
            for attempt in (0, 1):
                try:
                    if not self.ws:
                        self._open()
                    got = self._ask(command, **args)
                    if got.get("error_code"):
                        if not attempt and "uthentication" in str(got.get("details")):  # the login didn't hold: log in again, once
                            self.ws = None
                            continue
                        raise Refused(f"{command}: {got.get('details')}", str(got.get("details") or ""))
                    return got.get("result")
                except (websocket.WebSocketException, OSError):
                    self.ws = None
                    if attempt:
                        raise


_client = None


def check():
    """For Settings: (ok, what it says)."""
    try:
        info = client().call("info") or {}
        n = client().call("music/albums/count") or 0
        return True, f"Music Assistant {info.get('server_version', '')}, {n:,} albums"
    except Exception as e:
        msg = str(e)
        return False, "the token isn't accepted" if "token" in msg.lower() or "auth" in msg.lower() else f"not answering ({type(e).__name__})"


def client():
    global _client
    if _client is None:
        try:
            token = open(MA_TOKEN_FILE).read().strip() if MA_TOKEN_FILE else os.environ.get("MA_TOKEN", "")
        except OSError:
            token = ""
        _client = Client(MA_URL, token)
    return _client


# ───────────────────────── ids: songs get numbers of our own ─────────────────────────
# A song's number is made from its address and kept on disk (ID_FILE), so a page left open across a restart still means
# the same song (numbered as they were met, an old page's number came to mean another song, or none).
ID_FILE = ""  # set by the server: where the numbers are kept
_uris, _id_lock, _id_db = {}, threading.Lock(), [None]


def _ids_db():
    if _id_db[0] is None and ID_FILE:
        import sqlite3
        db = sqlite3.connect(ID_FILE, check_same_thread=False)
        db.execute("create table if not exists songs (id integer primary key, uri text)")
        _id_db[0] = db
    return _id_db[0]


def song_id(uri):
    """The song's number: from its address (52 bits, a whole number the app's JavaScript keeps exactly)."""
    if not uri:
        return 0
    n = int(hashlib.sha1(uri.encode()).hexdigest()[:13], 16)
    with _id_lock:
        if n not in _uris:
            _uris[n] = uri
            db = _ids_db()
            if db:
                db.execute("insert or ignore into songs values (?,?)", (n, uri))
                db.commit()
    return n


def uri_of(n):
    """A song's address by its number, or None."""
    with _id_lock:
        if n not in _uris:
            db = _ids_db()
            row = db.execute("select uri from songs where id = ?", (n,)).fetchone() if db else None
            if not row:
                return None
            _uris[n] = row[0]
        return _uris[n]


DIRECT_HOSTS = set()  # the picture sites the server's own proxy fetches from (Qobuz's, Wikimedia's…): set by the server


def image_url(im, size=1024):
    """One of an item's pictures as an address the server's picture proxy can fetch: the picture's own where it's on a
    site that proxy knows (Qobuz's covers), else Music Assistant's image proxy by the picture's id (local files' covers,
    and pictures from anywhere else: a podcast's own site, fanart.tv)."""
    path = str(im.get("path", ""))
    if im.get("remotely_accessible") and path.startswith("http") and (urllib.parse.urlparse(path).hostname or "") in DIRECT_HOSTS:
        return path
    if im.get("proxy_id"):  # its image proxy, by the picture's own id (sizes: 0, 80, 160, 256, 512, 1024)
        return f"{MA_URL}/imageproxy/{im['proxy_id']}?size={size}"
    return f"{MA_URL}/imageproxy?" + urllib.parse.urlencode({"path": urllib.parse.quote(im.get("path", ""), safe=""), "provider": im.get("provider", ""), "size": size})


def picture(item, size=600):
    """An item's cover (its first thumb), as image_url gives it."""
    for im in (item.get("metadata") or {}).get("images") or []:
        if im.get("type") == "thumb":
            return image_url(im)
    return ""


def best_format(item):
    fmts = [m.get("audio_format") or {} for m in item.get("provider_mappings") or []]
    return max(fmts, key=lambda f: (f.get("bit_depth") or 0, f.get("sample_rate") or 0), default={})


def quality_words(f):
    if not f.get("sample_rate"):
        return ""
    return f"{f.get('bit_depth') or 16}/{float(f['sample_rate']) / 1000:g}"


def source_of(item):
    doms = {m.get("provider_domain") for m in item.get("provider_mappings") or []}
    return "local" if doms & {"filesystem_local", "filesystem_smb", "filesystem_nfs"} else (sorted(doms - {"library"}) or ["local"])[0]


def artist_names(item):
    return " & ".join(a.get("name", "") for a in item.get("artists") or [] if a.get("name"))


IS_CAPTURE = lambda comment: False  # Soundsquatch's own test of a song's comment (soundsquatch.is_capture), set when it starts
CAPTURES = {}  # album id → (its local files, whether they are a capture): asked once an album, again when its files change


def captured(a):
    """An album whose own files are the turntable's recording, by any Soundsquatch: its local songs' comment says so (Music
    Assistant passes it on as the song's description). Music Assistant files a capture and the service's edition as one
    album, so it's the local songs that are asked."""
    local = sorted(m.get("item_id") or "" for m in a.get("provider_mappings") or [] if str(m.get("provider_domain", "")).startswith("filesystem"))
    if not local:
        return False
    hit = CAPTURES.get(a["item_id"])
    if hit and hit[0] == local:
        return hit[1]
    try:
        tracks = client().call("music/albums/album_tracks", item_id=str(a["item_id"]), provider_instance_id_or_domain="library") or []
    except Exception:
        return False  # asked again next time
    mine = next((t for t in tracks if any(str(m.get("provider_domain", "")).startswith("filesystem") for m in t.get("provider_mappings") or [])), None)
    CAPTURES[a["item_id"]] = (local, bool(mine and IS_CAPTURE((mine.get("metadata") or {}).get("description"))))
    return CAPTURES[a["item_id"]][1]


# ───────────────────────── the shelves ─────────────────────────
def library_rows():
    """Every album in Music Assistant's library as the shelves' rows: [id, title, artist, year, cover, rank, quality,
    artist id, genres, source, versions, when added], newest first (it gives the order, not the dates)."""
    albums, step = [], 500
    while True:
        got = client().call("music/albums/library_items", limit=step, offset=len(albums), order_by="timestamp_added_desc") or []
        albums += got
        if len(got) < step:
            break
    HEALTH.update(albums=len(albums), multi=sum(1 for a in albums if len(a.get("artists") or []) > 1))
    DEAD.clear()
    for a in albums:  # nothing playable (the service stopped streaming it): not on the shelves, but listed as gone
        if not any(m.get("available") for m in a.get("provider_mappings") or []):
            DEAD.append({"id": a["item_id"], "artist": (a.get("artists") or [{}])[0].get("name", ""), "title": a.get("name") or "",
                         "year": int(a.get("year") or 0), "art": picture(a), "source": source_of(a)})
    albums = [a for a in albums if any(m.get("available") for m in a.get("provider_mappings") or [])]
    rows = []
    for rank, a in enumerate(albums):
        first = dict((a.get("artists") or [{}])[0])  # the album's first artist, as Soundsquatch files albums
        if (first.get("name") or "").strip().lower() in ("various", "various artist", "va", "v.a."):
            first["name"] = "Various Artists"  # one name for them all, as Lyrion's shelves have it
        rows.append([int(a["item_id"]), a.get("name") or "", first.get("name") or "", int(a.get("year") or 0), picture(a), rank,
                     quality_words(best_format(a)), int(first.get("item_id") or 0) if str(first.get("item_id", "")).isdigit() else 0,
                     [], "vinyl" if captured(a) else source_of(a), [], 0])  # when added: Music Assistant says only the order (its rank)
    return rows


DEAD = []  # the library's albums with no playable copy left: the Gone list's
HEALTH = {"albums": 0, "multi": 0}  # how many albums it credits to several artists (most, in a library its old versions mixed up)


def damaged():
    """Music Assistant's library looks mixed up (most albums credited to several artists, as its older versions left
    some houses' libraries): its database reset puts it right."""
    return HEALTH["albums"] >= 50 and HEALTH["multi"] > HEALTH["albums"] * 0.25


def remove_album(album_id):
    """An album out of Music Assistant's library: {"uris": where it came from}, kept so it can be added back."""
    a = client().call("music/albums/get", item_id=str(album_id), provider_instance_id_or_domain="library") or {}
    uris = [f"{m['provider_instance']}://album/{m['item_id']}" for m in a.get("provider_mappings") or [] if m.get("provider_domain") not in ("library",)]
    client().call("music/library/remove_item", media_type="album", library_item_id=str(album_id))
    return {"uris": uris, "name": a.get("name") or ""}


def restore_album(ma):
    """A removed album added back to Music Assistant's library, from the first source that still has it."""
    for uri in ma.get("uris") or []:
        try:
            item = client().call("music/item_by_uri", uri=uri)
            if item:
                client().call("music/library/add_item", item=item)
                return True
        except Exception:
            continue
    return False


def drop_dead(item_id):
    """A dead album taken out of Music Assistant's library (once another edition has taken its place, or it is let go)."""
    client().call("music/library/remove_item", media_type="album", library_item_id=str(item_id))


def album_songs(album_id):
    return client().call("music/albums/album_tracks", item_id=str(album_id), provider_instance_id_or_domain="library") or []


# ───────────────────────── Lyrion's commands, answered ─────────────────────────
def _args(cmd):
    """Lyrion's tagged words (album_id:5) and the plain ones apart."""
    tagged, plain = {}, []
    for w in cmd:
        w = str(w)
        k, sep, v = w.partition(":")
        if sep and k.replace("_", "").isalpha() and not w.startswith("http"):
            tagged[k] = v
        else:
            plain.append(w)
    return tagged, plain


def _player(pid, every=None):
    return next((p for p in (every if every is not None else client().call("players/all") or []) if p.get("player_id") == pid), None)


def _outside(p, every):
    """What a room plays that Music Assistant didn't queue (its Spotify Connect or AirPlay receiver, the speaker's own app):
    (the source's name, its media, the source's abilities), or None. A room following another plays that room's queue."""
    src, media = p.get("active_source"), p.get("current_media") or {}
    if not src or src == p.get("player_id") or p.get("synced_to") or media.get("queue_item_id") or not (media.get("title") or media.get("uri")):
        return None
    if any(x.get("player_id") == src for x in every):  # another room's queue (a group's leader)
        return None
    source = next((x for x in p.get("source_list") or [] if x.get("id") == src), {})
    return source.get("name") or str(src), media, source


def _outside_row(name, m):
    return {"id": song_id(m.get("uri") or ""), "title": m.get("title") or "", "artist": m.get("artist") or "", "album": m.get("album") or "",
            "duration": float(m.get("duration") or 0), "artwork_url": m.get("image_url") or "", "url": m.get("uri") or "", "through": name, "playlist index": 0}


def _elapsed(x, playing):
    el = float(x.get("elapsed_time") or 0)
    at = x.get("elapsed_time_last_updated")
    return el + (time.time() - float(at) if playing and at else 0)


# What a room's queue has that a Soundsquatch command put there (Music Assistant marks nothing as its autoplay's):
# {room: {queue item ids}}, kept across restarts (STORE). The rest, in a room with autoplay or a radio on, is the
# radio's: what the ban sweep may take out (autoplay_uris).
HAND = {}
STORE = {"get": lambda k, d: d, "set": lambda k, v: None}  # the server's kept values (kv_get, kv_set)
_hand_loaded = [False]


def _hand():
    if not _hand_loaded[0]:
        _hand_loaded[0] = True
        HAND.update({k: set(v) for k, v in (STORE["get"]("ma-hand", {}) or {}).items()})
    return HAND


def _item_ids(pid):
    return {it.get("queue_item_id") for it in client().call("player_queues/items", queue_id=pid, limit=5000, offset=0) or []} - {None}


def enqueue(pid, media, option, **more):
    """play_media, and what it put in the queue noted as put there by hand."""
    before = set() if option == "replace" else _item_ids(pid)
    client().call("player_queues/play_media", queue_id=pid, media=media, option=option, **more)
    after, hand = _item_ids(pid), _hand()
    hand[pid] = (set() if more.get("radio_mode") else after) if option == "replace" else (hand.get(pid, set()) & after) | (after - before)
    STORE["set"]("ma-hand", {k: sorted(v) for k, v in hand.items()})


def autoplay_uris(pid):
    """The songs Music Assistant put in a room's queue itself (its autoplay, a radio's top-ups): in a room with either on,
    every one not put there by a Soundsquatch command. Songs added from Music Assistant's own app count as its too."""
    c = client()
    q = c.call("player_queues/get", queue_id=pid) or {}
    if not (q.get("dont_stop_the_music_enabled") or q.get("autoplay_enabled") or q.get("sources") or q.get("radio_source")):
        return set()
    mine = _hand().get(pid, set())
    return {(it.get("media_item") or {}).get("uri") for it in c.call("player_queues/items", queue_id=pid, limit=5000, offset=0) or []
            if it.get("queue_item_id") not in mine} - {None, ""}


def _track_row(item, index=None):
    """A queue item or an album song, as a status/titles row."""
    media = item.get("media_item") or item
    album = media.get("album") or {}
    f = best_format(media)
    row = {"id": song_id(media.get("uri") or ""), "title": media.get("name") or item.get("name") or "",
           "artist": artist_names(media), "album": album.get("name") or "", "duration": float(media.get("duration") or item.get("duration") or 0),
           "artwork_url": picture(media) or picture(album), "url": media.get("uri") or "", "album_id": album.get("item_id") or "",
           "tracknum": media.get("track_number") or "", "disc": media.get("disc_number") or "", "year": album.get("year") or "",
           "samplerate": str(int(f.get("sample_rate") or 0)), "samplesize": str(f.get("bit_depth") or ""), "type": f.get("content_type") or "",
           "src": source_of(media)}  # where it plays from: "local", or the service's ("qobuz", "spotify"), and its name
    row["src_name"] = next((p["name"] for p in streaming_providers() if p["domain"] == row["src"]), "") if row["src"] != "local" else ""
    if index is not None:
        row["playlist index"] = index
    return row


def move_queue(src, dst):
    """What one room plays, handed to another (Music Assistant moves the whole queue and the place in it)."""
    client().call("player_queues/transfer", source_queue_id=src, target_queue_id=dst, auto_play=True)
    return {"ok": True}


def players():
    out = []
    for p in client().call("players/all") or []:
        if p.get("type") == "group" and not p.get("group_members"):
            continue
        out.append({"playerid": p["player_id"], "name": p.get("display_name") or p.get("name") or "", "connected": int(bool(p.get("available"))),
                    "power": int(bool(p.get("powered"))), "isplaying": int(p.get("state") == "playing"), "model": p.get("provider") or "",
                    "canpoweroff": 1, "isplayer": 1})
    return {"count": len(out), "players_loop": out}


def status(pid, start, count):
    every = client().call("players/all") or []
    p, q = _player(pid, every), client().call("player_queues/get", queue_id=pid) or {}
    if not p:
        return {}
    cur = q.get("current_index")
    st = {"mode": {"playing": "play", "paused": "pause"}.get(q.get("state") or p.get("state"), "stop"), "time": float(q.get("elapsed_time") or 0),
          "power": int(bool(p.get("powered"))), "mixer volume": int(p.get("volume_level") or 0), "player_name": p.get("display_name") or "",
          "playlist shuffle": int(bool(q.get("shuffle_enabled"))), "playlist repeat": {"off": 0, "one": 1, "all": 2}.get(q.get("repeat_mode"), 0),
          "playlist_tracks": int(q.get("items") or 0), "can_seek": 1}
    if cur is not None:
        st["playlist_cur_index"] = cur
    try:  # its sleep timer: when it stops (a timestamp), as Lyrion's seconds to go
        ends = float(client().call("players/sleep_timer/get", player_id=pid) or 0)
    except Exception:  # a Music Assistant before the sleep timer
        ends = 0
    if ends > time.time():
        st["sleep"] = st["will_sleep_in"] = round(ends - time.time())
    members = [m for m in p.get("group_members") or [] if m]
    if p.get("synced_to"):  # following another room: that room leads
        lead = _player(p["synced_to"]) or {}
        members = [p["synced_to"]] + [m for m in lead.get("group_members") or [] if m and m != p["synced_to"]]
    if len(members) > 1:
        st["sync_master"], st["sync_slaves"] = members[0], ",".join(members[1:])
    out = _outside(p, every)
    if out:  # something Music Assistant didn't queue: the song as the source tells it, a queue of one
        name, m, source = out
        playing = (p.get("playback_state") or p.get("state")) == "playing"
        st.update({"mode": "play" if playing else "pause" if (p.get("playback_state") or p.get("state")) == "paused" else "stop", "time": _elapsed(m if m.get("elapsed_time") is not None else p, playing),
                   "playlist_tracks": 1, "playlist_cur_index": 0, "can_seek": int(bool(source.get("can_seek"))), "duration": float(m.get("duration") or 0),
                   "playlist shuffle": 0, "playlist repeat": 0, "through": name, "playlist_loop": [_outside_row(name, m)]})
        return st
    first = cur if start == "-" and cur is not None else int(start) if str(start).isdigit() else 0
    if st["playlist_tracks"]:
        items = client().call("player_queues/items", queue_id=pid, limit=max(1, int(count)), offset=first) or []
        st["playlist_loop"] = [_track_row(it, first + i) for i, it in enumerate(items)]
        if st["playlist_loop"] and cur is not None and first == cur:
            st["duration"] = st["playlist_loop"][0]["duration"]
    return st


def snapshot():
    """Every room's state and song in one ask (the listening log looks every couple of seconds): {room: (mode, uri)}."""
    out = {}
    for q in client().call("player_queues/all") or []:
        item = (q.get("current_item") or {}).get("media_item") or {}
        mode = {"playing": "play", "paused": "pause"}.get(q.get("state"), "stop")
        out[q["queue_id"]] = (mode, item.get("uri") or "" if mode != "stop" else "")
    every = client().call("players/all") or []
    for p in every:  # what plays from outside the queue (Spotify Connect through Music Assistant), as the queue's would
        got = _outside(p, every)
        if got:
            mode = {"playing": "play", "paused": "pause"}.get(p.get("playback_state") or p.get("state"), "stop")
            m = got[1]
            out[p["player_id"]] = (mode, (m.get("uri") or f"{got[0]}:{m.get('artist')}|{m.get('title')}") if mode != "stop" else "")
    return out


HEARD = None  # the listening log's ear, for the commands Soundsquatch itself sends (a skip, a new album)


def lms(pid, cmd):
    """One Lyrion command, answered from Music Assistant ({} where it has nothing like it)."""
    cmd = [str(c) for c in cmd]
    if not cmd:
        return {}
    if HEARD and pid and cmd[0] in ("playlist", "playlistcontrol") and len(cmd) > 1 and cmd[1] != "?" and cmd[1] not in ("shuffle", "repeat"):
        HEARD(pid, " ".join(cmd))  # heard as Lyrion's stream would tell it: "playlist index +1", "playlistcontrol cmd:load …"
    tagged, plain = _args(cmd)
    c = client()
    head = plain[0] if plain else ""
    try:
        if head == "players":
            return players()
        if head == "serverstatus":
            n = c.call("music/albums/count", favorite_only=False) or 0
            return {"lastscan": "0", "info total albums": n, "player count": players()["count"], "version": "Music Assistant"}
        if head == "status":
            return status(pid, plain[1] if len(plain) > 1 else "-", plain[2] if len(plain) > 2 else 1)
        if head == "playlists":  # Music Assistant's own playlists, as Lyrion's are asked for
            sub = plain[1] if len(plain) > 1 and not plain[1].isdigit() else ""
            pl = tagged.get("playlist_id")
            if not sub:
                got = c.call("music/playlists/library_items", limit=500) or []
                builtin = lambda x: x.get("provider") == "builtin" or any(m.get("provider_domain") == "builtin" for m in x.get("provider_mappings") or [])
                # what each may have done to it here: Music Assistant changes only one it marks editable, and has no
                # moving within one; a playlist made in it may go, a service's only from the service
                can = lambda x, own: (["add", "remove"] + (["delete"] if own else [])) if x.get("is_editable") else []
                loop = [{"id": int(x["item_id"]), "playlist": x.get("name") or "", "builtin": builtin(x), "can": can(x, builtin(x))} for x in got]
                loop += [{"id": k, "playlist": v["name"], "source": v["source"], "image": v["image"], "can": ["add", "remove"] if v["editable"] else []}
                         for k, v in source_playlists().items()]
                try:
                    songs = own_songs()
                except Exception:  # its songs not to be had just now: the playlists still listed
                    songs = []
                if songs:
                    loop.insert(0, {"id": "songs", "playlist": "Your songs", "songs": True, "count": len(songs), "image": picture(songs[0]) or picture(songs[0].get("album") or {}), "can": ["remove"]})
                return {"count": len(loop), "playlists_loop": loop}
            if pl == "songs":  # Your songs: its songs, or one taken out (no longer a favourite; liked on a service, out of the library, which tells the service)
                got = own_songs()
                if sub == "tracks":
                    return {"count": len(got), "playlisttracks_loop": [_track_row(t) for t in got]}
                if sub == "edit" and tagged.get("cmd") == "delete" and tagged.get("index", "").isdigit() and int(tagged["index"]) < len(got):
                    t = got[int(tagged["index"])]
                    if t.get("favorite"):
                        c.call("music/favorites/remove_item", media_type="track", library_item_id=str(t["item_id"]))
                    if _liked_on_service(t):
                        c.call("music/library/remove_item", media_type="track", library_item_id=str(t["item_id"]))
                    _songs[0] = 0
                    return {"playlist_id": "songs"}
                return {}
            if pl and str(pl).startswith("s") and str(pl) in _brought:  # brought into the library by an earlier change
                pl = tagged["playlist_id"] = _brought[str(pl)]
            elif pl and str(pl).startswith("s"):  # a streaming service's own playlist, not in the library
                sp = source_playlists().get(str(pl)) or source_playlists(again=True).get(str(pl))
                if sub == "tracks" and sp:
                    got = c.call("music/playlists/playlist_tracks", item_id=sp["item_id"], provider_instance_id_or_domain=sp["provider"]) or []
                    return {"count": len(got), "playlisttracks_loop": [_track_row(t) for t in got]}
                if sub == "edit" and sp and sp["editable"]:  # changed: brought into the library first (Music Assistant changes only those), then as one of its own
                    made = c.call("music/library/add_item", item=sp["uri"]) or {}
                    if not made.get("item_id"):
                        return {}
                    _brought[str(pl)] = str(made["item_id"])
                    pl = tagged["playlist_id"] = str(made["item_id"])
                    _source_pls[0] = 0  # listed again: it's the library's now
                else:
                    return {}
            if sub == "tracks" and pl:
                got = c.call("music/playlists/playlist_tracks", item_id=str(pl), provider_instance_id_or_domain="library") or []
                return {"count": len(got), "playlisttracks_loop": [_track_row(t) for t in got]}
            if sub == "new" and tagged.get("name"):
                made = c.call("music/playlists/create_playlist", name=tagged["name"]) or {}
                return {"playlist_id": made.get("item_id")}
            if sub == "edit" and pl and tagged.get("cmd") == "add" and tagged.get("url"):
                c.call("music/playlists/add_playlist_tracks", db_playlist_id=str(pl), uris=[tagged["url"]])
                return {"playlist_id": str(pl)}  # the library's id, for one brought in just now
            if sub == "edit" and pl and tagged.get("cmd") == "delete" and tagged.get("index", "").isdigit():
                c.call("music/playlists/remove_playlist_tracks", db_playlist_id=str(pl), positions_to_remove=[int(tagged["index"]) + 1])
                return {"playlist_id": str(pl)}
            if sub == "delete" and pl:
                c.call("music/library/remove_item", media_type="playlist", library_item_id=str(pl))
                return {}
            return {}
        if head == "titles" and tagged.get("track_id", "").isdigit() and uri_of(int(tagged["track_id"])):  # one song, by our number for it
            t = c.call("music/item_by_uri", uri=uri_of(int(tagged["track_id"]))) or {}
            return {"count": 1, "titles_loop": [_track_row(t)]} if t else {}
        if head == "playlist" and len(plain) > 2 and plain[1] in ("add", "insert") and "://" in plain[2]:  # a song by its address (one off the shelves): next, or at the end
            enqueue(pid, plain[2], "add" if plain[1] == "add" else "next")
            return {}
        if head == "playlist" and len(plain) > 2 and plain[1] == "play" and "://" in plain[2]:  # an address: the turntable's live stream, or a song off the shelves (an artist's best-known)
            enqueue(pid, plain[2], "replace")
            return {}
        if head == "playlist" and len(plain) > 2 and plain[1] == "save":  # the queue kept as a new playlist of Music Assistant's
            uris = [(it.get("media_item") or {}).get("uri") for it in c.call("player_queues/items", queue_id=pid, limit=5000, offset=0) or []]
            made = c.call("music/playlists/create_playlist", name=plain[2]) or {}
            if uris and made.get("item_id"):
                c.call("music/playlists/add_playlist_tracks", db_playlist_id=str(made["item_id"]), uris=[u for u in uris if u])
            return {"playlist_id": made.get("item_id")}
        if head == "titles" and tagged.get("search"):  # the library's songs by name (the app's search)
            got = c.call("music/tracks/library_items", search=tagged["search"], limit=min(int(plain[2]) if len(plain) > 2 and plain[2].isdigit() else 30, 200)) or []
            return {"count": len(got), "titles_loop": [_track_row(t) for t in got]}
        if head == "artists" and tagged.get("search"):  # the library's artists by name, with their numbers (a station's seeds)
            got = c.call("music/search", search_query=tagged["search"], media_types=["artist"], limit=20, library_only=True) or {}
            loop = [{"id": int(a["item_id"]), "artist": a.get("name") or ""} for a in got.get("artists") or [] if a.get("provider") == "library" and str(a.get("item_id", "")).isdigit()]
            return {"count": len(loop), "artists_loop": loop}
        if head == "titles" and tagged.get("artist_id"):  # an artist's songs in the library
            got = c.call("music/artists/artist_tracks", item_id=str(tagged["artist_id"]), provider_instance_id_or_domain="library", in_library_only=True) or []
            return {"count": len(got), "titles_loop": [_track_row(t) for t in got]}
        if head == "titles" and tagged.get("album_id"):
            songs = album_songs(tagged["album_id"])
            return {"count": len(songs), "titles_loop": [_track_row(s) for s in songs]}
        if head == "playlistcontrol":
            how = {"load": "replace", "add": "add", "insert": "next"}.get(tagged.get("cmd"), "replace")
            if tagged.get("album_id"):
                media = f"library://album/{tagged['album_id']}"
            elif tagged.get("playlist_id") == "songs":  # Your songs
                media = [t["uri"] for t in own_songs() if t.get("uri")]
                if not media:
                    return {}
            elif tagged.get("playlist_id", "").startswith("s"):  # a streaming service's own playlist, by its address
                sp = source_playlists().get(tagged["playlist_id"]) or source_playlists(again=True).get(tagged["playlist_id"])
                if not sp:
                    return {}
                media = sp["uri"]
            elif tagged.get("playlist_id"):
                media = f"library://playlist/{tagged['playlist_id']}"
            elif tagged.get("track_id"):  # one song, or several (track_id:1,2,3)
                media = [u for u in (uri_of(int(t)) for t in tagged["track_id"].split(",") if t.isdigit()) if u]
                if not media:
                    return {}
                media = media[0] if len(media) == 1 else media
            else:
                return {}
            enqueue(pid, media, how)
            if how == "replace" and tagged.get("play_index", "0") not in ("", "0"):
                c.call("player_queues/play_index", queue_id=pid, index=int(tagged["play_index"]))
            return {"count": 1}
        if pid and (head in ("play", "pause", "stop", "mode") or head == "time" and len(plain) > 1 and plain[1] != "?" or head == "playlist" and plain[1:3] in (["index", "+1"], ["index", "-1"])):
            every = c.call("players/all") or []
            p = _player(pid, every)
            if p and _outside(p, every):  # Spotify Connect and the like: the player's own buttons, not the queue's
                verb = plain[1] if head == "mode" and len(plain) > 1 else head
                if head == "time":
                    c.call("players/cmd/seek", player_id=pid, position=int(float(plain[1])))
                elif head == "playlist":
                    c.call("players/cmd/next" if plain[2] == "+1" else "players/cmd/previous", player_id=pid)
                elif verb == "pause" and (plain[1] if len(plain) > 1 else "") == "0":
                    c.call("players/cmd/play", player_id=pid)
                elif verb == "pause":
                    c.call("players/cmd/pause" if (plain[1] if len(plain) > 1 else "") == "1" else "players/cmd/play_pause", player_id=pid)
                elif verb in ("play", "stop"):
                    c.call(f"players/cmd/{verb}", player_id=pid)
                return {}
        if head == "mode" and len(plain) > 1 and plain[1] in ("play", "pause", "stop"):
            c.call({"play": "player_queues/play", "pause": "player_queues/pause", "stop": "player_queues/stop"}[plain[1]], queue_id=pid)
            return {}
        if head == "playlist" and len(plain) > 1:
            what = plain[1]
            if what == "index" and len(plain) > 2:
                v = plain[2]
                if v in ("+1", "-1"):
                    c.call("player_queues/next" if v == "+1" else "player_queues/previous", queue_id=pid)
                else:
                    c.call("player_queues/play_index", queue_id=pid, index=int(v))
            elif what == "clear":
                c.call("player_queues/clear", queue_id=pid)
            elif what == "delete" and len(plain) > 2:
                c.call("player_queues/delete_item", queue_id=pid, item_id_or_index=int(plain[2]))
            elif what == "move" and len(plain) > 3:
                frm, to = int(plain[2]), int(plain[3])
                item = (c.call("player_queues/items", queue_id=pid, limit=1, offset=frm) or [{}])[0]
                if item.get("queue_item_id"):
                    c.call("player_queues/move_item", queue_id=pid, queue_item_id=item["queue_item_id"], pos_shift=to - frm)
            elif what == "repeat" and len(plain) > 2:
                c.call("player_queues/repeat", queue_id=pid, repeat_mode={"0": "off", "1": "one", "2": "all"}.get(plain[2], "off"))
            elif what == "shuffle":
                c.call("player_queues/shuffle", queue_id=pid, shuffle_enabled=(plain[2] if len(plain) > 2 else "1") != "0")
            return {}
        if head == "sleep" and len(plain) > 1:  # its sleep timer: seconds to go, 0 to clear it
            secs = int(float(plain[1] or 0))
            if secs > 0:
                c.call("players/sleep_timer/set", player_id=pid, seconds=secs)
            else:
                c.call("players/sleep_timer/clear", player_id=pid)
            return {}
        if head in ("play", "stop"):
            c.call(f"player_queues/{head}", queue_id=pid)
            return {}
        if head == "pause":
            arg = plain[1] if len(plain) > 1 else ""
            c.call("player_queues/pause" if arg == "1" else "player_queues/play" if arg == "0" else "player_queues/play_pause", queue_id=pid)
            return {}
        if head == "mixer" and len(plain) > 2 and plain[1] == "volume":
            v = plain[2]
            p = _player(pid) or {}
            level = int(p.get("volume_level") or 0) + int(v) if v[0] in "+-" else int(float(v))
            c.call("players/cmd/volume_set", player_id=pid, volume_level=max(0, min(100, level)))
            return {}
        if head == "playerpref" and len(plain) > 2 and "dontstopthemusic" in plain[1]:  # the room's radio: Music Assistant's own
            if plain[2] == "?":
                q = c.call("player_queues/get", queue_id=pid) or {}
                return {"_p2": "1" if q.get("dont_stop_the_music_enabled") else "0"}
            c.call("player_queues/dont_stop_the_music", queue_id=pid, dont_stop_the_music_enabled=plain[2] not in ("0", ""))
            return {}
        if head == "power" and len(plain) > 1 and plain[1] in ("0", "1"):
            c.call("players/cmd/power", player_id=pid, powered=plain[1] == "1")
            return {}
        if head == "sync" and len(plain) > 1:
            if plain[1] == "-":  # this room plays on its own again
                c.call("players/cmd/ungroup", player_id=pid)
            else:  # the room named joins this one
                c.call("players/cmd/set_members", target_player=pid, player_ids_to_add=[plain[1]])
            return {}
        if head == "time" and len(plain) > 1 and plain[1] != "?":
            c.call("player_queues/seek", queue_id=pid, position=int(float(plain[1])))
            return {}
    except Refused as e:
        return {"_error": f"{e} [{pid[:8]} {' '.join(cmd)}]"[:300], "_said": e.said[:200]}
    except Exception as e:
        return {"_error": f"{type(e).__name__}: {e} [{pid[:8]} {' '.join(cmd)}]"[:300]}
    return {}


# ───────────────────────── Music Assistant's own settings ─────────────────────────
# Its settings describe themselves (key, type, label, options, range, category, advanced, depends_on), so the app draws
# them as its own screens: the music sources, players, plugins and metadata providers, and the core's parts.
KINDS = {"music": "Music sources", "player": "Kinds of speaker", "plugin": "Plugins", "metadata": "Where pictures and stories come from", "audio_analysis": "Listening to the audio"}


def config_overview():
    """Everything that has settings, by kind: [{kind, title, items: [{id, name, enabled, status, error}]}]."""
    c = client()
    groups = {k: [] for k in KINDS}
    for p in c.call("config/providers") or []:
        groups.setdefault(p.get("type") or "other", []).append({"kind": "provider", "id": p["instance_id"], "domain": p.get("domain"),
                                                               "name": p.get("name") or p.get("default_name") or p.get("domain"),
                                                               "enabled": bool(p.get("enabled", True)), "error": p.get("last_error") or ""})
    players = [{"kind": "player", "id": p["player_id"], "name": p.get("name") or p.get("default_name") or p["player_id"], "provider": p.get("provider"),
                "enabled": bool(p.get("enabled", True))} for p in c.call("config/players") or []]
    core = [{"kind": "core", "id": x.get("domain"), "name": (x.get("domain") or "").replace("_", " ").capitalize()} for x in c.call("config/core") or []]
    out = [{"kind": k, "title": KINDS.get(k, k.replace("_", " ").capitalize()), "items": sorted(v, key=lambda x: x["name"].lower())} for k, v in groups.items() if v]
    out.insert(1, {"kind": "players", "title": "Rooms and speakers", "items": sorted(players, key=lambda x: x["name"].lower())})
    out.append({"kind": "core", "title": "Music Assistant itself", "items": core})
    return out


def _entries(full):
    vals = full.get("values") or {}
    rows = list(vals.values()) if isinstance(vals, dict) else list(vals)
    keep = ("key", "type", "label", "description", "value", "default_value", "options", "range", "required", "category", "advanced", "hidden",
            "depends_on", "depends_on_value", "multi_value", "action", "action_label", "help_link")
    return [{k: e.get(k) for k in keep} for e in rows if not e.get("hidden")]


def config_get(kind, ident):
    """One thing's settings: {kind, id, name, entries: [...]} (a secret's value is never sent: only whether it is set)."""
    c = client()
    if kind == "provider":
        full = c.call("config/providers/get", instance_id=ident)
    elif kind == "player":
        full = c.call("config/players/get", player_id=ident)
    elif kind == "core":
        full = c.call("config/core/get", domain=ident)
    else:
        return {"error": "unknown"}
    entries = _entries(full or {})
    for e in entries:
        if e["type"] == "secure_string":
            e["is_set"], e["value"], e["default_value"] = bool(e.get("value")), None, None
    name = (full or {}).get("name") or (full or {}).get("default_name") or ident
    return {"kind": kind, "id": ident, "name": name, "domain": (full or {}).get("domain") or (full or {}).get("provider") or "", "entries": entries}


def config_save(kind, ident, values):
    """Changed values saved (only the keys sent; a secret left empty keeps what it had)."""
    values = {k: v for k, v in (values or {}).items() if not (isinstance(v, str) and v == "" and k.endswith(("password", "token", "key", "secret")))}
    c = client()
    if kind == "provider":
        full = c.call("config/providers/get", instance_id=ident) or {}
        return c.call("config/providers/save", provider_domain=full.get("domain"), values=values, instance_id=ident)
    if kind == "player":
        return c.call("config/players/save", player_id=ident, values=values)
    if kind == "core":
        return c.call("config/core/save", domain=ident, values=values)
    raise ValueError("unknown")


def config_action(kind, ident, action, values=None):
    """An action button (Refresh Recommendations, say): Music Assistant runs it as it builds the settings again."""
    c = client()
    if kind == "provider":
        full = c.call("config/providers/get", instance_id=ident) or {}
        return c.call("config/providers/get_entries", provider_domain=full.get("domain"), instance_id=ident, action=action, values=values or {})
    if kind == "core":
        return c.call("config/core/get_entries", domain=ident, action=action, values=values or {})
    raise ValueError("unknown")


# ───────────────────────── beyond the shelves: Music Assistant's own search, as a streaming service ─────────────────────────
STREAMING_SKIP = {"library", "builtin", "ambient_sounds", "filesystem_local", "filesystem_smb", "filesystem_nfs", "radiobrowser", "tunein"}


def _norm(t):
    import re
    return match.loose(re.sub(r"\s*[(\[].*$", "", t or ""))


_providers = [0, []]  # when asked, the streaming providers then


def streaming_providers():
    """The music providers that list an artist's albums (Qobuz, Spotify, TIDAL…), not radio, podcasts or local
    folders: [{instance, domain, name}], in Music Assistant's order. Asked again after five minutes."""
    import time as _t
    if _t.time() - _providers[0] < 300:
        return _providers[1]
    try:
        got = client().call("providers") or []
    except Exception:  # Music Assistant refusing (a token it no longer takes) mustn't take Settings down with it
        return _providers[1]
    _providers[:] = [_t.time(), [{"instance": p.get("instance_id"), "domain": p.get("domain"), "name": p.get("name") or p.get("domain")}
                                 for p in got if p.get("type") == "music" and p.get("domain") not in STREAMING_SKIP
                                 and "artist_albums" in (p.get("supported_features") or [])]]
    return _providers[1]


_source_pls = [0, {}]  # when asked, and the streaming services' own playlists then: "s" + a hash of each one's address → it
_brought = {}  # a service's playlist brought into the library to be changed: its "s" id → the library's


_songs = [0, []]  # when asked, and Your songs then


def _liked_on_service(t):
    """A song in a streaming service's own library: liked there (a Spotify like, a Qobuz favourite)."""
    able = {p["instance"] for p in streaming_providers()}
    return any(m.get("in_library") and m.get("provider_instance") in able for m in t.get("provider_mappings") or [])


def own_songs(again=False):
    """Your songs: every favourite song, and every song liked on a streaming service (Music Assistant's library holds a
    service's liked songs as the songs in that service's own library), newest first. The shelves are albums; these are
    the songs liked one by one. Asked again after five minutes, or after a change here."""
    if not again and time.time() - _songs[0] < 300:
        return _songs[1]
    c, out, seen = client(), [], set()
    def pages(**q):  # 500 at a time, until a short page
        got = []
        while True:
            page = c.call("music/tracks/library_items", limit=500, offset=len(got), order_by="timestamp_added_desc", **q) or []
            got += page
            if len(page) < 500:
                return got
    for t in pages(favorite=True) + [t for p in streaming_providers() for t in pages(provider=p["instance"])]:
        if t.get("item_id") not in seen:
            seen.add(t.get("item_id"))
            out.append(t)
    _songs[:] = [time.time(), out]
    return out


def keep_song(url):
    """A song made a favourite: into the library on its own, and told to its service (a Spotify like, a Qobuz favourite)."""
    t = client().call("music/item_by_uri", uri=url) or {}
    if not t:
        return {"error": "Music Assistant didn't find that song"}
    already = bool(t.get("favorite"))
    if not already:
        client().call("music/favorites/add_item", item=url)
        _songs[0] = 0
    return {"song": t.get("name") or "", "artist": artist_names(t), "result": "already" if already else "added"}


def source_playlists(again=False):
    """Each streaming service's own playlists (Spotify's, TIDAL's, Qobuz's…) that aren't in Music Assistant's library,
    which is all its playlists list has: whether a service's playlists are brought into the library is that service's
    setting in Music Assistant. {id: {name, source, uri, item_id, provider}}, asked again after five minutes."""
    import hashlib
    import time as _t
    if not again and _t.time() - _source_pls[0] < 300:
        return _source_pls[1]
    out = {}
    for prov in streaming_providers():
        try:
            got = client().call("music/browse", path=f"{prov['instance']}://playlists") or []
        except Exception:
            continue  # a service not answering: its playlists are left out this time
        for x in got:
            uri = x.get("uri") or ""
            if x.get("media_type") != "playlist" or not uri or uri.startswith("library://"):
                continue  # the library's own, listed already
            out["s" + hashlib.sha1(uri.encode()).hexdigest()[:12]] = {"name": x.get("name") or "", "source": prov["name"], "uri": uri,
                                                                     "item_id": str(x.get("item_id") or ""), "provider": x.get("provider") or prov["instance"], "image": picture(x),
                                                                     "editable": bool(x.get("is_editable"))}
    _source_pls[:] = [_t.time(), out]
    return out


def whose(name, candidates):
    """Which of several artists of one name is the house's (Soundsquatch sets this: lms_qobuz.whose); alone, the first."""
    return candidates[0][0]


def artist_full(name):
    """The library's artist of that name, whole (its metadata: the story, pictures and genres Music Assistant's
    metadata providers found), or None."""
    got = client().call("music/search", search_query=name, media_types=["artist"], limit=10, library_only=True) or {}
    for a in got.get("artists") or []:
        if _norm(a.get("name")) == _norm(name) and a.get("provider") == "library":
            return client().call("music/artists/get", item_id=a["item_id"], provider_instance_id_or_domain="library") or a
    return None


def plain_text(html):
    """A story as plain paragraphs: its tags gone, its entities read, a paragraph break kept as a blank line."""
    import html as _h
    t = re.sub(r"(?i)<\s*(br|/p|/div)\s*/?>", "\n\n", html or "")
    t = _h.unescape(re.sub(r"<[^>]+>", "", t))
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+", " ", t)).strip()


def similar_artists(who, n=24):
    """Artists like this one (Music Assistant's: Last.fm's, when its provider is on): [{name, image}]."""
    if not who:
        return []
    try:
        got = client().call("music/artists/similar_artists", item_id=who["item_id"], provider_instance_id_or_domain=who["provider"]) or []
    except Exception:
        return []
    out, seen = [], set()
    for a in got:
        k = _norm(a.get("name"))
        if k and k not in seen and k != _norm(who.get("name")):
            seen.add(k)
            out.append({"name": a.get("name"), "image": picture(a)})
    return out[:n]


def artist_photos(name):
    """The artist's photographs Music Assistant's metadata providers found (fanart.tv, TheAudioDB, the service): the wide
    ones first, as the profile's photos ({url, w, h}; their sizes as those providers give them, not measured)."""
    who = artist_full(name)
    out = []
    for im in ((who or {}).get("metadata") or {}).get("images") or []:
        if im.get("type") == "fanart":
            out.append({"url": image_url(im, 0), "w": 1920, "h": 1080})
        elif im.get("type") == "thumb":
            out.append({"url": image_url(im, 0), "w": 1000, "h": 1000})
    return sorted(out, key=lambda p: -p["w"])[:12]


class Service:
    """Search, artists' releases, play, queue and add to the library, through Music Assistant itself: whatever services it
    has (Qobuz, Spotify, TIDAL, Plex, …) answer together, so Soundsquatch needs no plugin of its own for any of them.
    Its label is the first streaming service Music Assistant has (Qobuz, say); a search's results are kept for a while,
    so an ask by its number (play the 3rd) means the same release it showed."""
    key, scheme = "ma", "ma"

    def __init__(self):
        self.found = {}  # term → (when, albums)

    @property
    def label(self):
        got = streaming_providers()
        return got[0]["name"] if got else "streaming"

    def available(self, can=None, player=""):
        return ON

    def _albums(self, term):
        import time as _t
        hit = self.found.get(term)
        if hit and _t.time() - hit[0] < 1800:
            return hit[1]
        got = client().call("music/search", search_query=term, media_types=["album"], limit=40) or {}
        albums = [a for a in got.get("albums") or [] if a.get("is_playable", True)]
        self.found[term] = (_t.time(), albums)
        return albums

    @staticmethod
    def _row(a):
        return ((a.get("artists") or [{}])[0].get("name", ""), a.get("name") or "", picture(a))

    def songs(self, term, player="", n=20):
        """Songs a search finds on the streaming services (the library's are found by Lyrion's own song search, as on
        Lyrion), one of each title by each artist: [{title, artist, album, url, cover}], the url Music Assistant's own."""
        got = client().call("music/search", search_query=term, media_types=["track"], limit=50) or {}
        out, seen = [], set()
        for t in got.get("tracks") or []:
            artist = ", ".join(a.get("name") or "" for a in t.get("artists") or [] if a.get("name"))
            k = _norm(re.sub(r"\s*[(\[].*?[)\]]", "", t.get("name") or "")) + "|" + _norm(artist)
            if t.get("provider") == "library" or not t.get("uri") or t.get("is_playable") is False or k in seen:
                continue
            seen.add(k)
            out.append({"title": t.get("name") or "", "artist": artist, "album": (t.get("album") or {}).get("name") or "", "url": t["uri"], "cover": picture(t) or picture(t.get("album") or {})})
            if len(out) >= n:
                break
        return out

    def search(self, term, player=""):
        return [self._row(a) for a in self._albums(term)]

    def _streaming_artist(self, name):
        """The artist on a streaming service that lists an artist's albums (through the library's link to it, or the
        search's own), as (item_id, provider instance, the artist as found)."""
        able = {p["instance"] for p in streaming_providers()}
        got = client().call("music/search", search_query=name, media_types=["artist"], limit=10) or {}
        named = [a for a in got.get("artists") or [] if _norm(a.get("name")) == _norm(name)]
        # the house's own link first: the library's artist tied to one artist on a service (through the albums kept)
        for a in named:
            if a.get("provider") == "library":
                linked = [m for m in a.get("provider_mappings") or [] if m.get("provider_instance") in able]
                if len(linked) == 1:
                    return linked[0]["item_id"], linked[0]["provider_instance"], a
        found, seen = [], set()
        for a in named:
            for i, prov in ([(a["item_id"], a["provider"])] if a.get("provider") in able else []) + [(m["item_id"], m["provider_instance"]) for m in a.get("provider_mappings") or [] if m.get("provider_instance") in able]:
                if (i, prov) not in seen:
                    seen.add((i, prov))
                    found.append((i, prov, a))
        if len(found) <= 1:
            return found[0] if found else (None, None, None)
        # several of the name on the services (three Placebos): the one whose albums are the house's
        albums = lambda i, prov: [x.get("name") or "" for x in client().call("music/artists/artist_albums", item_id=i, provider_instance_id_or_domain=prov, in_library_only=False) or []]
        return whose(name, [(f, lambda f=f: albums(f[0], f[1])) for f in found])

    def _releases(self, name):
        aid, prov, art = self._streaming_artist(name)
        if not aid:
            return None, []
        al = client().call("music/artists/artist_albums", item_id=aid, provider_instance_id_or_domain=prov, in_library_only=False) or []
        kind = {"album": "Albums", "single": "Singles & EPs", "ep": "Singles & EPs", "compilation": "Compilations", "live": "Live"}
        rels = [{"group": kind.get(a.get("album_type"), "Albums"), "artist": (a.get("artists") or [{}])[0].get("name", name), "album": a.get("name") or "",
                 "cover": picture(a), "year": a.get("year") or 0, "_a": a} for a in al]
        return art, rels

    def sheet(self, name, player=""):
        art, rels = self._releases(name)
        own = artist_full(name)  # the library's artist, with everything its metadata providers found
        if not art and not own:
            return {"error": "no such artist on " + self.label}
        who = own or art
        return {"name": (art or own).get("name") or name, "bio": plain_text(((own or {}).get("metadata") or {}).get("description") or ((art or {}).get("metadata") or {}).get("description") or ""),
                "photo": picture(who) or picture(art or {}), "heard": {},
                "releases": [dict({k: v for k, v in r.items() if k != "_a"}, i=i) for i, r in enumerate(rels)], "similar": similar_artists(who)}

    def top_songs(self, name, player=""):
        """The artist's three best-known songs (Music Assistant's top tracks: the service's, or Last.fm's), one of each
        title: [{title, album, url, cover}], the url Music Assistant's own address for the song."""
        who = artist_full(name) or (self._streaming_artist(name)[2])
        if not who:
            return []
        got = client().call("music/artists/top_tracks", item_id=who["item_id"], provider_instance_id_or_domain=who["provider"]) or []
        out, seen = [], set()
        for t in got:
            k = _norm(re.sub(r"\s+-\s+.*$", "", t.get("name") or ""))
            if not k or k in seen or not t.get("uri") or t.get("is_playable") is False:
                continue
            seen.add(k)
            out.append({"title": t.get("name") or "", "album": (t.get("album") or {}).get("name") or "", "url": t["uri"], "cover": picture(t) or picture(t.get("album") or {})})
            if len(out) >= 3:
                break
        return out

    def _pick(self, req):
        term, i = (req.get("term") or "").strip()[:120], int(req.get("index") or 0)
        if (req.get("action") or "").startswith("a"):
            rels = self._releases(term)[1]
            r = next((r for r in rels if r["album"] == req.get("album")), None) or (rels[i] if i < len(rels) else None)
            return r["_a"] if r else None
        found = self._albums(term)
        return found[i] if i < len(found) else None

    def _play(self, player, media, how, start=None):
        enqueue(player, media, how)
        if start:
            client().call("player_queues/play_index", queue_id=player, index=int(start))

    def keep(self, album):
        """An album added to Music Assistant's library (with 2-way sync on, to the service's favourites too)."""
        if album.get("provider") == "library" or any(m.get("in_library") for m in album.get("provider_mappings") or []):
            return "already"
        client().call("music/library/add_item", item=album)
        return "added"

    def act(self, req, player):
        action = req.get("action")
        if action == "search":
            got = client().call("music/search", search_query=req.get("term"), media_types=["artist"], limit=12) or {}
            return {"releases": [{"i": i, "artist": a, "album": t, "cover": c} for i, (a, t, c) in enumerate(self.search(req.get("term")))],
                    "artists": [{"name": x.get("name"), "image": picture(x)} for x in got.get("artists") or [] if x.get("name")]}
        album = self._pick(req)
        if not album:
            return {"error": f"{self.label} no longer lists that release"}
        name, artist = album.get("name") or "", (album.get("artists") or [{}])[0].get("name", "")
        verb = action[1:] if action in ("aplay", "aqueue", "akeep") else action
        if verb in ("play", "queue"):
            self._play(player, album["uri"], "replace" if verb == "play" else "add")
            return {"result": "playing" if verb == "play" else "queued", "album": name, "artist": artist}
        if verb == "keep":
            return {"result": self.keep(album), "album": name, "artist": artist, "year": album.get("year") or 0, "cover": picture(album)}
        return {"error": "unknown command"}

    def release(self, artist, title, want, player="", cover=""):
        term = f"{artist} {title}".strip()[:120]
        found = self._albums(term)
        fit = lambda a: (_norm(a.get("name")) == _norm(title)) * (2 if not artist or _norm((a.get("artists") or [{}])[0].get("name")) == _norm(artist) else 1)
        best = max(range(len(found)), key=lambda n: fit(found[n]), default=None)
        if best is None or not fit(found[best]):
            return None
        a = found[best]
        songs = client().call("music/albums/album_tracks", item_id=a["item_id"], provider_instance_id_or_domain=a["provider"]) or []
        secs = sum(int(s.get("duration") or 0) for s in songs)
        return {"artist": (a.get("artists") or [{}])[0].get("name", artist), "album": a.get("name") or title, "cover": picture(a), "term": term, "i": best,
                "details": {"length": f"{secs // 3600}:{secs % 3600 // 60:02d}:{secs % 60:02d}" if secs else ""},
                "tracks": [{"n": s.get("track_number") or n + 1, "title": s.get("name") or "", "k": n, "url": s.get("uri") or "", "secs": int(s.get("duration") or 0)} for n, s in enumerate(songs)],
                "year": a.get("year") or "", "kept": a.get("provider") == "library" or any(m.get("in_library") for m in a.get("provider_mappings") or [])}

    def play_release(self, term, i, track, how, player, qid=None):
        found = self._albums(term)
        if i >= len(found):
            return {"error": f"{self.label} no longer lists that release"}
        self._play(player, found[i]["uri"], "replace" if how == "play" else "next" if how == "insert" else "add", track)
        return {"result": "playing"}

    def album_of_uri(self, uri):
        t = client().call("music/item_by_uri", uri=uri) or {}
        return t.get("album") or {}

    def keep_track(self, player, url):
        album = self.album_of_uri(url)
        if not album:
            return {"error": "Music Assistant didn't say which album that is from"}
        full = client().call("music/item_by_uri", uri=album.get("uri")) or album
        return {"album": full.get("name") or "", "artist": (full.get("artists") or [{}])[0].get("name", ""), "result": self.keep(full), "cover": picture(full)}

    def unkeep_track(self, player, url):
        album = self.album_of_uri(url)
        lib = next((m for m in album.get("provider_mappings") or [] if m.get("provider_domain") == "library"), None)
        if album.get("provider") == "library" or lib:
            client().call("music/library/remove_item", media_type="album", library_item_id=album.get("item_id") if album.get("provider") == "library" else lib["item_id"])
            return True
        return False

    def link(self, player, url):
        album = self.album_of_uri(url)
        return next((m.get("url") for m in album.get("provider_mappings") or [] if m.get("url")), "")


SERVICE = Service()


def browse(path=None):
    """One level of Music Assistant's browse tree (each source's own: Qobuz's Artists, Albums, Playlists…): [{name, kind,
    path, uri, image, sub}], the way back ("..") left out."""
    out = []
    for x in client().call("music/browse", path=path or None) or []:
        if x.get("name") == ".." or x.get("path") == "root":
            continue
        kind = x.get("media_type") or "folder"
        sub = artist_names(x) if kind in ("album", "track") else (x.get("owner") or "") if kind == "playlist" else ""
        out.append({"name": x.get("name") or "", "kind": kind, "path": x.get("path") or "", "uri": x.get("uri") or "", "image": picture(x), "sub": sub,
                    "year": x.get("year") or 0})
    return out


def play_uri(player, uri, how="play"):
    """Anything Music Assistant can play (a song, a playlist, a radio station), played, next, or at the end."""
    enqueue(player, uri, {"play": "replace", "next": "next", "add": "add"}.get(how, "replace"))
    return {"ok": True}


if __name__ == "__main__":  # a look from the command line: python3 backend_ma.py
    rows = library_rows()
    print(len(rows), "albums; newest:", [r[1:4] + [r[6], r[9]] for r in rows[:3]])
    print([(p["name"], p["isplaying"]) for p in players()["players_loop"]])


# ───────────────────────── podcasts and audiobooks ─────────────────────────
def spoken_counts():
    """How many podcasts and audiobooks the library has: the app's tab for them shows only when there are some."""
    out = {}
    for kind in ("podcasts", "audiobooks"):
        try:
            out[kind] = int(client().call(f"music/{kind}/count") or 0)
        except Exception:
            out[kind] = 0
    return out


def _secs(ms):
    return int((ms or 0) / 1000)


def _date(x):
    return str(((x.get("metadata") or {}).get("release_date")) or "")[:10]


def _book(b):
    return {"uri": b.get("uri"), "id": b.get("item_id"), "name": b.get("name") or "", "authors": b.get("authors") or [], "narrators": b.get("narrators") or [],
            "cover": picture(b), "duration": int(b.get("duration") or 0), "position": _secs(b.get("resume_position_ms")), "done": bool(b.get("fully_played"))}


def _episode(e, show=None):
    return {"uri": e.get("uri"), "name": e.get("name") or "", "date": _date(e), "duration": int(e.get("duration") or 0), "position": _secs(e.get("resume_position_ms")),
            "done": bool(e.get("fully_played")), "about": plain_text(((e.get("metadata") or {}).get("description")) or "")[:280],  # two lines' worth: the list shows two
            "cover": picture(e) or picture(show or e.get("podcast") or {}), "show": (show or e.get("podcast") or {}).get("name") or ""}


def spoken():
    """The podcasts and audiobooks page: what's under way (Continue listening), the shows, the books."""
    c = client()
    pods = c.call("music/podcasts/library_items", limit=500) or []
    books = c.call("music/audiobooks/library_items", limit=500) or []
    going = []
    for x in c.call("music/in_progress_items", limit=12) or []:
        try:
            full = c.call("music/item_by_uri", uri=x.get("uri")) or x
        except Exception:
            full = x
        if full.get("fully_played"):
            continue
        row = _episode(full) if full.get("media_type") == "podcast_episode" else _book(full)
        going.append(dict(row, kind=full.get("media_type")))
    return {"resume": going,
            "podcasts": [{"id": p.get("item_id"), "provider": p.get("provider"), "name": p.get("name") or "", "publisher": p.get("publisher") or "",
                          "cover": picture(p), "episodes": int(p.get("total_episodes") or 0)} for p in pods],
            "books": [_book(b) for b in books]}


def podcast(item_id, provider="library"):
    """One podcast: its description and its episodes, newest first."""
    c = client()
    p = c.call("music/podcasts/get", item_id=str(item_id), provider_instance_id_or_domain=provider) or {}
    eps = c.call("music/podcasts/podcast_episodes", item_id=str(item_id), provider_instance_id_or_domain=provider) or []
    eps = sorted(eps, key=lambda e: (_date(e), e.get("position") or 0), reverse=True)
    return {"id": p.get("item_id"), "provider": p.get("provider"), "name": p.get("name") or "", "publisher": p.get("publisher") or "", "cover": picture(p),
            "about": plain_text(((p.get("metadata") or {}).get("description")) or ""), "episodes": [_episode(e, p) for e in eps]}


def spoken_play(player, uri):
    """An episode or audiobook played now in the room; Music Assistant picks it up where it was left."""
    enqueue(player, uri, "replace")


def spoken_mark(uri, played):
    """An episode or audiobook marked as heard (or not yet)."""
    item = client().call("music/item_by_uri", uri=uri)
    if not item:
        raise RuntimeError("no such item")
    if played:
        client().call("music/mark_played", media_item=item, fully_played=True)
    else:
        client().call("music/mark_unplayed", media_item=item)


# ───────────────────────── radio ─────────────────────────
RADIO_DOMAINS = {"tunein", "radiobrowser", "somafm", "radioparadise", "nts", "bbc_sounds", "digitally_incorporated", "siriusxm", "sverigesradio",
                 "orf_radiothek", "ard_audiothek", "abc_radio_network", "mammamiradio"}  # Music Assistant's radio providers


def radio_page():
    """The Radio tab: the stations saved in Music Assistant's library, and each radio provider to browse for more."""
    c = client()
    saved = c.call("music/radios/library_items", limit=500) or []
    roots = {x.get("path", "").split("://")[0]: x for x in (c.call("music/browse", path=None) or [])}
    sources = []
    for p in c.call("providers") or []:
        if p.get("type") == "music" and p.get("domain") in RADIO_DOMAINS:
            root = roots.get(p.get("instance_id")) or {}
            sources.append({"name": p.get("name") or p.get("domain"), "path": root.get("path") or f"{p.get('instance_id')}://"})
    return {"saved": [{"name": x.get("name") or "", "uri": x.get("uri"), "image": picture(x)} for x in saved], "sources": sources}


SCROBBLERS = {"lastfm_scrobble", "listenbrainz_scrobble", "subsonic_scrobble"}


def scrobblers():
    """Music Assistant's own scrobblers that are on (Last.fm, ListenBrainz…), by name: with Soundsquatch scrobbling too,
    every play would count twice."""
    try:
        return [p.get("name") or p.get("domain") for p in client().call("providers") or [] if p.get("domain") in SCROBBLERS]
    except Exception:
        return []

