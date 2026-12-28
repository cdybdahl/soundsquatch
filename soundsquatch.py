#!/usr/bin/env python3
"""Soundsquatch: the iPad's music app, served from sasquatch-server beside Lyrion, which stays the player and the library.

Runs in its container (Dockerfile; its data in SOUNDSQUATCH_DATA), with lms_qobuz.py, lms_keep_album.py and
library.py, whose helpers it uses. One address serves:

  GET  /                     the app (app/index.html; app.js and app.css stamped with their fingerprints, so a change reloads)
  POST /jsonrpc.js           Lyrion's own JSON-RPC, passed through: playing, the queue, volume, status, searching the library
  GET  /music/…, /imageproxy/…   Lyrion's covers, passed through
  GET  /img?u=URL            a picture from Qobuz, Wikipedia or Discogs, fetched once and kept (IMG_CACHE): the iPad
                             never asks those sites itself, and the page may read its colours
  GET  /api/library          every album (the best copy of each, as library.py dedupes them) with the house's
                             genres, and every album artist with their picture when the crawler has one
  GET  /api/artist?name=     an artist's profile (below); one never fetched is fetched there and then, Qobuz first, the
                             rest following ("partial": true until it has)
  GET  /api/album?id=        an album's tracks and review (Wikipedia's, through Music & Artist Information)
  GET  /api/story?name=      an artist's longer story (Wikipedia, else Last.fm, through Music & Artist Information); when it
                            covers several artists of the name, its pieces and the one chosen
  POST /api/story-pick      {name, part} which of those is the house's; {name, undo: true} all of them again
  GET  /api/home             what the Discover page is built from: the log's rotation, rediscoveries, the artist of the
                             day, connections between artists on the shelves, artists beyond them
  POST /api/qobuz            {action, term, player, index}: lms_qobuz.py's search, play, queue and keep, and aplay, aqueue
                             and akeep for an artist's releases
  GET  /api/crawl            how far the crawler has got

The crawler keeps a profile of every album artist on the shelves and of whatever any room plays (it looks every 20 s,
the next few in each queue included), in cache.db, a month at a time:

  qobuz   Qobuz's short biography, picture, releases (only the artist's own: lms_qobuz.py asks MusicBrainz) and similar artists
  mb      MusicBrainz: group or person, where from, active years, genres, and their relations (members, bands, projects)
  wiki    Wikipedia's summary and portrait (through Wikidata, from MusicBrainz's link to it)
  photos  Discogs's photographs (through Music & Artist Information)

What leaves the house: artist names and album titles, asked of Qobuz (through Lyrion's plugin, as the Music page already
does), MusicBrainz, Wikidata/Wikipedia and Discogs. Nothing about who listens or when.

Standard library only (Python 3.10 on the server).
"""
import gzip
import hashlib
import shutil
import tempfile
import hmac
import io
import json
import queue
import math
import os
import random
import re
import socket
import collections
import sqlite3
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("SOUNDSQUATCH_DATA", HERE)  # what it keeps: beside the script on a plain install, a volume in Docker
os.makedirs(DATA, exist_ok=True)
os.environ.setdefault("MB_CACHE", os.path.join(DATA, "mb"))
sys.path.insert(0, HERE)
sys.path.insert(1, os.path.join(HERE, "vendor"))  # mutagen, for genre tags (install.sh puts it there)
import lms_keep_album  # noqa: E402
import backend_ma  # noqa: E402  (Music Assistant in Lyrion's place, when MA_URL is set: a trial)
import lms_qobuz  # noqa: E402
import match  # noqa: E402
lms_qobuz.VET_HERE = False  # an artist page's records are kept to the artist's own by vet_releases, with the profile's identity
import streaming  # noqa: E402
from library import copies, quality, LOSSLESS, DSD  # noqa: E402

# the titles and names Discover matches again and again, each worked out once (a Raspberry Pi took 16 s over them)
copies = __import__("functools").lru_cache(maxsize=200000)(copies)
lms_qobuz.plain = __import__("functools").lru_cache(maxsize=200000)(lms_qobuz.plain)
import genres as house_genres  # noqa: E402
import turntable  # noqa: E402
import autoplay  # noqa: E402
import sound  # noqa: E402
import queue_mgr  # noqa: E402  (the queue as albums, and its tools)
from PIL import Image  # noqa: E402  (python3-pil, already on the server)

LMS = os.environ.get("LMS_URL", "http://127.0.0.1:9000")  # where it looks first; found on the network when not there (find_lms). LMS_URL is deprecated (Settings holds the address); kept so a house that set it starts as before
BIND = os.environ.get("MUSIC_APP_BIND", "0.0.0.0")
PORT = int(os.environ.get("MUSIC_APP_PORT", "8097"))
APP = os.path.join(HERE, "app")
DB = os.environ.get("MUSIC_APP_DB", os.path.join(DATA, "cache.db"))
IMG_CACHE = os.environ.get("IMG_CACHE", os.path.join(DATA, "img"))
ART_KEPT = os.path.join(DATA, "art-originals")
ARTIST_PICS = os.path.join(DATA, "artist-photos")  # pictures of artists sent from the house's own devices
chosen_photos = {}  # artist key → the picture chosen for them by hand: {"url": one of theirs} or {"file": one sent}  # the pictures albums carried before a new cover replaced them, to put back
IMG_CAP = 2 * 1024 ** 3  # bytes of pictures kept; the least recently used go first
COVERS = os.environ.get("COVER_CACHE", os.path.join(DATA, "covers"))  # every album's cover, at each size the app asks for
COVER_SIZES = (150, 300, 600, 800, 1600)  # 1600 for the full-width cover spreads, fetched on its own
PICTURE_WIDTHS = (160, 320, 640, 1600)  # what /img shrinks pictures to: faces, cards, the spotlight, heroes
LOG_DB = os.environ.get("LISTENING_DB", os.path.join(DATA, "listening.db"))
PLAYER = os.environ.get("QOBUZ_PLAYER", "")  # the player the Qobuz plugin answers on behalf of (any will do; read_music_dirs finds one)
STALE = 30 * 86400  # a profile is fetched again after a month
RETRY = 86400  # a profile missing a part tries for it again after a day
PICTURE_HOSTS = ("archive.org", "static.qobuz.com", "upload.wikimedia.org", "thumb.wikimedia.org", "i.discogs.com", "img.discogs.com", "coverartarchive.org",
                 "is1-ssl.mzstatic.com", "is2-ssl.mzstatic.com", "is3-ssl.mzstatic.com", "is4-ssl.mzstatic.com", "is5-ssl.mzstatic.com",  # Apple's covers
                 "cdn-images.dzcdn.net", "e-cdns-images.dzcdn.net",  # Deezer's
                 "resources.tidal.com",  # TIDAL's
                 "lastfm-img.freetls.fastly.net", "lastfm.freetls.fastly.net",
                 "www.omnycontent.com",  # KEXP's session pictures
                 "i.scdn.co")  # 1001 Albums' covers (Spotify's)  # Last.fm's, as Music & Artist Information names them
backend_ma.DIRECT_HOSTS.update(PICTURE_HOSTS)
backend_ma.ID_FILE = os.path.join(DATA, "ma-songs.db")  # Music Assistant's songs' numbers, kept across restarts
backend_ma.STORE = {"get": lambda k, d: kv_get(k, d), "set": lambda k, v: kv_set(k, v)}
HERE_RATE = 320000 // 8  # Listen on this device: Lyrion's web stream, bytes a second (its MP3 is 320 kbps)
HERE_LEAD = 3  # seconds of music the device may hold ahead of what it plays
HERE_RCVBUF = 16384  # how much Lyrion may queue on this side: it pushes as far ahead as the connection lets it (2.4 MB,
# a minute, was seen), and after a skip all of that is the old song still to come


def here_upstream(player):
    """Lyrion's web stream for a player, on a connection opened with a small receive buffer (set before connecting, so
    it holds): its body, readable like a file."""
    import socket
    u = urllib.parse.urlparse(LMS)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, HERE_RCVBUF)
    sock.settimeout(30)
    sock.connect((u.hostname, u.port or 80))
    sock.sendall(f"GET /stream.mp3?{urllib.parse.urlencode({'player': player})} HTTP/1.0\r\nHost: {u.hostname}\r\n\r\n".encode())
    f = sock.makefile("rb", buffering=0)
    head = b""
    while not head.endswith(b"\r\n\r\n"):
        c = f.read(1)
        if not c:
            raise ConnectionError("Lyrion closed the stream")
        head += c
    if b" 200 " not in head.split(b"\r\n", 1)[0]:
        raise ConnectionError(head.split(b"\r\n", 1)[0].decode("latin-1"))
    sock.settimeout(None)  # paused, Lyrion sends nothing for as long as it likes

    class Up:
        def read(self, n):
            return f.read(n)

        def drain(self):  # what has already arrived, let go (the song being skipped)
            sock.setblocking(False)
            try:
                while sock.recv(65536):
                    pass
            except (BlockingIOError, OSError):
                pass
            finally:
                sock.setblocking(True)

        def close(self):
            try:
                sock.close()
            except Exception:
                pass
    return Up()
_here_quiet = []
HERE_DONE = {}  # player → the last command-carrying stream's number: a browser asking again doesn't skip twice


def here_silence():
    """Half a second of silence as MP3 frames (320 kbps, 44.1 kHz stereo, as Lyrion sends), made once: the first thing
    a device listening here gets, so it has something to start on."""
    if not _here_quiet:
        try:
            out = subprocess.run(["ffmpeg", "-v", "quiet", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-t", "0.5", "-c:a", "libmp3lame",
                                  "-b:a", "320k", "-write_xing", "0", "-id3v2_version", "0", "-f", "mp3", "-"], capture_output=True, timeout=20).stdout
        except Exception:
            out = b""
        _here_quiet.append(out)
    return _here_quiet[0]
LRCLIB = "https://lrclib.net/api/"  # lyrics, synced where it has them; free and keyless
MUSIC_DIRS = ["/share/music"]  # Lyrion's media folders, as Lyrion has them (asked with each look at the library)
CAPTURE_DIR = os.environ.get("CAPTURE_DIR", "")  # the turntable's songs, one folder a record (default: "From vinyl" in the music folder, so the library has them)
TURNTABLE_PORT = int(os.environ.get("TURNTABLE_PORT", "8095"))  # where the listener on the Pi sends the record-out
REMOVED_DIR = os.environ.get("REMOVED_DIR", "/share/music-removed")  # where removed albums' files go: outside the scan, never deleted
HA_URL = os.environ.get("HA_URL", "")
DISCOGS_TOKEN = os.path.join(DATA, ".discogs_token")  # the house's Discogs token, for its record collection: never sent back
MA_TOKEN = os.environ.get("MA_TOKEN_FILE", os.path.join(DATA, ".ma_token"))  # Music Assistant's long-lived token, when it is the music server
HA_TOKEN = os.environ.get("HA_TOKEN_FILE", os.path.join(DATA, ".ha_token"))  # Soundsquatch's own long-lived token (stations)
AUDIO = (".flac", ".mp3", ".m4a", ".aac", ".ogg", ".opus", ".wav", ".aif", ".aiff", ".alac", ".ape", ".wv", ".dsf", ".dff")  # the playlist a room's music is saved to on its way to another room
VERSION = "0.23.0 beta"  # the release tag is v + its number
AGENT = {"User-Agent": f"Soundsquatch/{VERSION.split()[0]} (a home music app; https://github.com/cdybdahl/soundsquatch)"}
NOT_ARTISTS = {"various artists", "various", "unknown artist", "unknown", "", "artist", "no artist", "various artist"}  # and tags left as placeholders

# ───────────────────────── settings: settings.json beside the script, today's values the defaults ─────────────────────────
SETTINGS_FILE = os.environ.get("SETTINGS_FILE", os.path.join(DATA, "settings.json"))
DISCOVER_SECTIONS = ["cover", "stations", "because", "rotation", "back", "new", "spotlight", "fresh", "rediscover", "loved", "archive", "listenlater", "lbfresh", "pitchfork", "connections", "beyond", "round", "decade", "genre", "vinyl", "kexp", "sounds", "a1001", "explored", "found", "heard"]
DEFAULTS = {
    "connections": {"lms_url": LMS, "ha_url": HA_URL, "listening_db": LOG_DB, "lms_user": "", "lms_password": "", "ma_url": os.environ.get("MA_URL", "")},  # a login only for a Lyrion that asks for one
    "features": {"home_assistant": bool(HA_URL), "squatches": True, "stations": True, "archive": True, "history": True, "credits": True, "lyrics": True,
                 "write_files": False,  # changing music files (genres, titles, covers, removing): off until the house says so
                 "turntable_capture": False,  # each song the turntable plays kept as a file (in CAPTURE_DIR, outside the library)
                 "prefer_captured": True,  # an album with a take from the turntable shows and spins that take first
                 "capture_level": True,  # a quiet captured side raised to full level as it's filed (off: the recording as it came)
                 "keep_repeats": True,
                 "archive_tab": True,  # a Live Archive tab in the rail, while the Archive is on and its plugin there  # a record captured before, played again: its new takes kept beside the library's, to choose between
                 "netradio": False},  # a Radio tab: Lyrion's internet radio and favourites (off: no tab)
    "discover": {k: k != "found" for k in DISCOVER_SECTIONS},  # the squatch's finds: badged in Recently added, their own shelf if asked for
    "autoplay": dict(autoplay.DEFAULTS),  # Soundsquatch's own radio (autoplay.py): how far beyond the shelves, its sources, its repeat rules
    "house": {"rooms": {}, "pin": "", "discover_order": [], "turntable_lid": "", "turntable_room": "", "scrobble_url": "", "queue_history": 0},  # scrobble_url: a ListenBrainz-style API the plays go to ("" none)  # turntable_lid: Home Assistant's sensor, on (open) while a record plays  # rooms: player id → {"name": the app's own, "fixed": volume set on the device}; pin: a hash
}
settings = json.loads(json.dumps(DEFAULTS))
NEEDS = {"archive": "archive", "stations": "radio"}  # a feature that needs a Lyrion plugin, by HAVE's name for it
HAVE = {}  # what this Lyrion has (detect): qobuz, archive, mai (Music & Artist Information), radio (Don't Stop the Music with LastMix),
# listenlater (Listen Later's add), ll_shelf, lbf, pfr (Listen Later's, ListenBrainz Fresh Releases' and Pitchfork Reviews' home shelves)


ERRORS = deque(maxlen=25)  # the last things that went wrong, for the diagnostics a tester sends


def note_error(text):
    crawl_state["last_error"] = text
    ERRORS.append(time.strftime("%Y-%m-%d %H:%M ") + text)
    print("error: " + text, flush=True)  # and in the container's log


LMS_LOGIN = urllib.request.HTTPPasswordMgrWithPriorAuth()  # Lyrion's username and password, when it asks for them
urllib.request.install_opener(urllib.request.build_opener(urllib.request.HTTPBasicAuthHandler(LMS_LOGIN)))


def cli_login():
    """The line a Lyrion that asks for a password wants first on its command line, else none."""
    c = settings["connections"]
    return f"login {urllib.parse.quote(c['lms_user'])} {urllib.parse.quote(c['lms_password'])}\n".encode() if c.get("lms_user") else b""


def feature(name):
    """A feature at work: switched on for the house, and its plugin there (as far as is known)."""
    return bool(settings["features"].get(name)) and HAVE.get(NEEDS.get(name, ""), True) is not False


def detect():
    """The Lyrion plugins Soundsquatch leans on, each asked whether it answers; what is missing is left out (the app hides
    it, the crawler doesn't ask it). Also Lyrion's language: the Qobuz plugin's menus are read by position where they can
    be, but keeping and removing Qobuz albums still finds its menu items by their English names."""
    if backend_ma.ON:  # Music Assistant: none of Lyrion's plugins, but radio of its own (radio mode, Don't Stop the Music)
        HAVE.clear()
        HAVE.update(radio=True, language="EN", ma=True, archive=True, **backend_ma.spoken_counts())  # the Archive through archive.org itself  # podcasts, audiobooks: their tab shows when there are some
        return HAVE

    def can(*cmd):
        return bool(int(rpc("", "can", *cmd, "?", timeout=5).get("_can") or 0))

    def plugin(name):
        return rpc("", "pref", f"plugin.state:{name}", "?", timeout=5).get("_p2") == "enabled"
    try:
        # CrystalGipsy's plugins: their Material home shelves (flat, playable by item id) and Listen Later's own add command
        HAVE.update(listenlater=can("listenlater", "add"), ll_shelf=can("LLHome", "items"), lbf=can("LBFForYou", "items"),
                    pfr=can("PFRBnm", "items"), ratings=can("ratingslight", "ratealbum"))  # Ratings Light 3.2 on: track ratings are Lyrion's
        asker = PLAYER if lms_qobuz.PLAYER.match(PLAYER or "") else next((p["playerid"] for p in rpc("", "players", "0", "20", timeout=5).get("players_loop") or [] if p.get("connected")), "")
        HAVE.update(**{x.key: bool(x.available(can, asker)) for x in streaming.ALL})  # installed and signed in
        HAVE.update(a1001=can("1001Albums", "items"))  # 1001 Albums: the house's project, one album a day
        HAVE.update(kexp=can("kexp", "items"), bliss=can("blissmixer", "mix"))  # Bliss Mixer: how the house's own files sound  # Live on KEXP's sessions, through the KEXP plugin
        HAVE.update(archive=can("archivelma", "items"), mai=can("musicartistinfo", "biography"),
                    radio=ap_enabled() or (plugin("DontStopTheMusic") and plugin("LastMix")), language=rpc("", "pref", "language", "?", timeout=5).get("_p2") or "EN",
                    mai_lang=rpc("", "pref", "plugin.musicartistinfo:preferredLanguage", "?", timeout=5).get("_p2") or "")
    except Exception:
        pass  # Lyrion not answering: as it was
    if svc():
        qobuz_arrived()
    return HAVE


def svc():
    """The streaming service Lyrion has a plugin for (Qobuz first, when it has both), or None; with Music Assistant as the
    music server, its own search (every service it has)."""
    if backend_ma.ON:
        return backend_ma.SERVICE
    return next((x for x in streaming.ALL if HAVE.get(x.key)), None)


def lapsed_local_artwork():
    """Once: profiles built before Lyrion's local artwork was kept on arrival hold addresses that have lapsed (they last an
    hour); their photographs part is dropped so the crawler asks again."""
    if kv_get("local-artwork-refetched"):
        return
    n = 0
    with db_lock, db() as c:
        for k, (d, f, comp) in list(profiles.items()):
            ph = (d or {}).get("photos") or []
            if any("://" not in p["url"] and not have_picture(p["url"]) for p in ph):
                d = {x: v for x, v in d.items() if x not in ("photos", "_photos_at")}
                profiles[k] = (d, f, 0)
                c.execute("update artists set data = ?, complete = 0 where k = ?", (json.dumps(d, ensure_ascii=False), k))
                n += 1
    kv_set("local-artwork-refetched", {"at": time.time(), "profiles": n})


def qobuz_arrived():
    """Profiles built while there was no Qobuz kept an empty Qobuz part, and kept it for a month: once Qobuz answers,
    those parts are dropped so the crawler fetches them (an artist page shows Qobuz's albums within the hour, not next month)."""
    stale = [k for k, (d, f, comp) in list(profiles.items()) if d is not None and d.get("qobuz") == {}]
    if not stale:
        return
    with db_lock, db() as c:
        for k in stale:
            d, f, comp = profiles[k]
            d = {p: v for p, v in d.items() if p != "qobuz"}
            d.get("_tried", {}).pop("qobuz", None)
            profiles[k] = (d, f, 0)
            c.execute("update artists set data = ?, complete = 0 where k = ?", (json.dumps(d, ensure_ascii=False), k))
    payload["version"] += 1


def find_lms():
    """Lyrion on the network, found as its players find it: a discovery broadcast on port 3483, answered with its web
    port (the reply's JSON field). The address, or None."""
    if backend_ma.ON:
        return  # Music Assistant in Lyrion's place: no Lyrion to find or listen to
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        s.settimeout(3)
        s.sendto(b"eJSON\0", ("255.255.255.255", 3483))
        data, (ip, _) = s.recvfrom(1024)
        i, port = 1, "9000"
        while i + 5 <= len(data):
            tag, n = data[i:i + 4], data[i + 4]
            if tag == b"JSON":
                port = data[i + 5:i + 5 + n].decode() or port
            i += 5 + n
        return f"http://{ip}:{port}"
    except OSError:
        return None
    finally:
        s.close()


def reach_lms():
    """At the start: Lyrion where the settings say, else where it is found; a found address is kept in the settings. An
    address the house set itself in Settings is kept even when Lyrion isn't answering there (it may only be starting)."""
    if os.environ.get("LMS_URL") and os.environ["LMS_URL"].rstrip("/") != LMS:  # deprecated: it only gives a first start its address
        print(f"LMS_URL ({os.environ['LMS_URL']}) is not used: Lyrion's address is the one in Settings ({LMS}). Take the line out of compose.yaml", flush=True)
    try:
        rpc("", "serverstatus", "0", "0", timeout=5)
        return
    except urllib.error.HTTPError:
        return  # it's there (asking for a password, say): the first screen asks for what it wants
    except Exception:
        pass
    if settings.get("found_by_hand"):
        return  # an address the house gave: Lyrion may only be starting, as it is after a reboot
    found = find_lms()
    if found and found != LMS:
        save_settings({"connections": {"lms_url": found}, "found": True})


RECORDER = {"built_in": False}


def start_recorder():
    """The listening log: when a recorder of the house's own is keeping one (its database written in the last two days),
    Soundsquatch reads that; otherwise it records one itself (listening.py, beside it), with no steward."""
    global LOG_DB
    try:
        if os.path.exists(LOG_DB) and time.time() - os.path.getmtime(LOG_DB) < 2 * 86400 and os.path.abspath(LOG_DB) != os.path.join(DATA, "listening.db"):
            return
    except OSError:
        pass
    LOG_DB = os.path.join(DATA, "listening.db")
    host = urllib.parse.urlparse(LMS).hostname or "127.0.0.1"
    os.environ.update(LISTENING_DB=LOG_DB, LMS_HOST=host, LMS_WEB_PORT=str(urllib.parse.urlparse(LMS).port or 9000), LMS_CLI_PORT=str(cli_port()), STEWARD_PLAYERS="")
    import listening
    if backend_ma.ON:  # Music Assistant: its rooms looked at, and Soundsquatch's own skips told to the log
        listening.RPC, listening.SNAPSHOT = backend_ma.lms, backend_ma.snapshot
        backend_ma.HEARD = listening.heard
        threading.Thread(target=listening.listen_polled, name="recorder", daemon=True).start()
    else:
        threading.Thread(target=listening.listen, name="recorder", daemon=True).start()
    threading.Thread(target=listening.settling, name="recorder-settle", daemon=True).start()
    RECORDER["built_in"] = True


LYRION_PLAYER = lms_qobuz.PLAYER


def apply_settings():
    """The settings put to work: the module's own values (read where they are used, so nothing needs restarting)."""
    global LMS, HA_URL, LOG_DB
    c = settings["connections"]
    LMS, HA_URL, LOG_DB = c["lms_url"].rstrip("/"), c["ha_url"].rstrip("/"), c["listening_db"]
    lms_keep_album.LMS = LMS + "/jsonrpc.js"  # the Qobuz and keeping helpers talk to Lyrion through it
    backend_ma.configure(c.get("ma_url", ""), MA_TOKEN)  # Music Assistant's address set: it is the music server
    # a room's id: Lyrion's are its players' MACs; Music Assistant's are its own (a uuid, a service's id)
    lms_qobuz.PLAYER = lms_keep_album.PLAYER = re.compile(r"^[A-Za-z0-9_:.\-]{1,100}$") if backend_ma.ON else LYRION_PLAYER
    if c.get("lms_user"):  # every request to Lyrion carries the login (urllib's opener, for this address only)
        LMS_LOGIN.add_password(None, LMS, c["lms_user"], c["lms_password"], is_authenticated=True)
    os.environ["LMS_LOGIN"] = cli_login().decode()  # the recorder's event line logs in too


def load_settings():
    try:
        with open(SETTINGS_FILE) as f:
            saved = json.load(f)
    except (OSError, ValueError):
        saved = {}
    for group, values in DEFAULTS.items():
        settings[group] = dict(values, **{k: v for k, v in (saved.get(group) or {}).items() if k in values})
    if "enabled" not in (saved.get("autoplay") or {}) and os.environ.get("SOUNDSQUATCH_AUTOPLAY") == "0":
        settings["autoplay"]["enabled"] = False  # turned off in the compose file before 0.21.1 had a switch: off, as it was
    settings["found_by_hand"] = bool(saved.get("found_by_hand", "connections" in saved))  # settings from before it was noted: set by hand
    settings["server_chosen"] = bool(saved.get("server_chosen", "connections" in saved))  # a house from before the choice was asked: chosen
    # asked once, on a new house's first visit: when a queue runs out, songs, whole albums, or nothing (Chad, 2026-12-21).
    # A house from before the question has set its rooms already: not asked
    settings["radio_asked"] = bool(saved.get("radio_asked", "connections" in saved))
    settings["radio_default"] = saved.get("radio_default") if saved.get("radio_default") in ("songs", "albums") else "songs"
    apply_settings()
    read_music_dirs()


def check_settings():
    """What each connection finds, for the Settings page; and what Soundsquatch has worked out for itself."""
    out = {}
    if backend_ma.ON:  # Music Assistant is the music server: it answers, or it doesn't
        ok, said = backend_ma.check()
        if ok and backend_ma.damaged():
            said += f"; but {backend_ma.HEALTH['multi']:,} of its {backend_ma.HEALTH['albums']:,} albums are credited to several artists: its library looks mixed up (reset its library database: its Settings, Core, Music)"
        out.update(ma_url=said, ma_ok=ok, lms_ok=ok, lms_url="not used: Music Assistant is the music server")
        if ok:
            detect()
    try:
        if backend_ma.ON:
            raise StopIteration
        st = rpc("", "serverstatus", "0", "0", timeout=5)
        out["lms_url"] = f"Lyrion {st.get('version', '')}, {st.get('info total albums', 0)} albums"
        out["lms_ok"] = True
    except urllib.error.HTTPError as e:
        out["lms_url"] = "asks for a username and password" if e.code == 401 else f"not answering (HTTP {e.code})"
        out["lms_auth"] = e.code == 401
    except StopIteration:
        pass
    except Exception as e:
        out["lms_url"] = f"not answering ({type(e).__name__})"
    try:
        if not settings["features"]["home_assistant"] or not HA_URL:
            raise RuntimeError("off")
        with open(HA_TOKEN) as f:
            token = f.read().strip()
        req = urllib.request.Request(HA_URL + "/api/", headers={"Authorization": "Bearer " + token})
        with urllib.request.urlopen(req, timeout=5) as r:
            out["ha_url"] = "connected" if r.status == 200 else f"HTTP {r.status}"
            out["ha_ok"] = r.status == 200
    except RuntimeError:
        out["ha_url"] = "switched off"
    except OSError as e:
        out["ha_url"] = "no token yet: stations need one" if isinstance(e, FileNotFoundError) else f"not connected ({type(e).__name__})"
    out["listening_db"] = "Soundsquatch is keeping it itself" if RECORDER["built_in"] else "found: the house's own recorder keeps it" if os.path.exists(LOG_DB) else "not found"
    out["listening_ok"] = os.path.exists(LOG_DB)
    read_music_dirs()
    out["music_dirs"] = ", ".join(MUSIC_DIRS)
    out["removed_dir"] = REMOVED_DIR
    if out.get("lms_ok") and not backend_ma.ON:
        detect()
    return out


def home_room():
    """The room this house plays in most (the log's last month), for a screen that hasn't chosen one."""
    try:
        c = sqlite3.connect(f"file:{LOG_DB}?mode=ro", uri=True, timeout=5)
        row = c.execute("select player from plays where started > ? group by player order by count(*) desc limit 1", (time.time() - 30 * 86400,)).fetchone()
        c.close()
        return row[0] if row else ""
    except Exception:
        return ""


UPDATE = {}  # the newest release on GitHub, if it's newer than this one: asked once a day


def update_loop():
    while True:
        try:
            r = get_json("https://api.github.com/repos/cdybdahl/soundsquatch/releases/latest")
            num = lambda v: tuple(int(x) for x in re.findall(r"\d+", v))
            UPDATE.clear()
            if num(r["tag_name"]) > num(VERSION.split()[0]):
                UPDATE.update(version=r["tag_name"].lstrip("v"), url=r["html_url"])
        except Exception:
            pass  # offline, or no release yet: asked again tomorrow
        time.sleep(86400)


# ───────────────────────── the records on the shelf: the house's Discogs collection ─────────────────────────
DISCOGS = "https://api.discogs.com"
discogs_now = threading.Event()  # set when a token is saved: read the collection now, not tomorrow


def discogs_token():
    try:
        with open(DISCOGS_TOKEN) as f:
            return f.read().strip()
    except OSError:
        return ""


def discogs_get(path, token):
    req = urllib.request.Request(DISCOGS + path, headers=dict(AGENT, Authorization="Discogs token=" + token, Accept="application/json"))
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def discogs_sync():
    """The collection, every folder, a page of 100 at a time (Discogs allows 60 asks a minute): kept as the house's
    physical records, [release id, title, artist, year, cover, format, label and number, when added, {details}]."""
    token = discogs_token()
    if not token:
        kv_set("discogs", {})
        return
    try:
        user = discogs_get("/oauth/identity", token)["username"]
        recs, page, seen = [], 1, set()
        while True:
            got = discogs_get(f"/users/{urllib.parse.quote(user)}/collection/folders/0/releases?per_page=100&page={page}&sort=added&sort_order=desc", token)
            for r in got.get("releases", []):
                b = r.get("basic_information") or {}
                if b.get("id") in seen:
                    continue  # a second copy of the same pressing
                seen.add(b.get("id"))
                fmt = (b.get("formats") or [{}])[0]
                words = " ".join([fmt.get("name") or ""] + [d for d in fmt.get("descriptions") or [] if d in ("LP", "EP", '7"', '10"', '12"', "Single", "Album", "Compilation", "Mini-Album")][:2])
                if fmt.get("qty") and str(fmt["qty"]) not in ("", "1"):
                    words = f"{fmt['qty']}× " + words
                label = (b.get("labels") or [{}])[0]
                artist = ", ".join(re.sub(r" \(\d+\)$", "", a.get("name") or "") for a in b.get("artists") or [] if a.get("name")) or "Various"
                descs = [d for f in b.get("formats") or [] for d in f.get("descriptions") or []]
                recs.append([b.get("id"), b.get("title") or "", artist, int(b.get("year") or 0), b.get("cover_image") or b.get("thumb") or "",
                             words.strip(), " ".join(x for x in (label.get("name"), label.get("catno")) if x and x != "none"), (r.get("date_added") or "")[:10],
                             {"g": b.get("genres") or [], "s": b.get("styles") or [], "d": descs, "t": ", ".join(f.get("text") or "" for f in b.get("formats") or [] if f.get("text")),
                              "box": any(f.get("name") == "Box Set" for f in b.get("formats") or []), "r": r.get("rating") or 0,
                              "i": r.get("instance_id"), "f": r.get("folder_id"), "ln": label.get("name") or "", "n": {str(n.get("field_id")): n.get("value") for n in r.get("notes") or []}}])
            if page >= (got.get("pagination") or {}).get("pages", 1):
                break
            page += 1
            time.sleep(1.2)
        fields = [{"id": f.get("id"), "name": f.get("name") or ""} for f in discogs_get(f"/users/{urllib.parse.quote(user)}/collection/fields", token).get("fields") or []]
        kv_set("discogs", {"user": user, "at": int(time.time()), "records": recs, "fields": fields})
        payload["version"] += 1  # the shelves' payload carries them
    except urllib.error.HTTPError as e:
        kv_set("discogs", dict(kv_get("discogs", {}) or {}, error="the token wasn't accepted" if e.code == 401 else f"Discogs answered {e.code}"))
    except Exception as e:
        note_error(f"discogs: {e}")


def discogs_loop():
    while True:
        discogs_sync()
        discogs_now.wait(86400)
        discogs_now.clear()


# ───────────────────────── scrobbles: what the house plays, sent on to a scrobble server of its choosing ─────────────────────────
# Any server that takes ListenBrainz's API: ListenBrainz itself, or one of the house's own (Maloja, Koito). Each play the
# listening log writes is sent once it counts as a listen by last.fm's rule (half the track or four minutes, and the
# track at least 30 seconds long). The first time, everything the log already holds goes too.
SCROBBLE_TOKEN = os.path.join(DATA, ".scrobble_token")  # the server's token for Soundsquatch: never sent back
scrobble_now = threading.Event()  # set when the address or token changes: send now, not in a minute
scrobble_lock = threading.Lock()


def scrobble_token():
    try:
        with open(SCROBBLE_TOKEN) as f:
            return f.read().strip()
    except OSError:
        return ""


def scrobble_base():
    """The API's address as given ("…/apis/listenbrainz" for Maloja, "https://api.listenbrainz.org"), without a closing /1."""
    return re.sub(r"/1$", "", (settings["house"].get("scrobble_url") or "").strip().rstrip("/"))


def scrobble_call(method, token, body=None):
    data = json.dumps(body).encode() if body is not None else None
    headers = dict(AGENT, Authorization="token " + token)  # lower case: Maloja wants it so, and ListenBrainz doesn't mind
    if data:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(scrobble_base() + "/1/" + method, data, headers)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def scrobble_counts(played, duration):
    if duration:
        return duration >= 30 and played >= min(240, duration / 2)
    return played >= 240  # length unknown: four minutes heard


def scrobble_pass():
    """Send what the log has written since the last pass, oldest first. A server that turns one away stops the pass
    where it is, so nothing is skipped; a play at a second the server already has goes a second later (two rooms)."""
    token, base = scrobble_token(), scrobble_base()
    if not token or not base:
        return
    with scrobble_lock:
        st = kv_get("scrobble", {}) or {}
        if st.get("log") != os.path.abspath(LOG_DB) or st.get("base") != base:
            st = {"log": os.path.abspath(LOG_DB), "base": base, "cursor": 0, "sent": 0, "since": time.time()}  # a new server (or log): all of it
        if st["cursor"] == 0 or st.get("error"):  # a new server, or one that failed: is the token good? (ListenBrainz answers 200 either way)
            try:
                if not scrobble_call("validate-token", token).get("valid", True):
                    raise urllib.error.HTTPError(base, 401, "invalid token", None, None)
            except urllib.error.HTTPError as e:
                st.update(error="the token isn't accepted" if e.code in (401, 403) else f"the server said HTTP {e.code}", checked=time.time())
                kv_set("scrobble", st)
                return
            except OSError as e:
                st.update(error=f"not answering ({type(e).__name__})", checked=time.time())
                kv_set("scrobble", st)
                return
            st["error"] = ""
        c = sqlite3.connect(f"file:{LOG_DB}?mode=ro", uri=True, timeout=5)
        rows = c.execute("select id, started, played, duration, title, artist, album, url from plays where id > ? order by id limit 200", (st["cursor"],)).fetchall()
        recent = [tuple(r) for r in c.execute("select url, started from plays where id <= ? order by id desc limit 10", (st["cursor"],))]
        c.close()
        try:
            for pid, started, played, duration, title, artist, album, url in rows:
                same = any(u == url and abs(s - started) < 10 for u, s in recent)  # rooms playing together: one listen
                recent = [(url, started)] + recent[:9]
                if not same and title and (artist or "").strip().lower() not in NOT_ARTISTS and scrobble_counts(played or 0, duration or 0):
                    meta = {"artist_name": artist, "track_name": title, "additional_info": {"submission_client": "Soundsquatch", "submission_client_version": VERSION.split()[0]}}
                    if album:
                        meta["release_name"] = album
                    if duration:
                        meta["additional_info"]["duration"] = int(duration)
                    for nudge in range(5):
                        try:
                            scrobble_call("submit-listens", token, {"listen_type": "import", "payload": [{"listened_at": int(started) + nudge, "track_metadata": meta}]})
                            break
                        except urllib.error.HTTPError as e:
                            if e.code != 409 or nudge == 4:
                                raise
                    st["sent"] += 1
                    st["last"] = time.time()
                st["cursor"] = pid
            st["error"] = ""
        except urllib.error.HTTPError as e:
            st["error"] = "the token isn't accepted" if e.code in (401, 403) else f"the server said HTTP {e.code}"
        except OSError as e:
            st["error"] = f"not answering ({type(e).__name__})"
        st["checked"] = time.time()
        kv_set("scrobble", st)
    if len(rows) == 200 and not st["error"]:
        scrobble_now.set()  # more to send: straight on


def scrobble_loop():
    while True:
        try:
            scrobble_pass()
        except Exception as e:
            note_error(f"scrobbles: {type(e).__name__}: {e}")
        scrobble_now.wait(60)
        scrobble_now.clear()


def scrobble_for_settings():
    st = kv_get("scrobble", {}) or {}
    on = bool(scrobble_base() and scrobble_token())
    return {"url": settings["house"].get("scrobble_url") or "", "set": bool(scrobble_token()), "on": on,
            "sent": st.get("sent", 0) if on else 0, "last": st.get("last") if on else None, "error": st.get("error", "") if on else "",
            "twice": backend_ma.scrobblers() if on and backend_ma.ON else []}  # Music Assistant scrobbling the same plays itself


def physical_records(albums):
    """The collection beside the shelves: each record with the shelves' album it matches (0 for one on vinyl only) and,
    last, what Discogs says of it (genres, styles, the pressing's descriptions and notes, a box set, the house's rating)."""
    d = kv_get("discogs", {}) or {}
    by, house, keyed = {}, {}, {}
    for a in albums:
        by.setdefault((loose_artist(a[2]), lms_qobuz.plain(a[1])), a[0])
        keyed.setdefault(copies(a[2], a[1]), a[0])
        house[a[0]] = a[8] if len(a) > 8 else []
    links = kv_get("vinyl_links", {}) or {}  # the house's word: Discogs release id → the digital album's key ("" none)
    out = []
    for r in d.get("records", []):
        m, det = by.get((loose_artist(r[2]), lms_qobuz.plain(r[1])), 0), dict(r[8]) if len(r) > 8 and r[8] else {}
        if str(r[0]) in links:  # chosen by hand: that album (while the library has it), or none
            m, det["linked"] = keyed.get(links[str(r[0])], 0) if links[str(r[0])] else 0, True
        # the house's genres (as the Albums page files them): the digital album's when it has one, else from Discogs's
        # styles (Post Rock, Shoegaze…), its broad genres only to break a tie
        det["h"] = house.get(m) or house_genres.pick([[x, 3] for x in det.get("s") or []] + [[x, 0] for x in det.get("g") or []], house_genres.DISCOGS)
        # when the music first came out (a 2016 reissue of Meddle is 1971): MusicBrainz's year for the title in the artist's
        # records (the profile already held), else the digital album's; the pressing's own year stays r[3]
        try:
            g, _ = rg_of([0, r[1], re.sub(r"\s*\(\d+\)$", "", r[2] or ""), 0], tags=False)
        except Exception:
            g = None
        fy = int(g["date"][:4]) if g and str(g.get("date") or "")[:4].isdigit() else 0
        if fy and "Live" in (g.get("extra") or []):  # a bootleg of the show dates the group early: its first official release, once looked up
            fy = (kv_get("live_years", {}) or {}).get(g["id"]) or fy
        if m:
            ay = next((int(a[3] or 0) for a in albums if a[0] == m), 0)
            fy = min(x for x in (fy, ay) if x) if (fy or ay) else 0
        if fy:
            det["fy"] = fy
        out.append(r[:8] + [m, det])
    return out


def loose_artist(name):
    """An artist's name however it's punctuated, and without Discogs's number for a namesake ("Low (3)"): Godspeed You!
    Black Emperor and Godspeed You Black Emperor are one band."""
    return match.loose(re.sub(r"\s*\(\d+\)$", "", (name or "").strip()))


def qobuz_has(artist, title):
    """Whether Qobuz has a record (by that artist, or the first of those named, of that title whatever the edition or
    however its subtitle is set): True, False, or None when it couldn't be asked."""
    names = [re.sub(r"\s*\(\d+\)$", "", n).strip() for n in re.split(r",\s*", artist or "") if n.strip()] or [""]
    tidy = lambda t: lms_qobuz.plain(match.bare(t)) or lms_qobuz.plain(t or "")  # whatever the edition (match.py)
    want = tidy(title)
    same_t = lambda t: t == want or (min(len(t), len(want)) > 3 and (t.startswith(want) or want.startswith(t)))
    same_a = lambda a: any(lms_qobuz.same_name(a, n) or (loose_artist(a) and loose_artist(n) and (loose_artist(a) in loose_artist(n) or loose_artist(n) in loose_artist(a))) for n in names)
    try:
        found = svc().search(f"{names[0]} {re.sub(r'[(][^)]*[)]', '', title or '')}".strip()[:120], PLAYER)
    except Exception:
        return None
    return any(same_t(tidy(t)) and same_a(a) for a, t, _ in found)


def vinyl_qobuz_loop():
    """For the Vinyl page's To capture: which records on the shelf with nothing digital Qobuz has, so the ones it doesn't
    (capture them, or hear them only on the turntable) come first. Each asked once, and again after three months."""
    time.sleep(60)
    while True:
        try:
            if svc() and lms_qobuz.PLAYER.match(PLAYER or ""):
                known = kv_get("vinyl-qobuz", {}) or {}
                stale = lambda k: not k or time.time() - k[1] > 90 * 86400 or (not k[0] and len(k) < 3)  # a "no" before the looser match: asked again
                for r in [r for r in physical_now()[1] if not r[8] and stale(known.get(str(r[0])))][:300]:
                    has = qobuz_has(r[2], r[1])
                    if has is not None:
                        known[str(r[0])] = [has, time.time(), 2]
                        kv_set("vinyl-qobuz", known)
                    time.sleep(2)
        except Exception as e:
            note_error(f"records on Qobuz: {type(e).__name__}: {e}"[:200])
        time.sleep(6 * 3600)


def settings_for_app():
    checks, guess = check_settings(), ma_guess()
    conn = dict(settings["connections"], lms_password="")  # the password is never sent back
    return {"connections": conn, "lms_password_set": bool(settings["connections"]["lms_password"]), "features": settings["features"], "discover": settings["discover"], "discover_order": settings["house"]["discover_order"], "queue_history": int(settings["house"].get("queue_history") or 0), "radio_asked": bool(settings.get("radio_asked")), "radio_default": settings.get("radio_default") or "songs",
            "rooms": settings["house"]["rooms"], "pin": bool(settings["house"]["pin"]), "home_room": home_room(), "version": VERSION, "update": UPDATE or None, "mb_extras": MB_EXTRAS,
            "autoplay": dict(settings["autoplay"], on=ap_enabled() and not backend_ma.ON),
            "turntable": turntable_for_settings(), "scrobble": scrobble_for_settings(), "discogs": dict({k: v for k, v in (kv_get("discogs", {}) or {}).items() if k != "records"}, set=bool(discogs_token()), records=len((kv_get("discogs", {}) or {}).get("records", []))),
            "have": dict(HAVE, ratings=HAVE.get("ratings") and ratings_ready()), "backend": "ma" if backend_ma.ON else "lyrion", "ma_url": backend_ma.MA_URL if backend_ma.ON else "",
            "service": {"key": svc().key, "label": svc().label} if svc() else None, "token_set": os.path.exists(HA_TOKEN), "ma_token_set": os.path.exists(MA_TOKEN), "ma_guess": guess, "checks": checks,
            "choose": bool(guess and checks.get("lms_ok") and not settings.get("server_chosen"))}  # Lyrion and Music Assistant both answer on a first start: the house picks


def ma_guess():
    """Music Assistant's address when one answers beside Soundsquatch (its add-on on the same Home Assistant): offered on
    the first screen, so only its token is to be given."""
    if backend_ma.ON or not os.environ.get("SOUNDSQUATCH_ADDON"):
        return ""
    try:
        with urllib.request.urlopen("http://127.0.0.1:8095/info", timeout=2) as r:
            return "http://127.0.0.1:8095" if json.load(r).get("server_version") else ""
    except Exception:
        return ""


def pin_hash(pin):
    return hashlib.sha256(("soundsquatch|" + str(pin)).encode()).hexdigest()


PIN_MISSES = deque(maxlen=5)  # when the last wrong PINs were given: five in a minute and the next waits out the minute


def pin_ok(given):
    """No PIN set, or the one given (the app sends it with each request that changes the house's settings or files)."""
    if not settings["house"]["pin"]:
        return True
    if len(PIN_MISSES) == PIN_MISSES.maxlen and time.time() - PIN_MISSES[0] < 60:
        return False  # guessing: none is tried until the minute is out
    if hmac.compare_digest(pin_hash(given or ""), settings["house"]["pin"]):
        return True
    PIN_MISSES.append(time.time())
    return False


def save_settings(req):
    """Settings from the page: only known keys, of the right kind; a Home Assistant token is written to its own file and
    never sent back. Rooms' names and fixed volumes as given; a PIN kept only as its hash ("" clears it)."""
    for group in ("connections", "features", "discover"):
        for k, v in (req.get(group) or {}).items():
            if k == "lms_password" and not v and (req.get(group) or {}).get("lms_user"):
                continue  # left blank: the password as it was
            if k in DEFAULTS[group] and isinstance(v, type(DEFAULTS[group][k])):
                settings[group][k] = v.strip()[:500] if isinstance(v, str) else v
    for k, v in (req.get("autoplay") or {}).items():
        if k == "xmas" and v not in autoplay.XMAS_RULES:
            continue
        if k in autoplay.DEFAULTS and type(v) is type(autoplay.DEFAULTS[k]):
            lo, hi = AP_RANGE.get(k, (None, None))
            settings["autoplay"][k] = max(lo, min(hi, v)) if lo is not None else v
    if "enabled" in (req.get("autoplay") or {}) and not backend_ma.ON:  # stations need a radio: Squatchmix, or Lyrion's with LastMix
        HAVE["radio"] = ap_enabled() or (rpc("", "pref", "plugin.state:DontStopTheMusic", "?", timeout=5).get("_p2") == "enabled"
                                         and rpc("", "pref", "plugin.state:LastMix", "?", timeout=5).get("_p2") == "enabled")
    if (req.get("connections") or {}).get("lms_url") and not req.get("found"):
        settings["found_by_hand"] = True  # set on the Settings page or the first-start screen: never replaced by one found
    if req.get("server") in ("lyrion", "ma") or "ma_url" in (req.get("connections") or {}) or settings.get("found_by_hand"):
        settings["server_chosen"] = True  # the music server picked by the house: the first screen doesn't ask again
    for pid, r in (req.get("rooms") or {}).items():
        if lms_qobuz.PLAYER.match(pid) and isinstance(r, dict):
            room = {"name": re.sub(r"\s+", " ", str(r.get("name") or "")).strip()[:40], "fixed": bool(r.get("fixed"))}
            if room["name"] or room["fixed"]:
                settings["house"]["rooms"][pid] = room
            else:
                settings["house"]["rooms"].pop(pid, None)
    if isinstance(req.get("discover_order"), list):  # Discover's sections in the house's order ([] the looks' own)
        order = [k for k in req["discover_order"] if k in DISCOVER_SECTIONS]
        settings["house"]["discover_order"] = list(dict.fromkeys(order))
    if req.get("radio_answer") in ("songs", "albums", "off"):  # the first visit's question (radio_answer)
        radio_answer(req["radio_answer"])
    if req.get("radio_default") in ("songs", "albums"):  # how a room not yet set plays Squatchmix (Settings, Squatchmix: New rooms)
        settings["radio_default"] = req["radio_default"]
    if isinstance(req.get("queue_history"), int) and 0 <= req["queue_history"] <= 1000:  # played songs a queue keeps (0: all)
        settings["house"]["queue_history"] = req["queue_history"]
    if isinstance(req.get("new_pin"), str):
        settings["house"]["pin"] = pin_hash(req["new_pin"].strip()) if req["new_pin"].strip() else ""
    if isinstance(req.get("turntable_room"), str) and (lms_qobuz.PLAYER.match(req["turntable_room"]) or not req["turntable_room"]):
        settings["house"]["turntable_room"] = req["turntable_room"]
    if isinstance(req.get("turntable_lid"), str) and re.match(r"^(binary_sensor|input_boolean|switch)\.[a-z0-9_]+$|^$", req["turntable_lid"].strip()):
        settings["house"]["turntable_lid"] = req["turntable_lid"].strip()
    if isinstance(req.get("discogs_token"), str):  # "" disconnects
        t = re.sub(r"\s", "", req["discogs_token"])[:200]
        if t:
            with open(DISCOGS_TOKEN + ".tmp", "w") as f:
                f.write(t)
            os.chmod(DISCOGS_TOKEN + ".tmp", 0o600)
            os.replace(DISCOGS_TOKEN + ".tmp", DISCOGS_TOKEN)
        elif os.path.exists(DISCOGS_TOKEN):
            os.remove(DISCOGS_TOKEN)
        discogs_sync()  # at once, so the page says what it found
    if isinstance(req.get("scrobble_url"), str) and re.match(r"^(https?://\S{1,300})?$", req["scrobble_url"].strip()):
        settings["house"]["scrobble_url"] = req["scrobble_url"].strip()
        if isinstance(req.get("scrobble_token"), str) and req["scrobble_token"].strip():
            with open(SCROBBLE_TOKEN + ".tmp", "w") as f:
                f.write(re.sub(r"\s", "", req["scrobble_token"])[:300])
            os.chmod(SCROBBLE_TOKEN + ".tmp", 0o600)
            os.replace(SCROBBLE_TOKEN + ".tmp", SCROBBLE_TOKEN)
        elif not settings["house"]["scrobble_url"] and os.path.exists(SCROBBLE_TOKEN):
            os.remove(SCROBBLE_TOKEN)  # no address: disconnected
        scrobble_now.set()
    ma_token = (req.get("ma_token") or "").strip()
    if ma_token:
        with open(MA_TOKEN + ".tmp", "w") as f:
            f.write(ma_token)
        os.chmod(MA_TOKEN + ".tmp", 0o600)
        os.replace(MA_TOKEN + ".tmp", MA_TOKEN)
        backend_ma.configure("", "")  # the next ask opens with the new token
    token = (req.get("ha_token") or "").strip()
    if token:
        with open(HA_TOKEN + ".tmp", "w") as f:
            f.write(token)
        os.chmod(HA_TOKEN + ".tmp", 0o600)
        os.replace(HA_TOKEN + ".tmp", HA_TOKEN)
    with open(SETTINGS_FILE + ".tmp", "w") as f:
        json.dump(dict({g: settings[g] for g in DEFAULTS}, found_by_hand=bool(settings.get("found_by_hand")), server_chosen=bool(settings.get("server_chosen")),
                       radio_asked=bool(settings.get("radio_asked")), radio_default=settings.get("radio_default") or "songs"), f, indent=1)
    os.chmod(SETTINGS_FILE + ".tmp", 0o600)
    os.replace(SETTINGS_FILE + ".tmp", SETTINGS_FILE)
    apply_settings()
    # the shelves read again only when what they're read from or how they're sorted changed: Lyrion's address or login,
    # the Discogs collection, which copy leads. A Discover switch doesn't need it, and Lyrion, busy with the whole
    # library, kept the save's own checks waiting (8 s for a switch)
    if req.get("connections") or "ma_token" in req or "discogs_token" in req or "prefer_captured" in (req.get("features") or {}):
        library["scan"] = None
        threading.Thread(target=lambda: load_library(force=True), daemon=True).start()
    return dict(settings_for_app(), ok=True)

db_lock = threading.Lock()
mb_lock = threading.Lock()
library = {"albums": [], "artists": {}, "etag": "", "scan": None}
lib_lock = threading.Lock()
wanted = deque()  # artists asked for ahead of the shelves: playing now, opened in the app
wanted_set = set()
profiles = {}  # cache.db's artists, held in memory: key → (profile, fetched, complete)
urgent = [0]  # artists being fetched because someone is looking at them: the crawler waits its turn at MusicBrainz
building = set()
payload = {"version": 0, "built": -1, "body": None, "etag": ""}
heard_cache = {}
crawl_state = {"done": 0, "total": 0, "current": "", "errors": 0, "started": time.time()}


def key(name):
    return re.sub(r"\s+", " ", (name or "").strip().lower())


# ───────────────────────── storage ─────────────────────────
def db():
    c = sqlite3.connect(DB, timeout=30)
    c.execute("pragma journal_mode=wal")
    return c


def setup():
    with db_lock, db() as c:
        c.execute("create table if not exists artists (k text primary key, name text, data text, fetched real, complete integer)")
        c.execute("create table if not exists albums (k text primary key, data text, fetched real)")  # reviews, by copies(artist, album)
        c.execute("create table if not exists tracks (id integer primary key, scan text, data text)")  # an album's tracks, as of a library scan
        c.execute("create table if not exists stories (k text primary key, story text, fetched real)")
        # every MusicBrainz request, counted by day, what asked (a page opened, a background pass), what was asked
        # (artist, release…) and how it went: for Diagnostics, and for talking to MetaBrainz about how much we ask
        c.execute("create table if not exists mb_stats (day text, why text, kind text, outcome text, n integer, ms integer, primary key (day, why, kind, outcome))")
        c.execute("create table if not exists stations (key text primary key, name text, blurb text, seeds text, pos integer)")
        for col in ("dig text", "beyond integer default 1", "deep integer default 0"):  # since 0.19: a station made from a dig; one that stays on the shelves; (0.23) a deep dive
            try:
                c.execute("alter table stations add column " + col)
            except sqlite3.OperationalError:
                pass
        c.execute("create table if not exists kv (k text primary key, v text)")
        c.execute("create table if not exists bans (kind text, k text, label text, at real, primary key (kind, k))")  # never play: artists, tracks
        c.execute("create table if not exists album_genres (k text primary key, genres text, source text, fetched real)")  # by copies(artist, album)
        c.execute("create table if not exists life_dates (mbid text primary key, name text, born text, died text, wikidata text, fetched real)")  # the shelves' people: solo artists and bands' members
        c.execute("create table if not exists tag_edits (path text, field text, original text, at real, primary key (path, field))")  # a file's tags before Soundsquatch first changed them
        c.execute("create table if not exists marks (kind text, k text, heart integer, rating integer, tags text, at real, primary key (kind, k))")  # hearts, stars, tags
        c.execute("create table if not exists lyrics (k text primary key, data text, fetched real)")
        c.execute("create table if not exists credits (k text primary key, data text, fetched real)")  # an album's people, by copies(artist, album)
        c.execute("create table if not exists removals (at real, album text, artist text, data text)")  # what was taken off the shelves, to put back
        c.execute("create table if not exists shelf_seen (k text primary key, artist text, title text, year integer, art text, source text, last real, gone real, dismissed integer default 0)")  # every streamed album the shelves have held, to notice one that leaves on its own
        c.execute("create table if not exists found (k text primary key, artist text, album text, at real, via text, place text)")  # albums the squatch found: added from something it showed, not searched for
        c.execute("create table if not exists archive_details (id text primary key, data text, fetched real)")  # archive.org's metadata for a show
        c.execute("create table if not exists archive_seen (identifier text primary key, first_seen real)")  # when an Archive favourite first appeared
        c.execute("create table if not exists persons (mbid text primary key, data text, fetched real)")
        c.execute("create table if not exists similar (mbid text primary key, name text, data text, fetched real)")  # ListenBrainz's artists like one: [[name, mbid]]
        c.execute("create table if not exists ap_why (url text, at real, why text)")
        c.execute("create table if not exists ap_picks (at real, k text, artist text, station text, like text, sources text, fresh integer)")  # what Squatchmix brought from beyond, for keeps
        c.execute("create table if not exists ap_keeps (k text, album text, artist text, at real, station text, like text, sources text, primary key (k, album))")  # albums kept after Squatchmix brought their artist in
        c.execute("create table if not exists fame (mbid text primary key, users integer, fetched real)")  # ListenBrainz's listener count for an artist, for Squatchmix's "you passed on them"
        c.execute("create table if not exists sound (path text primary key, size integer, mtime real, data text)")  # each file's audio as sound.py read it
        c.execute("create table if not exists sound_album (id integer primary key, data text, at real)")  # each album's (version's) verdict and DR, for Suspect copies  # why autoplay put each song in a queue, for History (a year)
        c.execute("create index if not exists ap_why_url on ap_why (url, at)")
        c.execute("create table if not exists leans (kind text, k text, label text, way integer, at real, primary key (kind, k))")  # less often (-1), more often (1): artists, tracks  # what a person worked on, beyond the shelves
        for k, data, fetched, complete in c.execute("select k, data, fetched, complete from artists"):
            d = json.loads(data)
            profiles[k] = (d, fetched, int(all(p in d for p in PARTS)))  # a part added since makes a profile incomplete again


def get_profile(name):
    return profiles.get(key(name), (None, 0, 0))


def put_profile(name, data, complete):
    now = time.time()
    profiles[key(name)] = (data, now, int(complete))
    payload["version"] += 1
    with db_lock, db() as c:
        c.execute("insert or replace into artists values (?,?,?,?,?)", (key(name), name, json.dumps(data, ensure_ascii=False), now, int(complete)))


# ───────────────────────── Lyrion ─────────────────────────
def rpc(player, *cmd, timeout=30):
    before_replace(player, cmd)
    if backend_ma.ON:  # Music Assistant: a command it refused or never answered is raised, as Lyrion's not answering is
        got = backend_ma.lms(player, cmd)
        if got.get("_error"):
            note_error("music assistant: " + got["_error"])
            raise backend_ma.Trouble(got["_error"], got.get("_said") or "")
        return got
    body = json.dumps({"id": 1, "method": "slim.request", "params": [player, [str(x) for x in cmd]]}).encode()
    req = urllib.request.Request(LMS + "/jsonrpc.js", body, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r).get("result") or {}


# ───────────────────────── a queue replaced: kept first, to put back ─────────────────────────
# Lyrion's commands that empty a room's queue to put other music in: Spin it, a song tapped, a playlist, a station, an
# album off the shelves played now (a plugin's "playlist play"), the turntable
REPLACES = re.compile(r"^(playlistcontrol cmd:load\b|playlist (play|load|loadalbum|playalbum|loadtracks|resume)\b|\S+ playlist (play|load)\b|qobuz playalbum\b)")
REQ = threading.local()  # this request's: the queue it kept (its id goes back as X-Queue-Undo), and quiet inside the queue's own tools
replaced_at = {}  # player → when its queue was last kept before a replace (a station's few commands are one change)


def before_replace(player, cmd):
    """Before any command that replaces a room's queue, from anywhere (the app's own Lyrion calls pass through here
    too): the queue as it was kept among its earlier queues (QA 2026-12-20: a card's play button wiped a 23-song queue
    with nothing to put back). The queue's own tools keep theirs themselves."""
    if not player or getattr(REQ, "quiet", False) or not REPLACES.match(" ".join(str(c) for c in cmd)) or not lms_qobuz.PLAYER.match(player):
        return
    now = time.time()
    if now - replaced_at.get(player, 0) < 5:
        return
    replaced_at[player] = now
    REQ.quiet = True
    try:
        sid = queue_mgr.save_before_replace(queue_ctx(), player)
        if sid:
            REQ.undo = sid
    except Exception as e:
        note_error("queue kept before a replace: %s" % e)
    finally:
        REQ.quiet = False


# ───────────────────────── genres: the house's own, found for every album ─────────────────────────
def old_key(artist, title):  # how the Deepvalley Times' genres file keys an album
    return re.sub(r"[^a-z0-9|]+", "", (artist + "|" + title).lower())


def import_genres():
    """Once: the genres the house already has (the Deepvalley Times' file, from Home Assistant), so nothing is looked up again."""
    with db() as c:
        if c.execute("select count(*) from album_genres").fetchone()[0]:
            return
    if not HA_URL or not settings["features"]["home_assistant"]:
        return
    try:
        with urllib.request.urlopen(HA_URL + "/local/music-genres.json", timeout=15) as r:
            old = json.load(r).get("albums") or {}
    except Exception:
        return
    with lib_lock:
        albums = list(library["albums"])
    rows = [(copies(a[2], a[1]), json.dumps(old[old_key(a[2], a[1])]), "imported", time.time()) for a in albums if old_key(a[2], a[1]) in old]
    with db_lock, db() as c:
        c.executemany("insert or replace into album_genres values (?,?,?,?)", rows)
    crawl_state["genres_imported"] = len(rows)
    load_library(force=True)  # the shelves with their genres


_rg_picks = []  # the house's "Not this record?" choices, read once: album key → {rg ("" none), title, artist}


def album_rg_picks():
    if not _rg_picks:
        _rg_picks.append(kv_get("album_rg", {}) or {})
    return _rg_picks[0]


def album_rg(req):
    """An album's MusicBrainz record, as the house says ("Not this record?"): "rg" (that release group), "none" (MusicBrainz
    doesn't have it), or "forget" (matched by title again). Its year, kind and credits follow; the credits are fetched anew."""
    a, what = album_row(int(req.get("album") or 0)), req.get("what")
    if not a or what not in ("rg", "none", "forget"):
        return {"error": "album and what"}
    picks, k = dict(album_rg_picks()), copies(a[2], a[1])
    if what == "forget":
        picks.pop(k, None)
    else:
        rg = str(req.get("rg") or "") if what == "rg" else ""
        if what == "rg" and not re.fullmatch(r"[0-9a-f-]{36}", rg):
            return {"error": "no such record"}
        picks[k] = {"rg": rg, "title": a[1], "artist": a[2]}
    kv_set("album_rg", picks)
    _rg_picks[:] = [picks]
    with db_lock, db() as c:
        c.execute("delete from credits where k = ?", (k,))  # asked again, from the chosen record
    payload["version"] += 1  # the albums' first years come again, now
    payload["at"] = 0
    return {"ok": True}


def rg_of(a, tags=True):
    """An album's MusicBrainz release group, from its artist's profile (one browse for all their records, not a search
    each): (the group or None, whether the profile's groups can answer at all). Two of the name: the copy's year's, else
    the one with fewest extra types ("Dig": the 1956 album, not the 1975 compilation). The house's own choice first."""
    rgs = (get_profile(a[2])[0] or {}).get("rgs")
    if not rgs or (tags and "tags" not in rgs[0]):
        return None, False  # not fetched yet, or (for genres) kept before the groups carried their tags
    pick = album_rg_picks().get(copies(a[2], a[1]))
    if pick is not None:
        return next((g for g in rgs if g["id"] == pick["rg"]), None), True
    t = lms_qobuz.plain(a[1])
    same = [g for g in rgs if lms_qobuz.plain(g["title"]) == t]
    yr = lambda g: int(g["date"][:4]) if g["date"][:4].isdigit() else 9999
    y = int(a[3] or 0)
    if len(same) > 1:
        return next((g for g in same if y and yr(g) == y), None) or min(same, key=lambda g: (len(g["extra"]), yr(g))), True
    return (same[0] if same else None), True


def genres_for(a):
    """An album's genres from MusicBrainz: its release group's tags, else the artist's (from their profile, else asked)."""
    rg, known = rg_of(a)
    if known:  # the artist's profile knows their records: no search (MusicBrainz's heaviest kind of request)
        g = house_genres.pick(rg["tags"]) if rg else []
        if g:
            return g, "album"
    else:
        plain = (re.sub(r"\s*[(\[].*?[)\]]", "", a[1]).strip() or a[1]).replace('"', "")
        found = mb_get("release-group", query=f'releasegroup:"{plain}" AND artist:"{a[2].replace(chr(34), "")}"', limit=3).get("release-groups") or []
        if found and int(found[0].get("score") or 0) >= 90:
            g = house_genres.pick([[t["name"], t.get("count", 0)] for t in found[0].get("tags") or []])
            if g:
                return g, "album"
    d = profiles.get(key(a[2]), ({},))[0] or {}
    tags = [[t, 1] for t in (d.get("mb") or {}).get("genres") or []]
    if not tags and (d.get("mb") or {}).get("mbid"):
        got = mb_get(f"artist/{d['mb']['mbid']}", inc="tags")
        tags = [[t["name"], t.get("count", 0)] for t in got.get("tags") or []]
    g = house_genres.pick(tags)
    return g, "artist" if g else "none"


def genres_loop():
    """Genres for every album that has none yet (new ones as they come), a few at a time behind the other passes; an album
    MusicBrainz knows nothing of is asked again after a month."""
    time.sleep(90)
    while True:
        try:
            import_genres()
            with db() as c:
                have = {k: f for k, f, source in c.execute("select k, fetched, source from album_genres") if source != "edited"}
                mine = {k for (k,) in c.execute("select k from album_genres where source = 'edited'")}  # set by hand: never guessed again
            with lib_lock:
                todo = [a for a in library["albums"] if key(a[2]) not in NOT_ARTISTS and copies(a[2], a[1]) not in mine and
                        (copies(a[2], a[1]) not in have or (have[copies(a[2], a[1])] < time.time() - STALE and not a[8]))]
            crawl_state["genres_left"] = len(todo)
            if not todo:
                time.sleep(3600)
                continue
            # an album waits for its artist's profile (their release groups answer it without a search) while the crawler is
            # still on its first round; one the profile can't answer is searched for, after the others
            ready = [a for a in todo if get_profile(a[2])[0] is not None]
            if not ready and crawl_state["done"] < crawl_state["total"]:
                time.sleep(300)
                continue
            todo = sorted(ready or todo, key=lambda a: not rg_of(a)[1])  # no search: first
            for a in todo[:20]:
                try:
                    g, source = genres_for(a)
                except Exception:
                    continue
                with db_lock, db() as c:
                    c.execute("insert or replace into album_genres values (?,?,?,?)", (copies(a[2], a[1]), json.dumps(g), source, time.time()))
                if g:
                    with lib_lock:
                        for row in library["albums"]:
                            if row[0] == a[0]:
                                row[8] = g
                        library["etag"] = hashlib.sha1(json.dumps([library["albums"], library["scan"]]).encode()).hexdigest()[:16]
                crawl_state["genres_left"] -= 1
                time.sleep(2)
        except Exception as e:
            note_error(f"genres: {type(e).__name__}: {e}"[:200])
            time.sleep(60)


def file_genres(path, genres=None):
    """A music file's genre tag: read (genres None), or written as these. Mutagen's plain view of the tag, so mp3, flac, m4a
    and ogg alike; an mp3's ID3 is saved as 2.4, which keeps several genres apart."""
    import mutagen
    f = mutagen.File(path, easy=True)
    if f is None:
        raise ValueError("not a music file")
    if genres is None:
        return list((f.tags or {}).get("genre") or [])
    if f.tags is None:
        f.add_tags()
    if genres:
        f["genre"] = list(genres)
    elif "genre" in f.tags:
        del f["genre"]
    f.save()


def file_tag(path, field, value=None):
    """One plain tag of a music file (title, album, …): read (value None), or written."""
    import mutagen
    f = mutagen.File(path, easy=True)
    if f is None:
        raise ValueError("not a music file")
    if value is None:
        return ((f.tags or {}).get(field) or [""])[0]
    if f.tags is None:
        f.add_tags()
    f[field] = [value]
    f.save()


def track_files(track_id):
    """A track's file and the same track in every other copy of its album (same disc and number): (track, [paths])."""
    t = (rpc("", "titles", "0", "1", f"track_id:{int(track_id)}", "tags:ualetiJ").get("titles_loop") or [None])[0]
    if not t:
        return None, []
    paths = [file_path(t.get("url") or "")]
    with lib_lock:
        a = next((r for r in library["albums"] if copies(r[2], r[1]) == copies(t.get("albumartist") or t.get("artist") or "", t.get("album") or "")), None)
    if a:
        for i, _ in copies_of(a[0])[1]:
            for o in rpc("", "titles", "0", "500", f"album_id:{i}", "tags:uti").get("titles_loop") or []:
                if (o.get("tracknum"), o.get("disc")) == (t.get("tracknum"), t.get("disc")) and track_word(o.get("title")) == track_word(t.get("title")):
                    paths.append(file_path(o.get("url") or ""))
    return t, [f for f in dict.fromkeys(paths) if f and placed(f)[0] and os.path.isfile(f)]


def track_word(title):  # a title as a track's mark knows it (the app's trackKey)
    return match.title_word(title)


def track_title_info(track_id):
    t, files = track_files(track_id)
    if not t:
        return {"error": "no such track"}
    with db() as c:
        row = c.execute("select original from tag_edits where path = ? and field = 'title'", (files[0],)).fetchone() if files else None
    return {"title": t.get("title") or "", "local": bool(files), "original": json.loads(row[0]) if row else None}


def track_title_edit(req, rescan=True):
    """A track's title put right in its files (every copy of it), the old title kept so it can be put back; its heart and
    stars follow it to the new title, and Lyrion looks again. Streamed tracks have no files to change."""
    t, files = track_files(req.get("id") or 0)
    if not t:
        return {"error": "no such track"}
    if not files:
        return {"error": "a streamed track's title comes from its service"}
    if not settings["features"]["write_files"]:
        return {"error": "Changing music files is switched off (Settings, Features)"}
    undo, old = bool(req.get("undo")), t.get("title") or ""
    with db() as c:
        kept = {p: json.loads(o) for p, o in c.execute(f"select path, original from tag_edits where field = 'title' and path in ({','.join('?' * len(files))})", files)}
    new = (kept.get(files[0]) if undo else re.sub(r"\s+", " ", str(req.get("title") or "")).strip()[:200])
    if not new:
        return {"error": "nothing to put back" if undo else "a title, please"}
    written, problems = 0, []
    for f in files:
        try:
            if not undo and f not in kept:
                with db_lock, db() as c:
                    c.execute("insert or ignore into tag_edits values (?,?,?,?)", (f, "title", json.dumps(file_tag(f, "title")), time.time()))
            file_tag(f, "title", kept.get(f, new) if undo else new)
            if undo:
                with db_lock, db() as c:
                    c.execute("delete from tag_edits where path = ? and field = 'title'", (f,))
            written += 1
        except Exception as e:
            problems.append(f"{os.path.basename(f)}: {type(e).__name__}: {e}"[:160])
    base = copies(t.get("artist") or "", t.get("album") or "") + "|"
    if written and track_word(old) != track_word(new):
        with db_lock, db() as c:  # the track's heart and stars go with it
            c.execute("update or replace marks set k = ? where kind = 'track' and k = ?", (base + track_word(new), base + track_word(old)))
    with db_lock, db() as c:
        c.execute("delete from tracks where data like ?", (f'%"id": {int(t["id"])},%',))  # its album's track list asked of Lyrion again
    if written and rescan:
        rpc("", "rescan")
    return {"ok": True, "title": new, "written": written, "problems": problems[:5]}


# ───────────────────────── an album's details put right in its files ─────────────────────────
# The house's rule: bad names and years are fixed in the files (the data), never matched around in the app. An album's
# title, artist, year and disc number are written to every file of it (one copy: its other copies are albums of their
# own), each file's earlier values kept in the edit's log so it can be put back, and what the house keeps under the
# album's name (its genres, credits, review, heart and stars, songs' hearts, the squatch's find) moved to the new one.
# Lyrion looks again. Streamed albums have no files: their names are their service's.
ALBUM_FIELDS = {"album": "album", "artist": "albumartist", "year": "date", "disc": "discnumber"}
DISC_MARK = re.compile(r"\s*[-,:]?\s*[(\[]?\s*\b(?:cd|dis[ck])\s*(\d{1,2})\s*[)\]]?\s*$", re.I)  # "The Wall - Disc 2", "White Album] CD2", "(disc 2)"


def album_files(album_id):
    """The music files of this one copy of an album: [(path, its artist tag)], those in the music folders only."""
    rows = rpc("", "titles", "0", "500", f"album_id:{int(album_id)}", "tags:ua").get("titles_loop") or []
    out = []
    for t in rows:
        f = file_path(t.get("url") or "")
        if f and placed(f)[0] and os.path.isfile(f):
            out.append((f, t.get("artist") or ""))
    return out


def album_moves(old, new):
    """What the house keeps under an album's key, moved to another (where the new one holds something already, as for
    the discs of one album made one, what's there stays). Returns rows moved."""
    if old == new:
        return 0
    n = 0
    with db_lock, db() as c:
        for table in ("album_genres", "credits", "albums", "found"):
            n += c.execute(f"update or ignore {table} set k = ? where k = ?", (new, old)).rowcount
        n += c.execute("update or ignore marks set k = ? where kind = 'album' and k = ?", (new, old)).rowcount
        for (k,) in c.execute("select k from marks where kind = 'track' and k like ?", (old + "|%",)).fetchall():
            n += c.execute("update or ignore marks set k = ? where kind = 'track' and k = ?", (new + k[len(old):], k)).rowcount
    return n


def album_plan(a, fields):
    """For one album and the details asked: each file's changes {path: {tag: [now, new]}}, read from the files."""
    want = {}
    for k, v in (fields or {}).items():
        v = re.sub(r"\s+", " ", str(v if v is not None else "")).strip()[:300]
        if k not in ALBUM_FIELDS or (not v and k in ("album", "artist")):
            continue
        if k == "year" and v and not re.fullmatch(r"\d{4}", v):
            raise ValueError("a year is four digits")
        if k == "disc" and v and not re.fullmatch(r"\d{1,2}(/\d{1,2})?", v):
            raise ValueError("a disc is a number, or one of so many (2/3)")
        want[k] = v
    plan = {}
    for f, tagged in album_files(a[0]):
        ch = {}
        for k, v in want.items():
            tag = ALBUM_FIELDS[k]
            now = file_tag(f, tag)
            if now != v:
                ch[tag] = [now, v]
            if k == "artist":  # the song's own artist too, where it's the album's (a guest's song keeps its own)
                own = file_tag(f, "artist")
                if own != v and (not own or match.loose(own) == match.loose(a[2]) or match.loose(own) == match.loose(file_tag(f, "albumartist") or a[2])):
                    ch["artist"] = [own, v]
        if ch:
            plan[f] = ch
    return want, plan


# edits asked for from Needs fixing go into a queue and are written one at a time behind the page (a choice there leaves
# the page at once): Lyrion looks again once the queue has been quiet a few seconds, not after each. Albums waiting on
# it (written, Lyrion not yet looked) are left out of Needs fixing, so a reload doesn't offer them again.
edit_queue = queue.Queue()
edit_state = {"worker": False, "pending": set()}


def edit_worker():
    while True:
        job = edit_queue.get()
        try:
            out = album_edit(dict(job, later=True, background=False))
            if out.get("error") or out.get("problems"):
                note_error(f"album edit {job.get('label') or ''}: {out.get('error') or out.get('problems')}"[:200])
        except Exception as e:
            note_error(f"album edit: {type(e).__name__}: {e}"[:200])
        if edit_queue.empty():
            time.sleep(4)
            if edit_queue.empty():
                rpc("", "rescan")


def album_edit(req):
    """Details put right in an album's files, or several albums' at once (edits: [{id, fields}], one log entry: the discs
    of a set made one album). dry: what would change, nothing written. undo: an earlier edit (by its time) put back.
    later: Lyrion not asked to look again yet (its album ids change when it does; rescan: now)."""
    if req.get("undo"):
        return album_edit_undo(req.get("undo"))
    if req.get("rescan"):  # after several edits made with later (each its own, to put back alone): Lyrion looks once
        rpc("", "rescan")
        return {"ok": True}
    if req.get("background"):  # queued, the answer at once (edit_worker)
        if not settings["features"]["write_files"]:
            return {"error": "Changing music files is switched off (Settings, Features)"}
        if not edit_state["worker"]:
            edit_state["worker"] = True
            threading.Thread(target=edit_worker, name="album-edits", daemon=True).start()
        edit_state["pending"].update(int(e.get("id") or 0) for e in req.get("edits") or [])
        edit_state["scan"] = library.get("scan")  # cleared once Lyrion has scanned since
        edit_queue.put({k: v for k, v in req.items() if k != "background"})
        return {"ok": True, "queued": edit_queue.qsize()}
    edits = req.get("edits") or [{"id": req.get("id"), "fields": req.get("fields") or {}}]
    out, entry = [], {"at": time.time(), "label": str(req.get("label") or "")[:200], "files": {}, "keys": []}
    if not req.get("dry") and not settings["features"]["write_files"]:
        return {"error": "Changing music files is switched off (Settings, Features)"}
    for e in edits[:400]:  # the button for all of MusicBrainz's dates sends eighty-odd
        a = album_row(int(e.get("id") or 0))
        if not a:
            return {"error": "no such album"}
        try:
            want, plan = album_plan(a, e.get("fields"))
        except ValueError as x:
            return {"error": str(x)}
        if not plan and not album_files(a[0]):
            return {"error": f"{a[1]} is streamed: its details are its service's"}
        out.append({"id": a[0], "artist": a[2], "album": a[1], "files": len(plan), "changes": {os.path.basename(f): c for f, c in list(plan.items())[:3]}})
        if req.get("dry") or not plan:
            continue
        for f, ch in plan.items():
            for tag, (now, new) in ch.items():
                try:  # a file that won't be written is said, and the rest go on (each written one in the log, to put back)
                    with db_lock, db() as c:
                        c.execute("insert or ignore into tag_edits values (?,?,?,?)", (f, tag, json.dumps(now), time.time()))
                    file_tag(f, tag, new)
                    entry["files"].setdefault(f, {})[tag] = now
                except Exception as x:
                    entry.setdefault("problems", []).append(f"{os.path.basename(f)}: {type(x).__name__}: {x}"[:160])
        old_key, new_key = copies(a[2], a[1]), copies(want.get("artist") or a[2], want.get("album") or a[1])
        album_moves(old_key, new_key)
        if not edit_state["pending"]:
            edit_state["scan"] = library.get("scan")
        edit_state["pending"].add(a[0])  # however it was asked (queued or not): not offered again until Lyrion has looked
        entry["keys"].append([old_key, new_key])
        with db_lock, db() as c:
            c.execute("delete from tracks where id = ?", (a[0],))
    if req.get("dry"):
        return {"dry": True, "albums": out}
    if entry["files"]:
        log = (kv_get("album-edits", []) or [])[-99:]
        log.append(entry)
        kv_set("album-edits", log)
        if not req.get("later"):  # later: more edits to come by the ids Lyrion has now; it looks again after the last
            rpc("", "rescan")
    return {"ok": True, "albums": out, "written": len(entry["files"]), "at": entry["at"] if entry["files"] else None, "problems": (entry.get("problems") or [])[:5]}


def album_edit_undo(at):
    """An edit put back: each file's earlier values written again, the album's keeps moved back."""
    log = kv_get("album-edits", []) or []
    entry = next((x for x in log if abs(x["at"] - float(at or 0)) < 0.001), None)
    if not entry:
        return {"error": "no such edit"}
    if not settings["features"]["write_files"]:
        return {"error": "Changing music files is switched off (Settings, Features)"}
    problems = []
    for f, tags in entry["files"].items():
        for tag, old in tags.items():
            try:
                file_tag(f, tag, old) if old else file_tag_clear(f, tag)
            except Exception as e:
                problems.append(f"{os.path.basename(f)}: {type(e).__name__}"[:120])
    for old_key, new_key in entry["keys"]:
        album_moves(new_key, old_key)
    kv_set("album-edits", [x for x in log if x is not entry])
    rpc("", "rescan")
    return {"ok": True, "problems": problems[:5]}


def file_tag_clear(path, field):
    import mutagen
    f = mutagen.File(path, easy=True)
    if f is not None and f.tags is not None and field in f.tags:
        del f[field]
        f.save()


def name_overlay(req):
    """An artist's streamed albums shown under the house's spelling (name_overlays), or put back (undo: the service's
    spelling). Only a spelling of the same name: anything else is a different artist, not a spelling."""
    ov = dict(kv_get("name-overlays", {}) or {})
    if req.get("undo"):
        ov.pop(str(req["undo"]), None)
    else:
        src, to = str(req.get("name") or "").strip()[:200], str(req.get("as") or "").strip()[:200]
        if not src or not to or match.loose(src) != match.loose(to):
            return {"error": "only another spelling of the same name"}
        for k, v in list(ov.items()):
            if match.loose(k) == match.loose(to):
                ov.pop(k)  # a new choice for the name replaces the last
        if src != to:
            ov[src] = to
    kv_set("name-overlays", ov)
    threading.Thread(target=lambda: load_library(force=True), daemon=True).start()
    return {"ok": True, "overlays": ov}


def year_overlay(req):
    """Streamed copies of a record shown with the house's year (name_overlays): {keys: [copies key|source], year}, or
    undo: a key put back to the service's year."""
    yov = dict(kv_get("year-overlays", {}) or {})
    if req.get("undo"):
        yov.pop(str(req["undo"]), None)
    else:
        y = int(req.get("year") or 0)
        if not 1900 <= y <= 2100:
            return {"error": "a year"}
        for k in (req.get("keys") or [])[:20]:
            yov[str(k)[:400]] = y
    kv_set("year-overlays", yov)
    threading.Thread(target=lambda: load_library(force=True), daemon=True).start()
    return {"ok": True}


def album_edits_list():
    return [{"at": x["at"], "label": x.get("label") or "", "files": len(x["files"])} for x in reversed(kv_get("album-edits", []) or [])][:30]


# ───────────────────────── needs fixing: what's wrong in the library's data, for the house to put right ─────────────────────────
PLACEHOLDER = re.compile(r"^(unknown( album| artist)?( \(.*\))?|no album|untitled|misc|music|various)$", re.I)


def title_year(title):
    """A year a title states as a date ("1998-10-10 Schubas", "05/10/97", "Night 1-2/15/08", "(5/7/2007 …)"), else 0."""
    m = re.search(r"\b(19[5-9]\d|20[0-4]\d)-\d\d-\d\d\b", title) or re.search(r"\b\d{1,2}/\d{1,2}/((?:19|20)\d\d)\b", title)
    if m:
        return int(m.group(1))
    m = re.search(r"\b\d{1,2}/\d{1,2}/(\d\d)\b", title)
    if m:
        y = int(m.group(1))
        return 2000 + y if y <= int(time.strftime("%y")) else 1900 + y
    return 0


FILE_EXT = re.compile(r"\.(mp3|flac|m4a|aac|ogg|opus|wav|aiff?|wma|ape|wv|alac)\s*$", re.I)


def title_from_file(name, artist):
    """A title for a song Lyrion named by its file ("01 - Fourth of July.mp3"): without the extension, the track number
    and the artist in front. Offered for the house to look over, never written unasked."""
    t = FILE_EXT.sub("", name or "").strip()
    t = re.sub(r"^\s*(?:\d{1,2}[-.]\s?)?\d{1,3}(?:\s*[-._)]\s*|\s+)", "", t, count=1)
    if artist:
        t = re.sub(r"^\s*" + re.escape(artist) + r"\s*[-–:]\s*", "", t, count=1, flags=re.I)
    return t.strip() or (name or "")


def file_named_songs():
    """Songs on the shelves whose title is their file's name (their files carry no title tag), by album, each with the
    title Soundsquatch would give it. QA 2026-12-20: 108 at the house (Galaxie 500, Tom Zé), in search as
    "Mogwai - Like Herod.mp3"."""
    found = {}
    for ext in ("mp3", "flac", "m4a", "ogg", "wav", "aif", "wma"):
        try:
            got = rpc("", "titles", "0", "2000", "search:." + ext, "tags:aluei").get("titles_loop") or []
        except Exception:
            continue
        for t in got:
            if FILE_EXT.search(t.get("title") or "") and str(t.get("url") or "").startswith("file:"):
                found[t["id"]] = t
    albums = {}
    for t in sorted(found.values(), key=lambda t: (t.get("album") or "", int(t.get("tracknum") or 0) if str(t.get("tracknum") or "").isdigit() else 0, t.get("title") or "")):
        a = albums.setdefault(t.get("album_id") or 0, {"id": t.get("album_id") or 0, "album": t.get("album") or "", "artist": t.get("artist") or "", "songs": []})
        a["songs"].append({"id": t["id"], "now": t.get("title") or "", "title": title_from_file(t.get("title"), t.get("artist"))})
    return list(albums.values())


def track_titles_edit(req):
    """Several songs' titles put right at once (Fixes: songs named by their file), Lyrion asked to look again once."""
    edits = [e for e in (req.get("edits") or []) if isinstance(e, dict)][:500]
    done, problems = 0, []
    for e in edits:
        r = track_title_edit({"id": e.get("id"), "title": e.get("title")}, rescan=False)
        if r.get("error"):
            problems.append(r["error"])
        else:
            done += 1
            problems += r.get("problems") or []
    if done:
        rpc("", "rescan")
    return {"ok": True, "done": done, "problems": problems[:5]}


def fixes():
    """What's wrong in the library's data, each with the fix it needs: artists spelled two ways, albums in pieces (a disc
    each), albums with no year or copies whose years disagree, no cover, placeholder names. The house picks each fix;
    the app guesses nothing. Your own files only can be changed; a streamed album's names are its service's."""
    with lib_lock:
        shelves = list(library["albums"])
    # every copy, its other versions too: each is files with tags of their own (the discs of a set were filed as one
    # album's versions, their titles alike but for the disc, and hid from the list)
    albums, seen = [], set(edit_state["pending"])  # written or about to be, Lyrion not yet looked: not offered again
    for a in shelves:
        for r in [a] + [album_row(v[0]) for v in (a[10] if len(a) > 10 and a[10] else [])]:
            if r and r[0] not in seen:
                seen.add(r[0])
                albums.append(r)
    local = lambda a: a[9] in ("local",)
    row = lambda a: {"id": a[0], "artist": a[2], "album": a[1], "year": a[3], "local": local(a), "source": a[9], "art": a[4], "k": copies(a[2], a[1]) + "|" + str(a[9])}
    out = {}
    # artists spelled two ways: the same name but for case, punctuation or a symbol ("June Of '44", "Spiritualized®")
    spell = {}
    for a in albums:
        if key(a[2]) in NOT_ARTISTS:
            continue
        spell.setdefault(match.loose(a[2]), {}).setdefault(a[2], []).append(a)
    out["spelled"] = []
    for _, names in spell.items():
        if len(names) > 1:  # your files rewritten; streamed albums shown under the choice in Soundsquatch (name_overlays)
            out["spelled"].append({"names": [{"name": n, "albums": [row(a) for a in xs]} for n, xs in sorted(names.items(), key=lambda x: -len(x[1]))]})
    # albums in pieces: a title that ends with its disc ("The Wall - Disc 2"); the pieces of one, together
    pieces = {}
    for a in albums:
        m = DISC_MARK.search(a[1] or "")
        if m and local(a):
            base = a[1][:m.start()].strip(" -,:([")
            pieces.setdefault((match.loose(a[2]), match.loose(base)), {"artist": a[2], "title": base, "discs": []})["discs"].append(dict(row(a), disc=int(m.group(1))))
    out["pieces"] = sorted(([dict(v, discs=sorted(v["discs"], key=lambda d: d["disc"])) for v in pieces.values()]), key=lambda v: (v["artist"].lower(), v["title"].lower()))
    # no year in the files: MusicBrainz's, or the date the title states, offered
    def mb_year(a):  # MusicBrainz's year for the record, from the artist's profile (as the library's firsts)
        try:
            g, _ = rg_of(a, tags=False)
        except Exception:
            return 0
        return int(g["date"][:4]) if g and str(g.get("date") or "")[:4].isdigit() else 0
    out["noyear"] = [dict(row(a), mb=mb_year(a), titled=title_year(a[1] or "")) for a in albums if not a[3] and local(a)]
    # copies of one record whose years disagree (a reissue tagged with its own year beside the original's)
    same = {}
    for a in albums:
        same.setdefault((match.loose(a[2]), match.loose(a[1])), []).append(a)
    out["years"] = [{"copies": [row(a) for a in xs]} for xs in same.values() if len(xs) > 1 and len({a[3] for a in xs if a[3]}) > 1 and
                    max(a[3] for a in xs if a[3]) - min(a[3] for a in xs if a[3]) > 1 and any(local(a) for a in xs)]
    out["nocover"] = [row(a) for a in albums if not a[4]]
    out["placeholder"] = [row(a) for a in albums if PLACEHOLDER.match((a[2] or "").strip()) or PLACEHOLDER.match((a[1] or "").strip())]
    with db() as c:
        imported = c.execute("select count(*) from album_genres where source = 'imported'").fetchone()[0]
    out["genres"] = dict(kv_get("regenre", {}) or {}, imported=imported, busy=regenre_state["busy"])
    out["genres"].pop("diffs", None)
    out["genres"].pop("seen", None)
    out["edits"] = album_edits_list()
    out["overlays"] = kv_get("name-overlays", {}) or {}
    # each streamed copy shown with the house's year, by its name (its key, "karate|someboots|qobuz", isn't one)
    names = {copies(a[2], a[1]) + "|" + str(a[9]): (a[2], a[1]) for a in albums}
    out["year_overlays"] = [{"k": k, "year": y, "artist": names.get(k, ("", ""))[0], "album": names.get(k, ("", ""))[1]}
                            for k, y in (kv_get("year-overlays", {}) or {}).items()]
    out["filenames"] = file_named_songs()
    out["ready"] = bool(shelves)  # just after a start the shelves aren't in yet: nothing found isn't nothing wrong
    out["writes"] = bool(settings["features"]["write_files"])
    return out


# the genres imported once from the Deepvalley Times' file (2026-11), never looked at again: the Beatles were Classical.
# Looked again at MusicBrainz (genres_for, as every other album's are), the changes listed for the house, then used;
# the imported ones kept so they can be put back. Genres set by hand are never touched.
regenre_state = {"busy": False}


def regenre(req):
    what = req.get("what")
    st = kv_get("regenre", {}) or {}
    if what == "look":
        if regenre_state["busy"]:
            return {"busy": True}
        regenre_state["busy"] = True

        def run():
            try:
                with db() as c:
                    old = {k: json.loads(g) for k, g in c.execute("select k, genres from album_genres where source != 'edited'")}  # all but the house's own
                with lib_lock:
                    albums = [a for a in library["albums"] if copies(a[2], a[1]) in old]
                # a look cut short (a restart) goes on where it stopped: the albums looked at, and what they'd change, kept
                prev = kv_get("regenre", {}) or {}
                resume = not prev.get("looked") and prev.get("seen")
                diffs, seen = (list(prev.get("diffs") or []), set(prev.get("seen") or [])) if resume else ([], set())
                done = len(seen)
                kv_set("regenre", {"at": time.time(), "total": len(albums), "done": done, "changes": len(diffs), "looked": False, "diffs": diffs, "seen": sorted(seen)})
                for a in sorted(albums, key=lambda a: not rg_of(a)[1]):
                    if copies(a[2], a[1]) in seen:
                        continue
                    try:
                        g, source = genres_for(a)
                    except Exception:
                        g, source = [], "none"
                    k = copies(a[2], a[1])
                    if g and sorted(g) != sorted(old[k]):
                        diffs.append([k, a[2], a[1], old[k], g, source])
                    done += 1
                    seen.add(k)
                    if done % 10 == 0:
                        kv_set("regenre", {"at": time.time(), "total": len(albums), "done": done, "changes": len(diffs), "looked": False, "diffs": diffs, "seen": sorted(seen)})
                kv_set("regenre", {"at": time.time(), "total": len(albums), "done": done, "changes": len(diffs), "looked": True, "diffs": diffs})
            except Exception as e:
                note_error(f"genres again: {type(e).__name__}: {e}"[:200])
            finally:
                regenre_state["busy"] = False
        threading.Thread(target=run, name="regenre", daemon=True).start()
        return {"ok": True}
    if what == "list":
        return {"diffs": (st.get("diffs") or [])[:int(req.get("n") or 2000)], "state": dict({k: v for k, v in st.items() if k not in ("diffs", "seen")}, busy=regenre_state["busy"])}
    if what == "use":
        diffs = st.get("diffs") or []
        if not st.get("looked") or not diffs:
            return {"error": "nothing looked at yet"}
        # only: "album" takes MusicBrainz's word only where it has tags for the record itself; where it hasn't, the
        # artist's general ones would replace the record's own (Help! made psychedelic), and the old stay
        only = req.get("only")
        used = [x for x in diffs if not only or x[5] == only]
        kept = kv_get("regenre-old", {}) or {}
        with db_lock, db() as c:
            for k, artist, title, old, new, source in used:
                was = c.execute("select source from album_genres where k = ?", (k,)).fetchone()
                if was and was[0] != "edited":  # never what the house set by hand
                    kept.setdefault(k, [old, was[0]])
                    c.execute("update album_genres set genres = ?, source = ?, fetched = ? where k = ?", (json.dumps(new), source, time.time(), k))
            left = {x[0] for x in diffs} - {x[0] for x in used}
            for (k,) in c.execute("select k from album_genres where source = 'imported'").fetchall():
                if k not in left:  # the rest agreed with MusicBrainz: theirs now
                    c.execute("update album_genres set source = 'album', fetched = ? where k = ?", (time.time(), k))
        kv_set("regenre-old", kept)
        kv_set("regenre", {"at": time.time(), "used": len(used), "left": len(diffs) - len(used), "looked": False})
        payload["version"] += 1
        threading.Thread(target=lambda: load_library(force=True), daemon=True).start()
        return {"ok": True, "used": len(used)}
    if what == "undo":
        kept = kv_get("regenre-old", {}) or {}
        with db_lock, db() as c:
            for k, (g, source) in kept.items():
                c.execute("update album_genres set genres = ?, source = ? where k = ?", (json.dumps(g), source, k))
        kv_set("regenre-old", {})
        threading.Thread(target=lambda: load_library(force=True), daemon=True).start()
        return {"ok": True, "back": len(kept)}
    return {"error": "look, list, use or undo"}


# ───────────────────────── an album's cover, replaced ─────────────────────────
def get_json(url, timeout=12):
    with urllib.request.urlopen(urllib.request.Request(url, headers=AGENT), timeout=timeout) as r:
        return json.load(r)


def art_choices(album_id):
    """Covers to choose from for an album: the Cover Art Archive's (by MusicBrainz), Apple's and Deezer's; each a small
    picture to show and a large one to use. And whether the album has files to carry one, and has had its cover replaced."""
    a, found = copies_of(int(album_id or 0))
    if not a:
        return {"error": "no such album"}
    files = [f for _, urls in found for f in map(file_path, urls) if f and placed(f)[0] and os.path.isfile(f)]
    plain = re.sub(r"\s*[(\[].*?[)\]]", "", a[1]).strip() or a[1]
    out = []
    try:
        for rg in mb_get("release-group", query=f'releasegroup:"{plain.replace(chr(34), "")}" AND artist:"{a[2].replace(chr(34), "")}"', limit=3).get("release-groups") or []:
            if int(rg.get("score") or 0) >= 80:
                base = f"https://coverartarchive.org/release-group/{rg['id']}/front"
                out.append({"thumb": base + "-250", "full": base + "-1200", "source": "Cover Art Archive", "label": rg.get("title") or ""})
    except Exception:
        pass
    try:
        for r in get_json("https://itunes.apple.com/search?" + urllib.parse.urlencode({"term": f"{a[2]} {plain}", "entity": "album", "limit": 6})).get("results") or []:
            if key(r.get("artistName") or "") == key(a[2]) and r.get("artworkUrl100"):
                out.append({"thumb": r["artworkUrl100"].replace("100x100bb", "300x300bb"), "full": r["artworkUrl100"].replace("100x100bb", "1200x1200bb"),
                            "source": "Apple", "label": r.get("collectionName") or ""})
    except Exception:
        pass
    try:
        for r in get_json("https://api.deezer.com/search/album?" + urllib.parse.urlencode({"q": f'artist:"{a[2]}" album:"{plain}"', "limit": 6})).get("data") or []:
            if key((r.get("artist") or {}).get("name") or "") == key(a[2]) and r.get("cover_xl"):
                out.append({"thumb": r.get("cover_medium") or r["cover_xl"], "full": r["cover_xl"], "source": "Deezer", "label": r.get("title") or ""})
    except Exception:
        pass
    with db() as c:
        edited = bool(files) and bool(c.execute(f"select 1 from tag_edits where field = 'cover' and path in ({','.join('?' * len(files))}) limit 1", files).fetchone())
    return {"choices": out, "local": bool(files), "edited": edited}


def file_picture(path, data=None, mime="image/jpeg", remove=False):
    """A music file's front cover: read ((bytes, type) or None), written (data), or taken out (remove)."""
    import mutagen
    from mutagen.flac import FLAC, Picture
    from mutagen.id3 import APIC
    from mutagen.mp3 import MP3
    from mutagen.mp4 import MP4, MP4Cover
    f = mutagen.File(path)
    if isinstance(f, MP3):
        if data is None and not remove:
            pics = (f.tags.getall("APIC") if f.tags else [])
            pics.sort(key=lambda p: p.type != 3)
            return (pics[0].data, pics[0].mime) if pics else None
        if f.tags is None:
            f.add_tags()
        version = f.tags.version[1] if f.tags.version[1] in (3, 4) else 4
        f.tags.delall("APIC")
        if data is not None:
            f.tags.add(APIC(encoding=3, mime=mime, type=3, desc="Cover", data=data))
        f.save(v2_version=version)
    elif isinstance(f, FLAC):
        if data is None and not remove:
            pics = sorted(f.pictures, key=lambda p: p.type != 3)
            return (pics[0].data, pics[0].mime) if pics else None
        f.clear_pictures()
        if data is not None:
            im = Image.open(io.BytesIO(data))
            p = Picture()
            p.type, p.mime, p.data, p.width, p.height, p.depth = 3, mime, data, im.width, im.height, 24
            f.add_picture(p)
        f.save()
    elif isinstance(f, MP4):
        if data is None and not remove:
            got = (f.tags or {}).get("covr") or []
            return (bytes(got[0]), "image/png" if got[0].imageformat == MP4Cover.FORMAT_PNG else "image/jpeg") if got else None
        if f.tags is None:
            f.add_tags()
        if data is not None:
            f.tags["covr"] = [MP4Cover(data, imageformat=MP4Cover.FORMAT_PNG if mime == "image/png" else MP4Cover.FORMAT_JPEG)]
        elif "covr" in f.tags:
            del f.tags["covr"]
        f.save()
    else:
        raise ValueError("this kind of file can't carry a cover here")


def artist_photo_choices(name):
    """The pictures of an artist Soundsquatch has (Wikipedia's, Qobuz's, Discogs's) and whether one was chosen by hand."""
    d = get_profile(name)[0] or {}
    w, q = d.get("wiki") or {}, (d.get("qobuz") or {}).get("photo") or ""
    urls = [w.get("image", "").split("?")[0], q] + [p["url"] for p in d.get("photos") or [] if "://" in p["url"] or have_picture(p["url"])]
    return {"choices": [u for u in dict.fromkeys(urls) if u], "chosen": chosen_photos.get(key(name)), "now": pick_photo(dict(d, name=name))}


def artist_photo_edit(req):
    """An artist's picture chosen by hand: one of theirs ({"url"}), one sent from a device ({"data"}, base64), or the
    choice undone ({"reset": true}). Soundsquatch's alone: nothing in the music files holds an artist's picture."""
    name = (req.get("artist") or "").strip()
    k = key(name)
    if not k:
        return {"error": "no artist"}
    was = chosen_photos.get(k) or {}
    if req.get("reset"):
        chosen_photos.pop(k, None)
    elif req.get("url"):
        url = str(req["url"])
        if "://" in url and (not url.startswith("https://") or (urllib.parse.urlparse(url).hostname or "") not in PICTURE_HOSTS):
            return {"error": "not a picture from a known site"}
        if "://" not in url and not picture(url):
            return {"error": "Lyrion no longer has that picture"}
        chosen_photos[k] = {"url": url}
    elif req.get("data"):
        import base64
        im = Image.open(io.BytesIO(base64.b64decode(re.sub(r"^data:[^,]*,", "", str(req["data"]))))).convert("RGB")
        os.makedirs(ARTIST_PICS, exist_ok=True)
        name_on_disk = f"{re.sub(r'[^a-z0-9]', '', k)[:60] or 'artist'}-{int(time.time())}.jpg"
        for size, suffix in ((1920, ""), (320, "-320")):
            copy = im.copy()
            copy.thumbnail((size, size * 2), Image.LANCZOS)
            buf = io.BytesIO()
            copy.save(buf, "JPEG", quality=88, optimize=True, progressive=True)
            save(os.path.join(ARTIST_PICS, name_on_disk.replace(".jpg", suffix + ".jpg")), buf.getvalue())
        chosen_photos[k] = {"file": name_on_disk}
    else:
        return {"error": "no picture"}
    if was.get("file") and chosen_photos.get(k) != was:  # a picture sent before and now replaced: its files go (they are Soundsquatch's own)
        for suffix in ("", "-320"):
            try:
                os.remove(os.path.join(ARTIST_PICS, was["file"].replace(".jpg", suffix + ".jpg")))
            except OSError:
                pass
    kv_set("artist-photos", chosen_photos)
    with lib_lock:
        library["etag"] = hashlib.sha1((library.get("etag") or "").encode() + str(time.time()).encode()).hexdigest()[:16]
    return {"ok": True, "chosen": chosen_photos.get(k)}


def album_art_edit(req):
    """A new cover for an album, written into every file of every copy of it (where Lyrion finds it), and Lyrion asked
    to look again. The picture each file carried before is kept once (in art-originals/) so {"undo": true} puts it back.
    The picture is a chosen one's address (from art_choices) or one sent from the device (base64)."""
    a, found = copies_of(int(req.get("id") or 0))
    if not a:
        return {"error": "no such album"}
    files = [f for _, urls in found for f in map(file_path, urls) if f and placed(f)[0] and os.path.isfile(f)]
    if not files:
        return {"error": "a streamed album keeps its service's cover"}
    if not settings["features"]["write_files"]:
        return {"error": "Changing music files is switched off (Settings, Features)"}
    undo, data = bool(req.get("undo")), None
    if not undo:
        if req.get("url"):
            url = str(req["url"])
            if not url.startswith("https://") or (urllib.parse.urlparse(url).hostname or "") not in PICTURE_HOSTS:
                return {"error": "not a picture from a known site"}
            with urllib.request.urlopen(urllib.request.Request(url, headers=AGENT), timeout=30) as r:
                data = r.read(20 * 1024 * 1024)
        elif req.get("data"):
            import base64
            data = base64.b64decode(re.sub(r"^data:[^,]*,", "", str(req["data"])))
        else:
            return {"error": "no picture"}
        im = Image.open(io.BytesIO(data)).convert("RGB")  # whatever it was: a JPEG of at most 1400 pixels
        im.thumbnail((1400, 1400), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=90, optimize=True)
        data = buf.getvalue()
    written, problems = 0, []
    os.makedirs(ART_KEPT, exist_ok=True)
    for f in files:
        try:
            with db() as c:
                row = c.execute("select original from tag_edits where path = ? and field = 'cover'", (f,)).fetchone()
            if undo:
                if row is None:
                    continue
                was = json.loads(row[0])
                if was:
                    with open(os.path.join(ART_KEPT, was["keep"]), "rb") as kf:
                        file_picture(f, kf.read(), was["mime"])
                else:
                    file_picture(f, remove=True)
                with db_lock, db() as c:
                    c.execute("delete from tag_edits where path = ? and field = 'cover'", (f,))
            else:
                if row is None:
                    old = file_picture(f)
                    was = None
                    if old:
                        name = hashlib.sha1(old[0]).hexdigest() + (".png" if old[1] == "image/png" else ".jpg")
                        if not os.path.exists(os.path.join(ART_KEPT, name)):
                            save(os.path.join(ART_KEPT, name), old[0])
                        was = {"keep": name, "mime": old[1] or "image/jpeg"}
                    with db_lock, db() as c:
                        c.execute("insert or ignore into tag_edits values (?,?,?,?)", (f, "cover", json.dumps(was), time.time()))
                file_picture(f, data)
            written += 1
        except Exception as e:
            problems.append(f"{os.path.basename(f)}: {type(e).__name__}: {e}"[:160])
    if written:
        rpc("", "rescan")
        follow_shelves()  # the shelves take the new cover once Lyrion has looked
    return {"ok": True, "written": written, "files": len(files), "problems": problems[:5]}


def set_album_genres(a, genres, source):
    """An album's genres on the shelves at once, every copy of it."""
    k = copies(a[2], a[1])
    with db_lock, db() as c:
        if source is None:
            c.execute("delete from album_genres where k = ?", (k,))  # the genres loop finds them again
        else:
            c.execute("insert or replace into album_genres values (?,?,?,?)", (k, json.dumps(genres), source, time.time()))
    with lib_lock:
        for row in library["albums"]:
            if copies(row[2], row[1]) == k:
                row[8] = list(genres)
        library["etag"] = hashlib.sha1(json.dumps([library["albums"], library["scan"]]).encode()).hexdigest()[:16]


def album_genres_edit(req):
    """Genres set by hand for an album: kept by Soundsquatch (never guessed again) and, for music in Lyrion's folders,
    written into the files' genre tags and Lyrion asked to look again. Each file's tag as it was before Soundsquatch first
    changed it is kept, so {"undo": true} puts every file back and lets the genres be found afresh. Qobuz albums have no
    files: their genres are Soundsquatch's alone."""
    a, found = copies_of(int(req.get("id") or 0))
    if not a:
        return {"error": "no such album"}
    undo = bool(req.get("undo"))
    genres = [] if undo else [g for g in dict.fromkeys(re.sub(r"\s+", " ", str(x)).strip()[:40] for x in req.get("genres") or []) if g][:4]
    files = [f for _, urls in found for f in map(file_path, urls) if f and placed(f)[0] and os.path.isfile(f)]
    if not settings["features"]["write_files"]:
        files = []  # Soundsquatch's own, as a streamed album's are (any files changed before are put back by undo, below)
        if undo:
            with db() as c:
                files = [p for (p,) in c.execute("select path from tag_edits where field = 'genre'") if p in
                         {f for _, urls in found for f in map(file_path, urls) if f}]
    written, problems = 0, []
    for f in files:
        try:
            with db() as c:
                row = c.execute("select original from tag_edits where path = ? and field = 'genre'", (f,)).fetchone()
            if undo:
                if row is None:
                    continue
                file_genres(f, json.loads(row[0]))
                with db_lock, db() as c:
                    c.execute("delete from tag_edits where path = ? and field = 'genre'", (f,))
            else:
                if row is None:
                    was = file_genres(f)
                    with db_lock, db() as c:
                        c.execute("insert or ignore into tag_edits values (?,?,?,?)", (f, "genre", json.dumps(was), time.time()))
                file_genres(f, genres)
            written += 1
        except Exception as e:
            problems.append(f"{os.path.basename(f)}: {type(e).__name__}: {e}"[:160])
    set_album_genres(a, genres, None if undo else "edited")
    if written:
        rpc("", "rescan")  # Lyrion looks for changed files
    return {"ok": True, "genres": genres, "files": len(files), "written": written, "problems": problems[:5], "local": bool(files)}


def album_genres_info(album_id):
    """For the genre editor: the house's genres to choose from, the album's, and whether they were set by hand."""
    a = album_row(album_id)
    if not a:
        return {"error": "no such album"}
    with db() as c:
        row = c.execute("select source from album_genres where k = ?", (copies(a[2], a[1]),)).fetchone()
    return {"genres": a[8], "edited": bool(row and row[0] == "edited"), "choices": genre_choices()}


def genre_choices():
    """The house's list, then the genres added by hand (each offered for every album once it is on one)."""
    names = [n for n, _ in house_genres.GENRES]
    with db() as c:
        added = sorted({g for (gs,) in c.execute("select genres from album_genres where source = 'edited'") for g in json.loads(gs)} - set(names), key=str.lower)
    return names + added


WHO_PREVIEW = {}  # (name key, mbid) → a preview, kept for the choice that follows it


def artist_who(name, mbid=""):
    urgent[0] += 1  # someone is waiting on this: the background work stands aside at MusicBrainz
    try:
        return _artist_who(name, mbid)
    finally:
        urgent[0] -= 1


def _artist_who(name, mbid=""):
    """Who an artist name is: MusicBrainz's artists of that exact name, each in a line (what they are, where from, when,
    their genres), the house's current one marked; or, given one of them, a preview of what their page would say (the
    facts, the members, the records, Wikipedia's story) beside the service's biography, nothing saved."""
    name = (name or "").strip()[:200]
    if not name:
        return {"error": "no artist"}
    d = get_profile(name)[0] or {}
    now = (d.get("mb") or {}).get("mbid") or ""
    if not mbid:
        found = mb_get("artist", query=f'artist:"{name}"', limit=100).get("artists", [])
        exact = [a for a in found if (a.get("name") or "").lower() == name.lower()][:12]
        out = []
        for a in exact:
            life = a.get("life-span") or {}
            out.append({"mbid": a["id"], "type": a.get("type") or "", "what": a.get("disambiguation") or "",
                        "area": (a.get("begin-area") or {}).get("name") or (a.get("area") or {}).get("name") or a.get("country") or "",
                        "years": "–".join(x for x in ((life.get("begin") or "")[:4], (life.get("end") or "")[:4]) if x),
                        "genres": [t["name"] for t in sorted(a.get("tags") or [], key=lambda t: -t.get("count", 0))[:4]], "now": a["id"] == now})
        out.sort(key=lambda c: not c["now"])  # the current one first
        return {"name": name, "candidates": out, "locked": bool(d.get("lock")), "story": (d.get("lock") or {}).get("story", "")}
    if not re.match(r"^[0-9a-f-]{36}$", mbid):
        return {"error": "not an artist"}
    mb = mb_artist(mbid)
    try:
        wiki = part_wiki(mb)
    except Exception:
        wiki = {}
    try:
        rgs = part_rgs(mb) or []
    except Exception:
        rgs = []
    WHO_PREVIEW[(key(name), mbid)] = (mb, wiki, rgs)
    members = list(dict.fromkeys(r["name"] for r in mb.get("rels", []) if r.get("type") == "member of band" and r.get("dir") == "backward"))[:8]  # once each, however many spells
    return {"mbid": mbid, "area": mb.get("area", ""), "begin": mb.get("begin", ""), "end": mb.get("end", ""), "genres": mb.get("genres", []),
            "what": mb.get("disambiguation", ""), "members": members,
            "records": [f'{g["title"]} ({g["date"][:4]})' if g["date"] else g["title"] for g in sorted(rgs, key=lambda g: g["date"])][:10],
            "wiki": (wiki.get("extract") or "")[:900], "wiki_title": wiki.get("title") or "",
            "qobuz": ((d.get("qobuz") or {}).get("bio") or "")[:900]}


def artist_who_choose(req):
    urgent[0] += 1
    try:
        return _artist_who_choose(req)
    finally:
        urgent[0] -= 1


def _artist_who_choose(req):
    """The house's choice of who an artist is, kept: their page is made again from that MusicBrainz artist (the facts, the
    story, the records, the photographs) and stays so through every refresh, the story from Wikipedia or the service as
    chosen. Or, with reset, Soundsquatch chooses again."""
    name = (req.get("artist") or "").strip()[:200]
    have, fetched, complete = get_profile(name)
    if not name or not have:
        return {"error": "no such artist"}
    d = dict(have)
    if req.get("reset"):
        d.pop("lock", None)
    else:
        mbid = req.get("mbid") or ""
        if not re.match(r"^[0-9a-f-]{36}$", mbid):
            return {"error": "not an artist"}
        d["lock"] = {"mbid": mbid, "story": "wiki" if req.get("story") == "wiki" else "qobuz", "at": time.time()}
    for p in ("mb", "wiki", "rgs", "photos", "_tried", "_photos_at"):
        d.pop(p, None)
    d.pop("qobuz", None)  # the service's sheet again: the chosen artist's (lms_qobuz.whose), its story left out or put back
    pre = WHO_PREVIEW.pop((key(name), (d.get("lock") or {}).get("mbid")), None)
    if pre:
        d["mb"], d["wiki"], d["rgs"] = pre
    put_profile(name, d, False)
    build(name)  # what's still missing, now: the service's sheet, the photographs
    got = get_profile(name)[0] or d
    return {"ok": True, "locked": bool(got.get("lock"))}


def artist_tags_edit(req):
    """An artist's tags (MusicBrainz's) hidden on their page, or shown again; Soundsquatch's alone, as nothing in the files holds them."""
    k = key(req.get("artist") or "")
    if not k:
        return {"error": "no artist"}
    hidden = kv_get("hidden-tags", {})
    hidden[k] = sorted(set(req.get("hidden") or []))
    if not hidden[k]:
        del hidden[k]
    kv_set("hidden-tags", hidden)
    return {"ok": True, "hidden": hidden.get(k, [])}


def genres_file():
    """The genres as the Deepvalley Times' file has them (its Music Scene can read them from here)."""
    with lib_lock:
        albums = list(library["albums"])
    out = {old_key(a[2], a[1]): a[8] for a in albums if a[8]}
    names = [n for n, _ in house_genres.GENRES if any(n in v for v in out.values())]
    return {"genres": names, "albums": out}


def fold(artist, album):
    """Versions of one album as one: "Mogwai Young Team (Remastered)", "Young Team (Deluxe Edition)" and "Young Team - 2008
    Remaster" are all Young Team (the artist's name before the title, editions and remasters set aside)."""
    t = re.sub(r"^\s*" + re.escape(artist) + r"\s*[-:–]?\s+", "", album, flags=re.I) or album
    t = match.bare(t)  # "Young Team - 2008 Remaster", "Young Team (Deluxe Edition)"; "Orphans: Brawlers…" is the title's own (match.py)
    return copies(artist, t) if copies("", t).strip("|") else copies(artist, album)


def fold_keys(entries):
    """Each album's version group: its folded title, split by year only when plain (non-edition) albums of that title came
    out in different years (American Football's three American Footballs); editions then join the earliest of them."""
    groups = {}
    for e in entries:
        groups.setdefault(fold(e[2], e[1]), []).append(e)
    out = {}
    for k, es in groups.items():
        years = sorted({e[3] for e in es if e[3] and not match.is_edition(e[1])})
        for e in es:
            if len(years) < 2:
                out[e[0]] = k
            else:
                y = e[3] if e[3] in years and not match.is_edition(e[1]) else years[0]
                out[e[0]] = f"{k}|{y}"
    return out


def library_ready(wait=20):
    """Whether the shelves are in, waiting a little for them right after a start: an album asked for before then would be
    answered as unknown (or a record on the shelves as not on them), and a wall screen reloading after an update asks just then."""
    end = time.time() + wait
    while True:
        with lib_lock:
            if library["albums"]:
                return True
        if time.time() >= end:
            return False
        time.sleep(0.25)


JOINING = {}  # albums just added (a favourite): on the shelves at once, until Lyrion's scan brings the real one. key → album
FOLLOW = {"on": False, "until": 0}


def restamp():
    """The shelves' tag made again (what the app watches to read them again): the library and what is joining it."""
    with lib_lock:
        library["etag"] = hashlib.sha1(json.dumps([library["albums"], library["scan"], sorted(JOINING)]).encode()).hexdigest()[:16]


def joining(artist, album, year=0, cover=""):
    """An album just added: shown on the shelves now (the app opens it from its service until it's in), and the shelves
    read again the moment Lyrion has it."""
    if not album:
        return
    k = copies(artist or "", album)
    with lib_lock:
        there = any(copies(a[2], a[1]) == k for a in library["albums"])
    if not there:
        JOINING[k] = {"artist": artist or "", "album": album, "year": int(year or 0), "cover": cover or "", "at": time.time()}
        restamp()
    follow_shelves()


def joining_rows():
    """What is joining, as library rows: [-n, title, artist, year, cover url, rank, "", 0, [], "joining", [], when]."""
    return [[-(n + 1), j["album"], j["artist"], j["year"], j["cover"], -1, "", 0, [], "joining", [], int(j["at"])]
            for n, j in enumerate(sorted(JOINING.values(), key=lambda j: -j["at"]))]


def follow_shelves(rescan=False):
    """After anything that changes the shelves: Lyrion asked every few seconds, and the shelves read again as soon as it
    has the change (an album that's joining found, or a scan done), rather than at set times. rescan asks Lyrion to look
    at the online library first (an add made in a plugin's own menu)."""
    if rescan and not int(rpc("", "rescan", "?").get("_rescan") or 0):
        rpc("", "rescan", "onlinelibrary")
    FOLLOW["until"] = time.time() + 600
    if not FOLLOW["on"]:
        FOLLOW["on"] = True
        threading.Thread(target=_follow, name="follow", daemon=True).start()


def _follow():
    try:
        time.sleep(1)
        st = rpc("", "serverstatus", "0", "0")
        seen, quiet = (st.get("lastscan"), st.get("info total albums")), 0
        while time.time() < FOLLOW["until"]:
            time.sleep(2)
            st = rpc("", "serverstatus", "0", "0")
            now = (st.get("lastscan"), st.get("info total albums"))
            scanning = int(rpc("", "rescan", "?").get("_rescan") or 0)
            found = any(any(copies(x.get("artist") or "", x.get("album") or "") == k
                            for x in rpc("", "albums", "0", "20", "search:" + j["album"][:60], "tags:la").get("albums_loop") or [])
                        for k, j in list(JOINING.items()))
            if now != seen or found:
                seen = now
                load_library(force=True)
            for k in [k for k, j in JOINING.items() if time.time() - j["at"] > 900]:  # never came: not shown for ever
                JOINING.pop(k, None)
                restamp()
            quiet = 0 if scanning or JOINING else quiet + 1
            if quiet >= 3:
                break
    except Exception as e:
        note_error(f"follow: {type(e).__name__}: {e}"[:200])
    finally:
        FOLLOW["on"] = False


def first_dates(artist, copies_of, added, first_added):
    """When each copy of one album first joined the shelves: {id: date}. copies_of: [(id, title, quality, source)].
    The earliest date ever seen is kept by name and source (a service's re-import moves Lyrion's dates on). Two copies of
    one name from one source (a FLAC bought beside the old MP3) aren't one: the copy Lyrion has had longest keeps the
    name's date, each later one keeps its own (the new Tortoise took the MP3's 2019). Every copy is kept by its quality
    as well, so the new one keeps its date when the old one is removed and it's alone under the name again."""
    out, seen = {}, set()
    for i, title, quality, source in sorted(copies_of, key=lambda c: added.get(str(c[0]), 0) or float("inf")):
        k = copies(artist, title) + "|" + source
        qk = k + "|" + (quality or "")
        if k not in seen:  # the copy Lyrion has had longest: the name's date passes to it, the first time it's seen
            inherit = first_added(k, 0)
            if inherit and first_added(qk, 0) in (0, None):
                first_added(qk, inherit)
        out[i] = first_added(qk, added.get(str(i), 0))  # each copy by its quality too: alone again once the old copy is
        seen.add(k)                                     # removed, the FLAC keeps its own date (Tortoise, 2026-12-14)
    return out


def name_overlays(albums, artists):
    """The house's spelling for an artist whose streamed albums carry another, shown in Soundsquatch only (kv
    name-overlays: {the service's spelling: the house's}): the service's own names can't be changed in its files, as the
    house's own files' are (Needs fixing). Only spellings of one name (case, punctuation, a symbol), so the album's key,
    and all the house keeps under it, stays as it was."""
    ov, yov = kv_get("name-overlays", {}) or {}, kv_get("year-overlays", {}) or {}
    for a in albums:
        if a[2] in ov:
            a[2] = ov[a[2]]
        y = yov and len(a) > 9 and yov.get(copies(a[2], a[1]) + "|" + str(a[9]))  # a streamed copy's year, as the house has it (a reissue's own year on the service)
        if y:
            a[3] = y
    for k, x in artists.items():
        if x.get("name") in ov:
            x["name"] = ov[x["name"]]


# Lyrion's own added dates, when Soundsquatch can read them: its API gives each song's library date, which Clear and Rescan
# resets (the house's older songs all "added" the day of its March 2026 rebuild, in folder order: Recently added's tail
# came out reverse-alphabetical, mikes, 2026-12-21). persist.db keeps the date a song first came, by its address
# (urlmd5), and New Music sorts by it. Read from a copy (the file, its -wal and -shm), never Lyrion's own; where it isn't
# to be found (most Docker installs: one read-only line in compose.yaml mounts it), nothing changes.
LYRION_PREFS = ("/lyrion-prefs", "/var/lib/squeezeboxserver/prefs", "/config/prefs", os.path.expanduser("~/Library/Application Support/Squeezebox"))


def persist_added():
    """{urlmd5: when the song first came to Lyrion} from its persist.db, or {} where there's none to read."""
    src = next((os.path.join(d, "persist.db") for d in LYRION_PREFS if os.access(os.path.join(d, "persist.db"), os.R_OK)), None)
    if not src:
        return {}
    tmp = tempfile.mkdtemp(prefix="sq-persist-")
    try:
        for ext in ("", "-wal", "-shm"):
            if os.path.exists(src + ext):
                shutil.copyfile(src + ext, os.path.join(tmp, "persist.db" + ext))
        c = sqlite3.connect(os.path.join(tmp, "persist.db"))
        got = {m: int(a) for m, a in c.execute("select urlmd5, added from tracks_persistent where added > 0 and urlmd5 is not null")}
        c.close()
        return got
    except Exception as e:
        note_error(f"persist.db: {type(e).__name__}: {e}"[:200])
        return {}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def album_firsts(tracks, perm):
    """Each local album's oldest persistent added date (as New Music has it), by album id, from its songs' addresses."""
    out = {}
    for t in tracks:
        u = t.get("url") or ""
        if not u.startswith("file:"):
            continue
        a = perm.get(hashlib.md5(u.encode("utf-8")).hexdigest())
        k = str(t.get("album_id"))
        if a and (k not in out or a < out[k]):
            out[k] = a
    return out


TRACK_RATINGS, TRACK_BY_URL = {}, {}  # library song id → its rating (0-100); its address → id (load_library; rate_track keeps it current)


def load_library(force=False):
    """The shelves, as the Music page has them: one album a title (its best copy), newest first, with the house's genres."""
    if backend_ma.ON:
        return load_library_ma(force)
    status = rpc("", "serverstatus", "0", "0")
    scan = (status.get("lastscan"), status.get("info total albums"))
    if not force and scan == library["scan"] and library["albums"]:
        return
    total = int(status.get("info total albums") or 0)
    found = sorted(rpc("", "albums", "0", str(total + 50), "tags:lajySW", timeout=120).get("albums_loop", []), key=lambda a: -int(a["id"]))
    tracks, step = [], 25000  # a page at a time: a large library in one answer is more than Lyrion likes to build
    while True:
        got = rpc("", "titles", str(len(tracks)), str(step), "tags:eoIrTuDRASk", timeout=180).get("titles_loop", [])  # A, S: every contributor by role
        tracks += got
        if len(got) < step:
            break
    by_album, streamed, added, captured, rates = {}, {}, {}, set(), {}  # streamed: album → the service it streams from
    for t in tracks:  # Ratings Light's track ratings (0-100), for each album's stars: the rated tracks' average, to the half star
        if int(t.get("rating") or 0) > 0:
            rates.setdefault(str(t.get("album_id")), []).append(int(t["rating"]))
    rated = {int(k): round(sum(v) / len(v) / 10) / 2 for k, v in rates.items() if k.isdigit()}
    # each library song's rating (Ratings Light) and, by its address, its id: History's plays rated on their rows (the
    # songs' titles and artists asked for here too, a 25,000-song page grew past what Lyrion would send: 2026-12-21)
    ratings, by_url = {}, {}
    for t in tracks:
        if (t.get("url") or "").startswith("file:"):
            ratings[int(t["id"])] = int(t.get("rating") or 0)
            by_url[t["url"]] = int(t["id"])
    TRACK_RATINGS.clear()
    TRACK_RATINGS.update(ratings)
    TRACK_BY_URL.clear()
    TRACK_BY_URL.update(by_url)
    for t in tracks:  # the turntable's own recordings, by their comment (a capture made by any Soundsquatch): versions of their own
        if is_capture(t.get("comment")):
            captured.add(str(t.get("album_id")))
        added[str(t.get("album_id"))] = max(added.get(str(t.get("album_id")), 0), int(float(t.get("addedTime") or 0)))  # when it joined the shelves
        by_album.setdefault(str(t.get("album_id")), Counter())[quality(t)] += 1
        if not (t.get("url") or "").startswith("file:"):
            streamed[str(t.get("album_id"))] = (streaming.by_url(t.get("url")) or streaming.ALL[0]).key
    perm = persist_added()
    firsts_perm = album_firsts(tracks, perm) if perm else {}
    added.update(firsts_perm)  # a local album: when it first came to Lyrion, its oldest song's (New Music's date)
    library["persist"] = len(firsts_perm)
    best, versions, rows = {}, {}, []
    for rank, a in enumerate(found):
        q = by_album.get(str(a["id"]))
        qkey, words = q.most_common(1)[0][0] if q else ((0, 0, 0), "")
        rows.append((rank, qkey, [int(a["id"]), a.get("album") or "", a.get("artist") or "", int(a.get("year") or 0), a.get("artwork_track_id") or "", rank, words, int(a.get("artist_id") or 0)]))
    keys = fold_keys([r[2] for r in rows])
    for rank, qkey, entry in rows:
        k = keys[entry[0]]  # every version of it under one name: the best copy shows, the others are its versions
        versions.setdefault(k, []).append((qkey, entry))
        ours = str(entry[0]) in captured
        # the house's own record first when the house says so; otherwise its recording never displaces the master on a tie
        qkey = (ours, qkey) if settings["features"].get("prefer_captured") else (qkey, not ours)
        if k not in best or qkey > best[k][0]:
            if k in best:
                entry[5] = min(rank, best[k][1][5])
            best[k] = (qkey, entry)
        else:
            best[k][1][5] = min(rank, best[k][1][5])
    albums = sorted((e for _, e in best.values()), key=lambda e: e[5])
    with db() as c:
        genres = {k: json.loads(g) for k, g in c.execute("select k, genres from album_genres")}
    # when each album (each version: by its name and where it plays from) first joined the shelves, as Soundsquatch saw it:
    # Lyrion's own date goes forward whenever it imports a service's albums again (600 Qobuz albums "added" on 2026-12-03),
    # so the earliest date ever seen is kept, and Recently added keeps its order
    firsts, fresh = kv_get("first_added", {}) or {}, []
    def first_added(k, ts):
        had = firsts.get(k)
        if ts and (not had or ts < had):
            firsts[k] = ts
            fresh.append(k)
        return firsts.get(k, ts)
    for e in albums:
        e.append(genres.get(copies(e[2], e[1]), []))
        src = lambda i: "vinyl" if str(i) in captured else streamed[str(i)] if str(i) in streamed else "local"
        e.append(src(e[0]))  # [9] where it plays from: the shelves, Qobuz, or the turntable's own recording
        k = keys[e[0]]  # [10] its other versions: [id, title, quality, year, art, source], best first
        others = [v for _, v in sorted(versions.get(k, []), key=lambda x: x[0], reverse=True) if v[0] != e[0]]
        dates = first_dates(e[2], [(e[0], e[1], e[6], e[9])] + [(v[0], v[1], v[6], src(v[0])) for v in others], added, first_added)
        e.append([[v[0], v[1], v[6], v[3], v[4], src(v[0]), dates[v[0]]] for v in others])
        own = dates[e[0]]
        e.append(max([own] + [v[6] for v in e[10]]))  # [11] when it (or a version of it) first joined the shelves
    if fresh:
        kv_set("first_added", firsts)
    artists = {}
    for e in albums:
        if key(e[2]) in NOT_ARTISTS:
            continue
        a = artists.setdefault(key(e[2]), {"name": e[2], "id": e[7], "albums": 0, "rank": e[5]})
        a["albums"] += 1
    joint, appears = album_people(albums, tracks)
    for aid, names in joint.items():  # an album shared ("A & B", or both credited): each of them has it
        e = next((x for x in albums if x[0] == aid), None)
        for n in names:
            if key(n) in NOT_ARTISTS:
                continue
            a = artists.setdefault(key(n), {"name": n, "id": 0, "albums": 0, "rank": e[5] if e else 99999})
            a["albums"] += 1
    have = {copies(e[2], e[1]) for e in albums}
    for k in [k for k in JOINING if k in have]:  # in now: the real one replaces it
        JOINING.pop(k, None)
    # each album's release type as the house tagged it (Lyrion's RELEASETYPE; untagged is an album): the discography's kinds
    rtype = {int(a["id"]): release_kind(a.get("release_type")) for a in found if release_kind(a.get("release_type"))}
    types = {e[0]: rtype[e[0]] for e in albums if e[0] in rtype}
    with lib_lock:
        name_overlays(albums, artists)
        library.update(albums=albums, artists=artists, scan=scan, genres=genres, rated=rated, joint=joint, appears=appears, types=types)
        if edit_queue.empty() and edit_state["pending"] and scan != edit_state.get("scan"):
            edit_state["pending"].clear()  # Lyrion has looked since: its new albums (and ids) say what's left to fix
    restamp()
    note_shelves(albums)
    crawl_state["total"] = len(artists)


RELEASE_KINDS = {"ALBUM": "album", "EP": "ep", "SINGLE": "ep", "BESTOF": "comp", "COMPILATION": "comp", "LIVE": "live"}


def release_kind(t):
    """A release type as the house tagged it (Lyrion's RELEASETYPE), as the discography files it: the kinds it knows
    ("ALBUM", "EP", "LIVE"…) as theirs, any other ("BOOTLEG", "BOXSET", "SOUNDTRACK") as its own, "t:BOOTLEG", so the
    artist page gives it a heading of its own as Material does; untagged is ""."""
    t = re.sub(r"[^A-Z0-9_]+", "_", str(t or "").strip().upper()).strip("_")
    return RELEASE_KINDS.get(t) or ("t:" + t if t else "")


def fold_ma(albums):
    """Music Assistant's library with one album a title, as Lyrion's shelves are: where it keeps two of one album (a copy it
    didn't match to the other, a remaster beside the original: Animals, Ummagumma), the best copy shows and the others are
    its versions ([10]). Best: the higher resolution, then one with a cover, then the one added first; the house's own
    capture never displaces the master unless the house prefers its records."""
    keys = fold_keys(albums)
    groups = {}
    for e in albums:
        groups.setdefault(keys[e[0]], []).append(e)
    def score(e):
        m = re.match(r"(\d+)/([\d.]+)", e[6] or "")
        q = (int(m.group(1)), float(m.group(2))) if m else (0, 0.0)
        ours = e[9] == "vinyl"
        return ((ours, q) if settings["features"].get("prefer_captured") else (q, not ours)), bool(e[4]), -e[5]
    out = []
    for es in groups.values():
        es = sorted(es, key=score, reverse=True)
        best = es[0]
        best[5] = min(e[5] for e in es)
        best[10] = [[v[0], v[1], v[6], v[3], v[4], v[9], v[11] if len(v) > 11 else 0] for v in es[1:]]
        out.append(best)
    return sorted(out, key=lambda e: e[5])


def load_library_ma(force=False):
    """The shelves from Music Assistant's library (its rows already in the shelves' shape), with the house's genres."""
    if not force and library["albums"] and time.time() - library.get("ma_at", 0) < 600:
        return
    backend_ma.IS_CAPTURE = is_capture
    if not backend_ma.CAPTURES:  # what was asked before a restart: only albums new since are asked
        backend_ma.CAPTURES.update(kv_get("ma-captures", {}) or {})
    asked = len(backend_ma.CAPTURES)
    albums = backend_ma.library_rows()
    if len(backend_ma.CAPTURES) != asked:
        kv_set("ma-captures", backend_ma.CAPTURES)
    with db() as c:
        genres = {k: json.loads(g) for k, g in c.execute("select k, genres from album_genres")}
    albums = fold_ma(albums)
    for e in albums:
        e[8] = genres.get(copies(e[2], e[1]), [])
    artists = {}
    for e in albums:
        if key(e[2]) in NOT_ARTISTS or not e[2]:
            continue
        a = artists.setdefault(key(e[2]), {"name": e[2], "id": e[7], "albums": 0, "rank": e[5]})
        a["albums"] += 1
    with lib_lock:
        name_overlays(albums, artists)
        library.update(albums=albums, artists=artists, scan=("ma", len(albums)), genres=genres, rated={}, ma_at=time.time())
    restamp()
    gone_at = time.time() - GONE_AFTER - 1  # Music Assistant says so itself: listed at once
    with db_lock, db() as c:  # its dead albums on the Gone list (a dropped one stays dropped)
        c.executemany("insert into shelf_seen (k, artist, title, year, art, source, last, gone) values (?,?,?,?,?,?,?,?) on conflict(k) do update set art=excluded.art",
                      [(copies(d["artist"], d["title"]), d["artist"], d["title"], d["year"], d["art"], d["source"], gone_at, gone_at) for d in backend_ma.DEAD])
    crawl_state["total"] = len(artists)
# ───────────────────────── albums that leave on their own (a streaming service dropped them) ─────────────────────────
GONE_AFTER = int(os.environ.get("SOUNDSQUATCH_GONE_AFTER", 6 * 3600))  # off the shelves this long (past a scan's comings and goings) before it counts as gone


def note_shelves(albums):
    """Each streamed album on the shelves noted (its names kept, for when it's gone); one that was here, isn't now in any
    copy, wasn't taken off from here and has stayed away a while is gone: the service dropped it (Qobuz takes a release it
    no longer streams out of your favourites, and Lyrion's next look deletes it)."""
    now = time.time()
    here = {}
    for a in albums:
        here[copies(a[2], a[1])] = a
        for v in a[10] if len(a) > 10 and a[10] else []:
            here.setdefault(copies(a[2], v[1]), a)  # its other pressings count as it
    with db() as c:
        removed = {copies(r[1] or "", r[0] or "") for r in c.execute("select album, artist from removals")}
        seen = {r[0]: r for r in c.execute("select k, gone from shelf_seen")}
    rows = [(k, a[2], a[1], int(a[3] or 0), str(a[4] or ""), a[9], now) for k, a in here.items() if a[9] not in ("local", "vinyl", "joining")]
    with db_lock, db() as c:
        c.executemany("insert into shelf_seen (k, artist, title, year, art, source, last, gone) values (?,?,?,?,?,?,?,0) "
                      "on conflict(k) do update set artist=excluded.artist, title=excluded.title, year=excluded.year, art=excluded.art, "
                      "source=excluded.source, last=excluded.last, gone=0", rows)
        for k in set(seen) - set(here):
            if k in removed:
                c.execute("delete from shelf_seen where k = ?", (k,))  # taken off from here: not missing
            elif not seen[k][1]:
                c.execute("update shelf_seen set gone = ? where k = ?", (now, k))


def missing_albums():
    """Albums the service dropped: [{k, artist, title, year, art, source, gone}], newest loss first."""
    with db() as c:
        rows = c.execute("select k, artist, title, year, art, source, gone from shelf_seen where gone > 0 and gone < ? and not dismissed order by gone desc",
                         (time.time() - GONE_AFTER,)).fetchall()
    with lib_lock:
        here = {copies(a[2], a[1]) for a in library["albums"]}
    return [dict(zip(("k", "artist", "title", "year", "art", "source", "gone"), r)) for r in rows if r[0] not in here]




def repair_options(req):
    """For a gone album: the same record as the service has it now (another edition: a remaster, a reissue), best first."""
    k = req.get("k") or ""
    with db() as c:
        row = c.execute("select artist, title, year from shelf_seen where k = ?", (k,)).fetchone()
    if not row or not svc():
        return {"options": []}
    artist, title, year = row
    bare = match.bare(title)
    want, term = lms_qobuz.plain(bare), f"{artist} {bare}".strip()[:120]
    player = req.get("player") if lms_qobuz.PLAYER.match(req.get("player") or "") else PLAYER
    out = []
    for i, (a, t, cover) in enumerate(svc().search(term, player)):
        if lms_qobuz.plain(match.bare(t)) == want and lms_qobuz.same_name(a, artist):
            out.append({"i": i, "artist": a, "album": t, "cover": cover, "term": term})
    return {"artist": artist, "title": title, "year": year, "service": svc().label, "options": out[:4]}


def repair_do(req):
    """A gone album put right (the edition chosen added to the library: it joins the shelves at once), or let go."""
    k = req.get("k") or ""
    with db() as c:
        row = c.execute("select artist, title from shelf_seen where k = ?", (k,)).fetchone()
    if not row:
        return {"error": "not a missing album"}
    dead = next((d["id"] for d in backend_ma.DEAD if copies(d["artist"], d["title"]) == k), None) if backend_ma.ON else None
    if req.get("dismiss"):
        with db_lock, db() as c:
            c.execute("update shelf_seen set dismissed = 1 where k = ?", (k,))
        if dead:  # Music Assistant: the dead album out of its library too
            backend_ma.drop_dead(dead)
        return {"ok": True}
    out = qobuz({"action": "keep", "term": req.get("term") or "", "index": req.get("i"), "player": req.get("player") or PLAYER, "cover": req.get("cover") or ""})
    if out.get("result") in ("added", "already"):
        with db_lock, db() as c:
            c.execute("delete from shelf_seen where k = ?", (k,))
        if dead:  # Music Assistant: the new edition in, the dead one out
            backend_ma.drop_dead(dead)
    return out

CREDITED_ROLES = ("albumartist", "artist", "trackartist", "band")  # who plays it (composers and conductors are the credits')


def album_people(albums, tracks):
    """Every artist on each album, exactly as Lyrion credits them (Slim/Menu/BrowseLibrary/Releases.pm, what Material
    shows on an artist's page): an album is its album artists' own; with no album artist tagged, it is the own of
    every artist credited as its songs' artist; anyone credited only as a track artist or the band appears on it.
    Nothing guessed: no share of its songs, no names taken apart (an artist credited only within "A & B" is not on
    it, as in Lyrion). Returns ({album id: [the others it is by]}, {artist key: [album ids they appear on]}), the
    album's own artist (the shelves') left out of both."""
    names = {}
    try:
        for c in rpc("", "artists", "0", "100000", timeout=60).get("artists_loop") or []:
            names[str(c["id"])] = c.get("artist") or ""
    except Exception:
        return {}, {}
    of = {}  # Lyrion album id → {role: contributor ids}: album artists, artists (its songs'), track artists, bands
    for t in tracks:
        roles = of.setdefault(str(t.get("album_id")), {"albumartist": set(), "artist": set(), "trackartist": set(), "band": set()})
        for role, ids in roles.items():
            ids.update(i for i in str(t.get(role + "_ids") or "").split(",") if i)
    bare = lambda n: match.squash(match.fold(n))  # "June Of '44" and "June Of 44" are one band
    joint, appears = {}, {}
    for e in albums:
        main = bare(e[2])
        roles = {"albumartist": set(), "artist": set(), "trackartist": set(), "band": set()}
        for i in [str(e[0])] + [str(v[0]) for v in (e[10] if len(e) > 10 and e[10] else [])]:
            for role, ids in of.get(i, {}).items():
                roles[role] |= ids
        own = roles["albumartist"] or roles["artist"]  # its album artists; with none, its songs' artists (Lyrion's main releases)
        others = (roles["artist"] | roles["trackartist"] | roles["band"]) - own  # Lyrion's Appearances (and Band)
        ok = lambda i: names.get(i) and bare(names[i]) != main and key(names[i]) not in NOT_ARTISTS
        by = sorted({names[i] for i in own if ok(i)})
        if by:
            joint[e[0]] = by
        for i in others:
            if ok(i) and names[i] not in by:
                appears.setdefault(key(names[i]), []).append(e[0])
    return joint, appears


def library_payload():
    """The library for the app, with each artist's picture and kind from their profile when there is one: gzipped, with its
    ETag, made again only when the library or a profile has changed (and at most every half minute for profiles alone)."""
    stamp = (library["etag"], payload["version"])
    if payload["body"] and payload["built"] == stamp:
        return payload["body"], payload["etag"]
    if payload["body"] and payload["built"][0] == library["etag"] and time.time() - payload.get("at", 0) < 30:
        return payload["body"], payload["etag"]
    with lib_lock:
        albums, artists = library["albums"], dict(library["artists"])
    out = []
    for k, a in sorted(artists.items(), key=lambda x: re.sub(r"^the ", "", x[0])):
        d = profiles.get(k, ({},))[0] or {}
        out.append([a["name"], a["id"], a["albums"], pick_photo(d, "thumb") if d else "", (d.get("mb") or {}).get("type") or ""])
    # when each album first came out, where MusicBrainz says earlier than its own year (a 2011 remaster of a 1975 record
    # is 1975): the Artist sort's shelves file it there. From the artist profiles already held; none fetched for it
    firsts = {}
    for a in albums:
        try:
            g, _ = rg_of(a, tags=False)  # a date wants no tags
        except Exception:
            g = None
        y = int(g["date"][:4]) if g and str(g.get("date") or "")[:4].isdigit() else 0
        if y and (not a[3] or y < int(a[3])):
            firsts[a[0]] = y
    body = json.dumps({"albums": joining_rows() + albums, "firsts": firsts, "rated": library.get("rated") or {}, "joint": library.get("joint") or {}, "appears": library.get("appears") or {}, "types": library.get("types") or {}, "artists": out}, ensure_ascii=False, separators=(",", ":")).encode()
    # the record shelf (Discogs) apart: a third of it, wanted by the Vinyl page and the records' chips, and its own tag, so
    # a new scan doesn't send the records again nor a new record the shelves
    phys = json.dumps({"physical": physical_records(albums)}, ensure_ascii=False, separators=(",", ":")).encode()
    payload.update(body=gzip.compress(body, 6), built=stamp, at=time.time(), etag='"' + hashlib.sha1(body).hexdigest()[:16] + '"',
                   phys=gzip.compress(phys, 6), phys_etag='"' + hashlib.sha1(phys).hexdigest()[:16] + '"')
    return payload["body"], payload["etag"]


# ───────────────────────── the profile ─────────────────────────
MB_WHY = {"regenre": "genres looked at again", "refresh_rgs_loop": "release dates refreshed", "live_years": "live albums' years", "crawler": "artist profiles", "credits_loop": "album credits", "lifedates_loop": "life dates", "genres_loop": "genres",
          "vet_kept_similar": "vetting kindred spirits", "trail": "a person's trail", "label_page_of": "label pages", "mb_search": "search",
          "person": "person pages", "build": "artist pages opened", "credits_for": "album credits", "connections": "connections"}


def mb_why():
    """What a MusicBrainz request is for: the outermost known caller on this thread (a background pass, or the page
    someone opened), so the counts say where the asking comes from."""
    f, found, page = sys._getframe(2), None, False
    while f:
        name = f.f_code.co_name
        if name in MB_WHY:
            found = MB_WHY[name]
        page = page or name in ("do_GET", "do_POST")
        f = f.f_back
    t = threading.current_thread().name
    if found == "album credits" and page:
        found = "album credits (page opened)"
    return found or ("pages opened" if page or t == "urgent" else t)


def mb_count(why, kind, outcome, ms):
    try:
        with db_lock, db() as c:
            c.execute("insert into mb_stats values (?,?,?,?,1,?) on conflict(day, why, kind, outcome) do update set n = n + 1, ms = ms + excluded.ms",
                      (time.strftime("%Y-%m-%d", time.gmtime()), why, kind, outcome, int(ms)))
    except Exception:
        pass


def mb_stats(days=30):
    """MusicBrainz requests per day (UTC) for the last days: totals, by what asked, by what was asked, how they went."""
    since = time.strftime("%Y-%m-%d", time.gmtime(time.time() - days * 86400))
    with db() as c:
        rows = c.execute("select day, why, kind, outcome, n, ms from mb_stats where day >= ? order by day", (since,)).fetchall()
    out = {}
    for day, why, kind, outcome, n, ms in rows:
        d = out.setdefault(day, {"day": day, "sent": 0, "ok": 0, "refused": 0, "failed": 0, "rested": 0, "ms": 0, "why": Counter(), "kind": Counter()})
        d[outcome] = d.get(outcome, 0) + n
        if outcome != "rested":
            d["sent"] += n
            d["ms"] += ms
            d["why"][why] += n
            d["kind"][kind] += n
    return [dict(d, why=dict(d["why"].most_common()), kind=dict(d["kind"].most_common())) for d in out.values()]


def mb_summary(days=7):
    """The last days' MusicBrainz use in a few lines, for Diagnostics and for a letter."""
    st = [d for d in mb_stats(days)]
    if not st:
        return ["MusicBrainz: no requests counted yet"]
    sent = sum(d["sent"] for d in st)
    why, kind = Counter(), Counter()
    for d in st:
        why.update(d["why"])
        kind.update(d["kind"])
    busiest = max(st, key=lambda d: d["sent"])
    return [f"MusicBrainz, last {len(st)} days counted (UTC): {sent:,} requests, {sent // len(st):,} a day on average, busiest {busiest['day']} with {busiest['sent']:,}; "
            f"turned away {sum(d['refused'] for d in st):,}, failed {sum(d['failed'] for d in st):,}, held back while resting {sum(d['rested'] for d in st):,}",
            "  for: " + ", ".join(f"{w} {n:,}" for w, n in why.most_common()),
            "  asked: " + ", ".join(f"{k} {n:,}" for k, n in kind.most_common())]


# MetaBrainz (Nicolás, 2026-11-30): their API is overloaded and answers many with a global 503; not a block on us.
# Asked to keep at it: a background pass asks again every few seconds until it is answered; a page someone has
# opened asks a few times, then says MusicBrainz isn't answering rather than keep them waiting. One a second, always.
MB_BACKGROUND = ("crawler", "credits", "vetting", "autoplay_fetcher", "regenre")
MB_PAGE_TRIES = 4

# The features that lean on MusicBrainz anew (label pages, a person's bands and trail, people and labels in search,
# members and story names to person pages, choosing who an artist is, the one-time vetting of kept profiles): held
# back from releases 0.16-0.19 while MusicBrainz turned many asks away; on since 0.20 (MetaBrainz: those refusals are
# its global limit, not Soundsquatch). SOUNDSQUATCH_MB_EXTRAS=0 turns them off.
MB_EXTRAS = os.environ.get("SOUNDSQUATCH_MB_EXTRAS", "1") != "0"


def mb_get(path, **query):
    """MusicBrainz, a request a second across every thread (lms_qobuz.py's own calls come through here too). It answers
    503 when busy: a background pass asks again every few seconds until answered, a page a few times. The crawler
    stands aside while someone is waiting on an artist. Every request is counted (mb_stats)."""
    url = lms_qobuz.MB + path + "?" + urllib.parse.urlencode(dict(query, fmt="json"))
    why, kind = mb_why(), path.split("/")[0] + ("" if "/" in path else " search" if "query" in query else " browse")
    background = threading.current_thread().name in MB_BACKGROUND
    while background and urgent[0]:
        time.sleep(0.2)
    tries = 0
    while True:
        tries += 1
        with mb_lock:
            t0 = time.time()
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=lms_qobuz.MB_AGENT), timeout=20) as r:
                    got = json.load(r)
                mb_count(why, kind, "ok", (time.time() - t0) * 1000)
                return got
            except urllib.error.HTTPError as e:
                mb_count(why, kind, "refused" if e.code == 503 else "failed", (time.time() - t0) * 1000)
                if e.code != 503 or (not background and tries >= MB_PAGE_TRIES):
                    raise
            except (urllib.error.URLError, OSError, ValueError):  # no answer at all (a timeout, the network): counted too
                mb_count(why, kind, "failed", (time.time() - t0) * 1000)
                raise
            finally:
                time.sleep(1.05)
        time.sleep(3 + random.random() * 2)  # busy: again in a few seconds
        while background and urgent[0]:  # someone waiting on a page goes first
            time.sleep(0.2)


lms_qobuz.mb_get = mb_get


def spoken_play(req):
    """An episode or audiobook played in the room (Music Assistant only)."""
    player, uri = req.get("player") or PLAYER, str(req.get("uri") or "")
    if not backend_ma.ON or not uri or not lms_qobuz.PLAYER.match(player):
        return {"error": "nothing to play"}
    backend_ma.spoken_play(player, uri)
    return {"ok": True}


def spoken_mark(req):
    """An episode or audiobook marked as heard, or not yet."""
    if not backend_ma.ON or not req.get("uri"):
        return {"error": "nothing to mark"}
    backend_ma.spoken_mark(str(req["uri"]), bool(req.get("played")))
    return {"ok": True}


def shelved_titles(name):
    """The titles of the artist's albums in the library, as lms_qobuz.shelved gives them (both ways, to meet MusicBrainz's
    kept titles), from the library already read: Lyrion isn't asked, and with Music Assistant there's no Lyrion to ask
    (MusicBrainz's part failed for every artist: "connection refused")."""
    k, titles = key(name), set()
    with lib_lock:
        albums = list(library["albums"])
    for a in albums:
        if key(a[2]) == k:
            titles |= lms_qobuz.sides(a[1]) | lms_qobuz.old_sides(a[1])
    return titles


lms_qobuz.shelved = shelved_titles


def chosen_titles(name):
    """The records of the MusicBrainz artist the house chose for the name (Who this is), as kept from the lookup: so the
    service's artist of that name follows the choice too (lms_qobuz.whose)."""
    mbid = ((get_profile(name)[0] or {}).get("lock") or {}).get("mbid")
    if not mbid:
        return set()
    return next((t for i, _, t in lms_qobuz.mb_releases(name, kept_only=True) or [] if i == mbid), set())


lms_qobuz.chosen = chosen_titles
backend_ma.whose = lms_qobuz.whose


def get_json(url, timeout=15):
    with urllib.request.urlopen(urllib.request.Request(url, headers=dict(AGENT, Accept="application/json")), timeout=timeout) as r:
        return json.load(r)


def part_qobuz(name):
    """The artist's sheet on the streaming service (kept as the profile's "qobuz" part, whichever service it is)."""
    if not svc():
        return {}  # no service: the profile goes on without it
    sheet = svc().sheet(name, PLAYER)
    if sheet.get("error"):
        return None
    sheet.pop("heard", None)  # live, from the log, when the app asks
    sheet["service"] = svc().key
    sheet["photo"] = sheet.get("photo", "").replace("/covers/medium/", "/covers/large/")
    return sheet


def part_mb(name, qobuz=None, lock=None):
    """MusicBrainz's entry for the artist: the one the house chose for the name (Who this is), else the one of that name
    whose releases best match the shelves, then Qobuz's albums (as lms_qobuz.py chooses), with where they are from, their
    years, their genres and the people and groups they are tied to. Namesakes none of whose releases match: none of them
    (better no story than someone else's)."""
    if (lock or {}).get("mbid"):
        return mb_artist(lock["mbid"])
    candidates = lms_qobuz.mb_releases(name)
    if not candidates:
        return {}
    own = lms_qobuz.shelved(name)
    theirs = set().union(*[lms_qobuz.sides(r["album"]) | lms_qobuz.old_sides(r["album"]) for r in (qobuz or {}).get("releases", [])]) if qobuz else set()  # both ways: kept titles (lms_qobuz.theirs)
    score = lambda c: (len(c[2] & own), len(c[2] & theirs))
    best = max(candidates, key=score)
    if len(candidates) > 1 and sum(score(best)) == 0:
        return {}
    return mb_artist(best[0])


def mb_artist(mbid):
    """One MusicBrainz artist, by id, as a profile keeps it."""
    a = mb_get(f"artist/{mbid}", inc="artist-rels+url-rels+genres")
    rels, links = [], {}
    for r in a.get("relations", []):
        if r.get("target-type") == "artist" and r.get("artist"):
            rels.append({"type": r.get("type"), "dir": r.get("direction"), "name": r["artist"].get("name"), "mbid": r["artist"].get("id"),
                         "begin": (r.get("begin") or "")[:4], "end": (r.get("end") or "")[:4], "ended": bool(r.get("ended")),
                         "attrs": [x for x in r.get("attributes", []) if x not in ("original",)][:3], "original": "original" in (r.get("attributes") or [])})
        elif r.get("target-type") == "url":
            links.setdefault(r.get("type"), (r.get("url") or {}).get("resource"))
    life = a.get("life-span") or {}
    area = (a.get("begin-area") or {}).get("name") or (a.get("area") or {}).get("name") or ""
    country = (a.get("area") or {}).get("name") or ""
    genres = [g["name"] for g in sorted(a.get("genres", []), key=lambda g: -g.get("count", 0))[:6]]
    return {"mbid": a.get("id"), "type": a.get("type") or "", "area": area, "country": country if country != area else "",
            "begin": (life.get("begin") or "")[:4], "end": (life.get("end") or "")[:4], "ended": bool(life.get("ended")),
            "disambiguation": a.get("disambiguation") or "", "genres": genres, "rels": rels[:60],
            "wikidata": links.get("wikidata") or "", "homepage": links.get("official homepage") or "", "bandcamp": links.get("bandcamp") or ""}


def part_wiki(mb):
    """Wikipedia's summary and portrait, from MusicBrainz's link to Wikidata."""
    q = (mb or {}).get("wikidata", "").rstrip("/").split("/")[-1]
    if not q.startswith("Q"):
        return {}
    ent = get_json(f"https://www.wikidata.org/w/api.php?action=wbgetentities&ids={q}&props=sitelinks&sitefilter=enwiki&format=json")
    title = (((ent.get("entities") or {}).get(q) or {}).get("sitelinks") or {}).get("enwiki", {}).get("title")
    if not title:
        return {}
    s = get_json("https://en.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(title.replace(" ", "_"), safe=""))
    img = (s.get("originalimage") or {})
    return {"title": title, "extract": s.get("extract") or "", "image": img.get("source") or "", "w": img.get("width") or 0, "h": img.get("height") or 0,
            "thumb": (s.get("thumbnail") or {}).get("source") or "", "url": ((s.get("content_urls") or {}).get("desktop") or {}).get("page") or ""}


def part_photos(name, mb=None):
    if backend_ma.ON:  # Music Assistant's metadata providers' (fanart.tv, TheAudioDB), not Lyrion's plugin's
        return backend_ma.artist_photos(name)
    if HAVE.get("mai") is False:
        return []
    mbid = (mb or {}).get("mbid") or ""  # their MusicBrainz id: a namesake's photographs don't come instead
    got = rpc("", "musicartistinfo", "artistphotos", f"artist:{name}", *([f"mbid:{mbid}"] if mbid else []), timeout=25).get("item_loop") or []
    return [{"url": p["url"], "w": int(p.get("width") or 0), "h": int(p.get("height") or 0)} for p in got if p.get("url")][:12]


PARTS = ("qobuz", "mb", "wiki", "photos", "rgs")


def part_rgs(mb):
    """The artist's release groups on MusicBrainz with their dates, newest first (for New from your artists)."""
    if not (mb or {}).get("mbid"):
        return None
    got = mb_get("release-group", artist=mb["mbid"], limit=100, type="album|ep", inc="tags")  # with each one's tags: the albums' genres, without a search each
    out = [{"id": g["id"], "title": g.get("title") or "", "date": g.get("first-release-date") or "", "type": g.get("primary-type") or "",
            "extra": g.get("secondary-types") or [], "tags": [[t["name"], t.get("count", 0)] for t in sorted(g.get("tags") or [], key=lambda t: -t.get("count", 0))[:8]]}
           for g in got.get("release-groups", [])]
    return sorted(out, key=lambda g: g["date"], reverse=True)[:100]  # enough to know every record on the shelves by its kind


def refresh_rgs_loop():
    """Once, slowly: each artist profile kept before the release groups carried their tags (and, for some, before the
    list was a full page, oldest first) gets today's list, so every record finds when it first came out (a 2016 reissue
    of Meddle is 1971) and its genres. One MusicBrainz browse every half minute, the artists with records on the shelf
    first; nothing else in the profile changes, and it isn't stamped as fetched anew."""
    time.sleep(300)  # after the start's own work
    while True:
        with lib_lock:
            albums = list(library["albums"])
        shelf = [r[2] for r in (kv_get("discogs", {}) or {}).get("records", [])]
        names = list(dict.fromkeys([re.sub(r"\s*\(\d+\)$", "", n or "") for n in shelf] + [a[2] for a in albums]))
        todo = []
        for n in names:
            d = get_profile(n)[0] or {}
            g = d.get("rgs")
            if (d.get("mb") or {}).get("mbid") and g and "tags" not in g[0]:
                todo.append(n)
        if not todo:
            return live_years()
        for n in todo:
            try:
                d, fetched, comp = get_profile(n)
                got = part_rgs(d.get("mb"))
                if got:
                    d = dict(d, rgs=got)
                    profiles[key(n)] = (d, fetched, comp)
                    payload["version"] += 1  # the library's years and the records' come again
                    with db_lock, db() as c:
                        c.execute("update artists set data = ? where k = ?", (json.dumps(d, ensure_ascii=False), key(n)))
            except Exception as e:
                note_error(f"release dates for {n}: {type(e).__name__}: {e}"[:200])
            time.sleep(30)


def official_year(releases):
    """The year a release group first came out officially: MusicBrainz dates a group by any release in it, so a 2003
    bootleg of a show made Live at Knebworth 1990 (out in 2021) a 2003 album. 0 when no official release has a date."""
    ys = [int(r["date"][:4]) for r in releases or [] if r.get("status") == "Official" and str(r.get("date") or "")[:4].isdigit()]
    return min(ys) if ys else 0


def live_years():
    """Once for each live album on the record shelf: its group's releases, for the year of its first official one
    (kv live_years: group id → year, 0 when none is dated). One MusicBrainz browse every half minute."""
    shelf = (kv_get("discogs", {}) or {}).get("records", [])
    for r in shelf:
        try:
            g, _ = rg_of([0, r[1], re.sub(r"\s*\(\d+\)$", "", r[2] or ""), 0], tags=False)
        except Exception:
            continue
        if not g or "Live" not in (g.get("extra") or []) or g["id"] in (kv_get("live_years", {}) or {}):
            continue
        try:
            got = mb_get("release", **{"release-group": g["id"], "limit": 100})
        except Exception as e:
            note_error(f"live album year for {r[1]}: {type(e).__name__}: {e}"[:200])
            time.sleep(30)
            continue
        kv_set("live_years", dict(kv_get("live_years", {}) or {}, **{g["id"]: official_year(got.get("releases"))}))
        payload["version"] += 1  # the records' years come again
        time.sleep(30)


GENRE_FILLER = {"music", "and", "the", "of", "n"}


def genre_words(tags):
    return {w for t in tags for w in re.split(r"[^a-z0-9]+", t.lower()) if w and w not in GENRE_FILLER}


def vet_similar(name, d):
    """Qobuz's similar artists, when its page for the name is several artists' at once (releases on it aren't theirs,
    or, for a sheet kept before that was noted, MusicBrainz knows several of the name). Such a page is all of them (its "rex" is a slowcore band, a German rapper, a Chinese idol and
    more), and its similar artists are the whole pile's: each is kept only when it's on the shelves or MusicBrainz's
    genres for it meet the artist's own, the rest left out (better none than someone else's). The sheet is marked
    vetted; True when it was looked at now."""
    q = d.get("qobuz") or {}
    if not q.get("similar") or q.get("vetted"):
        return False
    if q["shared"] if "shared" in q else lms_qobuz.mb_namesakes(name) > 1:  # the page is namesakes' too (kept before that was noted: MusicBrainz knows several)
        mine, keep = genre_words((d.get("mb") or {}).get("genres") or []), []
        for x in q["similar"]:
            with lib_lock:
                shelved = key(x["name"]) in library["artists"]
            if shelved:
                keep.append(x)
                continue
            if not mine:
                continue
            try:
                found = mb_get("artist", query=f'artist:"{x["name"]}"', limit=5).get("artists", [])
            except Exception:
                continue
            a = next((a for a in found if (a.get("name") or "").lower() == x["name"].lower()), None)
            if a and genre_words([t.get("name") or "" for t in a.get("tags") or []]) & mine:
                keep.append(x)
        q["similar"] = keep
    q["vetted"] = True
    return True


def vet_releases(name, d, kept_only=False):
    """The streaming service's records on an artist's page, kept to the artist's own: a service's artist page is often
    several artists' of one name at once (Qobuz's MONO is a Japanese band's, a British duo's and a Korean singer's).
    Who the artist is was decided once, for the whole profile: their MusicBrainz entry (the house's own choice, else the
    one whose records best match the shelves'). Each record on the page is then:
      theirs     its title is one of theirs on MusicBrainz, or on the shelves: stays
      another's  its title is another artist's of the name on MusicBrainz, and not theirs: goes
      unknown    neither: goes only where the page is plainly mixed (MusicBrainz knows several artists of the name,
                 and under half the page is known theirs: Kingsley 2 of 142, MONO 26 of 165, Karate 20 of 76), else
                 stays (Ted Leo's records with the Pharmacists, Lalo Schifrin's scores, the Growlers' new singles:
                 records MusicBrainz hasn't caught up with are more often new than someone else's)
    Fewer than two of its records known theirs: MusicBrainz can't place the page, and all stay. Done once per identity
    (q["vetted_for"]); MusicBrainz not answering, nothing is marked and it's done at the profile's next look.
    kept_only: from MusicBrainz's titles already kept, never asking it. True when the page changed."""
    q, mbid = d.get("qobuz") or {}, (d.get("mb") or {}).get("mbid")
    if not q.get("releases") or not mbid or q.get("vetted_for") == mbid:
        return False
    try:
        candidates = lms_qobuz.mb_releases(name, kept_only=kept_only)
    except Exception:
        return False
    if candidates is None:
        return False
    theirs = next((c[2] for c in candidates if c[0] == mbid), None)
    if theirs is None:  # the house chose someone of another name: their titles aren't among these
        q["vetted_for"] = mbid
        return False
    others = set().union(set(), *[c[2] for c in candidates if c[0] != mbid])
    with lib_lock:
        own = set().union(set(), *[lms_qobuz.sides(a[1]) | lms_qobuz.old_sides(a[1]) for a in library["albums"] if key(a[2]) == key(name)])
    # both ways (MusicBrainz's kept titles, lms_qobuz.theirs), and whatever the edition ("Eph Reissue" is Eph)
    titles = lambda t: lms_qobuz.sides(t) | lms_qobuz.old_sides(t) | lms_qobuz.sides(match.bare(t))
    same = lambda a, b: a == b or (min(len(a), len(b)) >= 6 and (a in b or b in a))  # "Frigid Stars" is "Frigid Stars LP"
    meets = lambda r, pool: any(same(a, b) for a in titles(r.get("album")) for b in pool)
    releases = q["releases"]
    mine = [meets(r, theirs | own) for r in releases]
    q["vetted_for"] = mbid
    if sum(mine) < 2:
        return False  # MusicBrainz can't place the page: all stay
    mixed = len(candidates) > 1 and sum(mine) < len(releases) / 2  # several of the name, and most of the page not known theirs
    kept = [r for r, m in zip(releases, mine) if m or (not mixed and not meets(r, others))]
    if len(kept) == len(releases):
        return False
    q["releases"], q["shared"] = kept, True
    return True


def vet_kept_releases():
    """Once, for the profiles kept before vet_releases: each looked at with MusicBrainz's titles already kept (none
    asked for), its date left as it was. One whose titles aren't kept any more is done at its next refresh."""
    if kv_get("releases-vetted"):
        return
    with lib_lock:
        if not library["albums"]:
            return  # the shelves (the artist's own titles) not read yet: next time
    changed = 0
    for k in list(profiles):
        d, fetched, complete = profiles.get(k, (None, 0, 0))
        if not d or "mb" not in d or "qobuz" not in d:
            continue
        try:
            moved = vet_releases(d.get("name") or k, d, kept_only=True)
            if moved or (d.get("qobuz") or {}).get("vetted_for"):
                profiles[k] = (d, fetched, complete)
                with db_lock, db() as c:
                    c.execute("update artists set data = ? where k = ?", (json.dumps(d, ensure_ascii=False), k))
                changed += moved
        except Exception as e:
            note_error(f"vetting {k}: {type(e).__name__}: {e}"[:200])
    payload["version"] += 1
    kv_set("releases-vetted", {"at": time.time(), "changed": changed})
    print(f"releases: {changed} artist pages kept to the artist's own records", flush=True)


def namesakes_on_service(name):
    """Whether the streaming service lists more than one artist of the name (Qobuz asked; elsewhere, MusicBrainz's kept
    lookups say)."""
    if svc() and svc().key == "qobuz":
        found = lms_qobuz.rpc(PLAYER, "qobuz", "items", "0", "10", "item_id:0.0.1", f"search:{name}").get("loop_loop") or []
        return sum(1 for x in found if lms_qobuz.same_name(x.get("name") or "", name)) > 1
    return shared_name(name)


def recheck_namesakes():
    """Once, for the profiles kept before the service's artist was chosen among namesakes (lms_qobuz.whose): the sheet
    (story, photo, similar artists, records) of each name the service lists more than once is made again, the house's
    one (Placebo had the London band's story over Marc Moulin's records)."""
    if kv_get("namesakes-checked-2") or not svc():  # -2: again once a namesake's similar artists were known for the first one's
        return
    while True:
        with lib_lock:
            if library["albums"]:
                break
        time.sleep(60)  # the shelves (which one is the house's) not read yet
    redone = []
    for k in list(profiles):
        d = profiles.get(k, (None,))[0]
        if not d or "qobuz" not in d:
            continue
        name = d.get("name") or k
        try:
            if not namesakes_on_service(name):
                continue
            new = part_qobuz(name)
            old = d["qobuz"]
            look = lambda q, bio: (q.get("name"), q.get("photo"), bio, sorted(x.get("name") or "" for x in q.get("similar") or []))
            if not new or look(new, new.get("bio")) == look(old, old.get("bio") if (d.get("lock") or {}).get("story") != "wiki" else ""):
                continue
            d = dict(d)
            d.pop("qobuz", None)
            put_profile(name, d, False)
            build(name, only=["qobuz"])
            redone.append(name)
        except Exception as e:
            note_error(f"namesakes {k}: {type(e).__name__}: {e}"[:200])
        time.sleep(0.5)
    payload["version"] += 1
    kv_set("namesakes-checked-2", {"at": time.time(), "redone": redone})
    print(f"namesakes: {len(redone)} artist pages made again as the house's own: {', '.join(redone[:40])}", flush=True)


def vet_kept_similar():
    """Once, for the profiles kept before similar artists were vetted: each looked at, its date left as it was."""
    if kv_get("similar-vetted"):
        return
    for k in list(profiles):
        d, fetched, complete = profiles.get(k, (None, 0, 0))
        if not d or "mb" not in d:
            continue
        try:
            if vet_similar(d.get("name") or k, d):
                profiles[k] = (d, fetched, complete)
                with db_lock, db() as c:
                    c.execute("update artists set data = ? where k = ?", (json.dumps(d, ensure_ascii=False), k))
                payload["version"] += 1
        except Exception as e:
            note_error(f"vetting {k}: {type(e).__name__}: {e}"[:200])
    kv_set("similar-vetted", True)


def build(name, only=None):
    """Fetches the parts of an artist's profile it lacks (or all, when stale), keeping what it has if a part fails. The
    photographs (through Music & Artist Information) outlast a stale profile: found once, they are kept; an artist with
    none is asked again after two weeks (NOTHING_AGAIN)."""
    have, fetched, complete = get_profile(name)
    d = dict(have) if have else {"name": name}
    if have and time.time() - fetched > STALE:
        d = {"name": name}
        if have.get("lock"):  # the house's own choice of who this is outlasts every refresh
            d["lock"] = have["lock"]
        if "photos" in have and (have["photos"] or time.time() - have.get("_photos_at", fetched) < NOTHING_AGAIN):
            d.update(photos=have["photos"], _photos_at=have.get("_photos_at", fetched))
    missing = [p for p in PARTS if p not in d and (only is None or p in only)]
    for p in missing:
        try:
            if p == "qobuz":
                got = part_qobuz(name)
                if got and (d.get("lock") or {}).get("story") == "wiki":
                    got["bio"] = ""  # the house chose Wikipedia's story over the service's (often a namesake's)
            elif p == "mb":
                got = part_mb(name, d.get("qobuz"), d.get("lock"))
            elif p == "wiki":
                got = part_wiki(d.get("mb")) if "mb" in d else None
            elif p == "rgs":
                got = part_rgs(d.get("mb")) if "mb" in d else None
            else:
                got = part_photos(name, d.get("mb"))
                for ph in got or []:  # Lyrion's local artwork lasts an hour at its address: kept now, while it answers
                    if "://" not in ph["url"]:
                        picture(ph["url"])
                d["_photos_at"] = time.time()
            if got is not None:
                d[p] = got
            else:
                d.setdefault("_tried", {})[p] = time.time()  # nothing to be had: not asked again for a day
        except Exception as e:
            d.setdefault("_tried", {})[p] = time.time()
            crawl_state["errors"] += 1
            note_error(f"{name} {p}: {type(e).__name__}: {e}"[:200])
        if p == "qobuz" and "qobuz" in d and only is None:  # the app can show this much while the rest comes, its similar
            put_profile(name, dict(d, qobuz=dict(d["qobuz"], similar=[])), False)  # artists once they're vetted
    if "qobuz" in d and "mb" in d:
        try:
            vet_releases(name, d)
        except Exception as e:
            note_error(f"{name} releases: {type(e).__name__}: {e}"[:200])
        try:
            vet_similar(name, d)
        except Exception as e:
            note_error(f"{name} similar: {type(e).__name__}: {e}"[:200])
    put_profile(name, d, all(p in d for p in PARTS))
    for url, width in ((pick_photo(d), 1600), (pick_photo(d, "thumb"), 320)):  # the pictures the app will ask for, ready
        try:
            if url:
                picture(url, width)
        except Exception:
            pass
    return d


def shared_name(name):
    """Whether MusicBrainz knows more than one artist by this name (from the lookups already kept; unknown counts as no)."""
    path = os.path.join(lms_qobuz.MB_CACHE, hashlib.sha1(name.lower().encode()).hexdigest() + ".json")
    try:
        with open(path) as f:
            return len(json.load(f)) > 1
    except (OSError, ValueError):
        return False


def pick_photo(d, size="hero"):
    """The best picture of the artist: the one chosen by hand; else Wikipedia's portrait (found through MusicBrainz, so
    theirs for certain; a landscape one for the hero), then Qobuz's (the Qobuz artist whose albums are on the shelves),
    then Discogs's, which are found by name alone: not when MusicBrainz knows others by that name (Shift the New York
    band got an electronic duo's), better the album's cover than a stranger's face."""
    mine = chosen_photos.get(key(d.get("name") or ""))
    if mine:
        if mine.get("file"):
            return "/artist-photo/" + (mine["file"].replace(".jpg", "-320.jpg") if size == "thumb" else mine["file"])
        return mine["url"]
    w = d.get("wiki") or {}
    q = (d.get("qobuz") or {}).get("photo") or ""
    photos = [p for p in d.get("photos") or [] if "://" in p["url"] or have_picture(p["url"])]  # Lyrion's local artwork: while it's kept
    if shared_name(d.get("name") or ""):  # a namesake's photographs left out; the house's own (local artwork) are theirs for certain
        photos = [p for p in photos if "://" not in p["url"]]
    lyrion = lyrion_pics.get(key(d.get("name") or "")) or ""  # Lyrion's own picture of them, when it has one
    if size == "thumb":
        return q or w.get("thumb") or (photos[0]["url"] if photos else "") or lyrion
    if w.get("image") and w.get("w", 0) >= 500:
        img = w["image"].split("?")[0]
        if w.get("w", 0) > 1800:  # Wikipedia's own resizer, at 1920 pixels (one of the widths it keeps): …/thumb/a/ab/F.jpg/3840px-F.jpg, or made so from the original
            if re.search(r"/thumb/.*/\d+px-[^/]+$", img):
                img = re.sub(r"/\d+px-([^/]+)$", r"/1920px-\1", img)
            elif "/commons/" in img and not img.lower().endswith(".svg"):
                img = img.replace("/commons/", "/commons/thumb/", 1) + "/1920px-" + img.rsplit("/", 1)[1]
        return img
    big = [p for p in photos if p["w"] >= 500]
    return q or (big[0]["url"] if big else "") or w.get("image") or (photos[0]["url"] if photos else "") or lyrion


def have_picture(url):
    """Whether the picture cache holds this one (Lyrion's own addresses can't be asked again once they've lapsed)."""
    if "://" not in url:
        url = LMS + "/" + url.lstrip("/")
    return os.path.exists(os.path.join(IMG_CACHE, hashlib.sha1(url.encode()).hexdigest()))


lyrion_pics = {}  # key(artist) → Lyrion's own picture of them (its address), for artists none of the profile's pictures fit


def lyrion_pictures_loop():
    """Lyrion's own picture of each artist on the shelves that has none from the profiles (Music & Artist Information's,
    by Lyrion's artist id, so the address lasts), asked once in the background and kept. Lyrion answers an artist it has
    no picture of with the same placeholder every time: the picture that comes back for many artists is that one."""
    lyrion_pics.update(kv_get("lyrion-pics", {}) or {})
    time.sleep(240)
    while True:
        try:
            if HAVE.get("mai"):
                asked = kv_get("lyrion-pics-asked", {}) or {}
                with lib_lock:
                    todo = [(k, a) for k, a in library["artists"].items() if k not in asked or time.time() - asked[k] > 30 * 86400]
                seen = Counter(kv_get("lyrion-pics-seen", {}) or {})
                for k, a in todo[:400]:
                    d = get_profile(a["name"])[0] or {}
                    asked[k] = time.time()
                    if pick_photo(dict(d, name=a["name"]), "thumb") and k not in lyrion_pics:
                        continue  # a picture already
                    url = f"imageproxy/mai/artist/{a['id']}/image_360x360_m.png"
                    got = picture(url)
                    sig = hashlib.sha1(got[0]).hexdigest() if got else ""
                    if sig:
                        seen[sig] += 1
                    if got and seen[sig] < 3:
                        lyrion_pics[k] = url
                    else:
                        lyrion_pics.pop(k, None)
                    time.sleep(0.2)
                placeholder = {s for s, n in seen.items() if n >= 3}  # the placeholder: not anyone's picture
                for k in [k for k, u in lyrion_pics.items() if have_picture(u) and hashlib.sha1(picture(u)[0]).hexdigest() in placeholder]:
                    lyrion_pics.pop(k)
                kv_set("lyrion-pics", lyrion_pics), kv_set("lyrion-pics-asked", asked), kv_set("lyrion-pics-seen", dict(seen))
                if todo:
                    payload["version"] += 1  # the Artists page shows them
        except Exception as e:
            note_error(f"Lyrion's artist pictures: {type(e).__name__}: {e}"[:200])
        time.sleep(3600)


def heard(name):
    """What the listening log has heard of the artist (read straight from its database, which sits on the same disk), kept a minute."""
    hit = heard_cache.get(key(name))
    if hit and time.time() - hit[0] < 60:
        return hit[1]
    try:
        c = sqlite3.connect(f"file:{LOG_DB}?mode=ro", uri=True, timeout=5)
        rows = c.execute("select outcome, started, played from plays where lower(artist) = ?", (key(name),)).fetchall()
        c.close()
    except Exception:
        return {}
    out = {"plays": len(rows), "finished": sum(1 for r in rows if r[0] == "finished"),
           "skipped": sum(1 for r in rows if r[0] == "skipped" and (r[2] or 0) < 45), "last": round(max((r[1] for r in rows), default=0))}
    heard_cache[key(name)] = (time.time(), out)
    return out


def build_now(name):
    """An artist someone is looking at, fetched at once on a thread of its own, ahead of the crawler."""
    k = key(name)
    if k in building:
        return
    building.add(k)

    def go():
        urgent[0] += 1
        try:
            build(name)
        except Exception:
            pass
        finally:
            urgent[0] -= 1
            building.discard(k)
    threading.Thread(target=go, name="urgent", daemon=True).start()


def top_songs(name, player=""):
    """An artist's three best-known songs (the service's most played), kept a month (none found, a week); each the house's
    own copy where the shelves have it (its track and album), else the service's to stream."""
    k = key(name)
    if not k or k in NOT_ARTISTS:
        return {"songs": []}
    kept = top_cache.get(k)
    if kept and time.time() - kept[0] < (STALE if kept[1] else 7 * 86400):
        return {"songs": kept[1]}
    s = svc()
    if not s or not hasattr(s, "top_songs"):
        return {"songs": []}
    player = player if lms_qobuz.PLAYER.match(player or "") else PLAYER
    try:
        songs = s.top_songs(name, player)
    except Exception as e:
        note_error(f"top songs for {name}: {type(e).__name__}: {e}"[:200])
        return {"songs": []}
    for t in songs:  # the house's own copy, when the shelves have the song: it plays from there, its album the shelves'
        try:
            found = rpc("", "titles", "0", "40", f"search:{t['title'][:100]}", "tags:aleu").get("titles_loop") or []
        except Exception:
            found = []
        mine = [f for f in found if lms_qobuz.plain(f.get("title")) == lms_qobuz.plain(t["title"]) and lms_qobuz.same_name(f.get("artist") or "", name)]
        if mine:
            t.update(url=mine[0].get("url") or t["url"], track_id=int(mine[0]["id"]), album_id=int(mine[0].get("album_id") or 0), album=mine[0].get("album") or t["album"], mine=True)
    top_cache[k] = (time.time(), songs)
    with db_lock, db() as c:
        c.execute("insert or replace into kv values (?,?)", ("top-songs:" + k, json.dumps([time.time(), songs], ensure_ascii=False)))
    return {"songs": songs}


class TopCache(dict):  # the songs found, kept in the database between starts
    def get(self, k, default=None):
        if k not in self:
            got = kv_get("top-songs:" + k)
            if got:
                self[k] = tuple(got)
        return dict.get(self, k, default)


top_cache = TopCache()


def look_again(name):
    """Look again (the app's button on an empty story or records): the parts that came back empty or failed are let go and
    asked for at once, not after RETRY or STALE; what was found is kept. Not while the artist is already being fetched."""
    d, fetched, complete = get_profile(name)
    if key(name) in building or d is None:
        return
    d = dict(d)
    q = d.get("qobuz")
    if q is not None and not (q.get("releases") or q.get("bio")):
        d.pop("qobuz")
    if not (d.get("wiki") or {}).get("extract"):
        d.pop("wiki", None)
    if not d.get("mb"):  # no MusicBrainz entry: the story (Wikipedia, through it) and the release groups wait on it
        d.pop("mb", None)
        d.pop("wiki", None)
        d.pop("rgs", None)
    if not d.get("rgs"):
        d.pop("rgs", None)
    d.pop("_tried", None)
    put_profile(name, d, False)


def profile_for_app(name, again=False):
    """The profile as it is now; one never fetched comes back at once with only its name, the app asking again shortly.
    again: Look again (look_again), then fetched at once."""
    if again:
        look_again(name)
        build_now(name)
    d, fetched, complete = get_profile(name)
    if d is None:
        build_now(name)
        d = {"name": name}
    elif not complete and time.time() - fetched > RETRY:
        build_now(name)
    out = dict(d)
    if d.get("rgs"):
        out["rgs"] = [{k: v for k, v in g.items() if k != "tags"} for g in d["rgs"]]  # the tags are for the house's genres only
    out["hero"] = pick_photo(d)
    out["thumb"] = pick_photo(d, "thumb")
    out["partial"] = not all(p in d for p in PARTS) and (key(name) in building or "qobuz" not in d)
    out["heard"] = heard(d.get("qobuz", {}).get("name") or name)
    out["kexp"] = kexp_of(name) or kexp_of(d.get("qobuz", {}).get("name") or "")
    out["hidden_tags"] = kv_get("hidden-tags", {}).get(key(name), [])
    out["rg_picks"] = {lms_qobuz.plain(v["title"]): v["rg"] for v in album_rg_picks().values() if key(v["artist"]) == key(name)}  # the house's "Not this record?"
    if shared_name(d.get("name") or name):  # Discogs's pictures, found by name, may be a namesake's: not shown
        out["photos"] = []
    if not library_ready():  # just started: the shelves aren't read yet, and who they're like waits for them (the app asks again)
        out["partial"] = True
    else:
      try:  # who they're like, by Squatchmix's rules (kin): the shelves' own and the famous too, as a page says who's alike
        out["kin"] = kin([d.get("name") or name], 24, agree=1, mine=True, familiar=True)
      except Exception as e:
        note_error(f"kin of {name}: {type(e).__name__}: {e}"[:200])
    return out


def want(name, front=False):
    k = key(name)
    if k in NOT_ARTISTS or k in wanted_set:
        return
    wanted_set.add(k)
    (wanted.appendleft if front else wanted.append)(name)


# ───────────────────────── the crawler ─────────────────────────
def crawler():
    """Profiles for whatever is wanted first, then the shelves' artists, least recently fetched first; then waits."""
    while True:
        try:
            if wanted:
                name = wanted.popleft()
                wanted_set.discard(key(name))
            else:
                name = next_on_shelves()
            if not name:
                time.sleep(30)
                continue
            crawl_state["current"] = name
            build(name)
            crawl_state["current"] = ""
            time.sleep(3)  # likewise for the artists' photos
        except Exception as e:
            crawl_state["errors"] += 1
            note_error(f"{type(e).__name__}: {e}"[:200])
            time.sleep(10)


def diagnostics():
    """What a tester pastes when something goes wrong: versions, what was found, how far it has got, the last errors.
    No addresses, names or listening."""
    st = {}
    try:
        st = rpc("", "serverstatus", "0", "0", timeout=5)
    except Exception as e:
        st = {"error": type(e).__name__}
    s = settling()
    with lib_lock:
        versions = sum(len(a[10]) for a in library["albums"] if len(a) > 10)
    try:
        groups = sum(1 for p in rpc("", "players", "0", "100", timeout=5).get("players_loop") or [] if p.get("model") == "group" or p.get("modelname") == "Group")
    except Exception:
        groups = "?"
    # Lyrion's My Music settings: which roles count as artists, release types (for how its own browsing looks)
    prefs = ("useUnifiedArtistsList", "trackartistInArtists", "bandInArtists", "composerInArtists", "conductorInArtists", "useTPE2AsAlbumArtist",
             "variousArtistAutoIdentification", "groupArtistAlbumsByReleaseType", "ignoreReleaseTypes", "cleanupReleaseTypes", "groupdiscs", "splitList")
    try:
        my_music = ", ".join(f"{p} {rpc('', 'pref', p, '?', timeout=5).get('_p2', '?')}" for p in prefs)
    except Exception as e:
        my_music = type(e).__name__
    with db() as c:
        tally = {"found": 0, "none": 0, "another": 0}
        for (d,) in c.execute("select data from albums"):
            d = json.loads(d)
            tally["found" if d.get("review") else d.get("why") or "none"] = tally.get("found" if d.get("review") else d.get("why") or "none", 0) + 1
    pieces = f"{tally['found']} found, {tally['none']} none, {tally['another']} about another record, {MAI_FAILED[0]} failed since the start"
    lines = [f"Soundsquatch {VERSION}, Python {sys.version.split()[0]}, {'Docker' if os.path.exists('/.dockerenv') else 'no Docker'}",
             f"Lyrion {st.get('version', st.get('error', '?'))}, language {HAVE.get('language', '?')}, {st.get('player count', '?')} players, login {'yes' if settings['connections']['lms_user'] else 'no'}",
             "Plugins: " + ", ".join(f"{k} {'yes' if v else 'no'}" for k, v in HAVE.items() if k not in ("language", "mai_lang")),
             f"Library: {s['albums']} albums (+{versions} other versions), {s['artists']} artists; profiled {s['profiled']}, genres to find {s['genres_left']}, credits to find {s['credits_left']}",
             f"Gone from the streaming service (dropped, not removed here): {len(missing_albums())}",
             f"Added dates: {('Lyrion persist.db, ' + str(library.get('persist')) + ' local albums') if library.get('persist') else 'Lyrion library dates (persist.db not found)'}",
             *([f"Music Assistant: {backend_ma.HEALTH['multi']} of {backend_ma.HEALTH['albums']} albums credited to several artists"
                + (" (its library looks mixed up: reset its library database in its Settings, Core, Music)" if backend_ma.damaged() else "")] if backend_ma.ON else []),
             f"Lyrion counts {st.get('info total albums', '?')} albums, {st.get('info total artists', '?')} artists; group players {groups}",
             f"My Music: {my_music}",
             *mb_summary(7),
             f"Write-ups: {pieces}; Music & Artist Information asked in {', '.join(mai_langs())}{' (its own setting)' if HAVE.get('mai_lang') else ''}",
             "Features at work: " + ", ".join(k for k in settings["features"] if feature(k)),
             f"Listening log: {'its own' if RECORDER['built_in'] else 'the house recorder'}; PIN {'set' if settings['house']['pin'] else 'none'}; music folders {len(MUSIC_DIRS)}",
             f"Crawl: {crawl_state.get('errors', 0)} errors since {time.strftime('%Y-%m-%d %H:%M', time.localtime(crawl_state['started']))}; {crawl_state.get('ahead', 0)} artists from beyond the library fetched ahead",
             "Last errors:"]
    return "\n".join(lines + (["  " + e for e in list(ERRORS)[-12:]] or ["  none"]))


def settling():
    """How far Soundsquatch has got with what it gathers about the shelves (a new house's first hours): artists profiled,
    albums with genres and credits, and a rough time left. MusicBrainz, one question a second, sets the pace: an artist
    takes about nine, an album's genres one or two, its credits about three, and a real library about 1.4 times that. Settled when only a stray few are left."""
    with lib_lock:
        names = list(library["artists"])
        shelf = [copies(a[2], a[1]) for a in library["albums"] if key(a[2]) not in NOT_ARTISTS]
        albums = len(library["albums"])
    # an artist is done when every part of their profile is there or was looked for and isn't to be had (no Wikipedia page)
    tried = lambda d: d is not None and all(p in d or p in d.get("_tried", {}) for p in PARTS)
    profiled = sum(1 for k in names if tried(profiles.get(k, (None,))[0]))
    with db() as c:
        have_genres = {k for (k,) in c.execute("select k from album_genres")}
        have_credits = {k for (k,) in c.execute("select k from credits")}
    genres_left = sum(1 for k in shelf if k not in have_genres)
    credits_left = sum(1 for k in shelf if k not in have_credits) if settings["features"]["credits"] else 0
    left = ((len(names) - profiled) * 9 + genres_left * 1.5 + credits_left * 3) * 1.4  # measured 2026-11-24: a real library runs about 1.4 times these
    few = lambda n, of: n <= max(3, of * 0.02)
    return {"artists": len(names), "profiled": profiled, "albums": albums, "genres_left": genres_left, "credits_left": credits_left,
            "minutes": round(left / 60), "settled": bool(names) and few(len(names) - profiled, len(names)) and few(genres_left, albums) and few(credits_left, albums)}


def next_on_shelves():
    with lib_lock:
        names = [(a["rank"], a["name"]) for a in library["artists"].values()]
    now = time.time()
    done = 0
    todo = []
    for rank, n in names:
        d, f, comp = get_profile(n)
        tried = (d or {}).get("_tried", {})
        fresh = d is not None and now - f < STALE and all(p in d or now - tried.get(p, 0) < RETRY for p in PARTS)
        if fresh:
            done += 1
        else:
            todo.append((0 if not f else 1, rank, n))  # never fetched first, newest additions first
    crawl_state["done"] = done
    return min(todo)[2] if todo else None


SOON_RETRY = 600  # a partial profile of the artist playing or up next is asked again after ten minutes, not a day
BEYOND_AHEAD, BEYOND_HOURLY = 8, 30  # songs ahead looked at for artists from beyond the shelves; at most this many new ones an hour


def watcher():
    """Every 20 s, what each room is playing and the next few in its queue: their artists go to the front of the crawl,
    if they are on the shelves. Those from beyond the shelves in a playing room's queue (Squatchmix's finds, a streamed
    album) are fetched ahead too, so their page and Now Playing's About open whole (Chad, 2026-12-22), but gently: only
    queued songs with a length (an internet radio stream names a new artist every song), only ones never looked up, at
    the back of the crawl (a page asked for comes first), and at most BEYOND_HOURLY an hour, so a day of radio doesn't
    send the streaming service hundreds of searches."""
    beyond_at = collections.deque()  # when each one from beyond was asked for, the last hour's
    looked = {}  # streamed albums made ready (or found on the shelves), by away_album's key: when

    def room_left():
        while beyond_at and time.time() - beyond_at[0] > 3600:
            beyond_at.popleft()
        return len(beyond_at) < BEYOND_HOURLY
    while True:
        album = None  # one streamed album's page made ready a round (the service answers in a few seconds)
        try:
            players = rpc("", "players", "0", "50").get("players_loop") or []
            for p in players:
                if not p.get("connected"):
                    continue
                st = rpc(p["playerid"], "status", "-", str(BEYOND_AHEAD + 1), "tags:adlu")
                playing = st.get("mode") == "play"
                for i, t in enumerate(st.get("playlist_loop") or []):
                    soon = playing and i <= 1  # the song playing and the one up next: anyone's, at the front of the crawl
                    who = (split_artists(t.get("artist") or "") or [""])[0]
                    if playing and not album and float(t.get("duration") or 0) and t.get("album") and who and "://" in str(t.get("url") or "") and not str(t.get("url")).startswith("file:"):
                        k = (key(who), lms_qobuz.plain(re.sub(r"\s*[(\[].*$", "", t["album"])) or lms_qobuz.plain(t["album"]), lms_qobuz.album_id(""))
                        hit = AWAY.get(k)
                        if not (hit and time.time() - hit[0] < 86400) and time.time() - looked.get(k, 0) > 86400:
                            album = (k, who, t["album"], p["playerid"])
                    for a in split_artists(t.get("artist") or ""):
                        with lib_lock:
                            mine = key(a) in library["artists"]
                        d, f, comp = get_profile(a)
                        if mine:
                            if d is None or (not comp and time.time() - f > RETRY) or time.time() - f > STALE:
                                want(a, front=True)
                            continue
                        if soon and float(t.get("duration") or 0) and key(a) not in building and (d is None or (not comp and time.time() - f > SOON_RETRY)):
                            # from beyond, playing now or next (a Squatchmix find): at the front, outside the hourly
                            # count, and a partial one asked again, so its page and Now Playing's About are whole when
                            # looked at (Chad, 2026-12-24: Tom Misch, playing, took a while; he waited at the back)
                            if key(a) in wanted_set:
                                try:
                                    wanted.remove(next(x for x in wanted if key(x) == key(a)))
                                except (StopIteration, ValueError):
                                    pass
                                wanted_set.discard(key(a))
                            want(a, front=True)
                            continue
                        if d is not None or not playing or not float(t.get("duration") or 0) or key(a) in wanted_set or key(a) in building:
                            continue
                        if not room_left():
                            continue
                        beyond_at.append(time.time())
                        crawl_state["ahead"] = crawl_state.get("ahead", 0) + 1
                        want(a)
            if album and room_left():  # in the library after all: away_album says so at once, and nothing is asked
                beyond_at.append(time.time())
                looked[album[0]] = time.time()  # once a day at most, found or not (one in the library has no page to keep)
                away_album(*album[1:])
        except Exception:
            pass
        time.sleep(20)


def split_artists(s):
    """ "A feat. B" is A's; "A & B", "A, B" is A's when A is on the shelves; anything else is the whole name."""
    s = s.strip()
    if not s:
        return []
    with lib_lock:
        if key(s) in library["artists"]:
            return [s]
    with lib_lock:
        names = set(library["artists"])
    return [match.credit_artist(s, lambda n: key(n) in names)]  # "A feat. B": A's; "A & B" A's when A is on the shelves (match.py)


# ───────────────────────── keys moved to match.py's (once) ─────────────────────────
# The keys albums and songs were stored under before match.py (to 0.17): accents and letters of other scripts simply
# dropped ("Sigur Rós" → "sigurrs", a Japanese title → ""). Kept only to find what was stored under them.
def old_copies(artist, album):
    return re.sub(r"[^a-z0-9|]", "", re.sub(r"[(\[].*?[)\]]", "", f"{artist}|{album}".lower().replace("&", "and")))


def old_track_word(title):
    return re.sub(r"[^a-z0-9]", "", re.sub(r"[(\[].*?[)\]]", "", str(title or "").lower()))


def move_keys():
    """Once, the first time the shelves are read after match.py came in: what was stored under an album's old key
    (its genres, credits, review, place on the Gone list, heart and stars) and under a song's (its heart and stars)
    moved to the new one. Only names with accents or other scripts have a new key; a plain-ASCII name's is unchanged.
    Where both keys already hold something (two copies now one album), what's under the new one stays. Returns how
    many rows moved (also in the log, and kept under kv "keys-folded")."""
    if kv_get("keys-folded"):
        return 0
    with lib_lock:
        albums = list(library["albums"])
    if not albums:
        return 0  # the shelves not read yet: next time
    pairs = set()
    for a in albums:
        pairs.add((a[2], a[1]))
        for v in a[10] if len(a) > 10 and a[10] else []:
            pairs.add((a[2], v[1]))  # its other copies, by their own names
    with db() as c:
        pairs |= {(r[0] or "", r[1] or "") for r in c.execute("select artist, title from shelf_seen")}
        songs = [t for (d,) in c.execute("select data from tracks") for t in json.loads(d) if isinstance(t, dict)]
    moves = {old_copies(*p): copies(*p) for p in pairs}
    moves = {o: n for o, n in moves.items() if o != n}
    song_moves = {}
    for t in songs:
        o = old_copies(t.get("artist") or "", t.get("album") or "") + "|" + old_track_word(t.get("title"))
        n = copies(t.get("artist") or "", t.get("album") or "") + "|" + track_word(t.get("title"))
        if o != n:
            song_moves[o] = n
    moved = 0
    with db_lock, db() as c:
        for table in ("album_genres", "credits", "albums", "shelf_seen"):
            moved += c.executemany(f"update or ignore {table} set k = ? where k = ?", [(n, o) for o, n in moves.items()]).rowcount
        # the shelves were read (under the new keys) just before this: a streamed album's row on the Gone list's watch is
        # there twice, and the old one, never seen again, would be counted gone in six hours: it goes
        c.executemany("delete from shelf_seen where k = ? and exists (select 1 from shelf_seen where k = ?)", [(o, n) for o, n in moves.items()])
        moved += c.executemany("update or ignore marks set k = ? where kind = 'album' and k = ?", [(n, o) for o, n in moves.items()]).rowcount
        moved += c.executemany("update or ignore marks set k = ? where kind = 'track' and k = ?", [(n, o) for o, n in song_moves.items()]).rowcount
    kv_set("keys-folded", {"at": time.time(), "albums": len(moves), "songs": len(song_moves), "moved": moved})
    print(f"keys: {moved} stored rows moved to match.py's keys ({len(moves)} albums, {len(song_moves)} songs with accents or other scripts)", flush=True)
    return moved


def library_loop():
    while True:
        try:
            load_library()
            if library_ready(0):
                keeps_backfill()
            if move_keys():
                load_library(force=True)  # the moved genres on the shelves
            vet_kept_releases()
        except Exception as e:
            note_error(f"library: {type(e).__name__}: {e}"[:200])
        time.sleep(3600)  # a safety net only: Lyrion says when a scan is done (radio_events), and the shelves are read then


# ───────────────────────── albums, stories, home ─────────────────────────
def album_tracks(album_id):
    """An album's tracks, kept until the library is next scanned."""
    scan = str(library["scan"]) + ":h2"  # :h, kept since they carry their grouping (a session, "Bonus tracks"); 2, their disc's subtitle
    with db() as c:
        got = c.execute("select data from tracks where id = ? and scan = ?", (album_id, scan)).fetchone()
    if got:
        return json.loads(got[0])
    found = rpc("", "titles", "0", "300", f"album_id:{album_id}", "sort:tracknum", "tags:atdyJoTIrsiqAh", timeout=20).get("titles_loop") or []
    out = [{"id": t.get("id"), "n": t.get("tracknum") or "", "disc": t.get("disc") or "", "title": t.get("title") or "", "artist": t.get("artist") or "",
            "album": t.get("album") or "", "duration": float(t.get("duration") or 0), "composer": t.get("composer") or "", "year": t.get("year") or "",
            "grouping": (t.get("grouping") or "").strip()[:200], "discsub": (t.get("discsubtitle") or "").strip()[:200]} for t in found]
    with db_lock, db() as c:
        c.execute("insert or replace into tracks values (?,?,?)", (album_id, scan, json.dumps(out, ensure_ascii=False)))
    return out


def about_another(review, artist, title=""):
    """Whether Wikipedia's piece is about someone else's record of that name: its opening names the maker ("…is the
    eleventh studio album by the English musician David Bowie"), and none of its "album by …" says this artist (nor "of
    the same name"), or it opens on another title. Low's EP Low got Bowie's Low."""
    import unicodedata
    plain = match.loose
    text = re.sub(r"\s+", " ", review or "")[:600]
    # the piece opens on another record's name: SAULT's 10 got their Air ("Air is the sixth studio album by…")
    opening = re.match(r"(.{1,120}?)\s+(?:is|was)\s+(?:the|an?)\b", text)
    if opening and title.strip():
        named, want = (re.sub(r"^the", "", plain(t)) for t in (opening.group(1), re.sub(r"\s*[(\[].*$", "", title)))
        self_titled = named == re.sub(r"^the", "", plain(artist)) and re.match(r".{0,160}?\b(?:is|was) the [^.]{0,60}\balbum\b", text)
        if named and want and want not in named and named not in want and not self_titled:  # (Peter Gabriel's III: "Peter Gabriel is the third…")
            return True
    makers = re.findall(r"\b(?:album|EP|LP|record|single|compilation|soundtrack|mixtape|box set)\s+by\s+(.{0,90})", text)
    if not makers:
        return False
    first = re.sub(r"^the", "", plain((match.credit_parts(artist) or [""])[0]))
    if any(first and first in plain(m) or "of the same name" in m for m in makers):
        return False
    untitled = re.sub(re.escape(re.sub(r"\s*[(\[].*$", "", title).strip()), " ", text, flags=re.I) if title.strip() else text
    return not (first and first in plain(untitled))  # named elsewhere in the opening (Revolver's starts on the remix)


def mai_langs():
    """The Wikipedias Music & Artist Information is asked in: the one chosen in its own settings, else English (the app's
    language, where the long pieces are) and then Lyrion's own. Left to itself it asks in Lyrion's language, so a Dutch
    house got Kid A's 3,000 Dutch characters over the 34,000 English ones."""
    if HAVE.get("mai_lang"):
        return [HAVE["mai_lang"]]
    own = str(HAVE.get("language") or "EN").lower()
    return ["en"] + ([own] if own != "en" else [])


MAI_FAILED = [0]  # write-ups and stories whose lookup didn't get through, since the start (for the diagnostics)


NOTHING_AGAIN = 14 * 86400  # a record or artist Music & Artist Information had nothing on is asked again after two weeks


def review_lookup(artist, title, album_id=None, fetch=True, again=False):
    """Wikipedia's piece on an album (through Music & Artist Information) and why there is none: (text, why), why ""
    when found, "none" (nothing written), "another" (the piece by that name is about another record), "failed" (the
    lookup itself didn't get through: noted, never kept) or "no-mai" (the plugin isn't there). A piece found is kept for
    good; none is asked again after NOTHING_AGAIN, or at once when again. (None, None) when not yet asked and fetch is
    off. Asked by Lyrion's album id first, so the plugin can use the record's own tags (its MusicBrainz id, a review
    file beside it), then by name."""
    if not (title or "").strip():  # no title to go by (the library still loading after a start): nothing asked, nothing kept
        return ("", "none") if fetch else (None, None)
    k = copies(artist, title)
    with db() as c:
        got = c.execute("select data, fetched from albums where k = ?", (k,)).fetchone()
    plain = re.sub(r"\s*[(\[].*?[)\]]", "", title)  # "(Remastered)" and the like: Wikipedia knows the album without them
    if got:
        data = json.loads(got[0])
        if data.get("review") and about_another(data["review"], artist, plain):  # kept before the check knew better
            data, got = {"review": "", "why": "another"}, (None, time.time())
            with db_lock, db() as c:
                c.execute("insert or replace into albums values (?,?,?)", (k, json.dumps(data), got[1]))
        if data.get("review"):
            return tidy(data["review"]), ""
        if not again and time.time() - got[1] < NOTHING_AGAIN:
            return "", data.get("why") or "none"
    if not fetch:
        return None, None
    if HAVE.get("mai") is False:
        return "", "no-mai"
    asks = [ask + [f"lang:{lang}"] for lang in mai_langs()
            for ask in ([[f"album_id:{int(album_id)}"]] if album_id and int(album_id) > 0 else []) + [[f"artist:{artist}", f"album:{plain}"]]]
    review = ""
    try:
        for ask in asks:
            review = (rpc("", "musicartistinfo", "albumreview", *ask, timeout=20).get("albumreview") or "").strip()
            if review:
                break
    except Exception as e:
        MAI_FAILED[0] += 1
        note_error(f"album piece, {artist} - {title}: {type(e).__name__}: {e}"[:200])
        return "", "failed"
    why = "" if review else "none"
    if review and about_another(review, artist, plain):
        review, why = "", "another"  # another record of that name: none rather than the wrong one
    with db_lock, db() as c:
        c.execute("insert or replace into albums values (?,?,?)", (k, json.dumps({"review": review, "why": why}), time.time()))
    return tidy(review), why


def review_of(artist, title, fetch=True, album_id=None):
    return review_lookup(artist, title, album_id, fetch)[0]


def album_row(album_id):
    """An album on the shelves by its id, or one of an album's other versions, as a row of its own."""
    with lib_lock:
        for a in library["albums"]:
            if a[0] == album_id:
                return a
            for v in a[10] if len(a) > 10 else []:
                if v[0] == album_id:
                    return [v[0], v[1], a[2], v[3], v[4], a[5], v[2], a[7], a[8], v[5], [], v[6] if len(v) > 6 else 0, a[0]]  # [12]: the album it is a pressing of
    return None


def without_versions(gone):
    """The shelves with these Lyrion albums taken off: a removed version leaves its album's versions; when the version
    shown goes, the best one left stands in its place; an album with none left goes."""
    out = []
    for x in library["albums"]:
        left = [v for v in x[10] if v[0] not in gone]
        if x[0] not in gone:
            out.append(x[:10] + [left] + x[11:12])
        elif left:
            v = left[0]
            out.append([v[0], v[1], x[2], v[3], v[4], x[5], v[2], x[7], x[8], v[5], left[1:], max([v[6] if len(v) > 6 else 0] + [w[6] for w in left[1:] if len(w) > 6])])
    return out


def album(album_id):
    """The tracks at once, and the review when it is already kept (else null: the app asks /api/review for it)."""
    tracks = album_tracks(album_id)
    row = album_row(album_id)
    artist, title = (row[2], row[1]) if row else ((tracks[0]["artist"] if tracks else ""), (tracks[0]["album"] if tracks else ""))
    if not get_profile(artist)[0]:
        want(artist, front=True)
    text, why = review_lookup(artist, title, fetch=False)
    return {"id": album_id, "album": title, "artist": artist, "review": text, "why": why, "tracks": tracks}


# ───────────────────────── a record not on the shelves: its own page, from Qobuz ─────────────────────────
AWAY = {}  # (artist, title) → (when asked, the page), a day
AWAY_DETAILS = {"Genre": "genre", "Qobuz Release Type": "type", "Duration": "length", "Released at": "released", "Music Label": "label"}


def away_album(artist, title, player, fresh=False, cover=""):
    """A record off the shelves, as a page: on the shelves after all → its album id; else Qobuz's release of that name by
    that artist (the plugin's search, then the release's own menu): its songs, the facts its menu lists, whether it's a
    favourite, and the search and place that play, queue or keep it. A card's cover from Qobuz names the release
    exactly (its id): that one, never another edition of the same name."""
    artist, title = (artist or "").strip()[:200], (title or "").strip()[:200]
    if not title:
        return {"error": "no record named"}
    want = lms_qobuz.plain(re.sub(r"\s*[(\[].*$", "", title)) or lms_qobuz.plain(title)
    yr = int((re.search(r"\((\d{4})\)\s*$", title) or [0, 0])[1])  # the service's "Quartet (2007)" is not the shelves' 1996 "Quartet"
    for a in list(library["albums"]):
        if (not artist or key(a[2]) == key(artist)) and lms_qobuz.plain(re.sub(r"\s*[(\[].*$", "", a[1])) == want and not (yr and int(a[3] or 0) and abs(int(a[3]) - yr) > 1):
            return {"album_id": a[0]}
    k = (key(artist), want, lms_qobuz.album_id(cover))
    hit = AWAY.get(k)
    if hit and not fresh and time.time() - hit[0] < 86400:
        return hit[1]
    out = {"artist": artist, "album": title, "tracks": [], "details": {}, "kept": False}
    player = player if lms_qobuz.PLAYER.match(player or "") else PLAYER  # the plugin answers for a player; any will do to look
    if not svc() or not lms_qobuz.PLAYER.match(player or ""):
        return dict(out, error="no Qobuz")
    out["service"] = svc().label
    try:
        page = svc().release(artist, title, want, player, cover=cover)
    except Exception as e:
        note_error(f"{svc().label} for {artist} - {title}: {type(e).__name__}: {e}")
        return dict(out, error="failed")
    if not page:
        AWAY[k] = (time.time(), dict(out, error="not on Qobuz"))
        return AWAY[k][1]
    page["service"] = svc().label
    AWAY[k] = (time.time(), page)
    return page


def album_ratings(album_id):
    """An album's track ratings in Lyrion (Ratings Light keeps them there, 0-100, 20 a star): each rated track's, and
    their average in stars to the half star (unrated tracks left out of it)."""
    got = rpc("", "titles", "0", "500", f"album_id:{int(album_id)}", "tags:R").get("titles_loop") or []
    rated = {t["id"]: int(t.get("rating") or 0) for t in got if int(t.get("rating") or 0) > 0}
    avg = round(sum(rated.values()) / len(rated) / 10) / 2 if rated else 0
    return {"tracks": len(got), "rated": len(rated), "stars": avg, "ratings": rated}


def rate_album(req):
    """Every track of the album rated the same, in Lyrion through Ratings Light (stars 0-5, halves allowed; 0 unrates)."""
    if not HAVE.get("ratings"):
        return {"error": "Ratings Light isn't installed"}
    stars = max(0.0, min(5.0, round(float(req.get("stars") or 0) * 2) / 2))
    got = rpc("", "ratingslight", "ratealbum", str(int(req.get("album_id") or 0)), str(int(stars * 20)))
    return dict(album_ratings(int(req.get("album_id") or 0)), count=int(got.get("count") or 0), scanning=bool(got.get("scanning")))


def rate_track(req):
    """One song rated in Lyrion through Ratings Light (stars 0-5, halves allowed; 0 unrates), wherever it shows: by its
    id, or (History's plays) by its artist and title among the library's songs. Chad, 2026-12-21: rate tracks wherever
    they show."""
    if not HAVE.get("ratings"):
        return {"error": "Ratings Light isn't installed"}
    tid = int(req.get("id") or 0)
    if tid <= 0 and req.get("url"):
        tid = TRACK_BY_URL.get(req["url"], 0)
    if tid <= 0 and req.get("title"):
        want_a, want_t = key(req.get("artist") or ""), track_word(req.get("title") or "")
        for t in rpc("", "titles", "0", "50", "search:" + str(req["title"])[:200], "tags:au").get("titles_loop") or []:
            if (t.get("url") or "").startswith("file:") and track_word(t.get("title") or "") == want_t and (not want_a or key(t.get("artist") or "") == want_a or want_a in [key(x) for x in split_artists(t.get("artist") or "")]):
                tid = int(t["id"])
                break
    if tid <= 0:
        return {"error": "that song isn't in your library"}
    stars = max(0.0, min(5.0, round(float(req.get("stars") or 0) * 2) / 2))
    rpc("", "ratingslight", "setratingpercentnoclient", str(tid), str(int(stars * 20)))
    TRACK_RATINGS[tid] = int(stars * 20)
    return {"ok": True, "id": tid, "rating": int(stars * 20)}


def ratings_ready():
    """Album stars are Lyrion's (Ratings Light's) once the house's own have gone over to it, or when there were none."""
    if kv_get("ratings-carried"):
        return True
    with db() as c:
        return not c.execute("select 1 from marks where kind = 'album' and rating > 0 limit 1").fetchone()


def carry_ratings():
    """Once, when Ratings Light is found: the album stars given in Soundsquatch before it go to those albums' tracks in
    Lyrion (only tracks not yet rated), so the stars the house gave aren't lost when the albums' stars become Lyrion's."""
    for _ in range(120):  # the library first (it loads after the start)
        if library["albums"]:
            break
        time.sleep(10)
    if not HAVE.get("ratings") or kv_get("ratings-carried"):
        return
    with db() as c:
        starred = dict(c.execute("select k, rating from marks where kind = 'album' and rating > 0").fetchall())
    done = 0
    with lib_lock:
        rows = [r for r in library["albums"] if copies(r[2], r[1]) in starred]
    for r in rows:
        for aid in [r[0]] + [v[0] for v in (r[10] if len(r) > 10 and r[10] else [])]:
            if not str(aid).isdigit():
                continue  # not one of Lyrion's albums
            try:
                done += int(rpc("", "ratingslight", "ratealbum", str(int(aid)), str(int(starred[copies(r[2], r[1])]) * 20), "1").get("count") or 0)
            except Exception as e:
                note_error(f"carrying ratings: {type(e).__name__}: {e}"[:200])
                return  # asked again at the next start
    kv_set("ratings-carried", {"at": time.time(), "albums": len(rows), "tracks": done})


def retire_hearts():
    """Once (0.14): hearts and tags were Soundsquatch's own marks, and they're gone; a rating is the one mark, and Lyrion's
    (Ratings Light) where it's installed. A hearted album or track with no rating of its own gets five stars; the
    hearted artists are noted (Lyrion rates no artists), then every heart and tag is cleared."""
    if kv_get("hearts-retired"):
        return
    for _ in range(120):
        if library["albums"]:
            break
        time.sleep(10)
    with db() as c:
        rows = c.execute("select kind, k, heart, rating, tags from marks where heart > 0 or tags != '[]'").fetchall()
    lyrion = HAVE.get("ratings") and ratings_ready()
    with lib_lock:
        by_key = {copies(r[2], r[1]): r for r in library["albums"]}
    done = {"albums": [], "tracks": 0, "artists": []}
    for kind, k, heart, rating, _tags in rows:
        if not heart:
            continue
        if kind == "artist":
            done["artists"].append(k)
        elif kind == "album" and lyrion and k in by_key:
            r = by_key[k]
            if not album_ratings(r[0])["rated"]:
                rpc("", "ratingslight", "ratealbum", str(int(r[0])), "100", "1")  # only tracks not rated yet
                done["albums"].append(f"{r[2]} – {r[1]}")
        elif not rating:
            with db_lock, db() as c:
                c.execute("update marks set rating = 5 where kind = ? and k = ?", (kind, k))
            done["albums" if kind == "album" else "tracks"] += [k] if kind == "album" else 1
    with db_lock, db() as c:
        c.execute("update marks set heart = 0, tags = '[]'")
        c.execute("delete from marks where (rating is null or rating = 0)")
    kv_set("hearts-retired", dict(done, at=time.time()))
    load_library(force=True)


def away_play(req):
    """One song of a record off the shelves, played from there on (its place in the release's menu)."""
    term, player = (req.get("term") or "")[:120], req.get("player") or PLAYER
    if not lms_qobuz.PLAYER.match(player) or not (term or req.get("qid")):
        return {"error": "no such player or record"}
    if not svc():
        return {"error": "no streaming service"}
    track, qid = int(req["track"]) if req.get("track") is not None else None, str(req.get("qid") or "")[:40] or None
    if req.get("how") in ("insert", "next"):  # next: after the album playing and what was sent next before (queue_mgr.add_next)
        return queue_mgr.add_next(queue_ctx(), player, lambda: svc().play_release(term, int(req.get("index") or 0), track, "add", player, qid=qid), "album" if track is None else "song")
    return svc().play_release(term, int(req.get("index") or 0), track, "play", player, qid=qid)


def review(album_id, again=False):
    row = album_row(album_id)
    if not row:
        tracks = album_tracks(album_id)
        row = [album_id, tracks[0]["album"], tracks[0]["artist"]] if tracks else None
    if not row:
        return {"review": "", "why": "none"}
    text, why = review_lookup(row[2], row[1], album_id, again=again)
    return {"review": text, "why": why}


def warmer():
    """Every album made ready before it is opened, newest first: first every cover (at each size) and track list, which
    are quick, then Wikipedia's reviews, which take a few seconds each. Then it waits for the next scan."""
    done_scan = None
    while True:
        try:
            scan = library["scan"]
            if not library["albums"] or scan == done_scan:
                time.sleep(60)
                continue
            albums = list(library["albums"])
            with db() as c:
                have = {r[0] for r in c.execute("select id from tracks where scan = ?", (str(scan),))}
            for a in albums:
                if library["scan"] != scan:
                    break
                try:
                    if a[4] and not os.path.exists(cover_path(a[4], 300)):
                        cover_file(a[4], 300)
                    if a[0] not in have:
                        album_tracks(a[0])
                except Exception:
                    pass
                crawl_state["warmed"] = crawl_state.get("warmed", 0) + 1
            for a in albums:
                if library["scan"] != scan:
                    break
                if review_of(a[2], a[1], fetch=False) is None:
                    try:
                        review_of(a[2], a[1], album_id=a[0])
                    except Exception:
                        pass
                    time.sleep(4)  # gently: Music & Artist Information's service and Wikipedia turned the first, faster pass away
            else:
                done_scan = scan
        except Exception as e:
            note_error(f"warmer: {type(e).__name__}: {e}"[:200])
            time.sleep(30)


def tidy(text):
    """Text as Music & Artist Information hands it over: lines broken at 80 characters, paragraphs by blank lines."""
    paras = re.split(r"\n\s*\n", (text or "").replace("\r", ""))
    out = []
    for p in paras:
        p = re.sub(r"\s*\n\s*", " ", p).strip()
        head = re.match(r"^(.*?)\s*[-=]{3,}$", p) or re.match(r"^=+\s*(.*?)\s*=+$", p)  # Wikipedia's section headings, underlined
        if head:
            p = "§ " + head.group(1).strip() if head.group(1).strip() else ""
        elif p and not p.startswith("§") and len(p) < 60 and len(p.split()) <= 6 and p[0].isupper() and not re.search(r"[.!?:;,\"'”’)\]]$", p):
            p = "§ " + p  # a sub-heading that came without its underline ("Critical reception"): a line no sentence ends
        if p:
            out.append(p)
    return "\n\n".join(out)


def story(name, again=False):
    """Wikipedia's whole story of an artist (through Music & Artist Information) and why there is none, as review_lookup:
    (text, why). Asked with their MusicBrainz id when the profile has it, so a namesake's story doesn't come instead."""
    with db() as c:
        got = c.execute("select story, fetched from stories where k = ?", (key(name),)).fetchone()
    if got and (got[0] and time.time() - got[1] < STALE or not again and not got[0] and time.time() - got[1] < NOTHING_AGAIN):
        return got[0], "" if got[0] else "none"
    if HAVE.get("mai") is False:
        return "", "no-mai"
    mbid = ((get_profile(name)[0] or {}).get("mb") or {}).get("mbid") or ""
    text = ""
    try:
        for lang in mai_langs():
            text = tidy(rpc("", "musicartistinfo", "biography", f"artist:{name}", *([f"mbid:{mbid}"] if mbid else []), f"lang:{lang}", timeout=25).get("biography") or "")
            if text:
                break
    except Exception as e:
        MAI_FAILED[0] += 1
        note_error(f"story, {name}: {type(e).__name__}: {e}"[:200])
        return "", "failed"
    text = re.sub(r"<[^>]+>", "", text)
    with db_lock, db() as c:
        c.execute("insert or replace into stories values (?,?,?)", (key(name), text, time.time()))
    return text, "" if text else "none"


LASTFM_TAIL = re.compile(r"\s*\(?\s*Read more on Last\.?fm[\s\S]*$", re.I)
MANY_NAMED = re.compile(r"^There (?:are|is) (?:at least )?(\d+|two|three|four|five|six|seven|eight|nine|ten)\b[^.\n]*?\b(?:named|called|with the name|by the name)\b[^\n]*?[.:]\s*", re.I)
NUMBER_WORDS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}


def story_parts(text):
    """A story that says it's about several artists of one name (Last.fm's "There are at least 2 bands named Whale Fall."):
    (its opening line, one piece per artist), so the house can say which is theirs. ("", []) when it isn't one, or its
    pieces can't be told apart for certain (then it's shown whole)."""
    body = LASTFM_TAIL.sub("", text or "").strip()
    m = MANY_NAMED.match(body)
    if not m:
        return "", []
    n = int(m.group(1)) if m.group(1).isdigit() else NUMBER_WORDS[m.group(1).lower()]
    rest = body[m.end():].strip()
    numbered = [x.strip() for x in re.split(r"(?:^|\s)\(?\d{1,2}[).]\s+", rest) if x.strip()]  # "1) ... 2) ..."
    if re.match(r"\(?1[).]\s", rest) and len(numbered) >= 2:
        return m.group(0).strip(), numbered
    paras = [x.strip() for x in re.split(r"\n\s*\n|\n", rest) if x.strip()]
    return (m.group(0).strip(), paras) if len(paras) == n and n >= 2 else ("", [])


def story_mark(part):  # a piece of a story known again by its opening words, whatever else changes
    return key(part[:80])


def story_reply(name, text, why):
    """/api/story: the story, and when it covers several artists of the name its pieces and which is the house's."""
    lead, parts = story_parts(text)
    mark = (kv_get("story-picks", {}) or {}).get(key(name), "")
    pick = next((i for i, x in enumerate(parts) if story_mark(x) == mark), None) if mark else None
    return {"story": text, "why": why, "lead": lead, "parts": parts, "pick": pick}


def story_pick(req):
    """Which of a story's artists of the name is the house's (the others never shown again); undo: all of them again."""
    name = str(req.get("name") or "").strip()[:200]
    if not name:
        return {"error": "no name"}
    picks = dict(kv_get("story-picks", {}) or {})
    if req.get("undo"):
        picks.pop(key(name), None)
    else:
        part = str(req.get("part") or "")
        if not part.strip():
            return {"error": "no part"}
        picks[key(name)] = story_mark(part)
    kv_set("story-picks", picks)
    return {"ok": True}


cover_cache = {}


STAGE_PHOTOS = os.path.join(HERE, "stage-photos.json")


def venue_picture(venue, place, artist, rng):
    """A picture for a show's spread: a stage, any stage (small rooms, lights and gear, no recognisable faces), from
    stage-photos.json, chosen by hand from Wikimedia Commons. (url, credit)"""
    try:
        photos = json.load(open(STAGE_PHOTOS))["photos"]
        p = rng.choice(photos)
        return p["url"], p["credit"]
    except Exception:
        return "", ""


# ───────────────────────── the shelves' people: their birthdays, and the days they died ─────────────────────────
# ───────────────────────── artist radio: a station of one ─────────────────────────
ASIDE = re.compile(r"[(\[][^)\]]*\b(live|remix|mix|demo|edit|version|instrumental|acoustic|session|take)\b|^\s*(intro|outro|interlude|untitled|skit|reprise)\b|\b(interlude|reprise)\s*$", re.I)


def album_word(a):  # an album as one record, whoever it's filed under: "Mogwai Young Team (Remastered)" is "Young Team (Deluxe)"
    return copies("", re.sub(re.escape(a[2]), "", a[1], flags=re.I))


# ───────────────────────── who an artist is ─────────────────────────
# One identity for each artist, wherever names are matched: the house's MusicBrainz id for the name (its profile's,
# chosen by the shelves' records or by you, Who this is). Names alone kept being taken for one another (a namesake's
# single filed under Ida played as Ida's; Kramer the producer as a French dance act; Idaho's plays as Ida's), each
# mended where it showed. Now a kin list's entry is known by its id, a name given two ids is nobody's, and an album
# filed under a name is doubted only on evidence it's another's (album_doubt).
def house_ids():
    """The house's artists (and those it has looked up): folded name → MusicBrainz id."""
    def make():
        out = {}
        for d, _, _ in list(profiles.values()):
            m = ((d or {}).get("mb") or {}).get("mbid")
            if m and d.get("name"):
                out[autoplay.fold(d["name"])] = m
        return out
    return ap_cached("house_ids", 600, make)


def same_title(title, titles):
    """Whether a title is among a record list's (ap_title_key's), "Frigid Stars" as "Frigid Stars LP"."""
    t = ap_title_key(title)
    return bool(t) and any(t == x or (min(len(t), len(x)) >= 6 and (t in x or x in t)) for x in titles)


ENSEMBLE = re.compile(r"^(and )?(his |her |the )?(quintet|quartet|trio|sextet|septet|octet|nonet|band|group|orchestra|big band|ensemble|experience|combo|all stars|allstars|and friends|friends|singers|choir|players|revue)\b")


def album_doubt(a, tracks=None):
    """Whether an album filed under an artist is someone else's of that name: None (theirs, or nothing says otherwise)
    or (why, detail). Only with evidence, never a guess (years alone aren't: archival live sets and reissues come long
    after a band ends): ("namesake", what MusicBrainz calls the other one) when MusicBrainz lists it under another of
    the name and not under theirs; ("credited", the name) when its own songs credit someone whose name begins with
    theirs (Ida Tangjerd on "WHATEVER", filed under Ida), not an ensemble of theirs (the Miles Davis Quintet). An
    album in their own record list (MusicBrainz's, by the house's id) is always theirs."""
    if doubt_key(a) in set(kv_get("misfiled_ok", []) or []):
        return None  # you said it's theirs
    d = get_profile(a[2])[0] or {}
    mbid = (d.get("mb") or {}).get("mbid")
    if mbid:
        own = {ap_title_key(g.get("title")) for g in d.get("rgs") or []} | (ap_titles(mbid) or set())
        if same_title(a[1], own):
            return None
        try:
            others = lms_qobuz.mb_releases(a[2], kept_only=True) or []
        except Exception:
            others = []
        for i, what, titles in others:
            if i != mbid and same_title(a[1], {ap_title_key(t) for t in titles}):
                return ("namesake", what or "")
    name = autoplay.fold(a[2])
    try:
        songs = tracks if tracks is not None else album_tracks(a[0])
    except Exception:
        songs = []
    with lib_lock:
        shelf = set(library["artists"])
    for t in songs:
        for part in match.credit_parts(t.get("artist") or ""):
            f = autoplay.fold(part)
            if f.startswith(name + " ") and not ENSEMBLE.match(f[len(name) + 1:]) and key(part) not in shelf:
                return ("credited", part.strip())
    return None


def doubt_key(a):
    return key(a[2]) + "|" + ap_title_key(a[1])


def misfiled_ok(req):
    """You say an album is the artist's after all: never doubted again (kept by artist and title, through rescans)."""
    with lib_lock:
        a = next((x for x in library["albums"] if x[0] == int(req.get("id") or 0)), None)
    if not a:
        return {"error": "no such album"}
    kept = kv_get("misfiled_ok", []) or []
    if doubt_key(a) not in kept:
        kv_set("misfiled_ok", kept + [doubt_key(a)])
    return {"ok": True}


misfiled_state = {"at": 0, "list": [], "busy": False}


def misfiled_scan():
    with lib_lock:
        albums = list(library["albums"])
    out = []
    for a in albums:
        mbid = ((get_profile(a[2])[0] or {}).get("mb") or {}).get("mbid")
        if mbid:
            ap_titles(mbid)  # their whole record list asked for (in the background), so their own are known for sure
        why = album_doubt(a)
        if why:
            out.append({"id": a[0], "title": a[1], "artist": a[2], "year": a[3], "why": why[0], "detail": why[1]})
    return out


def misfiled():
    """Albums on the shelves that look like a namesake's (album_doubt), for you to look at (Settings, House); nothing
    is moved. Looked for in the background (every album's songs: a while, the first time after a scan), hourly."""
    if time.time() - misfiled_state["at"] > 3600 and not misfiled_state["busy"] and library_ready():
        misfiled_state["busy"] = True

        def run():
            try:
                misfiled_state["list"], misfiled_state["at"] = misfiled_scan(), time.time()
            except Exception as e:
                note_error(f"misfiled: {type(e).__name__}: {e}"[:200])
            finally:
                misfiled_state["busy"] = False
        threading.Thread(target=run, daemon=True).start()
    ok = set(kv_get("misfiled_ok", []) or [])
    with lib_lock:
        here = {a[0]: a for a in library["albums"]}
    return {"misfiled": [x for x in misfiled_state["list"] if x["id"] in here and doubt_key(here[x["id"]]) not in ok], "looking": misfiled_state["busy"]}


def plays_by(artist):
    """The log's plays of one artist's songs: [(title, outcome)]. Theirs alone, credited with others or not ("Ida &
    Low"), never another's with the name inside theirs: a search for "%Ida%" took Idaho's plays (and Florida's) as
    Ida's (2026-12-14)."""
    try:
        lc = sqlite3.connect(f"file:{LOG_DB}?mode=ro", uri=True, timeout=5)
        rows = lc.execute("select title, outcome, artist from plays where artist like ?", (f"%{artist}%",)).fetchall()
        lc.close()
    except Exception:
        return []
    return [(t, o) for t, o, a in rows if key(a) == key(artist) or key(artist) in {key(x) for x in match.credit_parts(a or "")}]


def song_artist(credit, album_artist):
    """Who a song of an artist's own album is by, as a queue says it: its credit when it names them ("Low feat. …") or
    another artist on the shelves (a guest's song), else the album's artist: a credit that only lists the band's members
    is the band's (MONO's songs came as "Tamaki-Yasunori Takada-Yoda-Takaakira "Taka" Gore", 2026-12-15)."""
    credit = (credit or "").strip()
    if not credit or key(album_artist) in key(credit):
        return credit or album_artist
    names = split_artists(credit)  # takes the library's lock itself
    with lib_lock:
        known = any(key(x) in library["artists"] for x in names)
    return credit if known else album_artist


def best_tracks(artist, n, rng, not_from=(), full=False):
    """An artist's tracks from the shelves for a radio's start: whole songs (no interludes, live cuts, remixes or demos),
    the hearted, the starred and the often finished first, never two from one album; a little chance in the order."""
    with lib_lock:
        mine = [a for a in library["albums"] if key(a[2]) == key(artist)]
    mine = [a for a in mine if not album_doubt(a)]  # a namesake's record filed under the name isn't theirs
    with db() as c:
        marks = {k: (h, r) for k, h, r in c.execute("select k, heart, rating from marks where kind = 'track'")}
        bans = {(k, kk) for k, kk in c.execute("select kind, k from bans")}
    heard = Counter()
    for title, outcome in plays_by(artist):
        heard[track_word(title)] += 1 if outcome == "finished" else -1 if outcome == "skipped" else 0
    mine = [a for a in mine if album_word(a) not in not_from]
    studio = [a for a in mine if not re.search(r"\blive\b|^\d{4}-\d\d-\d\d", a[1], re.I)] or mine  # live albums (and dated tapes) only when there is nothing else
    found = []
    for a in studio:
        for t in album_tracks(a[0]):
            if not (100 <= t["duration"] <= 900) or ASIDE.search(t["title"]) or banned(dict(t, album=t.get("album") or a[1], albumartist=a[2]), bans):
                continue
            h, r = marks.get(copies(t.get("artist") or a[2], a[1]) + "|" + track_word(t["title"]), (0, 0))
            album = album_word(a)
            found.append((6 * h + r + min(heard[track_word(t["title"])], 5) + rng.random() * 3, album, track_word(t["title"]), t["id"],
                          dict(t, track_id=t["id"], artist=song_artist(t.get("artist"), a[2]), album=a[1], album_id=a[0]) if full else None))
    found.sort(key=lambda x: -x[0])
    out, albums, songs = [], set(), set()
    for _, album, song, tid, row in found:
        if album not in albums and song not in songs:  # never two from one album, nor one song twice
            out.append(row if full else tid)
            albums.add(album)
            songs.add(song)
        if len(out) == n:
            break
    return out


def artist_radio(req):
    """Artist radio, as a station of one: three or four of their best tracks from different albums, with one each from
    three or four artists like them on the shelves (Qobuz's similar artists, MusicBrainz's ties: members' other bands
    and the like) between, then the room's radio carries on from all of them."""
    artist, player = (req.get("artist") or "").strip(), req.get("player") or ""
    if not artist or not lms_qobuz.PLAYER.match(player):
        return {"error": "no artist or room"}
    rng = random.Random()
    theirs = best_tracks(artist, 4, rng)
    if not theirs:
        return {"error": f"none of {artist}'s songs in your library to start from"}
    with lib_lock:
        shelf = {k: a["name"] for k, a in library["artists"].items()}
    d = profiles.get(key(artist), ({},))[0] or {}
    kin = [x["name"] for x in (d.get("qobuz") or {}).get("similar", [])] + [r.get("name") or "" for r in (d.get("mb") or {}).get("rels") or []]
    kin = [shelf[key(x)] for x in dict.fromkeys(kin) if key(x) in shelf and key(x) != key(artist)]
    rng.shuffle(kin)
    others, names = [], []
    with lib_lock:
        theirs_albums = {album_word(a) for a in library["albums"] if key(a[2]) == key(artist)}
    for name in kin:
        got = best_tracks(name, 1, rng, theirs_albums)  # never one of their own albums filed under a member's name
        if got:
            others += got
            names.append(name)
        if len(others) == 4:
            break
    order = theirs[:2]  # two of theirs, then one like them and one of theirs in turn
    for i in range(max(len(theirs) - 2, len(others))):
        order += others[i:i + 1] + theirs[2 + i:3 + i]
    if req.get("dry"):  # what it would queue, played nowhere
        got = {}
        for t in order:
            x = (rpc("", "titles", "0", "1", f"track_id:{t}", "tags:al").get("titles_loop") or [{}])[0]
            got[t] = f"{x.get('artist')} – {x.get('title')} ({x.get('album')})"
        return {"ok": True, "would": [got[t] for t in order], "kin": names}
    rpc(player, "playlistcontrol", "cmd:load", "track_id:" + ",".join(str(t) for t in order))
    return {"ok": True, "tracks": len(order), "kin": names}


def focuses(req=None):
    """The house's kept focuses (the Albums page's combined filters, named): read, or replaced with {"list": […]}."""
    if req is not None:
        keep = [{"name": str(f.get("name") or "").strip()[:40], "f": {k: [str(v)[:40] for v in (vs or [])][:40] for k, vs in (f.get("f") or {}).items() if isinstance(vs, list)}}
                for f in req.get("list") or [] if isinstance(f, dict) and str(f.get("name") or "").strip()][:50]
        kv_set("focuses", keep)
    return {"list": kv_get("focuses", [])}


def heard_albums():
    """When each album was last played and how often, from the listening log: {copies key: [last, plays]} (Focus's Listening)."""
    out = {}
    try:
        lc = sqlite3.connect(f"file:{LOG_DB}?mode=ro", uri=True, timeout=5)
        for artist, album, last, n in lc.execute("select artist, album, max(started), count(*) from plays where album != '' group by artist, album"):
            k = copies(artist or "", album or "")
            if k not in out or last > out[k][0]:
                out[k] = [round(last), n + (out[k][1] if k in out else 0)]
        lc.close()
    except Exception:
        pass
    return out


def album_plays(album_id):
    """An album's listening, from the log (every pressing of it): each listen, newest first, as History groups them (its
    tracks one after another in one room, a start again before a track could have run its course joined to it), and how
    often each track was heard (begun and played past half a minute, or to the end): {listens [{t, room, who, n}],
    tracks {track word: plays}, plays, last}."""
    a = album_row(album_id)
    if not a:
        return {"error": "no such album"}
    k = copies(a[2], a[1])
    try:
        lc = sqlite3.connect(f"file:{LOG_DB}?mode=ro", uri=True, timeout=5)
        rows = [r for r in lc.execute("select started, room, title, artist, album, outcome, played, duration, who from plays where lower(album) = lower(?) order by started",
                                      (a[1],)).fetchall() if copies(r[3] or "", r[4] or "") == k]
        lc.close()
    except Exception:
        return {"listens": [], "tracks": {}, "plays": 0, "last": 0}
    heard, listens, last = [], [], None
    for started, room, title, artist, album, outcome, played, duration, who in rows:
        if last and last[1] == room and track_word(last[2]) == track_word(title) and started - last[0] < (last[7] or 0) + 120:
            continue  # begun again: the same listen
        last = (started, room, title, artist, album, outcome, played, duration, who)
        if outcome == "finished" or (played or 0) >= 30:
            heard.append(last)
    tracks = Counter(track_word(r[2]) for r in heard)
    for r in heard:
        cur = listens[-1] if listens else None
        if cur and cur["room"] == (r[1] or "") and r[0] - cur["_end"] < 1800:
            cur["_titles"].add(track_word(r[2]))
            cur["_end"] = r[0] + (r[7] or 0)
        else:
            listens.append({"t": round(r[0]), "room": r[1] or "", "who": r[8] or "", "_titles": {track_word(r[2])}, "_end": r[0] + (r[7] or 0)})
    out = [{"t": x["t"], "room": x["room"], "who": x["who"], "n": len(x["_titles"])} for x in reversed(listens)]
    return {"listens": out[:100], "tracks": dict(tracks), "plays": len(out), "last": out[0]["t"] if out else 0}


def play_albums(req):
    """A mix from a set of albums (a Focus): one whole song from each of up to twelve of them, drawn at random, then the
    room's radio carries on."""
    player, ids = req.get("player") or "", [int(i) for i in req.get("ids") or [] if str(i).lstrip("-").isdigit()]
    if not lms_qobuz.PLAYER.match(player) or not ids:
        return {"error": "nothing to play"}
    rng = random.Random()
    rng.shuffle(ids)
    with db() as c:
        bans = {(k, kk) for k, kk in c.execute("select kind, k from bans")}
    picks = []
    for i in ids[:30]:
        songs = [t for t in album_tracks(i) if 100 <= t["duration"] <= 900 and not ASIDE.search(t["title"]) and not banned(t, bans)]
        if songs:
            picks.append(rng.choice(songs)["id"])
        if len(picks) == 12:
            break
    if not picks:
        return {"error": "no songs to start from"}
    rpc(player, "playlistcontrol", "cmd:load", "track_id:" + ",".join(str(t) for t in picks))
    return {"ok": True, "tracks": len(picks)}


def people_on_shelves():
    """The individuals behind the shelves: each solo artist, and each member of each band (MusicBrainz's): {mbid: (name,
    the artist on the shelves whose records they are, whether as a member)}. Bands themselves are not born and do not die."""
    with lib_lock:
        shelf = dict(library["artists"])
    out = {}
    for k, a in shelf.items():
        mb = (profiles.get(k, ({},))[0] or {}).get("mb") or {}
        if mb.get("type") == "Person" and mb.get("mbid"):
            out[mb["mbid"]] = (a["name"], a["name"], False)
        elif mb.get("mbid"):
            for r in mb.get("rels") or []:
                if r.get("type") == "member of band" and r.get("dir") == "backward" and r.get("mbid"):
                    out.setdefault(r["mbid"], (r.get("name") or "", a["name"], True))
    return out


def lifedates_loop():
    """Each of the shelves' people's birth and death dates, from MusicBrainz at its pace (a few an hour once all are
    known): the living asked again every three months."""
    time.sleep(240)
    while True:
        try:
            people = people_on_shelves()
            with db() as c:
                have = {m: (died, fetched) for m, died, fetched in c.execute("select mbid, died, fetched from life_dates")}
            todo = [m for m in people if m not in have or (not have[m][0] and have[m][1] < time.time() - 90 * 86400)]
            crawl_state["people_left"] = len(todo)
            if not todo:
                time.sleep(6 * 3600)
                continue
            for m in todo[:100]:
                got = mb_get(f"artist/{m}", inc="url-rels")
                if not got.get("id"):
                    continue
                life = got.get("life-span") or {}
                wd = next(((r.get("url") or {}).get("resource") or "" for r in got.get("relations") or [] if r.get("type") == "wikidata"), "")
                with db_lock, db() as c:
                    c.execute("insert or replace into life_dates values (?,?,?,?,?,?)", (m, got.get("name") or people[m][0], life.get("begin") or "",
                              life.get("end") or "", wd if got.get("type") == "Person" else "", time.time()))
                crawl_state["people_left"] -= 1
        except Exception as e:
            note_error(f"people: {type(e).__name__}: {e}"[:200])
            time.sleep(300)


def member_weight(band, mbid, name, credited=0):
    """How much a band's member is the band (0.1–1), from what the band's profile already holds: a founding member, one
    in for much of the band's life, one its story names, or one credited on the house's albums counts fully; one
    MusicBrainz marks "additional" (Mazzy Star's touring players) hardly. MusicBrainz often leaves the years out (every
    Steely Dan member's): then the story decides (it names Becker and Fagen, never Royce Jones, a backing singer)."""
    mb = (band or {}).get("mb") or {}
    rows = [r for r in mb.get("rels") or [] if r.get("type") == "member of band" and r.get("dir") == "backward" and r.get("mbid") == mbid]
    if not rows:
        return 1.0
    yr = lambda x: int(x) if str(x or "").isdigit() else None
    b0, b1 = yr(mb.get("begin")), yr(mb.get("end")) or (None if mb.get("ended") else int(time.strftime("%Y")))
    c, share = 0.2, None  # nothing known
    if b0 and b1 and b1 >= b0:
        spans = {(yr(r.get("begin")) or b0, yr(r.get("end")) or b1) for r in rows if yr(r.get("begin")) or yr(r.get("end"))}
        if spans:
            share = min(1.0, sum(max(0, min(e, b1) - max(s, b0)) + 1 for s, e in spans) / (b1 - b0 + 1))
            c = share
    starts = [yr(r.get("begin")) for r in rows if yr(r.get("begin"))]
    if any(r.get("original") for r in rows) or (b0 and starts and min(starts) <= b0 + 1):
        # a founding member (MusicBrainz's mark, or in from the band's first year: Mogwai's 1995 band, its 1996 four);
        # one gone within a year or two only partly (Brendan O'Hare's 1997 wasn't founding; Low's first bassist left in a year)
        c = max(c, 1.0 if share is None or share >= 0.25 else 0.6)
    # the band's story: named in full at its head (the founders, as Steely Dan's opening names Becker and Fagen) or
    # again and again, they are the band; named once in passing (Fleetwood Mac's names nearly everyone), a little
    n = match.loose(name or "")
    if n:
        for text in ((band.get("qobuz") or {}).get("bio") or "", (band.get("wiki") or {}).get("extract") or ""):
            told = match.loose(text).count(n)
            if n in match.loose(text[:400]) or told >= 3:
                c = max(c, 0.9)
            elif told:
                c = max(c, 0.6 if told == 2 else 0.4)
    if credited >= 2:
        c = max(c, 0.8)
    elif credited == 1:
        c = max(c, 0.4)
    if any("additional" in (r.get("attrs") or []) for r in rows):
        c = min(c, 0.2)  # MusicBrainz's word for a supporting member
    return round(0.1 + 0.9 * c, 3)


def people_story(md, today, rng):
    """One of the shelves' people born on this date (living) or who died on it: the artists most played and the round
    numbers first, a band's member by how much they are the band (member_weight). With their Wikipedia portrait and
    opening; a solo artist without one wears their artist picture, a member without one isn't chosen."""
    people = people_on_shelves()
    with db() as c:
        rows = {m: (n, b, d, w) for m, n, b, d, w in c.execute("select mbid, name, born, died, wikidata from life_dates")}
    plays = Counter()
    try:
        lc = sqlite3.connect(f"file:{LOG_DB}?mode=ro", uri=True, timeout=5)
        for artist, n in lc.execute("select artist, count(*) from plays where started > ? group by artist", (time.time() - 365 * 86400,)):
            for x in split_artists(artist or ""):
                plays[key(x)] += n
        lc.close()
    except Exception:
        pass
    credited = Counter()  # how many of the house's albums credit each person (MusicBrainz's credits, as kept)
    with db() as c:
        for (data,) in c.execute("select data from credits"):
            for m in set(re.findall(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", data or "")):
                credited[m] += 1
    found = []
    for m, (name, artist, member) in people.items():
        if m not in rows:
            continue
        n, born, died, wd = rows[m]
        for kind, date in (("born", born), ("died", died)):
            if len(date) == 10 and date[5:] == md and (kind == "died" or not died):
                years = int(today[:4]) - int(date[:4])
                if years > 0:
                    round_ = 25 if years % 10 == 0 else 10 if years % 5 == 0 else 0
                    # a band's member counts by how much they are the band (member_weight): Becker and Fagen fully,
                    # Steely Dan's backing singer Royce Jones hardly (he led Discover on 2026-12-15)
                    core = member_weight(profiles.get(key(artist), ({},))[0] or {}, m, n or name, credited[m]) if member else 1.0
                    weight = (1 + plays[key(artist)]) * core + round_ * core
                    found.append((weight, kind, m, n or name, artist, member, date, years, born, died, wd))
    if not found:
        return None
    # drawn by weight; a member is shown only with a picture of their own (else the band's photo sat under their name:
    # Becker and Fagen as Royce Jones), so the draw goes on to the next until one has, or to none
    pool, tries = list(found), 0
    while pool and tries < 6:
        tries += 1
        pick = rng.choices(pool, weights=[f[0] for f in pool])[0]
        pool.remove(pick)
        w, kind, m, name, artist, member, date, years, born, died, wd = pick
        wiki = {}
        try:
            wiki = part_wiki({"wikidata": wd}) if wd else {}
        except Exception:
            pass
        own = wiki.get("image") if wiki.get("w", 0) >= 400 else ""
        if member and not own:
            continue
        d = profiles.get(key(artist), ({},))[0] or {}
        return {"kind": kind, "name": name, "artist": artist, "member": member, "date": date, "years": years,
                "born": born[:4], "died": died[:4], "pic": own or pick_photo(dict(d, name=artist)) or wiki.get("image") or "",
                "text": (wiki.get("extract") or "")[:600], "others": len(found) - 1}
    return None


def released_on(a, rgs, md):
    """The date an album on the shelves first came out, when it fell on this month and day ("MM-DD"); else None. Its
    release group is the one of its own title, asides and all ("Yoshimi Battles the Pink Robots (Live at the OKC Zoo…)"
    is another record; only the shelf copy's own "(Deluxe Edition)" is let go), the record itself before a demo or live
    take of the same name, and never one dated more than a year after the album's own year: a reissue, a live take or a
    new recording of the same name is not the day it came out."""
    full = match.loose
    year = int(a[3]) if str(a[3] or "").isdigit() else None
    # a year's grace: tags often carry the year it was recorded, the one before it came out
    dated = [g for g in rgs if len(g.get("date") or "") == 10 and not (year and int(g["date"][:4]) > year + 1)]
    own = [g for g in dated if full(g.get("title")) == full(a[1])]  # its very title, asides and all
    if not own:  # else its title without the shelf copy's own aside ("(Deluxe Edition)")
        own = [g for g in dated if full(g.get("title")) == lms_qobuz.plain(a[1])]
    own = [g for g in own if not g.get("extra")] or own  # the record itself before a demo, live or compilation of its name
    # the kind it is before an earlier one of its name: an album isn't the EP it was named after (The Lumineers' 2009 EP
    # made their 2012 album "seventeen years ago today", 2026-12-15); only an EP on the shelves is taken as the EP
    want = ("EP", "Single") if (library.get("types") or {}).get(a[0]) == "ep" else ("Album",)  # the house's tag (release_kind)
    own = [g for g in own if (g.get("type") or "Album") in want] or own
    first = min(own, key=lambda g: g["date"], default=None)  # the earliest of its own title: the original
    return first["date"] if first and first["date"][5:] == md else None


MONTHS = {m: i + 1 for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"])}


def says_other_day(text, date):
    """Whether an album's write-up names another release day in the same year as date ("released on December 27,
    1979" against MusicBrainz's 1979-12-20): then "this day" isn't sure, and the cover tells another album's. The
    write-up's day said under the headline had contradicted it (QA 2026-12-20)."""
    days = set()
    for m in re.finditer(r"\b(january|february|march|april|may|june|july|august|september|october|november|december) (\d{1,2}),? (\d{4})\b|\b(\d{1,2}) (january|february|march|april|may|june|july|august|september|october|november|december),? (\d{4})\b", (text or "").lower()):
        mon, day, yr = (m.group(1), m.group(2), m.group(3)) if m.group(1) else (m.group(5), m.group(4), m.group(6))
        if yr == date[:4]:
            days.add("%s-%02d-%02d" % (yr, MONTHS[mon], int(day)))
    return bool(days) and date not in days


def cover_stories():
    """Discover's cover, a new one each day: an album on the shelves released on this date (MusicBrainz's dates, from the
    profiles), a show in the Archive collections recorded on this date, and a record not heard lately. Each is drawn so
    the same day gives the same stories."""
    today = time.strftime("%Y-%m-%d")
    if cover_cache.get("day") == today:
        return cover_cache["data"]
    saved = os.path.join(DATA, "cover-today.json")  # the day's cover, the same all day, restarts and all
    try:
        with open(saved) as f:
            got = json.load(f)
        if got.get("date") == today and got.get("stories"):
            cover_cache.update(day=today, data=got)
            return got
    except (OSError, ValueError):
        pass
    md, rng = today[5:], random.Random("cover" + today)
    with lib_lock:
        albums = list(library["albums"])
    stories = []
    # on this day: the shelves' albums whose release fell on this date
    dated = []
    for a in albums:
        d = profiles.get(key(a[2]), ({},))[0] or {}
        date = released_on(a, d.get("rgs") or [], md)
        if date:
            dated.append((a, date))
    dated.sort(key=lambda x: (not x[0][4], x[1]))  # with a cover first
    pool = [x for x in dated if x[0][4]] or dated
    while pool:
        a, date = pool.pop(rng.randrange(len(pool)))
        try:
            review = review_of(a[2], a[1], album_id=a[0]) or ""  # fetched now if the background pass has not reached it
        except Exception:
            review = ""
        if says_other_day(review, date):  # its own write-up says another day: another album's day, if there is one
            continue
        stories.append({"kind": "day", "album_id": a[0], "title": a[1], "artist": a[2], "art": a[4], "date": date, "years": int(today[:4]) - int(date[:4]),
                        "text": review.split("\n\n")[0][:600] if review else "", "others": len(dated) - 1})
        break
    # the shelves' people: a birthday, or the day one of them died
    try:
        st = people_story(md, today, rng)
        if st:
            stories.append(st)
    except Exception as e:
        note_error(f"cover people: {type(e).__name__}: {e}"[:200])
    # on this night: a show from the plugin's collections recorded on this date (its identifier carries the date)
    try:
        cols = rpc("", "pref", "plugin.archivelma:collections", "?").get("_p2") or []
        if cols:
            q = "collection:(" + " OR ".join(cols) + f") AND identifier:*-{md}*"
            got = get_json("https://archive.org/advancedsearch.php?" + urllib.parse.urlencode(
                [("q", q), ("fl[]", "identifier"), ("fl[]", "title"), ("fl[]", "creator"), ("fl[]", "date"), ("fl[]", "venue"), ("fl[]", "coverage"), ("rows", "200"), ("output", "json")]), timeout=30)
            shows = [x for x in got.get("response", {}).get("docs", []) if str(x.get("date", ""))[5:10] == md]
            mine = [x for x in shows if key(x.get("creator") if isinstance(x.get("creator"), str) else (x.get("creator") or [""])[0]) in library["artists"]]
            if shows:
                x = rng.choice(mine or shows)
                creator = x.get("creator") if isinstance(x.get("creator"), str) else (x.get("creator") or [""])[0]
                bg, credit = venue_picture(x.get("venue") or "", x.get("coverage") or "", creator, rng)
                stories.append({"kind": "night", "bg": bg, "credit": credit, "id": x["identifier"], "title": x.get("title") or "", "artist": creator, "venue": x.get("venue") or "",
                                "place": x.get("coverage") or "", "date": str(x.get("date"))[:10], "years": int(today[:4]) - int(str(x.get("date"))[:4]),
                                "image": f"https://archive.org/services/img/{x['identifier']}", "others": len(shows) - 1})
    except Exception as e:
        note_error(f"cover night: {type(e).__name__}: {e}"[:200])
    # record of the day: one not heard lately, with a cover and, where there is one, a review
    pool, lately = [a for a in albums if a[4] and a[5] > 30], False
    try:
        c = sqlite3.connect(f"file:{LOG_DB}?mode=ro", uri=True, timeout=5)
        heard = {copies(r[0] or "", r[1] or "") for r in c.execute("select artist, album from plays where started > ?", (time.time() - 90 * 86400,))}
        c.close()
        unheard = [a for a in pool if copies(a[2], a[1]) not in heard]
        lately = bool(heard and unheard)  # "not heard lately" only says something once the house has been listening
        pool = unheard or pool
    except Exception:
        pass
    for a in rng.sample(pool, min(25, len(pool))):
        review = review_of(a[2], a[1], fetch=False) or ""
        if review or a is pool[-1]:
            stories.append({"kind": "record", "album_id": a[0], "title": a[1], "artist": a[2], "art": a[4], "year": a[3], "text": review.split("\n\n")[0][:600], "lately": lately})
            break
    else:
        if pool:
            a = rng.choice(pool)
            stories.append({"kind": "record", "album_id": a[0], "title": a[1], "artist": a[2], "art": a[4], "year": a[3], "text": "", "lately": lately})
    out = {"date": today, "stories": stories}
    if stories:
        cover_cache.update(day=today, data=out)
        with open(saved + ".tmp", "w") as f:
            json.dump(out, f, ensure_ascii=False)
        os.replace(saved + ".tmp", saved)
    return out


STUDIO = re.compile(r"producer|mixing|engineer|recording|remix|master|programming|edit", re.I)  # the studio's work, not the playing
NOT_MUSIC = re.compile(r"copyright|publish|legal|misc|booking|manage|label|liner|photo|design|art direction|illustrat|composer|lyricist|writer", re.I)
credit_index = [0, []]


def credit_people(albums, artists, profs):
    """The people the shelves' credits share, each with one song (or, for a producer, one record) for each of the
    shelves' artists they worked with, leaving out their own records and their band's. Three kinds, the most telling
    first: "guest", an artist on the shelves playing on another's record; "player", a session hand (who played, not who
    engineered or mixed); "producer", only one with a name of their own (on the shelves, or producing five or more of its
    artists). Kept an hour (it reads every album's credits)."""
    if time.time() - credit_index[0] < 3600:
        return credit_index[1]
    if not profs:  # who is in which band comes from the profiles: without them, a band's own would count as outside work
        return []
    by_key = {copies(a[2], a[1]): a for a in albums if key(a[2]) not in NOT_ARTISTS}
    members = {k: {key(r.get("name")) for r in (d.get("mb") or {}).get("rels", []) if r.get("type") in ("member of band", "is person")}
               for k, d in profs.items() if k in artists}
    plain = lambda s: match.squash(match.fold(s))
    shelved = {plain(k) for k in artists}
    who, names = {}, {}
    with db() as c:
        rows = c.execute("select k, data from credits").fetchall()
    for k, data in rows:
        a = by_key.get(k)
        if not a:
            continue
        try:
            d = json.loads(data)
        except ValueError:
            continue
        ak = key(a[2])
        for t in d.get("tracks") or []:
            for p in t.get("people") or []:
                if not (isinstance(p, list) and len(p) > 2 and p[1]) or NOT_MUSIC.search(p[2] or ""):
                    continue
                pk = key(p[0])
                if plain(pk) == plain(ak) or pk in members.get(ak, ()) or ak in members.get(pk, ()):
                    continue
                names[p[1]] = p[0]
                on = who.setdefault(p[1], {}).setdefault(ak, {"artist": a[2], "played": {}, "studio": {}})
                side = on["studio" if STUDIO.search(p[2]) else "played"]
                side.setdefault((a[0], a[1], a[3], tuple(a[8] or ()), t.get("n"), t.get("title") or ""), []).append(p[2])
    out = []
    for mbid, on in who.items():
        guest = plain(key(names[mbid])) in shelved
        played = {ak: v for ak, v in on.items() if v["played"]}
        studio = {ak: v for ak, v in on.items() if v["studio"]}
        if guest and played or len(played) >= 2:  # an artist on the shelves on one other's record is a connection already
            kind, use = ("guest" if guest else "player"), played
        elif len(studio) >= 2 and (guest or len(studio) >= 5):
            kind, use = "producer", studio
        else:
            continue
        rows = []
        for ak, v in use.items():
            if kind == "producer":  # a record, not a song: the album they worked on most
                albums_ = Counter((x[0], x[1], x[2], x[3]) for x in v["studio"])
                (aid, title, year, genres), _ = albums_.most_common(1)[0]
                roles = sorted({r for x, rs in v["studio"].items() if x[0] == aid for r in rs})
                rows.append({"artist": v["artist"], "album_id": aid, "album": title, "year": year, "genres": list(genres), "song": "", "n": 0, "roles": roles})
            else:  # a song: the one they did most on
                x, roles = max(v["played"].items(), key=lambda kv: len(kv[1]))
                rows.append({"artist": v["artist"], "album_id": x[0], "album": x[1], "year": x[2], "genres": list(x[3]), "song": x[5], "n": x[4], "roles": sorted(set(roles))})
        out.append({"kind": kind, "name": names[mbid], "mbid": mbid, "on": rows})
    credit_index[:] = [time.time(), out]
    return out


def leap(rows):
    """How far a connection reaches: genres that don't overlap, and the years between its records (0 to 2)."""
    best = 0
    for i, x in enumerate(rows):
        for y in rows[i + 1:]:
            gx, gy = set(x["genres"]), set(y["genres"])
            apart = 1 - len(gx & gy) / len(gx | gy) if gx and gy else 0.5
            years = min(abs((x["year"] or 0) - (y["year"] or 0)), 30) / 30 if x["year"] and y["year"] else 0
            best = max(best, apart + years)
    return best


def credit_links(albums, artists, profs, links, rng, today):
    """Discover's connections, chosen once a day: four people the shelves' credits share (two of its own artists on
    each other's records, a session player, a producer with a name; nobody again for ninety days), each reaching as
    far as it can (genres and decades apart). Without credits, MusicBrainz's ties between artists on the shelves."""
    kept = kv_get("connections_day", {})
    if kept.get("date") == today and kept.get("picks"):
        return kept["picks"]
    seen = {m: d for m, d in (kv_get("connections_seen", {}) or {}).items() if d > time.strftime("%Y-%m-%d", time.localtime(time.time() - 90 * 86400))}
    people = credit_people(albums, artists, profs)
    fresh = [p for p in people if p["mbid"] not in seen] or people  # all shown lately: start round again
    # each with the three records that reach furthest apart; the people whose reach is widest first, in steps, so a
    # day's choice isn't always the same few
    cands = [dict(p, on=sorted(p["on"], key=lambda r: -leap([r] + [x for x in p["on"] if x is not r]))[:3], more=max(0, len(p["on"]) - 3)) for p in fresh]
    rng.shuffle(cands)
    cands.sort(key=lambda p: -round(leap(p["on"]) * 2) / 2)
    picks = []
    for kind, n in (("guest", 2), ("player", 1), ("producer", 1)):
        picks += [p for p in cands if p["kind"] == kind][:n]
    picks += [p for p in cands if p not in picks][:4 - len(picks)] if picks else []  # a kind missing: the next widest
    if not picks:  # no credits (switched off, or not gathered yet): the ties between artists, the unusual first
        ties = [l for l in links if l["type"] != "member of band"] + [l for l in links if l["type"] == "member of band"]
        picks = [dict(l, kind="band") for l in ties[:6]]
    for p in picks:
        if p.get("mbid"):
            seen[p["mbid"]] = today
    if picks:  # nothing to choose from yet (the shelves still loading): chosen again next time
        kv_set("connections_seen", seen)
        kv_set("connections_day", {"date": today, "picks": picks})
    return picks


beyond_asking = set()


def conn_beyond(pick, artists):
    """Where a connection leads off the shelves: two records the person worked on that the house doesn't have, by the
    artists they worked with most (a long collaboration says more than a one-off), one an artist. Their MusicBrainz
    credits are asked for in the background the first time; until then, nothing."""
    if not pick.get("mbid") or not artists:  # the shelves not loaded yet (a restart): what they hold can't be told apart
        return []
    p = person(pick["mbid"], pick["name"], local=True)
    if p.get("pending"):
        if pick["mbid"] not in beyond_asking:
            beyond_asking.add(pick["mbid"])
            threading.Thread(target=lambda: person(pick["mbid"], pick["name"]), name="connections", daemon=True).start()
        return []
    work = [w for w in p.get("work") or [] if not w["owned"] and w.get("artist") and key(w["artist"]) not in artists and key(w["artist"]) not in NOT_ARTISTS and key(w["artist"]) not in [key(pick["name"])] + key(pick["name"]).split()  # theirs as "Eno"
            and w.get("type") not in ("Single", "EP", "Broadcast") and not re.search(r"\b(live|demo|session|bootleg|single|remix|ep|tribute)\b", w["title"], re.I)]
    for w in work:
        w["roles"] = [r for r in w["roles"] if not NOT_MUSIC.search(r)]
    work = [w for w in work if w["roles"]]
    # their kind of work first: a producer's records produced, a player's played on
    fits = lambda w: any(bool(STUDIO.search(r)) == (pick["kind"] == "producer") and not re.search(r"additional|assistant", r, re.I) for r in w["roles"])
    often = Counter(key(w["artist"]) for w in work)
    out, had = [], set()
    for w in sorted(work, key=lambda w: (not fits(w), -often[key(w["artist"])], not w.get("group"), w.get("date") or "9999")):
        if key(w["artist"]) not in had:
            had.add(key(w["artist"]))
            out.append({k: w.get(k) for k in ("title", "artist", "date", "cover", "roles")})
        if len(out) == 2:
            break
    return out


def conn_photo(pick, profs):
    """A connection's picture: one of the shelves' own artists wears their profile's; anyone else, their Wikidata
    portrait, once their credits have been looked up (conn_beyond asks)."""
    d = profs.get(key(pick.get("name") or ""))
    if d and pick.get("kind") == "guest":
        return pick_photo(d, "thumb") or ""
    if not pick.get("mbid"):
        return ""
    return person(pick["mbid"], pick["name"], local=True).get("photo") or ""


def home():
    """The Discover page's makings. Rotation and rediscoveries come from the listening log; the rest from the profiles."""
    now = time.time()
    with lib_lock:
        albums, artists = library["albums"], library["artists"]
    today = time.strftime("%Y-%m-%d")
    rng = random.Random(today)
    plays = []
    try:
        c = sqlite3.connect(f"file:{LOG_DB}?mode=ro", uri=True, timeout=5)
        plays = c.execute("select artist, album, started, outcome, played, library from plays where started > ?", (now - 60 * 86400,)).fetchall()
        c.close()
    except Exception:
        pass
    week = Counter(key(p[0]) for p in plays if p[2] > now - 14 * 86400 and (p[3] == "finished" or (p[4] or 0) > 60))
    rotation = [artists[k]["name"] for k, _ in week.most_common(30) if k in artists][:12]
    heard_albums = {copies(p[0], p[1]) for p in plays}
    back = []
    seen = set()
    for p in sorted(plays, key=lambda p: -p[2]):
        k = copies(p[0], p[1])
        if k in seen:
            continue
        seen.add(k)
        hit = next((a[0] for a in albums if copies(a[2], a[1]) == k), None)
        if hit:
            back.append(hit)
        if len(back) >= 16:
            break
    local = {a[0] for a in albums if a[9] in ("local", "vinyl")}
    own_heard = [i for i in back if i in local]  # the house's own files heard lately: what Bliss Mixer can start from
    pool = [a for a in albums if a[4] and a[5] > 60 and copies(a[2], a[1]) not in heard_albums]
    rediscover = [a[0] for a in rng.sample(pool, min(18, len(pool)))] if heard_albums else []  # a house not yet listening has nothing to rediscover
    profs = {k: v[0] for k, v in list(profiles.items())}
    # the artist of the day: one on the shelves with a picture and a story, and more than one album
    candidates = sorted(k for k, d in profs.items() if k in artists and artists[k]["albums"] >= 2 and pick_photo(d) and ((d.get("wiki") or {}).get("extract") or (d.get("qobuz") or {}).get("bio")))
    kept = kv_get("spotlight", {})  # the artist of the day, chosen once and kept all day, however the shelves shift meanwhile
    if kept.get("date") == today and key(kept.get("name", "")) in artists:
        spotlight = kept["name"]
    else:
        spotlight = artists[rng.choice(candidates)]["name"] if candidates else ""
        kv_set("spotlight", {"date": today, "name": spotlight})
    # connections: two artists on the shelves that MusicBrainz ties together
    links, done = [], {}
    for k, d in profs.items():
        if k not in artists:
            continue
        for r in (d.get("mb") or {}).get("rels", []):
            other = key(r.get("name"))
            if other not in artists or other == k:
                continue
            pair = frozenset((k, other))  # each pair once, whichever way round and however many roles MusicBrainz lists (keyboard, piano)
            if pair in done:
                had = done[pair]
                had["attrs"] = had["attrs"] + [x for x in r.get("attrs", []) if x not in had["attrs"]]
                continue
            done[pair] = {"a": artists[k]["name"], "b": artists[other]["name"], "type": r.get("type"), "dir": r.get("dir"), "attrs": list(r.get("attrs", []))}
            links.append(done[pair])
    rng.shuffle(links)
    # beyond the shelves: who the artists in rotation (or, before there's listening, forty on the shelves) are most alike
    # to, by Squatchmix's own rules (kin): the house's leans and bans, the famous it passed on left out, at most three put
    # down to any one artist in rotation
    shelved_profs = sorted(k for k in profs if k in artists)
    base = rotation or [artists[k]["name"] for k in rng.sample(shelved_profs, min(40, len(shelved_profs)))]
    try:
        beyond = kin(base, 24, cap=3)
        if len(beyond) < 16:  # the seeds agree on few: the closest to one of them after
            had = {b["name"] for b in beyond}
            beyond += [b for b in kin(base, 40, agree=1, cap=2) if b["name"] not in had][:24 - len(beyond)]
    except Exception as e:
        note_error(f"beyond your library: {type(e).__name__}: {e}"[:200])
        beyond = []
    # round numbers: the shelves' albums turning 10, 20, 25, 30, 40, 50… this month (MusicBrainz's release months), oldest first
    month, rounds = today[:7], {}
    for a in albums:
        if not a[4]:
            continue
        d = profs.get(key(a[2])) or {}
        g = next((g for g in d.get("rgs") or [] if len(g["date"]) >= 7 and lms_qobuz.plain(g["title"]) == lms_qobuz.plain(a[1])), None)
        if g and g["date"][5:7] == month[5:7]:
            age = int(month[:4]) - int(g["date"][:4])
            if age >= 10 and (age % 10 == 0 or age in (25, 75)):
                rounds.setdefault(age, []).append(a[0])
    round_ = [{"age": age, "albums": ids[:18]} for age, ids in sorted(rounds.items(), reverse=True)]
    decades = sorted({a[3] // 10 * 10 for a in albums if a[3] >= 1950})
    decade = rng.choice(decades) if decades else 0
    genres = sorted({g for a in albums for g in a[8]})
    return {"date": today, "rotation": rotation, "back": back, "rediscover": rediscover, "spotlight": spotlight,
            "connections": [dict(c, beyond=conn_beyond(c, artists), photo=conn_photo(c, profs)) for c in credit_links(albums, artists, profs, links, rng, today)], "beyond": beyond, "round": round_, "decade": decade,
            "decade_albums": [a[0] for a in rng.sample([a for a in albums if a[3] // 10 * 10 == decade and a[4]], min(18, sum(1 for a in albums if a[3] // 10 * 10 == decade and a[4])))] if decade else [],
            "genre": rng.choice(genres) if genres else "", "kexp": kexp_front(rotation, rng),
            "sounds": {"seeds": own_heard[:3], "albums": sounds_front(own_heard)} if HAVE.get("bliss") and own_heard else None,
            "a1001": album_1001()}


# where an add came from that counts as the squatch's find (the app's foundVia): a search, Lyrion's own menus or
# Settings are the house's own finds, never noted
FOUND_VIA = {"discover", "artist", "album", "genre", "label", "person", "show", "log", "playing", "record", "explored", "away", "past", "squatchmix"}
KEEP_DAYS = 14  # an album added within this of Squatchmix bringing its artist in is Squatchmix's find


def record_link(req):
    """The house's word on two records the matching can't settle (bad or different data on two services): a service's
    record on an artist's page "is one of mine" (taken as that album on the shelves, so not listed again), or "not the
    same record" (listed, though the matching took it as one of the shelves'). By the artist, the service record's key and
    the shelves' album's: a rescan or the service renaming its copy doesn't undo it. "forget" lets the matching decide again."""
    what, who, svc, album = req.get("what"), str(req.get("who") or "")[:200], str(req.get("svc") or "")[:300], str(req.get("album") or "")[:300]
    if what not in ("same", "apart", "forget") or not who or not svc:
        return {"error": "what, who and svc"}
    links = [l for l in kv_get("record_links", []) or [] if not (l["who"] == who and l["svc"] == svc)]
    if what != "forget":
        links.append({"who": who, "svc": svc, "album": album, "same": what == "same", "title": str(req.get("title") or "")[:300], "at": time.time()})
    kv_set("record_links", links)
    return {"ok": True, "links": links}


def vinyl_link(req):
    """A record on the shelf and its digital album, as the house says: "album" (that one, by its key), "none" (no digital
    copy, whatever the matching thinks), or "forget" (the matching decides again). By Discogs's release id."""
    rid, what = str(req.get("record") or "")[:20], req.get("what")
    if not rid.isdigit() or what not in ("album", "none", "forget"):
        return {"error": "record and what"}
    links = dict(kv_get("vinyl_links", {}) or {})
    if what == "forget":
        links.pop(rid, None)
    else:
        a = album_row(int(req.get("album") or 0)) if what == "album" else None
        if what == "album" and not a:
            return {"error": "no such album"}
        links[rid] = copies(a[2], a[1]) if a else ""
    kv_set("vinyl_links", links)
    payload["version"] += 1  # the records come again with it, now (not after the half minute profiles wait)
    payload["at"] = 0
    return {"ok": True}


def squatch_keep(artist, album):
    """An album added whose artist Squatchmix brought in from beyond the library in the last KEEP_DAYS: a keep, noted
    with what led there (the station, the seeds it was like, the lists), however the album was added. The station's
    name, or None. (Dakota Suite came on Chill, "like Early Day Miners", and was kept two minutes later; the find
    said Discover, 2026-12-15.)"""
    if not artist or not album:
        return None
    with db() as c:
        row = c.execute("select station, like, sources from ap_picks where k = ? and at > ? order by at desc limit 1",
                        (key(split_artists(artist)[0] if split_artists(artist) else artist), time.time() - KEEP_DAYS * 86400)).fetchone()
    if not row:
        return None
    with db_lock, db() as c:
        c.execute("insert or ignore into ap_keeps values (?,?,?,?,?,?,?)", (key(split_artists(artist)[0]), album, artist, time.time(), row[0], row[1], row[2]))
    ap_cache.pop("kept", None)
    st = next((x for x in station_rows() if x["key"] == row[0]), None)
    return st["name"] if st else ""


def keeps_backfill():
    """Once: albums added before Squatchmix noted what it brought (ap_picks), matched to its reasons as History keeps
    them (ap_why, the log's song at that address) within KEEP_DAYS before the add: keeps, the station the one whose
    seeds the reason names most. The find is said to be Squatchmix's."""
    if kv_get("keeps-backfilled"):
        return
    try:
        lc = sqlite3.connect(f"file:{LOG_DB}?mode=ro", uri=True, timeout=5)
        by_url = {u: a for u, a in lc.execute("select url, artist from plays where url like '%://%'")}
        lc.close()
    except Exception:
        return
    with db() as c:
        whys = c.execute("select url, at, why from ap_why").fetchall()
        finds = c.execute("select k, artist, album, at from found").fetchall()
    stations = station_rows()
    n = 0
    for k, artist, album, at in finds:
        a = key((split_artists(artist) or [artist])[0])
        hit = [(t, w) for u, t, w in whys if at - KEEP_DAYS * 86400 < t < at and w.startswith(("New to you", "Heard before", "Further out"))
               and key((split_artists(by_url.get(u) or "") or [""])[0]) == a]
        if not hit:
            continue
        t, w = max(hit)
        tail = w.split(": like ", 1)[1] if ": like " in w else ""
        like = [x.strip() for x in tail.split(" and ") if x.strip() and not re.match(r"\d+ more", x.strip())]
        best = max(stations, key=lambda st: sum(1 for x in like if key(x) in {key(y) for y in st["seeds"]}), default=None)
        st = best["key"] if best and any(key(x) in {key(y) for y in best["seeds"]} for x in like) else ""
        with db_lock, db() as c:
            c.execute("insert or ignore into ap_keeps values (?,?,?,?,?,?,?)", (a, album, artist, at, st, json.dumps(like), "[]"))
            c.execute("update found set via = 'squatchmix', place = ? where k = ?", (best["name"] if st else "", k))
        n += 1
    kv_set("keeps-backfilled", {"at": time.time(), "keeps": n})
    ap_cache.pop("kept", None)


def ap_kept(station):
    """The artists the house kept after this station brought them in (ap_keeps): its light seeds (autoplay.KEPT)."""
    def make():
        out = {}
        with db() as c:
            for k, artist, st in c.execute("select k, artist, station from ap_keeps where at > ?", (time.time() - 365 * 86400,)):
                out.setdefault(st or "", []).append(split_artists(artist)[0] if split_artists(artist) else artist)
        return out
    return list(dict.fromkeys(ap_cached("kept", 600, make).get(station or "", [])))


def note_found(artist, album, req):
    """An album just added from something the squatch showed: noted once (the first find stands), with where. One whose
    artist Squatchmix brought in lately is Squatchmix's find (squatch_keep), whichever page it was added from."""
    via = str(req.get("via") or "")
    kept = squatch_keep(artist, album)
    if kept is not None:
        req = dict(req, via="squatchmix", place=kept)
        via = "squatchmix"
    if via not in FOUND_VIA or not album:
        return
    with db_lock, db() as c:
        c.execute("insert or ignore into found values (?,?,?,?,?,?)", (copies(artist or "", album), artist or "", album, time.time(), via, str(req.get("place") or "")[:120]))


def found_list():
    """The squatch's finds, newest first: [key, artist, album, when, via, place]."""
    with db() as c:
        return {"found": [list(r) for r in c.execute("select k, artist, album, at, via, place from found order by at desc")]}


def qobuz(req):
    action, term, player = req.get("action"), (req.get("term") or "").strip()[:120], req.get("player") or PLAYER
    if not lms_qobuz.PLAYER.match(player) or not (term or req.get("qid")):
        return {"error": "no such player or nothing to ask"}
    if not svc():
        return {"error": "Lyrion has no streaming plugin", "releases": [], "artists": []}
    if action not in ("search", "songs", "play", "queue", "keep", "aplay", "aqueue", "akeep"):
        return {"error": "unknown action"}
    if action == "songs":  # songs by name on the service, the banned left out: [{title, artist, album, url, cover}]
        with db() as c:
            keys = {(k, kk) for k, kk in c.execute("select kind, k from bans")}
        return {"songs": [x for x in svc().songs(term, player) if not (keys and banned({"artist": x["artist"], "title": x["title"]}, keys))]}
    if action in ("queue", "aqueue"):  # at the end of what you chose: before the radio's picks yet to play
        out = {}
        placed = queue_mgr.add_next(queue_ctx(), player, lambda: out.update(svc().act(dict(req, term=term), player)), "end")
        return out if out else placed
    out = svc().act(dict(req, term=term), player)
    if action in ("keep", "akeep") and out.get("result") == "added":  # on the shelves now, not after Lyrion's scan
        joining(out.get("artist") or "", out.get("album") or "", req.get("year"), req.get("cover"))
        note_found(out.get("artist") or req.get("artist") or "", out.get("album") or req.get("album") or "", req)
    return out


# ───────────────────────── marks, lyrics, history, new releases, rooms ─────────────────────────
def marks():
    """Every heart, rating and tag, for the app to hold: {kind: {key: [heart, rating, [tags]]}}."""
    out = {}
    with db() as c:
        for kind, k, heart, rating, tags in c.execute("select kind, k, heart, rating, tags from marks"):
            out.setdefault(kind, {})[k] = [heart or 0, rating or 0, json.loads(tags or "[]")]
    return out


def mark(req):
    """Sets what is given of an album's, track's or artist's heart, rating and tags; a mark left empty is dropped."""
    kind, k = req.get("kind"), (req.get("key") or "")[:300]
    if kind not in ("album", "track", "artist") or not k:
        return {"error": "nothing to mark"}
    with db_lock, db() as c:
        row = c.execute("select heart, rating, tags from marks where kind = ? and k = ?", (kind, k)).fetchone() or (0, 0, "[]")
        heart = int(bool(req["heart"])) if "heart" in req else row[0]
        rating = max(0, min(5, int(req["rating"]))) if "rating" in req else row[1]
        tags = sorted({t.strip()[:40] for t in req["tags"] if t.strip()})[:20] if "tags" in req else json.loads(row[2] or "[]")
        if heart or rating or tags:
            c.execute("insert or replace into marks values (?,?,?,?,?,?)", (kind, k, heart, rating, json.dumps(tags), time.time()))
        else:
            c.execute("delete from marks where kind = ? and k = ?", (kind, k))
    return {"ok": True, "mark": [heart, rating, tags]}


def lyrics(artist, title, album, duration):
    """A song's lyrics from LRCLIB, synced when it has them: {"synced": "[mm:ss.xx] line…", "plain"}, kept a month (a miss a week)."""
    k = hashlib.sha1(f"{key(artist)}|{key(title)}".encode()).hexdigest()
    with db() as c:
        got = c.execute("select data, fetched from lyrics where k = ?", (k,)).fetchone()
    if got:
        data = json.loads(got[0])
        if time.time() - got[1] < (STALE if data.get("plain") or data.get("synced") else 7 * 86400):
            return data
    data = {}
    query = {"artist_name": artist, "track_name": re.sub(r"\s*[(\[].*?[)\]]", "", title).strip() or title}
    try:
        q = dict(query, album_name=album, duration=int(duration)) if album and duration else query
        hit = get_json(LRCLIB + "get?" + urllib.parse.urlencode(q), timeout=10)
    except Exception:
        try:  # nothing for that exact album and length: the best match by name
            found = get_json(LRCLIB + "search?" + urllib.parse.urlencode(query), timeout=10)
            hit = next((f for f in found if f.get("syncedLyrics")), found[0] if found else {})
        except Exception:
            hit = {}
    data = {"synced": hit.get("syncedLyrics") or "", "plain": hit.get("plainLyrics") or "", "instrumental": bool(hit.get("instrumental"))}
    with db_lock, db() as c:
        c.execute("insert or replace into lyrics values (?,?,?)", (k, json.dumps(data), time.time()))
    return data


def history(days):
    """What the listening log has heard in the last days, newest first, with the library's album where it has it."""
    with lib_lock:
        by_copy = {copies(a[2], a[1]): a for a in library["albums"]}
    try:
        c = sqlite3.connect(f"file:{LOG_DB}?mode=ro", uri=True, timeout=5)
        rows = c.execute("select started, room, title, artist, album, outcome, played, duration, who, library, url from plays where started > ? order by started desc limit 6000",
                         (time.time() - days * 86400,)).fetchall()
        c.close()
    except Exception:
        return {"plays": []}
    # one listen, however often the log saw it start: a track begun again in the same room before it could have run its
    # course (a restart, a re-queue, the radio refilling) joins the earlier start: its time added, the better ending kept.
    # A track played through and then played again is two listens.
    rank = {"finished": 4, "skipped": 3, "replaced": 2, "stopped": 1, "cut": 0}
    merged = []
    for r in reversed(rows):  # oldest first
        r = list(r)
        prev = merged[-1] if merged else None
        if (prev and prev[1] == r[1] and key(prev[2]) == key(r[2]) and key(prev[3]) == key(r[3])
                and r[0] - prev[0] < (prev[7] or 0) + 120 and not (prev[5] == "finished" and (prev[6] or 0) >= 0.9 * (prev[7] or 1))):
            prev[6] = min((prev[6] or 0) + (r[6] or 0), max(prev[7] or 0, r[7] or 0) or 1e9)
            if rank.get(r[5], 0) > rank.get(prev[5], 0):
                prev[5] = r[5]
            continue
        merged.append(r)
    rows = list(reversed(merged))
    whys = ap_whys(rows)
    out = []
    for started, room, title, artist, album, outcome, played, duration, who, lib, url in rows:
        a = by_copy.get(copies(artist or "", album or ""))
        out.append({"t": round(started), "room": room or "", "title": title or "", "artist": artist or "", "album": album or "", "outcome": outcome or "",
                    "played": round(played or 0), "duration": round(duration or 0), "who": who or "", "library": lib, "album_id": a[0] if a else None, "art": a[4] if a else "",
                    "url": url if streaming.by_url(url) and not a else "",  # a Qobuz album not on the shelves: keepable
                    "why": whys.get((url, started), ""),
                    "src": url or "",  # the song itself, to spin again from History
                    "tid": TRACK_BY_URL.get(url or "", 0)})  # the library's song (its address), rated on its row
        out[-1]["rating"] = TRACK_RATINGS.get(out[-1]["tid"], 0)
    return {"plays": out}


def heard_new(days=30):
    """Discover's "Worth a closer look": artists from beyond the library you've let play right through two or more times
    in the last month, each as the album of theirs heard most, with its cover. A song not skipped once is no
    recommendation; one artist let play again and again is (Chad, 2026-12-21: albums, not songs, and a stronger signal)."""
    by = {}
    for x in history(days)["plays"]:
        if not x["url"] or x["library"] or x["outcome"] != "finished" or not x["artist"] or not x["album"]:
            continue
        if x["duration"] and x["played"] < 0.8 * x["duration"]:
            continue
        e = by.setdefault(key(x["artist"]), {"artist": x["artist"], "n": 0, "last": 0, "albums": Counter(), "url": {}})
        e["n"] += 1
        e["last"] = max(e["last"], x["t"])
        e["albums"][x["album"]] += 1
        e["url"].setdefault(x["album"], x["url"])
    out = []
    for e in sorted(by.values(), key=lambda e: (-e["n"], -e["last"])):
        if e["n"] < 2:
            continue
        alb = e["albums"].most_common(1)[0][0]
        out.append({"artist": e["artist"], "album": alb, "n": e["n"], "cover": heard_cover(e["url"][alb], e["artist"], alb)})
        if len(out) == 16:
            break
    return {"albums": out}


def heard_cover(url, artist="", album=""):
    """An album's cover for Worth a closer look: Lyrion's for the song while it still has it, else the service's release
    (as an album off the shelves finds it). Kept once found, so the service is asked once per record; none found, asked
    again after six hours."""
    k = "heard-cover3:" + key(artist) + "|" + key(album)
    got = kv_get(k)
    if isinstance(got, list) and (got[0] or time.time() - got[1] < 6 * 3600):
        return got[0]
    art = ""
    try:
        rows = rpc("", "songinfo", "0", "100", "url:" + url, "tags:K").get("songinfo_loop") or []
        art = next((r["artwork_url"] for r in rows if isinstance(r, dict) and r.get("artwork_url")), "")
        if not art and artist and album and svc():
            art = (away_album(artist, album, PLAYER) or {}).get("cover") or ""
    except Exception as e:
        note_error(f"worth a closer look: cover: {type(e).__name__}: {e}"[:200])
        return ""
    kv_set(k, [art, time.time()])
    return art


def ap_whys(rows):
    """Why autoplay chose each play it chose: the reason kept when it put that song in a queue, the latest put in before
    the play began and within a day of it. Plays autoplay didn't choose have none."""
    urls = {r[10] for r in rows if r[10]}
    if not urls or not rows:
        return {}
    try:
        with db() as c:
            got = {}
            for u, at, w in c.execute("select url, at, why from ap_why where at > ? order by at", (min(r[0] for r in rows) - 86400,)):
                if u in urls:
                    got.setdefault(u, []).append((at, w))
    except sqlite3.Error:
        return {}
    out = {}
    for r in rows:
        best = None
        for at, w in got.get(r[10], ()):
            if at <= r[0] + 5 and r[0] - at < 86400:
                best = w
        if best:
            out[(r[10], r[0])] = best
    return out


def afterwork(req):
    """The after-work record (Home Assistant's 4:20 mix): a record added to the shelves in the last two weeks that the
    listening log has never heard (nor judged before). "pick" chooses it (announced at 4:15), "another" chooses again
    from the rest, "play" plays the one chosen, whole and in order, in a room; it is then remembered for the verdict."""
    what, player = req.get("what") or "play", req.get("player") or ""
    if not lms_qobuz.PLAYER.match(player):
        return {"error": "no such room"}
    offer = kv_get("afterwork_offer") or {}
    if what == "play" and offer.get("id") and time.time() - offer.get("at", 0) < 3600:
        a = [offer["id"], offer["title"], offer["artist"]]
    else:
        with lib_lock:
            albums = list(library["albums"])
        judged = kv_get("afterwork_judged", {})
        passed = set(offer.get("passed", [])) | {offer.get("id")} if what == "another" else set()  # those already turned down today
        newest = []  # each record as the version that came in last (a new pressing of an old one is what's new): [id, title, artist, when]
        for e in albums:
            if e[11] > time.time() - 14 * 86400:
                v = next((x for x in e[10] if x[6] and x[6] == e[11]), None)
                newest.append([v[0], v[1], e[2], e[11]] if v else [e[0], e[1], e[2], e[11]])
        try:
            c = sqlite3.connect(f"file:{LOG_DB}?mode=ro", uri=True, timeout=5)
            heard = {copies(r[0] or "", r[1] or "") for r in c.execute("select artist, album from plays where started > ?", (time.time() - 30 * 86400,))}
            c.close()
        except Exception:
            return {"error": "the listening log can't be read"}
        newest = [v for v in newest if str(v[0]) not in judged and copies(v[2], v[1]) not in heard and v[0] not in passed]
        if not newest:
            return {"error": "nothing else new and unheard in your library" if passed else "nothing new and unheard in your library"}
        a = random.choice(newest)
        kv_set("afterwork_offer", {"id": a[0], "title": a[1], "artist": a[2], "at": time.time(), "passed": sorted(x for x in passed if x)})
    if what == "play":
        rpc(player, "playlist", "shuffle", "0")  # a record plays in its order
        rpc(player, "playlistcontrol", "cmd:load", f"album_id:{a[0]}")
        kv_set("afterwork", {"id": a[0], "title": a[1], "artist": a[2], "player": player, "at": time.time()})
        kv_set("afterwork_offer", None)
    return {"ok": True, "id": a[0], "title": a[1], "artist": a[2]}


def afterwork_verdict(req):
    """Stay or go for the after-work record: staying keeps it off the after-work list for good; going takes it off the
    shelves as Remove does (its files moved to music-removed, never deleted)."""
    cur, verdict = kv_get("afterwork"), req.get("verdict")
    if not cur or verdict not in ("stay", "go"):
        return {"error": "nothing to judge"}
    out = {"ok": True, "title": cur["title"], "artist": cur["artist"], "verdict": verdict}
    if verdict == "go":
        done = remove_album(int(cur["id"]), cur["player"])
        if done.get("error"):
            return dict(out, ok=False, error=done["error"])
    judged = kv_get("afterwork_judged", {})
    judged[str(cur["id"])] = verdict
    kv_set("afterwork_judged", judged)
    kv_set("afterwork", None)
    return out


def keep_from_log(req):
    """A Qobuz album the log heard, added to the library (a Qobuz favourite), by one of its tracks."""
    url, player = req.get("url") or "", req.get("player") or PLAYER
    if backend_ma.ON and req.get("via") == "playing":  # the song playing: a favourite of its own (Your songs; a Spotify like), its album left as it is
        return backend_ma.keep_song(url)
    if backend_ma.ON:  # a song the log heard: its album added to Music Assistant's library
        out = backend_ma.SERVICE.keep_track(player, url)
        if out.get("result") == "added":
            joining(out.get("artist") or req.get("artist") or "", out.get("album") or req.get("album") or "", req.get("year"), out.get("cover") or req.get("cover"))
            note_found(out.get("artist") or req.get("artist") or "", out.get("album") or req.get("album") or "", req)
        return out
    service = streaming.by_url(url)
    if not service or not re.fullmatch(r"\w+://\d+\.\w+", url) or not lms_qobuz.PLAYER.match(player):
        return {"error": "not a streamed track"}
    out = service.keep_track(player, url)
    if out.get("result") == "added":
        joining(out.get("artist") or req.get("artist") or "", out.get("album") or req.get("album") or "", req.get("year"), req.get("cover"))
        note_found(out.get("artist") or req.get("artist") or "", out.get("album") or req.get("album") or "", req)
    return out


def morning_loop():
    """The day's front page made at five in the morning, so the first look of the day doesn't wait for it."""
    while True:
        now = time.localtime()
        at = time.mktime((now.tm_year, now.tm_mon, now.tm_mday, 5, 0, 0, 0, 0, -1))
        if at <= time.time():
            at = time.mktime((now.tm_year, now.tm_mon, now.tm_mday + 1, 5, 0, 0, 0, 0, -1))  # tomorrow's five o'clock, summer time or not
        time.sleep(max(60, at - time.time()))
        try:
            warm_the_day()
        except Exception as e:
            note_error(f"morning: {type(e).__name__}: {e}"[:200])


HOME = {"day": "", "at": 0, "body": None, "building": False}
home_lock = threading.Lock()


def home_kept():
    """Discover's makings, kept: the last one answered at once (each day's picks are seeded by the date, so they hold
    all day), made again in the background when it's ten minutes old; the day's first visit, or the first after a
    start, waits for one to be made (and anyone else asking meanwhile waits for that same one)."""
    today = time.strftime("%Y-%m-%d")
    if HOME["body"] is not None and HOME["day"] == today:
        if time.time() - HOME["at"] > 600 and not HOME["building"]:
            HOME["building"] = True
            threading.Thread(target=make_home, name="home", daemon=True).start()
        return HOME["body"]
    return make_home()


def make_home(force=False):
    with home_lock:
        today = time.strftime("%Y-%m-%d")
        try:
            if not force and HOME["body"] is not None and HOME["day"] == today and time.time() - HOME["at"] < 60:
                return HOME["body"]  # made while this one waited its turn
            body = dict(home(), new=new_releases())
            with lib_lock:
                loaded = bool(library["albums"])
            if loaded:  # one made while the library is still coming in isn't kept
                HOME.update(day=today, at=time.time(), body=body)
            return body
        finally:
            HOME["building"] = False


def home_loop():
    """Discover made ahead: as soon as the library is in after a start (the first visit after an update shouldn't wait),
    then every half hour."""
    while True:
        try:
            with lib_lock:
                loaded = bool(library["albums"])
            if loaded:
                make_home(force=True)
                time.sleep(1800)
                continue
        except Exception as e:
            note_error(f"Discover made ahead: {type(e).__name__}: {e}"[:200])
        time.sleep(15)


# ───────────────────────── 1001 Albums: the house's project, the album of the day ─────────────────────────
# The 1001 Albums plugin holds the house's username (its settings); the project is read where the plugin reads it,
# 1001albumsgenerator.com's own API, and kept an hour: today's album, how far the project has come, its genres and
# where to find it. On the shelves already, it opens its own page; else its page from the streaming service.
A1001 = {"at": 0, "data": None}


def album_1001():
    if not HAVE.get("a1001"):
        return None
    if A1001["data"] is not None and time.time() - A1001["at"] < 3600:
        return A1001["data"]
    out = None
    try:
        user = rpc("", "pref", "plugin.1001albums:username", "?", timeout=5).get("_p2") or ""
        if user:
            d = get_json("https://1001albumsgenerator.com/api/v1/projects/" + urllib.parse.quote(user))
            c = d.get("currentAlbum") or {}
            if c and not d.get("paused"):
                imgs = sorted(c.get("images") or [], key=lambda i: -(i.get("height") or 0))
                want = lms_qobuz.plain(c.get("name") or "")
                with lib_lock:
                    own = next((a[0] for a in library["albums"] if lms_qobuz.plain(a[1]) == want and loose_artist(a[2]) == loose_artist(c.get("artist") or "")), None)
                out = {"artist": c.get("artist") or "", "album": c.get("name") or "", "year": str(c.get("releaseDate") or "")[:4],
                       "image": (imgs[0].get("url") if imgs else ""), "genres": (c.get("styles") or c.get("genres") or [])[:3],
                       "day": len(d.get("history") or []) + 1, "album_id": own, "wiki": c.get("wikipediaUrl") or "",
                       "page": d.get("shareableUrl") or f"https://1001albumsgenerator.com/{urllib.parse.quote(user)}"}
            elif d.get("paused"):
                out = {"paused": True, "page": f"https://1001albumsgenerator.com/{urllib.parse.quote(user)}"}
    except Exception as e:
        note_error(f"1001 Albums: {type(e).__name__}: {e}"[:200])
        return A1001["data"]  # the last one, while the site is away
    A1001.update(at=time.time(), data=out)
    return out


# ───────────────────────── Sounds like: Bliss Mixer's ear for the house's own files ─────────────────────────
SOUNDS = {}  # album id → (when, [album ids]), a day


def sounds_like(album_ids, n=12, exclude=(), per_album=5):
    """The albums on the shelves that sound most like these: Bliss Mixer's nearest tracks (its "list", ranked by how
    alike they sound; its "mix" is a varied playlist, shuffled, no good for this) to a few songs spread through each,
    each album scored by how near its tracks came, at most two an artist; less the seeds and what's excluded. Only
    the house's own files are analysed, so streamed albums are neither seeds nor results."""
    if not HAVE.get("bliss"):
        return []
    with lib_lock:
        by = {copies(a[2], a[1]): a[0] for a in library["albums"]}
        artist_of = {a[0]: key(a[2]) for a in library["albums"]}
        main = {a[0]: a[0] for a in library["albums"]}
        for a in library["albums"]:
            for v in a[10] or []:
                main[v[0]] = a[0]
    seeds = {main.get(i, i) for i in album_ids}
    seed_keys = {k for k, i in by.items() if i in seeds}
    score = Counter()
    for i in album_ids:
        tracks = rpc("", "titles", "0", "100", f"album_id:{int(i)}", "tags:t").get("titles_loop") or []
        if not tracks:
            continue
        step = max(1, len(tracks) // per_album)
        for t in tracks[::step][:per_album]:
            got = rpc("", "blissmixer", "list", f"track_id:{t['id']}", "count:25", timeout=30).get("titles_loop") or []
            for rank, x in enumerate(got):
                k = copies(x.get("artist") or "", x.get("album") or "")
                a = by.get(k)
                if a and a not in seeds and a not in exclude and k not in seed_keys:
                    score[a] += 1 / (rank + 3)
    # by ear and by kind: an album that shares none of the house's genres with the seeds is left out, as Bliss's sound
    # alone heard Muse's Black Holes and Revelations in Seven Swans (2026-12-15); one without genres is let be
    with lib_lock:
        genres_of = {x[0]: set(x[8] or []) for x in library["albums"]}
    seed_genres = set().union(*[genres_of.get(i, set()) for i in seeds]) if seeds else set()
    out, per_artist = [], Counter()
    for a, _ in score.most_common():
        if seed_genres and genres_of.get(a) and not genres_of[a] & seed_genres:
            continue
        if per_artist[artist_of.get(a)] >= 2:
            continue
        per_artist[artist_of.get(a)] += 1
        out.append(a)
        if len(out) >= n:
            break
    return out


def sounds_like_album(album_id):
    hit = SOUNDS.get(album_id)
    if hit and time.time() - hit[0] < 86400:
        return hit[1]
    try:
        got = sounds_like([album_id])
    except Exception:
        return []
    SOUNDS[album_id] = (time.time(), got)
    return got


def sounds_front(albums_heard):
    """Discover's "Sounds like what you've been playing": seeded by the albums of the house's own files heard lately."""
    try:
        return sounds_like(albums_heard[:3], 12, per_album=2)
    except Exception:
        return []


# ───────────────────────── Live on KEXP: the sessions of the artists on the shelves ─────────────────────────
# Through the KEXP plugin's menus: Live on KEXP (2), its Search Artists (2.1) by a name; each session found opens to
# "Play Session" (its stream's own address, which lasts, in its favourites address) and its setlist. Its search matches
# within names ("Low" finds Slowdive), so only sessions by the artist themselves are kept ("Calexico and Iron & Wine"
# counts for both). Each artist asked once a month; kept in kv "kexp": {artist key: {"at", "sessions"}}.
KEXP = {}


def kexp_performer_matches(performer, name):
    performer = re.sub(r"\s*\[[^\]]*\]\s*$", "", performer or "").strip()
    if lms_qobuz.same_name(performer, name):
        return True
    return any(lms_qobuz.same_name(part, name) for part in match.credit_parts(performer))


def kexp_find(name):
    """An artist's Live on KEXP sessions: [{"artist", "date", "mins", "url", "image", "setlist", "title"}], newest first."""
    found = rpc(PLAYER, "kexp", "items", "0", "40", "item_id:2.1", f"search:{name}", "menu:1").get("item_loop") or []
    out, dates = [], set()
    for i, x in enumerate(found):
        lines = (x.get("text") or "").split("\n")
        performer, when = lines[0], lines[1] if len(lines) > 1 else ""
        if not kexp_performer_matches(performer, name):
            continue
        date, _, mins = when.partition(" \u00b7 ")
        if date in dates:
            continue  # the same day again: KEXP's "Performance & Interview Only" cut of that visit
        sub = rpc(PLAYER, "kexp", "items", "0", "60", f"item_id:2.1.{i}", f"search:{name}", "menu:1").get("item_loop") or []
        play = next((y for y in sub if y.get("type") == "audio"), None)
        pp = (play or {}).get("presetParams") or {}
        if not pp.get("favorites_url"):
            continue
        dates.add(date)
        out.append({"artist": re.sub(r"\s*\[[^\]]*\]\s*$", "", performer).strip(), "date": date, "mins": re.sub(r"\D", "", mins),
                    "url": pp["favorites_url"], "title": pp.get("favorites_title") or f"{performer} - Live on KEXP ({date})", "image": pp.get("icon") or "",
                    "setlist": [re.sub(r"^\d+\.\s*", "", (y.get("text") or "")) for y in sub if re.match(r"^\d+\.\s", y.get("text") or "")]})
    return out


def kexp_one_a_day(sessions):
    """One session a day an artist played: KEXP also publishes a "Performance & Interview Only" cut of the same visit."""
    seen, out = set(), []
    for x in sessions:
        k = (key(x.get("artist") or ""), x.get("date"))
        if k not in seen:
            seen.add(k)
            out.append(x)
    return out


def kexp_of(name):
    hit = KEXP.get(key(name or ""))
    return kexp_one_a_day(hit["sessions"]) if hit else []


def kexp_front(rotation, rng):
    """Discover's Live on KEXP: sessions of the artists in rotation first, then the newest of the rest; a dozen."""
    when = lambda s: time.mktime(time.strptime(s["date"], "%b %d, %Y")) if re.match(r"^[A-Z][a-z]{2} \d{1,2}, \d{4}$", s.get("date") or "") else 0
    spun = {key(n) for n in rotation}
    every = kexp_one_a_day([s for k, v in KEXP.items() for s in v["sessions"]])
    first = sorted((s for k, v in KEXP.items() if k in spun for s in v["sessions"][:1]), key=when, reverse=True)
    rest = sorted((s for s in every if s not in first), key=when, reverse=True)
    return (first + rest)[:12]


def kexp_loop():
    KEXP.update(kv_get("kexp", {}) or {})
    time.sleep(300)
    while True:
        try:
            if HAVE.get("kexp") and lms_qobuz.PLAYER.match(PLAYER or ""):
                with lib_lock:
                    names = [(k, a["name"]) for k, a in library["artists"].items() if k not in NOT_ARTISTS]
                n = 0
                for k, name in names:
                    if time.time() - (KEXP.get(k) or {}).get("at", 0) < 30 * 86400:
                        continue
                    try:
                        KEXP[k] = {"at": time.time(), "sessions": kexp_find(name)}
                    except Exception:
                        continue  # asked again next time round
                    n += 1
                    if n % 25 == 0:
                        kv_set("kexp", KEXP)
                    time.sleep(1)
                if n:
                    kv_set("kexp", KEXP)
                    payload["version"] += 1
                    HOME["at"] = 0  # Discover made again at the next visit, with the sessions in it
        except Exception as e:
            note_error(f"Live on KEXP: {type(e).__name__}: {e}"[:200])
        time.sleep(6 * 3600)


def kexp_play(req):
    """A session played (or put next) in a room, by its stream's address and title."""
    player, url = req.get("player") or "", req.get("url") or ""
    if not lms_qobuz.PLAYER.match(player) or not re.match(r"^https://", url):
        return {"error": "no such room or session"}
    title = (req.get("title") or "Live on KEXP")[:200]
    if req.get("how") == "insert":  # next: after the song playing and what was sent next before
        return dict(queue_mgr.add_next(queue_ctx(), player, lambda: rpc(player, "playlist", "add", url, title), "song"), result="next")
    rpc(player, "playlist", "play", url, title)
    return {"ok": True}


def warm_the_day():
    """What the front page asks for, done ahead: the cover stories (their text looked up), Discover's makings, the new
    releases, and the pictures shown at the sizes the page asks for (the stories', the artist of the day's, the faces on
    rotation)."""
    t = time.time()
    st = cover_stories()
    h = home()
    new_releases()
    for x in st.get("stories") or []:
        for u, w in ((x.get("bg"), 1600), (x.get("image"), 640), (x.get("pic"), 1600), (x.get("pic"), 640)):
            if u:
                picture(u, w)
    for name in [h.get("spotlight")] + list(h.get("rotation") or [])[:8]:
        if not name:
            continue
        if get_profile(name)[0] is None:
            build(name)
        d = get_profile(name)[0] or {}
        for url, w in ((pick_photo(d), 1600), (pick_photo(d, "thumb"), 320)):
            if url:
                picture(url, w)
    crawl_state["morning"] = f"{time.strftime('%Y-%m-%d %H:%M')}, {round(time.time() - t)} s"


def new_releases(days=200):
    """Releases from artists on the shelves that came out lately (MusicBrainz's dates), with whether the shelves have them and
    where Qobuz has them (for playing from the artist's page)."""
    since = time.strftime("%Y-%m-%d", time.localtime(time.time() - days * 86400))
    with lib_lock:
        artists, albums = dict(library["artists"]), library["albums"]
    owned = {lms_qobuz.plain(a[1]) for a in albums}
    out = []
    for k, (d, _, _) in list(profiles.items()):
        if k not in artists:
            continue
        q = {lms_qobuz.plain(r["album"]): r for r in (d.get("qobuz") or {}).get("releases", [])}
        for g in d.get("rgs") or []:
            if g["date"] < since or g["date"] > time.strftime("%Y-%m-%d", time.localtime(time.time() + 14 * 86400)):
                continue
            if set(g["extra"]) & {"Compilation", "Live", "Remix", "DJ-mix", "Demo"}:
                continue
            hit = q.get(lms_qobuz.plain(g["title"]))
            out.append({"artist": artists[k]["name"], "title": g["title"], "date": g["date"], "type": g["type"], "owned": lms_qobuz.plain(g["title"]) in owned,
                        "cover": (hit or {}).get("cover") or f"https://coverartarchive.org/release-group/{g['id']}/front-500",
                        "qobuz": {"i": hit["i"], "album": hit["album"], "artist": hit["artist"]} if hit else None})
    return sorted(out, key=lambda r: r["date"], reverse=True)[:30]


def move_room(src, dst, play=True):
    """What src is playing, moved to dst: the queue from the current track on, copied across track by track (Lyrion
    cannot always save a playlist to hand it over: it has no folder of its own for them here), then the same place in
    the track. src stops only once dst holds the whole queue; if anything is short, src plays on and nothing is lost."""
    if not (lms_qobuz.PLAYER.match(src or "") and lms_qobuz.PLAYER.match(dst or "")) or src == dst:
        return {"error": "no such rooms"}
    if backend_ma.ON:
        return backend_ma.move_queue(src, dst)
    st = rpc(src, "status", "-", "1")
    if not int(st.get("playlist_tracks") or 0):
        return {"error": "nothing to move"}
    index, at, playing = int(st.get("playlist_cur_index") or 0), float(st.get("time") or 0), st.get("mode") == "play"
    urls = [t.get("url") for t in rpc(src, "status", str(index), "500", "tags:u").get("playlist_loop") or [] if t.get("url")]
    if not urls:
        return {"error": "nothing to move"}
    rpc(dst, "playlist", "clear")
    for u in urls:
        rpc(dst, "playlist", "add", u)
    have = int(rpc(dst, "status", "-", "1").get("playlist_tracks") or 0)
    if have < len(urls):
        return {"error": f"only {have} of {len(urls)} tracks reached the other room; nothing was stopped"}
    if not play:
        return {"ok": True, "tracks": have, "dry": True}
    rpc(dst, "playlist", "index", "0")
    if at > 5:
        # the same place in the song, once the room is really playing: a Chromecast (through CastBridge) takes seconds to
        # wake, and a jump while it is still starting stops it ("Stop while still launching receiver")
        for _ in range(20):
            time.sleep(0.5)
            now = rpc(dst, "status", "-", "1")
            if now.get("mode") == "play" and float(now.get("time") or 0) > 0.5:
                rpc(dst, "time", str(int(at)))
                break
    if not playing:
        rpc(dst, "pause", "1")
    rpc(src, "stop")
    return {"ok": True, "tracks": have}


# ───────────────────────── credits: who made each album, from MusicBrainz ─────────────────────────
NOT_ROLES = {"additional", "assistant", "co", "guest", "solo", "executive", "lead", "background", "spoken vocals"}


def role_words(rel):
    """A MusicBrainz relationship as a credit reads: "guitar, bass", "lead vocals", "producer", "assistant engineer"."""
    t, attrs = rel.get("type") or "", rel.get("attributes") or []
    if t == "instrument":
        return ", ".join(a for a in attrs if a not in NOT_ROLES) or "instruments"
    if t == "vocal":
        return ", ".join(a for a in attrs if a not in ("additional", "guest", "solo")) or "vocals"
    words = {"mix": "mixing", "recording": "recording", "design/illustration": "design and illustration", "audio": "audio engineer",
             "sound": "sound engineer", "programming": "programming", "performer": "performer", "performing orchestra": "orchestra"}.get(t, t)
    for a in ("executive", "co", "assistant", "additional"):
        if a in attrs:
            words = ("co-" if a == "co" else a + " ") + words
    return words


def find_release(artist, title, ntracks, mbid, rg=None):
    """The MusicBrainz release that is this album: with its release group known (the artist's profile), that group's
    releases (a browse, far lighter for MusicBrainz than a search): the one with the same number of tracks, an official
    one, the earliest. Else those a search finds by title (and the artist's id, when the profile has it), the surest first."""
    year = lambda r: int((r.get("date") or "9999")[:4]) if (r.get("date") or "")[:4].isdigit() else 9999
    if rg:
        got = mb_get("release", **{"release-group": rg["id"]}, inc="media", limit=100).get("releases") or []
        for r in got:
            r["track-count"] = sum(m.get("track-count") or 0 for m in r.get("media") or [])
        return max(got, key=lambda r: (-abs(r["track-count"] - ntracks) if ntracks else 0, r.get("status") == "Official", -year(r)), default=None)
    plain = (re.sub(r"\s*[(\[].*?[)\]]", "", title).strip() or title).replace('"', "")
    q = f'release:"{plain}" AND ' + (f"arid:{mbid}" if mbid else f'artist:"{artist.replace(chr(34), "")}"')
    got = [r for r in mb_get("release", query=q, limit=15).get("releases", []) if int(r.get("score") or 0) >= 85]
    if not got:
        return None
    return max(got, key=lambda r: (int(r.get("score") or 0) >= 95, -abs((r.get("track-count") or 0) - ntracks) if ntracks else 0, r.get("status") == "Official", -year(r)))


def fetch_credits(a):
    """Everyone MusicBrainz credits on an album (a library row): the release's own credits and each recording's, by person,
    with their roles and the tracks they played on (0 for the whole record)."""
    if key(a[2]) in NOT_ARTISTS:
        return {"release": None, "people": [], "tracks": []}
    mbid = ((get_profile(a[2])[0] or {}).get("mb") or {}).get("mbid")
    rel = find_release(a[2], a[1], len(album_tracks(a[0])), mbid, rg_of(a)[0])
    if not rel:
        return {"release": None, "people": [], "tracks": []}
    r = mb_get(f"release/{rel['id']}", inc="artist-credits+labels+recordings+artist-rels+recording-level-rels")
    people, tracks, n = {}, [], 0

    def add(x, track):
        if x.get("target-type") != "artist" or not x.get("artist"):
            return None
        p = x["artist"]
        e = people.setdefault(p["id"], {"name": p.get("name") or "", "mbid": p["id"], "roles": {}})
        role = role_words(x)
        e["roles"].setdefault(role, set()).add(track)
        return [e["name"], p["id"], role]
    for x in r.get("relations", []):
        add(x, 0)
    for m in r.get("media", []):
        for t in m.get("tracks", []):
            n += 1
            rec = t.get("recording") or {}
            row = [add(x, n) for x in rec.get("relations", [])]
            tracks.append({"n": n, "title": t.get("title") or rec.get("title") or "", "people": [x for x in row if x]})
    labels = sorted({(li.get("label") or {}).get("name") or "" for li in r.get("label-info", [])} - {""})
    return {"release": rel["id"], "title": r.get("title") or "", "date": r.get("date") or "", "label": ", ".join(labels), "tracks": tracks,
            "people": [{"name": e["name"], "mbid": e["mbid"], "roles": [[role, sorted(t for t in ts if t)] for role, ts in e["roles"].items()]} for e in people.values()]}


CREDITS_KEPT = 6 * STALE  # a record's credits rarely change: asked again twice a year, not monthly (MusicBrainz is overloaded)


def tag_credits(album_id):
    """Who the album's files themselves name, by role, as Lyrion read them: its songs' artists, track artists, composers,
    conductors, bands, and any roles set up in Lyrion (a PERFORMER tag Lyrion was told to read as a role comes as
    "performer"). For records MusicBrainz knows little about, and for libraries tagged with their side players (mikes,
    2026-12-24). The record's own artist is left out where they are a song's only artist (the heading says it already),
    and listed first as "albumartist" where a song names others too: a leader filed under their name, the songs by
    their trio, was missing from Now Playing, which heads with the song's artist (Fred Hersch, 2026-12-27).
    {"roles": [[role, [{"name", "id", "at", "tracks"}]]], "count"}: at, positions in the album's track list, and tracks,
    their numbers as a sleeve gives them ("2-3" on a set of discs); both empty: every track."""
    found = rpc("", "titles", "0", "300", f"album_id:{album_id}", "sort:tracknum", "tags:tiAS", timeout=20).get("titles_loop") or []
    if not found:
        return {"roles": [], "count": 0}
    a = album_row(album_id)  # Lyrion leaves albumartist out when it's the songs' own artist
    lead = {}  # the record's own artists: lower name → [name, Lyrion id]
    for t in found:
        names, ids = str(t.get("albumartist") or "").split(", "), str(t.get("albumartist_ids") or "").split(",")
        for n, i in zip(names, ids if len(ids) == len(names) else [""] * len(names)):
            if n.strip():
                lead.setdefault(n.strip().lower(), [n.strip(), i])
    if a and a[2] and a[2].strip():
        lead.setdefault(a[2].strip().lower(), [a[2].strip(), ""])
    for va in ("various artists", "various", "va"):  # a compilation has no leader
        lead.pop(va, None)
    by = {}  # role → name → [id, set of positions]
    order = []

    def add(role, name, cid, i):
        if role not in by:
            by[role] = {}
            order.append(role)
        by[role].setdefault(name, [cid, set()])[1].add(i)

    for i, t in enumerate(found):
        named = []  # (role, name, id) as the song's tags give them
        for k in t:
            if not k.endswith("_ids") or k[:-4] not in t or k[:-4] == "albumartist":
                continue
            role = k[:-4]
            ids, names = str(t[k]).split(","), str(t[role]).split(", ")
            if len(ids) != len(names):
                names, ids = [str(t[role])], [ids[0]]  # a name with ", " in it: kept whole
            named += [(role, n.strip(), cid) for cid, n in zip(ids, names) if n.strip()]
        plays = {n.lower() for r, n, _ in named if r in ("artist", "trackartist")}
        others = bool(plays - set(lead))  # the song names someone besides the record's own artist
        if others:
            for low in lead:
                add("albumartist", lead[low][0], lead[low][1], i)
        for role, name, cid in named:
            if role in ("artist", "trackartist") and name.lower() in lead:
                continue  # the record's own: the heading, or "albumartist" above
            add(role, name, cid, i)
    if "albumartist" in order:  # the leader first
        order.remove("albumartist")
        order.insert(0, "albumartist")
    multi = len({str(t.get("disc") or "1") for t in found}) > 1
    label = lambda t: (f"{t.get('disc') or 1}-" if multi else "") + str(t.get("tracknum") or "?")
    roles = []
    for role in order:
        people = [{"name": n, "id": v[0], "at": [] if len(v[1]) == len(found) else sorted(v[1]),
                   "tracks": [] if len(v[1]) == len(found) else [label(found[j]) for j in sorted(v[1])]} for n, v in by[role].items()]
        roles.append([role, people])
    return {"roles": roles, "count": len(found)}


def credits_for(album_id, fetch=True):
    """An album's credits, kept six months (a month when MusicBrainz didn't know the album: it may since); None when not
    yet fetched and fetch is off. Fetched for someone looking at the album, it goes ahead of the background passes."""
    a = album_row(album_id)
    if not a:
        return {"release": None, "people": [], "tracks": []}
    k = copies(a[2], a[1])
    with db() as c:
        got = c.execute("select data, fetched from credits where k = ?", (k,)).fetchone()
    if got:
        data = json.loads(got[0])
        if time.time() - got[1] < (CREDITS_KEPT if data.get("release") else STALE):
            return data
    if not fetch:
        return None
    urgent[0] += threading.current_thread().name not in ("crawler", "credits")
    try:
        out = fetch_credits(a)
    finally:
        urgent[0] -= threading.current_thread().name not in ("crawler", "credits")
    with db_lock, db() as c:
        c.execute("insert or replace into credits values (?,?,?)", (k, json.dumps(out, ensure_ascii=False), time.time()))
    return out


def credits_loop():
    """Every album's credits, newest first, a little at a time behind the artists; then again when they're stale (credits_for)."""
    time.sleep(120)
    while True:
        try:
            todo = [a for a in list(library["albums"]) if credits_for(a[0], fetch=False) is None and key(a[2]) not in NOT_ARTISTS]
            crawl_state["credits_left"] = len(todo)
            if not todo:
                time.sleep(3600)
                continue
            # an album waits for its artist's profile (their release groups answer it without a search) while the crawler is
            # still on its first round; one the profile can't answer is searched for, after the others
            ready = [a for a in todo if get_profile(a[2])[0] is not None]
            if not ready and crawl_state["done"] < crawl_state["total"]:
                time.sleep(300)
                continue
            todo = sorted(ready or todo, key=lambda a: not rg_of(a)[1])  # no search: first
            for a in todo[:20]:
                try:
                    credits_for(a[0])
                except Exception as e:
                    note_error(f"credits {a[1]}: {type(e).__name__}: {e}"[:200])
                    with db_lock, db() as c:  # not asked again until the month is out
                        c.execute("insert or replace into credits values (?,?,?)", (copies(a[2], a[1]), json.dumps({"release": None, "people": [], "tracks": []}), time.time()))
                crawl_state["credits_left"] -= 1
        except Exception as e:
            note_error(f"credits: {type(e).__name__}: {e}"[:200])
            time.sleep(60)


def wikidata_photo(mb):
    """A person's portrait: Wikidata's image (its P18) for the MusicBrainz artist, as a 400px Wikimedia Commons
    thumbnail; else the first picture on their Discogs page (MusicBrainz's link to it, so theirs for certain), which
    most session players have when Wikipedia has no free one."""
    link = lambda t: next(((r.get("url") or {}).get("resource") or "" for r in mb.get("relations") or [] if r.get("type") == t), "")
    q = link("wikidata").rstrip("/").split("/")[-1]
    m = re.search(r"/artist/(\d+)", link("discogs"))
    token = m and discogs_token()
    if not re.fullmatch(r"Q\d+", q):
        return discogs_photo(m.group(1), token) if token else ""
    try:
        ent = get_json(f"https://www.wikidata.org/w/api.php?action=wbgetentities&ids={q}&props=claims&format=json")
        f = ent["entities"][q]["claims"]["P18"][0]["mainsnak"]["datavalue"]["value"].replace(" ", "_")
    except Exception:
        return discogs_photo(m.group(1), token) if token else ""
    h = hashlib.md5(f.encode()).hexdigest()
    name = urllib.parse.quote(f)
    return f"https://upload.wikimedia.org/wikipedia/commons/thumb/{h[0]}/{h[:2]}/{name}/400px-{name}" + (".png" if f.lower().endswith((".tif", ".tiff", ".svg")) else "")


def discogs_photo(artist_id, token):
    try:
        imgs = discogs_get(f"/artists/{int(artist_id)}", token).get("images") or []
    except Exception:
        return ""
    best = next((i for i in imgs if i.get("type") == "primary"), imgs[0] if imgs else {})
    return best.get("uri") or ""


def person(mbid, name, local=False):
    """A person's page: what they made that is on the shelves (with their roles there), and from MusicBrainz what else
    they are credited on, newest first, marked where the shelves have it."""
    if not re.fullmatch(r"[0-9a-f-]{36}", mbid or ""):
        return {"error": "no such person"}
    with lib_lock:
        by_copy = {copies(a[2], a[1]): a for a in library["albums"]}
        artists = library["artists"]
    shelves = []
    with db() as c:
        for k, data in c.execute("select k, data from credits where data like ?", (f"%{mbid}%",)):
            a = by_copy.get(k)
            e = next((p for p in json.loads(data)["people"] if p["mbid"] == mbid), None)
            if a and e:
                shelves.append({"album_id": a[0], "roles": [r for r, _ in e["roles"]]})
        got = c.execute("select data, fetched from persons where mbid = ?", (mbid,)).fetchone()
    if got and time.time() - got[1] < STALE and '"v": 3' in got[0]:  # kept from before their bands: asked again
        data = json.loads(got[0])
    elif local:  # what the shelves know, at once; the app asks again for the rest
        return {"name": name, "mbid": mbid, "shelves": shelves, "work": [], "pending": True, "type": "", "area": "", "begin": "", "end": "", "disambiguation": "",
                "artist": artists[key(name)]["name"] if key(name) in artists else ""}
    else:
        urgent[0] += 1
        try:
            p = mb_get(f"artist/{mbid}", inc="release-rels+release-group-rels+url-rels+artist-rels")
        except Exception:
            if not got:
                raise
            p = None  # MusicBrainz not answering: the page as it was kept (from before their bands, perhaps), not an error
        finally:
            urgent[0] -= 1
        if p is None:
            data = json.loads(got[0])
            data.setdefault("bands", [])
        else:
            seen, work = {}, []
            for x in p.get("relations", []):
                t = x.get("release") or x.get("release_group") or x.get("release-group")
                if not t or x.get("target-type") not in ("release", "release_group", "release-group"):
                    continue
                title, date = t.get("title") or "", t.get("date") or t.get("first-release-date") or ""
                k = lms_qobuz.plain(title)
                if k in seen:
                    w = seen[k]
                    if role_words(x) not in w["roles"]:
                        w["roles"].append(role_words(x))
                    w["date"] = min(w["date"] or "9999", date or "9999").replace("9999", "")
                    continue
                w = {"title": title, "date": date, "roles": [role_words(x)], "release": t.get("id") if x.get("target-type") == "release" else "",
                     "group": t.get("id") if x.get("target-type") != "release" else ""}
                seen[k] = w
                work.append(w)
            by_id = {}  # whose records they are: MusicBrainz's search takes forty ids at once
            for field, ids in (("reid", [w["release"] for w in work if w["release"]]), ("rgid", [w["group"] for w in work if w["group"]])):
                for i in range(0, min(len(ids), 240), 40):
                    try:
                        kind = "release" if field == "reid" else "release-group"
                        found = mb_get(kind, query=" OR ".join(f"{field}:{x}" for x in ids[i:i + 40]), limit=100).get(kind + "s", [])
                        for f in found:
                            by_id[f["id"]] = ("".join(c.get("name", "") + c.get("joinphrase", "") for c in f.get("artist-credit") or []),
                                              (f.get("release-group") or {}).get("primary-type") or f.get("primary-type") or "")
                    except Exception:
                        pass
            for w in work:
                w["artist"], w["type"] = by_id.get(w["release"] or w["group"], ("", ""))
            bands, seen_band = [], set()  # the bands they have been in (and, for a band, its members), oldest first
            for x in p.get("relations", []):
                a = x.get("artist") or {}
                if x.get("target-type") != "artist" or x.get("type") != "member of band" or not a.get("id") or a["id"] in seen_band:
                    continue
                seen_band.add(a["id"])
                bands.append({"name": a.get("name") or "", "mbid": a["id"], "band": x.get("direction") == "forward",
                              "begin": (x.get("begin") or "")[:4], "end": (x.get("end") or "")[:4], "role": ", ".join(x.get("attributes") or [])})
            bands.sort(key=lambda b: (not b["band"], b["begin"] or "9999"))
            data = {"name": p.get("name") or name, "type": p.get("type") or "", "area": (p.get("area") or {}).get("name") or "", "bands": bands,
                    "begin": ((p.get("life-span") or {}).get("begin") or "")[:4], "end": ((p.get("life-span") or {}).get("end") or "")[:4],
                    "disambiguation": p.get("disambiguation") or "", "photo": wikidata_photo(p), "v": 3, "work": sorted(work, key=lambda w: w["date"] or "0", reverse=True)[:240]}
            with db_lock, db() as c:
                c.execute("insert or replace into persons values (?,?,?)", (mbid, json.dumps(data, ensure_ascii=False), time.time()))
    owned = {lms_qobuz.plain(a[1]) for a in by_copy.values()}
    for w in data["work"]:
        w["owned"] = copies(w.get("artist", ""), w["title"]) in by_copy or (not w.get("artist") and lms_qobuz.plain(w["title"]) in owned)
        w["cover"] = f"https://coverartarchive.org/release/{w['release']}/front-250" if w["release"] else f"https://coverartarchive.org/release-group/{w['group']}/front-250" if w["group"] else ""
    return dict(data, mbid=mbid, shelves=shelves, artist=artists[key(data["name"])]["name"] if key(data["name"]) in artists else "")


def band_records(mbid):
    """A band's own records on MusicBrainz (its release groups: albums, EPs, singles; not live, compilations, remixes),
    oldest first, kept a month (none: a week). One request a band; the person page and the trail share it."""
    hit = kv_get("band-rgs:" + mbid)
    if hit and time.time() - hit[0] < (STALE if hit[1] else 7 * 86400):
        return hit[1]
    got = mb_get("release-group", artist=mbid, limit=100).get("release-groups", [])
    out = sorted(({"title": g.get("title") or "", "date": g.get("first-release-date") or "", "type": g.get("primary-type") or "", "id": g["id"]}
                  for g in got if g.get("primary-type") in ("Album", "EP", "Single") and not g.get("secondary-types")),
                 key=lambda g: g["date"] or "9999")
    with db_lock, db() as c:
        c.execute("insert or replace into kv values (?,?)", ("band-rgs:" + mbid, json.dumps([time.time(), out], ensure_ascii=False)))
    return out


def person_bands(mbid, name):
    """A person's bands as places to go: each band's picture (its kept profile's, when that is the same band) and its own
    records, the shelves' copies marked, Cover Art Archive's covers. For the person page, after it has drawn."""
    p = person(mbid, name)
    if p.get("error"):
        return {"bands": [], "error": p["error"]}
    with lib_lock:
        by_copy = {copies(a[2], a[1]): a for a in library["albums"]}
    out, busy = [], False
    for b in [b for b in p.get("bands") or [] if b.get("band")][:8]:
        try:
            recs = band_records(b["mbid"])
        except Exception:
            recs, busy = [], True
        d = get_profile(b["name"])[0] or {}
        same = ((d.get("mb") or {}).get("mbid") or "") == b["mbid"]
        out.append({"name": b["name"], "mbid": b["mbid"], "photo": pick_photo(d, "thumb") if same else "",
                    "records": [dict(g, cover=f"https://coverartarchive.org/release-group/{g['id']}/front-250",
                                     album_id=(by_copy.get(copies(b["name"], g["title"])) or [0])[0]) for g in recs]})
    return {"bands": out, "busy": busy}


MB_FOUND = {}  # a search's people and labels, kept a day: MusicBrainz takes one request a second from the house


# a first name's usual long and short forms: "Jim Minor" is James Minor on MusicBrainz (of Compound Red)
NICKNAMES = [{"jim", "jimmy", "james"}, {"bob", "bobby", "rob", "robert"}, {"mike", "michael"}, {"bill", "billy", "will", "william"},
             {"tom", "tommy", "thomas"}, {"dave", "david"}, {"chris", "christopher"}, {"joe", "joseph"}, {"dan", "danny", "daniel"},
             {"steve", "steven", "stephen"}, {"rick", "ricky", "rich", "dick", "richard"}, {"tony", "anthony"}, {"matt", "matthew"},
             {"andy", "andrew"}, {"greg", "gregory"}, {"pete", "peter"}, {"ed", "eddie", "edward"}, {"ken", "kenny", "kenneth"},
             {"al", "alan", "allen", "albert"}, {"charlie", "chuck", "charles"}, {"nick", "nicholas"}, {"sam", "samuel"},
             {"ben", "benjamin"}, {"tim", "timothy"}, {"jon", "john", "johnny", "jack"}, {"larry", "lawrence"}, {"ron", "ronald"},
             {"don", "donald"}, {"jeff", "jeffrey"}, {"pat", "patrick"}, {"liz", "beth", "elizabeth"}, {"kate", "katie", "katherine", "catherine"},
             {"jen", "jenny", "jennifer"}, {"sue", "susan"}, {"maggie", "margaret", "peg", "peggy"}]


def name_forms(q):
    """The search's words, and the same with the first name's other usual forms (one search asks for them all)."""
    words = q.split(" ")
    first = words[0].lower()
    for group in NICKNAMES:
        if first in group and len(words) > 1:
            return [q] + [" ".join([n.capitalize()] + words[1:]) for n in sorted(group - {first})]
    return [q]


def shelf_ties(mbids):
    """Who of these MusicBrainz artists the shelves' own artists' profiles name (a member, a collaborator), as a few words
    to tell namesakes apart ("guitar, Compound Red"): from what is kept, nothing asked of MusicBrainz."""
    out = {}
    for d, _, _ in list(profiles.values()):
        for r in ((d or {}).get("mb") or {}).get("rels") or []:
            if r.get("mbid") in mbids and r["mbid"] not in out:
                out[r["mbid"]] = ", ".join((r.get("attrs") or [])[:2] + [d.get("name") or ""]).strip(", ")
    return out


def mb_search(q):
    """People and labels MusicBrainz knows by a search's words (a producer, a session drummer, a label), close matches
    only: for search beyond the shelves. Artists who make records are the service's and the shelves' part."""
    q = re.sub(r"\s+", " ", (q or "").strip())[:80]
    if len(q) < 4:
        return {"people": [], "labels": []}
    hit = MB_FOUND.get(key(q))
    if hit and time.time() - hit[0] < 86400:
        return known_photos(hit[1])
    out, busy = {"people": [], "labels": []}, False
    try:  # people: those MusicBrainz calls a person, and those it never said what they are (most who only appear in
        # credits, like Jim Minor of Compound Red); not groups, orchestras, choirs (the service's and the shelves' part)
        found = [x for x in mb_get("artist", query=" OR ".join(f'artist:"{n}" OR alias:"{n}"' for n in name_forms(q)), limit=12).get("artists", [])
                 if int(x.get("score") or 0) >= 90 and x.get("type") in (None, "Person")]
        tied = shelf_ties({x["id"] for x in found})
        found.sort(key=lambda x: x["id"] not in tied)  # the one tied to the shelves first (stable: MusicBrainz's order after)
        out["people"] = [{"name": x["name"], "mbid": x["id"], "what": tied.get(x["id"]) or x.get("disambiguation") or ""} for x in found][:5]
    except Exception:
        busy = True
    try:
        out["labels"] = [{"name": x["name"], "mbid": x["id"], "what": ", ".join(v for v in ((x.get("area") or {}).get("name"), (x.get("life-span") or {}).get("begin", "")[:4]) if v)}
                         for x in mb_get("label", query=f'label:"{q}"', limit=5).get("labels", []) if int(x.get("score") or 0) >= 90][:3]
    except Exception:
        busy = True
    if busy:  # what it found is shown, and the app offers to ask again; nothing kept
        return known_photos(dict(out, error="busy"))
    MB_FOUND[key(q)] = (time.time(), out)
    return known_photos(out)


def known_photos(out):
    """The people's portraits the house already has (their person page opened before, it found one): nothing asked, as
    finding one is a MusicBrainz request a person (Wikidata's or Discogs's, through its links)."""
    ids = [p["mbid"] for p in out.get("people") or []]
    if not ids:
        return out
    try:
        with db_lock, db() as c:
            rows = c.execute(f"select mbid, data from persons where mbid in ({','.join('?' * len(ids))})", ids).fetchall()
    except Exception:
        return out
    photo = {m: (json.loads(d) or {}).get("photo") or "" for m, d in rows}
    return dict(out, people=[dict(p, photo=photo.get(p["mbid"], "")) for p in out["people"]])


def genre_beyond(req):
    """A genre beyond the shelves: who the house's own in it (most albums first) are most alike to, by Squatchmix's
    rules (kin), each with the two of the house's they're most like; two of them must agree, or, in a genre of a few,
    one. Nothing asked of anyone but the seeds' ListenBrainz lists not yet kept (fetched in the background)."""
    mine = [a for a in (req.get("artists") or [])[:60] if isinstance(a, str)]
    got = kin(mine, 12, agree=2, cap=3)
    if len(got) < 4:
        got = kin(mine, 8, agree=1, cap=3)
    return {"artists": got}


def explored(req=None):
    """Recently explored: the artists and records off the shelves the house has opened lately, newest first (twenty),
    for Discover; a page opened again moves to the front. Kept for everyone: a trail found on the iPad is on the wall."""
    got = kv_get("explored", []) or []
    if req:
        kind, name, artist = req.get("kind"), (req.get("name") or "").strip()[:200], (req.get("artist") or "").strip()[:200]
        if kind not in ("artist", "album") or not name:
            return {"error": "nothing explored"}
        if kind == "artist" and key(name) in library["artists"] or kind == "album" and any(key(a[2]) == key(artist) and lms_qobuz.plain(a[1]) == lms_qobuz.plain(name) for a in library["albums"]):
            return {"ok": True}  # on the shelves: not a place explored
        k = (kind, key(name), key(artist))
        got = [dict(kind=kind, name=name, artist=artist, cover=(req.get("cover") or "")[:500], at=time.time())] + [x for x in got if (x["kind"], key(x["name"]), key(x.get("artist", ""))) != k]
        kv_set("explored", got[:20])
        return {"ok": True}
    out = []
    for x in got:
        if x["kind"] == "artist" and key(x["name"]) in library["artists"]:
            continue  # joined the shelves since
        if x["kind"] == "artist" and not x.get("cover"):
            d = get_profile(x["name"])[0]
            x = dict(x, cover=pick_photo(d, "thumb") if d else "")
        out.append(x)
    return {"explored": out}


def trail(mbid, name, player=""):
    """A person's trail: the best-known songs of every band they have been in (and their own, as an artist), taken in
    turn, the house's own copies where it has them. For "Play their trail" on their page."""
    p = person(mbid, name)
    if p.get("error"):
        return {"error": p["error"], "songs": []}
    who = [(b["name"], b["mbid"]) for b in p.get("bands") or [] if b.get("band")]
    if p.get("type") != "Group":
        who = [(p.get("name") or name, mbid)] + who

    def theirs(w, wid):
        """The band's best-known songs, only those from its own records on MusicBrainz: the service finds by name, and a
        name can be a namesake's (HiM, Doug Scharin's band, is not HIM of Finland)."""
        songs = top_songs(w, player).get("songs") or []
        try:
            titles = {lms_qobuz.plain(g.get("title")) for g in band_records(wid)}
        except Exception:
            return []
        fits = lambda t: any(k and (t == k or t.startswith(k) or k.startswith(t)) for k in titles)
        return [dict(t, artist=w) for t in songs if t.get("mine") or fits(lms_qobuz.plain(t.get("album")))]
    lists = [theirs(w, wid) for w, wid in who[:10]]
    who = [w for w, _ in who]
    songs = [l[i] for i in range(3) for l in lists if i < len(l)]  # each band's best first, then each one's second…
    return {"songs": songs[:15], "bands": [w for w, l in zip(who, lists) if l]}


def label_page(name, mbid=""):
    try:
        return label_page_of(name, mbid)
    except Exception as e:
        return {"error": "busy" if isinstance(e, urllib.error.HTTPError) and e.code == 503 else "failed", "name": name}


def label_page_of(name, mbid=""):
    """A record label's page: from MusicBrainz, the label (by its id, else the one of that name) and its releases, one
    each whatever the edition, newest first, marked where the shelves have them; kept a month."""
    name = (name or "").strip()[:120]
    if not re.fullmatch(r"[0-9a-f-]{36}", mbid or ""):
        if not name:
            return {"error": "no label"}
        hit = kv_get("label-id:" + key(name))
        if not hit:
            found = mb_get("label", query=f'label:"{name}"', limit=10).get("labels", [])
            same = [x for x in found if key(x.get("name")) == key(name)] or found[:1]
            if not same:
                return {"error": "MusicBrainz knows no such label", "name": name}
            hit = same[0]["id"]
            kv_set("label-id:" + key(name), hit)
        mbid = hit
    kept = kv_get("label:" + mbid)
    if kept and time.time() - kept.get("at", 0) < STALE:
        data = kept
    else:
        urgent[0] += 1
        try:
            lab = mb_get(f"label/{mbid}")
            groups = {}
            for offset in (0, 100, 200):
                got = mb_get("release", label=mbid, inc="artist-credits+release-groups", limit=100, offset=offset)
                for r in got.get("releases", []):
                    g = r.get("release-group") or {}
                    k = g.get("id") or r["id"]
                    artist = "".join(c.get("name", "") + c.get("joinphrase", "") for c in r.get("artist-credit") or [])
                    date = r.get("date") or ""
                    if k not in groups or (date and date < (groups[k]["date"] or "9999")):
                        groups[k] = {"title": g.get("title") or r.get("title") or "", "artist": artist, "date": date,
                                     "type": g.get("primary-type") or "", "release": r["id"], "group": g.get("id") or ""}
                if offset + 100 >= got.get("release-count", 0):
                    break
        finally:
            urgent[0] -= 1
        data = {"name": lab.get("name") or name, "mbid": mbid, "area": (lab.get("area") or {}).get("name") or "", "type": lab.get("type") or "",
                "begin": ((lab.get("life-span") or {}).get("begin") or "")[:4], "end": ((lab.get("life-span") or {}).get("end") or "")[:4],
                "releases": sorted(groups.values(), key=lambda w: w["date"] or "0", reverse=True), "at": time.time()}
        kv_set("label:" + mbid, data)
    with lib_lock:
        by_copy = {copies(a[2], a[1]): a for a in library["albums"]}
    for w in data["releases"]:
        a = by_copy.get(copies(w["artist"], w["title"]))
        w["album_id"] = a[0] if a else None
        w["cover"] = f"https://coverartarchive.org/release-group/{w['group']}/front-250" if w["group"] else f"https://coverartarchive.org/release/{w['release']}/front-250"
    return data


# ───────────────────────── taking an album off the shelves ─────────────────────────
def copies_of(album_id):
    """Every copy Lyrion holds of an album (the shelves show one, its best): [(Lyrion's album id, [track urls])]."""
    a = album_row(album_id)
    if not a:
        return None, []
    k = copies(a[2], a[1])
    plain = re.sub(r"\s*[(\[].*?[)\]]", "", a[1]).strip() or a[1]
    found = rpc("", "albums", "0", "100", f"search:{plain}", "tags:la").get("albums_loop") or []
    ids = {int(x["id"]) for x in found if copies(x.get("artist") or "", x.get("album") or "") == k} | {a[0]}
    out = []
    for i in sorted(ids):
        urls = [t.get("url") or "" for t in rpc("", "titles", "0", "500", f"album_id:{i}", "tags:u").get("titles_loop") or []]
        out.append((i, [u for u in urls if u]))
    return a, out


def read_music_dirs():
    """Lyrion's own media folders (its mediadirs setting): where removing an album may move files from. Removed music goes
    beside the first of them (/share/music → /share/music-removed). And the player the Qobuz plugin is asked through: the
    one set before if it is still there, else any connected one."""
    global MUSIC_DIRS, REMOVED_DIR, PLAYER
    try:
        players = [p for p in rpc("", "players", "0", "50", timeout=5).get("players_loop") or [] if p.get("connected")]
        if players and PLAYER not in [p["playerid"] for p in players]:
            PLAYER = players[0]["playerid"]
    except Exception:
        pass
    try:
        got = rpc("", "pref", "mediadirs", "?", timeout=5).get("_p2")
        dirs = [d.rstrip("/") for d in (got if isinstance(got, list) else [got]) if d]
        if dirs:
            MUSIC_DIRS = dirs
    except Exception:
        pass
    REMOVED_DIR = os.environ.get("REMOVED_DIR") or MUSIC_DIRS[0] + "-removed"
    return MUSIC_DIRS


def placed(f):
    """A file's media folder and its place under removed music: as it sits in its folder when Lyrion has one folder, under
    that folder's own name when it has several. (root, rel) or (None, None) when it is in none of them."""
    for root in MUSIC_DIRS:
        if f.startswith(root + "/"):
            rel = os.path.relpath(f, root)
            return root, (rel if len(MUSIC_DIRS) == 1 else os.path.join(os.path.basename(root), rel))
    return None, None


def file_path(url):
    return urllib.parse.unquote(url[len("file://"):]) if url.startswith("file://") else None


def this_version(album_id):
    """The one album chosen, as Lyrion holds it: (row, [(its id, [track urls])]). Its other versions are albums of their
    own (each listed in the album's versions), removed one by one."""
    a = album_row(album_id)
    if not a:
        return None, []
    urls = [t.get("url") or "" for t in rpc("", "titles", "0", "500", f"album_id:{album_id}", "tags:u").get("titles_loop") or []]
    return a, [(album_id, [u for u in urls if u])]


def removal_plan(album_id):
    """What removing an album would do, for the app to say before it is done."""
    if backend_ma.ON:  # Music Assistant: out of its library (a file-based album's files stay where they are)
        a = album_row(album_id)
        return {"album": a[1], "artist": a[2], "ma": True, "local": a[9] == "local", "copies": 1, "qobuz": 0, "files": 0, "folders": [], "to": "", "versions_left": 0} if a else {"error": "no such album"}
    a, found = this_version(album_id)
    if not a:
        return {"error": "no such album"}
    qobuz = sum(1 for _, urls in found if any(streaming.by_url(u) for u in urls))
    read_music_dirs()
    files = [f for _, urls in found for f in map(file_path, urls) if f and placed(f)[0]]
    folders = sorted({os.path.dirname(placed(f)[1]) for f in files})
    gone = {i for i, _ in found}
    main = album_row(a[12]) if len(a) > 12 else a  # the album it is a pressing of
    others = [v for v in ([[main[0]]] + [[v[0]] for v in main[10]]) if v[0] not in gone] if main and len(main) > 10 else []
    return {"album": a[1], "artist": a[2], "copies": len(found), "qobuz": qobuz, "files": len(files), "folders": folders[:6], "to": REMOVED_DIR, "versions_left": len(others)}


def remove_album(album_id, player):
    """Takes an album off the shelves, the version chosen (its other versions stay): a Qobuz favourite is no longer one (the release's own menu, as keeping
    it used), and the files are moved, folder by folder as they were, to REMOVED_DIR, where Lyrion does not look and from
    where they can be put back. Then Lyrion looks again. What was done is written down (removals)."""
    if backend_ma.ON:  # Music Assistant: out of its library, written down so it can be put back
        a = album_row(album_id)
        if not a:
            return {"error": "no such album"}
        got = backend_ma.remove_album(album_id)
        with db_lock, db() as c:
            c.execute("insert into removals values (?,?,?,?)", (time.time(), a[1], a[2], json.dumps({"ma": got, "moved": [], "qobuz": []}, ensure_ascii=False)))
        with lib_lock:
            library["albums"] = [x for x in library["albums"] if x[0] != a[0]]
        restamp()
        return {"ok": True, "album": a[1], "qobuz": 0, "moved": 0, "problems": []}
    a, found = this_version(album_id)
    if not a:
        return {"error": "no such album"}
    local = any(u.startswith("file:") for _, urls in found for u in urls)
    if not settings["features"]["write_files"] and local:
        return {"error": "Its files would be moved: changing music files is switched off (Settings, Features)"}
    read_music_dirs()
    try:  # removed music stays on the music's own disk (a move, never a copy): in Docker, the music's parent folder mounted
        if local and os.stat(os.path.dirname(REMOVED_DIR)).st_dev != os.stat(MUSIC_DIRS[0]).st_dev:
            raise OSError
    except OSError:
        return {"error": f"{REMOVED_DIR} isn't on the music's own disk: mount the folder above {MUSIC_DIRS[0]} (or set REMOVED_DIR)"}
    done = {"qobuz": [], "moved": [], "problems": [], "art": a[4], "album_id": a[0], "roots": {}}
    for _, urls in found:
        q = next((u for u in urls if streaming.by_url(u)), None)
        if q:
            try:
                if streaming.by_url(q).unkeep_track(player, q):
                    done["qobuz"].append(q)  # the streamed copies let go (kept under "qobuz", whichever service)
                else:
                    done["problems"].append(f"{streaming.by_url(q).label} offered no way to let it go (not a favorite?)")
            except Exception as e:
                done["problems"].append(f"Qobuz: {type(e).__name__}")
        emptied = set()
        for f in [file_path(u) for u in urls]:
            root, rel = placed(f) if f else (None, None)
            if not root or not os.path.exists(f):
                continue
            done["roots"][rel.split("/", 1)[0] if len(MUSIC_DIRS) > 1 else ""] = root  # for putting it back
            for src in (f, os.path.join(os.path.dirname(f), "._" + os.path.basename(f))):  # a Mac's sidecar goes with its track
                if os.path.exists(src):
                    dst = os.path.join(REMOVED_DIR, os.path.dirname(rel), os.path.basename(src))
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    os.replace(src, dst)
                    done["moved"].append(os.path.relpath(dst, REMOVED_DIR))
            emptied.add(os.path.dirname(f))
        for d in emptied:  # a folder left with no music: its covers, cue sheets and the rest follow, and it goes
            try:
                left = os.listdir(d)
                if d not in MUSIC_DIRS and not any(n.lower().endswith(AUDIO) and not n.startswith("._") for n in left):
                    for n in left:
                        src = os.path.join(d, n)
                        if os.path.isfile(src):
                            dst = os.path.join(REMOVED_DIR, placed(src)[1])
                            os.makedirs(os.path.dirname(dst), exist_ok=True)
                            os.replace(src, dst)
                            done["moved"].append(os.path.relpath(dst, REMOVED_DIR))
                    if not os.listdir(d):
                        os.rmdir(d)
            except OSError as e:
                done["problems"].append(f"{os.path.basename(d)}: {e.strerror}")
    with db_lock, db() as c:
        c.execute("insert into removals values (?,?,?,?)", (time.time(), a[1], a[2], json.dumps(done, ensure_ascii=False)))
    if done["moved"]:
        rpc("", "rescan")  # looks for new, changed and missing files
    if done["qobuz"]:
        rpc("", "rescan", "onlinelibrary")
    follow_shelves()  # the shelves follow once Lyrion has looked
    with lib_lock:  # and leave the app's list at once (its other versions stay)
        library["albums"] = without_versions({i for i, _ in found})
    restamp()
    return {"ok": True, "album": a[1], "qobuz": len(done["qobuz"]), "moved": len([m for m in done["moved"] if not os.path.basename(m).startswith("._")]), "problems": done["problems"]}


def removals():
    """What has been taken off the shelves, newest first, and whether it has been put back."""
    with db() as c:
        rows = c.execute("select rowid, at, album, artist, data from removals order by at desc limit 200").fetchall()
    out = []
    for rid, at, album, artist, data in rows:
        d = json.loads(data)
        out.append({"id": rid, "at": round(at), "album": album, "artist": artist, "art": d.get("art", ""), "qobuz": len(d.get("qobuz", [])),
                    "files": len([m for m in d.get("moved", []) if not os.path.basename(m).startswith("._")]), "restored": round(d.get("restored") or 0)})
    return {"removals": out}


def restore(rid, player):
    """A removal undone: the files moved back where they were (never over a file that has since appeared there), the Qobuz
    favourite added again, Lyrion rescanning. Nothing is deleted on either side."""
    read_music_dirs()
    with db() as c:
        row = c.execute("select album, data from removals where rowid = ?", (rid,)).fetchone()
    if not row:
        return {"error": "no such removal"}
    d = json.loads(row[1])
    if d.get("ma"):  # Music Assistant: the album added to its library again, from the source it came from
        backend_ma.restore_album(d["ma"])
        d["restored"] = time.time()
        with db_lock, db() as c:
            c.execute("update removals set data = ? where rowid = ?", (json.dumps(d, ensure_ascii=False), rid))
        follow_shelves()
        return {"ok": True, "album": row[0], "files": 0, "qobuz": 1, "kept": 0, "problems": []}
    back, kept, problems = 0, 0, []
    for rel in d.get("moved", []):
        # the folder each file came from: with one media folder its place is as it was; with several, under the folder's name
        roots = d.get("roots") or {"": MUSIC_DIRS[0]}
        if "" in roots:
            dst = os.path.join(roots[""], rel)
        else:
            head, _, rest = rel.partition("/")
            if head not in roots:
                continue
            dst = os.path.join(roots[head], rest)
        src = os.path.join(REMOVED_DIR, rel)
        if not os.path.exists(src):
            continue
        if os.path.exists(dst):
            kept += 1  # something is there again: it stays, and so does the removed copy
            continue
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        os.replace(src, dst)
        back += not os.path.basename(rel).startswith("._")
    for rel in sorted({os.path.dirname(r) for r in d.get("moved", [])}, key=len, reverse=True):  # folders left empty in music-removed
        try:
            path = os.path.join(REMOVED_DIR, rel)
            while path != REMOVED_DIR and os.path.isdir(path) and not os.listdir(path):
                os.rmdir(path)
                path = os.path.dirname(path)
        except OSError:
            pass
    added = 0
    for q in d.get("qobuz", []):
        try:
            out = (streaming.by_url(q) or streaming.ALL[0]).keep_track(player, q)
            added += out.get("result") in ("added", "already")
        except Exception as e:
            problems.append(f"Qobuz: {type(e).__name__}")
    d["restored"] = time.time()
    with db_lock, db() as c:
        c.execute("update removals set data = ? where rowid = ?", (json.dumps(d, ensure_ascii=False), rid))
    if back:
        rpc("", "rescan")
    follow_shelves()
    return {"ok": True, "album": row[0], "files": back, "qobuz": added, "kept": kept, "problems": problems}


# ───────────────────────── what only lives here, exported for the backup ─────────────────────────
BACKUPS = os.path.join(DATA, "backups")  # its own nightly copies, two weeks of them
KEEP_BACKUPS = 14


def export():
    """Everything the house has made here that can't be fetched again: hearts, stars, tags, removals (to put things
    back), stations and their seeds, the never-play list, the settings, and the albums' genres (so none is asked again)."""
    with db() as c:
        out = {"soundsquatch": 2, "exported": time.time(),
               "marks": [list(m) for m in c.execute("select kind, k, heart, rating, tags, at from marks")],
               "removals": [list(r) for r in c.execute("select at, album, artist, data from removals")],
               "stations": [list(r) for r in c.execute("select key, name, blurb, seeds, pos, dig, beyond from stations")],
               "bans": [list(r) for r in c.execute("select kind, k, label, at from bans")],
               "genres": [list(r) for r in c.execute("select k, genres, source, fetched from album_genres")],
               "tag_edits": [list(r) for r in c.execute("select path, field, original, at from tag_edits")],
               "found": [list(r) for r in c.execute("select k, artist, album, at, via, place from found")],
               "kv": [list(r) for r in c.execute("select k, v from kv")]}
    out["settings"] = json.loads(json.dumps({g: settings[g] for g in DEFAULTS}))
    out["settings"]["connections"]["lms_password"] = ""  # a backup is a file anyone may download: no password, no PIN in it
    out["settings"]["house"]["pin"] = ""
    return out


def backup_now():
    os.makedirs(BACKUPS, exist_ok=True)
    path = os.path.join(BACKUPS, f"soundsquatch-{time.strftime('%Y-%m-%d')}.json")
    with open(path + ".tmp", "w") as f:
        json.dump(export(), f, ensure_ascii=False)
    os.replace(path + ".tmp", path)
    for old in sorted(f for f in os.listdir(BACKUPS) if f.startswith("soundsquatch-") and f.endswith(".json"))[:-KEEP_BACKUPS]:
        os.remove(os.path.join(BACKUPS, old))
    kv_set("last_backup", time.time())
    return path


def backups_loop():
    """A copy each night (at half past three), and one at start if the last is more than a day old."""
    time.sleep(120)
    while True:
        try:
            if time.time() - (kv_get("last_backup", 0) or 0) > 20 * 3600 and (time.localtime().tm_hour == 3 or time.time() - (kv_get("last_backup", 0) or 0) > 36 * 3600):
                backup_now()
        except Exception as e:
            note_error(f"backup: {type(e).__name__}: {e}"[:200])
        time.sleep(900)


def backup_list():
    try:
        files = sorted((f for f in os.listdir(BACKUPS) if f.endswith(".json")), reverse=True)
    except OSError:
        files = []
    return {"last": kv_get("last_backup", 0), "files": [{"name": f, "size": os.path.getsize(os.path.join(BACKUPS, f))} for f in files]}


def import_(req):
    """A backup put back: marks, stations, bans, genres and the like it holds replace those here; removals it has that are
    not here are added; its settings are taken (the connections only if this server has none of its own yet)."""
    if req.get("soundsquatch") not in (1, 2):
        return {"error": "not a Soundsquatch backup"}
    with db_lock, db() as c:
        for kind, k, heart, rating, tags, at in req.get("marks", []):
            c.execute("insert or replace into marks values (?,?,?,?,?,?)", (kind, k, heart, rating, tags, at))
        have = {(r[0], r[1]) for r in c.execute("select at, album from removals")}
        added = 0
        for at, album, artist, data in req.get("removals", []):
            if (at, album) not in have:
                c.execute("insert into removals values (?,?,?,?)", (at, album, artist, data))
                added += 1
        for row in req.get("stations", []):
            row = list(row) + [None, 1][len(row) - 5:] if len(row) < 7 else row  # a backup from before a station had a dig
            c.execute("insert or replace into stations (key, name, blurb, seeds, pos, dig, beyond) values (?,?,?,?,?,?,?)", row)
        for row in req.get("bans", []):
            c.execute("insert or replace into bans values (?,?,?,?)", row)
        for row in req.get("genres", []):
            c.execute("insert or replace into album_genres values (?,?,?,?)", row)
        for row in req.get("tag_edits", []):
            c.execute("insert or ignore into tag_edits values (?,?,?,?)", row)  # the oldest original stands
        for row in req.get("found", []):
            c.execute("insert or ignore into found values (?,?,?,?,?,?)", row)  # the first find stands
        for k, v in req.get("kv", []):
            if k != "last_backup":
                c.execute("insert or replace into kv values (?,?)", (k, v))
    if req.get("settings"):
        save_settings({g: v for g, v in req["settings"].items() if g != "connections"})
    load_library(force=True)
    return {"ok": True, "marks": len(req.get("marks", [])), "removals": added, "stations": len(req.get("stations", [])), "bans": len(req.get("bans", []))}


# ───────────────────────── playlists (Lyrion's own) ─────────────────────────
# a streaming service's playlists the server keeps a copy of (Lyrion's Qobuz, TIDAL and Spotty plugins bring them in, as
# "Qobuz: name", when importing to the library), by the copy's address: the service's own, replaced on its next import
PLAYLIST_SOURCES = {"qobuz": "Qobuz", "tidal": "TIDAL", "wimp": "TIDAL", "spotify": "Spotify", "deezer": "Deezer", "youtube": "YouTube"}


def playlist_source(pl):
    """(the service, the name without the plugin's "Qobuz: " before it) for a service's own playlist; ("", name) for the
    house's own."""
    name = pl.get("playlist") or ""
    if pl.get("source"):  # Music Assistant's: said already
        return pl["source"], name
    src = PLAYLIST_SOURCES.get(re.split(r":", pl.get("url") or "", 1)[0].lower(), "")
    if src and name.lower().startswith(src.lower() + ": "):
        name = name[len(src) + 2:]
    return src, name


def playlist_can(pl, src):
    """What may be done to a playlist here: Music Assistant says for each of its own; on Lyrion the house's own take
    everything, and a service's copy nothing (the plugin's next import would undo it)."""
    if "can" in pl:
        return pl["can"]
    return [] if src else ["add", "remove", "move", "rename", "delete"]


def playlists():
    """Every playlist the server keeps, with how many tracks and the covers of its first few: the house's own first, then
    the streaming services' (played from here, changed only on the service)."""
    out = []
    for pl in rpc("", "playlists", "0", "500", "tags:u").get("playlists_loop") or []:
        src, name = playlist_source(pl)
        if pl.get("source"):  # Music Assistant's from a service: its picture, not its tracks read for covers and a count (dozens, each slow)
            out.append({"id": pl["id"], "name": name, "count": None, "arts": [pl["image"]] if pl.get("image") else [], "source": src, "can": playlist_can(pl, src)})
            continue
        got = rpc("", "playlists", "tracks", "0", "12", f"playlist_id:{pl['id']}", "tags:JK")
        arts, seen = [], set()
        for t in got.get("playlisttracks_loop") or []:
            art = t.get("artwork_track_id") and f"/cover/{t['artwork_track_id']}/300.jpg" or t.get("artwork_url") or ""
            if art and art not in seen:
                seen.add(art)
                arts.append(art)
        if pl.get("builtin") and not int(got.get("count") or 0):
            continue  # Music Assistant's own mixes with nothing in them yet (its empty favourites lists): not the house's playlists
        out.append({"id": pl["id"], "name": name, "count": int(got.get("count") or 0), "arts": arts[:4], "source": src, "can": playlist_can(pl, src), "songs": bool(pl.get("songs"))})
    # Your songs (Music Assistant's favourites and liked songs) first, the server's own next, then the services' (played from here, changed only there)
    return {"playlists": sorted(out, key=lambda p: (not p.get("songs"), bool(p["source"]), p["name"].lower()))}


def playlist_ref(v):
    """A playlist's id as a page asks for it: the server's number, or Music Assistant's own names for its lists ("songs",
    Your songs; "s…", a service's playlist)."""
    v = str(v or "")
    return int(v) if v.isdigit() else v if re.fullmatch(r"[a-z0-9]{1,40}", v) else 0


def playlist(pid):
    got = rpc("", "playlists", "tracks", "0", "1000", f"playlist_id:{pid}", "tags:altdJKuR")
    pl = next((p for p in rpc("", "playlists", "0", "500", "tags:u").get("playlists_loop") or [] if str(p.get("id")) == str(pid)), {})
    src, name = playlist_source(pl) if pl else ("", "")
    return {"id": pid, "name": name, "source": src, "can": playlist_can(pl, src) if pl else [], "songs": bool(pl.get("songs")), "tracks": [{"id": t.get("id"), "title": t.get("title") or "", "artist": t.get("artist") or "", "album": t.get("album") or "", "duration": float(t.get("duration") or 0),
                                   "art": t.get("artwork_track_id") or "", "remote_art": t.get("artwork_url") or "", "url": t.get("url") or "", "rating": int(t.get("rating") or 0)} for t in got.get("playlisttracks_loop") or []]}


SONG_URL = re.compile(r"^[a-z][a-z0-9+._-]{0,40}://\S{1,400}$")  # a song's address: a file, or a streaming service's (qobuz://N.flac)


def song_urls(req):
    """The addresses a request names (urls, or one url), only those that look like one."""
    got = req.get("urls") if isinstance(req.get("urls"), list) else [req.get("url")]
    return [u for u in got[:300] if isinstance(u, str) and SONG_URL.match(u)]


def away_queue(req):
    """Songs by their addresses (an away album's, an artist's top songs), played now, next or at the end of the queue."""
    player, urls = req.get("player") or PLAYER, song_urls(req)
    if not lms_qobuz.PLAYER.match(player) or not urls:
        return {"error": "nothing to queue"}
    if req.get("how") == "play":
        rpc(player, "playlist", "play", urls[0])
        for u in urls[1:]:
            rpc(player, "playlist", "add", u)
        return {"ok": True, "queued": len(urls)}
    if req.get("how") == "next":  # after the song playing and what was sent next before (queue_mgr.add_next)
        r = queue_mgr.add_next(queue_ctx(), player, lambda: [rpc(player, "playlist", "add", u) for u in urls], "album" if req.get("unit") == "album" else "song")
        return dict(r, queued=r.get("n", 0)) if r.get("ok") else r
    r = queue_mgr.add_next(queue_ctx(), player, lambda: [rpc(player, "playlist", "add", u) for u in urls], "end")  # before the radio's picks yet to play
    return dict(r, queued=r.get("n", 0)) if r.get("ok") else r


def playlist_add(req):
    """Adds an album's tracks, one track, or songs by their addresses (off the shelves too) to a playlist (a new one when
    a name is given instead)."""
    pid = req.get("playlist_id")
    if not pid and (req.get("name") or "").strip():
        made = rpc("", "playlists", "new", f"name:{req['name'].strip()[:100]}")
        pid = made.get("playlist_id") or made.get("overwritten_playlist_id")
    if not pid:
        return {"error": "no playlist"}
    if req.get("album_id"):
        urls = [t.get("url") for t in rpc("", "titles", "0", "300", f"album_id:{int(req['album_id'])}", "sort:tracknum", "tags:u").get("titles_loop") or []]
    elif req.get("track_id"):
        urls = [t.get("url") for t in rpc("", "titles", "0", "1", f"track_id:{int(req['track_id'])}", "tags:u").get("titles_loop") or []]
    else:
        urls = song_urls(req)
    for u in [u for u in urls if u]:
        pid = rpc("", "playlists", "edit", "cmd:add", f"playlist_id:{pid}", f"url:{u}").get("playlist_id") or pid  # a service's, brought into Music Assistant's library by the first
    return {"ok": True, "playlist_id": pid, "added": len([u for u in urls if u])}


def playlist_do(req):
    """A playlist changed: a track moved or taken out, the list renamed or deleted, or the queue saved as a new one."""
    pid, what = req.get("playlist_id"), req.get("what")
    if what == "new":  # an empty playlist, to fill from albums' and tracks' playlist buttons
        name = (req.get("name") or "").strip()[:100]
        if not name:
            return {"error": "no name"}
        made = rpc("", "playlists", "new", f"name:{name}")
        if made.get("overwritten_playlist_id"):
            return {"error": "there is a playlist of that name already", "playlist_id": made["overwritten_playlist_id"]}
        return {"ok": True, "playlist_id": made.get("playlist_id")}
    if what == "save":
        rpc(req.get("player") or PLAYER, "playlist", "save", (req.get("name") or "Saved queue").strip()[:100], "silent:1")
    elif what == "move":
        rpc("", "playlists", "edit", "cmd:move", f"playlist_id:{pid}", f"index:{int(req['from'])}", f"toindex:{int(req['to'])}")
    elif what == "remove":
        pid = rpc("", "playlists", "edit", "cmd:delete", f"playlist_id:{pid}", f"index:{int(req['index'])}").get("playlist_id") or pid
        return {"ok": True, "playlist_id": pid}  # a service's (Music Assistant): brought into its library, by a new id
    elif what == "rename":
        rpc("", "playlists", "rename", f"playlist_id:{pid}", f"newname:{(req.get('name') or '').strip()[:100]}")
    elif what == "delete":
        rpc("", "playlists", "delete", f"playlist_id:{pid}")
    else:
        return {"error": "unknown"}
    return {"ok": True}


# ───────────────────────── sharing: an album's public address ─────────────────────────
share_cache = {}


def qobuz_album_link(cover):
    """Qobuz's public page for an album, from its cover's address (…/covers/9b/jn/kk6wx5x06jn9b_600.jpg)."""
    qid = lms_qobuz.album_id(cover)
    return f"https://open.qobuz.com/album/{qid}" if qid else ""


def share_link(album_id):
    """A library album's public address, when it came from Qobuz: one of its tracks' cover, as Lyrion's song info has it."""
    if album_id in share_cache:
        return share_cache[album_id]
    urls = [t.get("url") or "" for t in rpc("", "titles", "0", "50", f"album_id:{album_id}", "tags:u").get("titles_loop") or []]
    q = next((u for u in urls if u.startswith("qobuz:")), None)
    link = ""
    t = next((u for u in urls if u.startswith("tidal:")), None)
    if t and not q:  # TIDAL's public page for the album
        link = streaming.by_url(t).link(PLAYER, t)
    if q:
        for row in rpc(PLAYER, "songinfo", "0", "40", f"url:{q}", "tags:K").get("songinfo_loop") or []:
            if row.get("artwork_url"):
                link = qobuz_album_link(row["artwork_url"])
    share_cache[album_id] = {"url": link}
    return share_cache[album_id]


# ───────────────────────── stations: the chill mix's way, for every bin ─────────────────────────


def ha_call(path, data, timeout=30):
    """Home Assistant's REST API, with Soundsquatch's own token (HA_TOKEN); None when there is no token."""
    try:
        with open(HA_TOKEN) as f:
            token = f.read().strip()
    except OSError:
        return None
    req = urllib.request.Request(HA_URL + path, json.dumps(data).encode(), {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def ha_get(path, timeout=15):
    """Home Assistant's REST API, read (GET), with Soundsquatch's own token; None when there is no token or no answer."""
    try:
        with open(HA_TOKEN) as f:
            token = f.read().strip()
        with urllib.request.urlopen(urllib.request.Request(HA_URL + path, headers={"Authorization": "Bearer " + token}), timeout=timeout) as r:
            return json.load(r)
    except Exception:
        return None


NEAR = {}  # the places near home, once found


def near_places(km=40, most=10):
    """The cities near the house, nearest first, for Live Archive's Close to home: Home Assistant's home location
    against a list of the world's cities kept here (cities.tsv, GeoNames, 50,000 people or more), so where the house is
    never leaves it. [] with no Home Assistant."""
    if "names" in NEAR and time.time() - NEAR.get("at", 0) < 86400:
        return NEAR["names"]
    cfg = ha_get("/api/config") if HA_URL else None
    names = []
    if cfg and cfg.get("latitude") is not None:
        lat, lon = float(cfg["latitude"]), float(cfg["longitude"])
        near = []
        try:
            with open(os.path.join(HERE, "cities.tsv"), encoding="utf-8") as f:
                for line in f:
                    if line.startswith("#"):
                        continue
                    name, _, _, a, b, _ = line.rstrip("\n").split("\t")
                    a, b = float(a), float(b)
                    d = 6371 * 2 * math.asin(math.sqrt(math.sin(math.radians(a - lat) / 2) ** 2 + math.cos(math.radians(lat)) * math.cos(math.radians(a)) * math.sin(math.radians(b - lon) / 2) ** 2))
                    if d <= km:
                        near.append((d, name))
        except OSError:
            pass
        names = [n for _, n in sorted(near)][:most]
    NEAR.update(names=names, at=time.time())
    return names


DSTM = "plugin.dontstopthemusic:provider"
STATION_SEEDS, STATION_TRACKS = 3, 9


def kv_get(k, default=None):
    with db() as c:
        row = c.execute("select v from kv where k = ?", (k,)).fetchone()
    return json.loads(row[0]) if row else default


def kv_set(k, v):
    with db_lock, db() as c:
        c.execute("insert or replace into kv values (?,?)", (k, json.dumps(v, ensure_ascii=False)))


STARTER_STATIONS, STARTER_SEEDS = 8, 10


def starter_stations():
    """A new house's stations, made once from its own shelves when most of their genres are known: one for each of its
    biggest genres (four artists at least; the broad ones, rock and pop and the like, only to make up the number),
    seeded with the artists who have the most records in it, never-plays left out. None (and asked again later) while
    the genres are still being found. A house that has stations, or has had them and deleted them, keeps its own."""
    if kv_get("stations_started"):
        return
    with db() as c:
        if c.execute("select count(*) from stations").fetchone()[0]:
            kv_set("stations_started", True)  # a house with stations already (made before this, or by hand)
            return
    with lib_lock:
        albums = [a for a in library["albums"] if key(a[2]) not in NOT_ARTISTS]
    if not albums or sum(1 for a in albums if a[8]) < 0.6 * len(albums):
        return
    with db() as c:
        banned = {k for (k,) in c.execute("select k from bans where kind = 'artist'")}
    by_genre = {}
    for a in albums:
        if key(a[2]) in banned:
            continue
        for g in a[8]:
            by_genre.setdefault(g, Counter())[a[2]] += 1
    ranked = sorted(((g, n) for g, n in by_genre.items() if len(n) >= 4), key=lambda x: -len(x[1]))
    chosen = [x for x in ranked if x[0] not in house_genres.BROAD][:STARTER_STATIONS]
    chosen += [x for x in ranked if x[0] in house_genres.BROAD][:STARTER_STATIONS - len(chosen)]
    rows = []
    for n, (g, artists) in enumerate(chosen):
        seeds, seen = [], set()
        for name, _ in artists.most_common():  # one spelling of each ("Spiritualized®" is Spiritualized)
            loose = match.squash(match.fold(name))
            if loose not in seen and len(seeds) < STARTER_SEEDS:
                seen.add(loose)
                seeds.append(name)
        blurb = house_genres.BLURBS.get(g) or f"From your shelves: {', '.join(seeds[:2])} and {seeds[2]}."
        rows.append((re.sub(r"[^a-z0-9]+", "-", g.lower()).strip("-"), g, blurb, json.dumps(seeds, ensure_ascii=False), n))
    with db_lock, db() as c:
        c.executemany("insert or replace into stations (key, name, blurb, seeds, pos) values (?,?,?,?,?)", rows)
    kv_set("stations_started", True)
    if kv_get("exclude_albums") is None:
        kv_set("exclude_albums", [])


def import_stations():
    starter_stations()


def station_rows():
    with db() as c:
        return [{"key": k, "name": n, "blurb": b, "seeds": json.loads(sd), "dig": json.loads(dg) if dg else None, "beyond": beyond is None or bool(beyond), "deep": bool(deep)}
                for k, n, b, sd, dg, beyond, deep in c.execute("select key, name, blurb, seeds, dig, beyond, deep from stations order by pos, name")]


# ───────────────────────── the sound of each album: dynamic range, and whether its lossless copy is the real thing ─────────────────────────
# sound.py reads each local file's audio once (ffmpeg, numpy; nothing leaves the house), in the background and gently:
# Recently added first, an album someone opens at once. Kept by file (path, size, modified), so a file replaced is read again.
sound_wanted, sound_wake = [], threading.Event()


def sound_track(path):
    """A file's measurements, read now if not kept (or the file changed since)."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    with db() as c:
        row = c.execute("select size, mtime, data from sound where path = ?", (path,)).fetchone()
    if row and row[0] == st.st_size and abs(row[1] - st.st_mtime) < 1:
        return json.loads(row[2])
    try:
        got = sound.analyse(path) or {}
    except Exception as e:
        note_error(f"sound: {os.path.basename(path)}: {type(e).__name__}: {e}"[:200])
        got = {}
    with db_lock, db() as c:
        c.execute("insert or replace into sound values (?,?,?,?)", (path, st.st_size, st.st_mtime, json.dumps(got)))
    return got


def sound_files(album_id):
    """An album's local files, in order: [(title, path)]; [] for one that streams."""
    rows = rpc("", "titles", "0", "300", f"album_id:{album_id}", "sort:tracknum", "tags:tuo").get("titles_loop") or []
    return [(t.get("title") or "", file_path(t.get("url") or "")) for t in rows if file_path(t.get("url") or "")], rows


def sound_kept(path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    with db() as c:
        row = c.execute("select size, mtime, data from sound where path = ?", (path,)).fetchone()
    return json.loads(row[2]) if row and row[0] == st.st_size and abs(row[1] - st.st_mtime) < 1 else None


def album_sound(album_id, read=False):
    """One album (one version of it) as sound.py found it: its format, dynamic range (the album's and each track's), and
    what its lossless copy really is. Tracks not read yet are read now (read) or left for sound_loop (counted in "todo")."""
    files, rows = sound_files(album_id)
    if not files:
        return {"local": False}
    types = Counter((t.get("type") or "").lower() for t in rows)
    kind = types.most_common(1)[0][0]
    t0 = next((t for t in rows if (t.get("type") or "").lower() == kind), rows[0])
    info = rpc("", "songinfo", "0", "40", f"track_id:{t0.get('id')}", "tags:IrTo").get("songinfo_loop") or []
    det = {k: v for d in info for k, v in d.items()}
    lossless = kind in LOSSLESS or kind in DSD
    tracks, todo = [], 0
    for title, path in files:
        m = sound_track(path) if read else sound_kept(path)
        todo += m is None
        tracks.append({"title": title, "dr": (m or {}).get("dr"), "cutoff": (m or {}).get("cutoff"), "cliff": (m or {}).get("cliff"), "m": m})
    got = [t["m"] for t in tracks if t["m"]]
    rate, bits = int(det.get("samplerate") or 0), int(det.get("samplesize") or 0)
    v, cut = sound.verdict(got, lossless, rate or 44100, bits) if got else ("", 0)
    return {"local": True, "type": kind, "lossless": lossless, "rate": rate, "bits": bits,
            "kbps": int(re.sub(r"\D.*", "", str(det.get("bitrate") or "")) or 0), "dr": sound.album_dr(got), "verdict": v if not todo else "", "cutoff": cut,
            "tracks": [{"title": t["title"], "dr": None if t["dr"] is None else int(round(t["dr"]))} for t in tracks], "todo": todo, "of": len(tracks)}


def sound_api(req):
    """/api/sound?id=: an album's sound, as far as it's read; one not read yet goes to the front of the queue."""
    i = str(req.get("id") or "")
    if not i.isdigit() or backend_ma.ON:
        return {"local": False}
    out = album_sound(int(i))
    if out.get("todo"):
        if int(i) not in sound_wanted:
            sound_wanted.insert(0, int(i))
        sound_wake.set()
    return out


def sound_suspects():
    """Lossless copies that aren't what they say: made from an MP3 or the like, or a hi-res file made from a CD. Every
    version on the shelves, as far as sound_loop has read."""
    if backend_ma.ON:
        return {"suspects": []}
    with db() as c:
        found = {int(k): json.loads(v) for k, v in c.execute("select id, data from sound_album")}
    with lib_lock:
        albums = library["albums"]
    out = []
    for e in albums:
        for i, title, q in [(e[0], e[1], e[6])] + [(v[0], v[1], v[2]) for v in e[10]]:
            s = found.get(i)
            if s and s.get("verdict") in ("lossy", "upsampled"):
                out.append({"id": i, "main": e[0], "artist": e[2], "title": title, "quality": q, "verdict": s["verdict"], "cutoff": s.get("cutoff"), "dr": s.get("dr")})
    return {"suspects": out}


def sound_loop():
    """Every album on the shelves (each version) read once, gently: one file at a time, never while the turntable plays
    (its capture comes first), an album someone opened first, then Recently added's order."""
    if backend_ma.ON:
        return
    time.sleep(120)
    while True:
        try:
            with db() as c:
                done = {int(k) for (k,) in c.execute("select id from sound_album")}
            with lib_lock:
                albums = sorted(library["albums"], key=lambda e: -(e[11] or 0))
            queue = list(sound_wanted) + [i for e in albums for i in [e[0]] + [v[0] for v in e[10]] if i not in done]
            if not queue:
                sound_wake.wait(3600)
                sound_wake.clear()
                continue
            i = queue[0]
            if i in sound_wanted:
                sound_wanted.remove(i)
            while TT["state"] not in ("idle",):
                time.sleep(60)
            s = album_sound(i, read=True)
            with db_lock, db() as c:
                c.execute("insert or replace into sound_album values (?,?,?)", (i, json.dumps({k: s.get(k) for k in ("local", "verdict", "cutoff", "dr")}), time.time()))
            time.sleep(2)
        except Exception as e:
            note_error(f"sound loop: {type(e).__name__}: {e}"[:200])
            time.sleep(300)


def station_arts(albums, seeds):
    """Four covers from the shelves for a station's card, each by a different seed artist."""
    keys, arts = {key(n) for n in seeds}, []
    for a in albums:
        if key(a[2]) in keys and a[4] and a[2] not in [x[1] for x in arts]:
            arts.append((a[4], a[2]))
        if len(arts) == 4:
            break
    return [x[0] for x in arts]


def stations():
    """The stations, each with its seed artists and four covers from the shelves for its card, and stations the
    library suggests (station_ideas, "Station ideas for you")."""
    if not feature("stations"):
        return {"stations": [], "token": True}
    import_stations()
    with lib_lock:
        albums = library["albums"]
    rows = station_rows()
    out = [dict(st, arts=station_arts(albums, st["seeds"])) for st in rows]
    try:
        ideas = [dict(x, arts=station_arts(albums, x["seeds"])) for x in station_ideas(albums, rows)] if rows else []
    except Exception as e:
        note_error(f"station ideas: {type(e).__name__}: {e}"[:200])
        ideas = []
    return {"stations": out, "ideas": ideas, "token": True}


IDEAS_MOST, IDEAS_POOL, IDEAS_SEEDS, IDEAS_KIN = 6, 30, 8, 5


def station_ideas(albums, rows, day=None):
    """Stations the library could have and doesn't: artists with no station between them. Two kinds. Around an artist:
    one the house has plenty of (records, and plays this past year) with at least five kin on the shelves (the
    service's similar artists and ListenBrainz's, both ways), none of them a seed anywhere. And a genre with no station:
    six of its artists or more, hardly any a seed, five of them like two others of them at least. Each artist in one idea only; the biggest first. "genre" is the one
    most of its artists share when no station has that name (the app calls the rest "Like" their artist). One turned
    down (Not this one) isn't offered again; banned artists never are. Six a day, from the best thirty: they change each
    day (the bigger ones come up more often), and stay put through the day."""
    no = set(kv_get("station_ideas_no") or [])
    with db() as c:
        banned = {k for (k,) in c.execute("select k from bans where kind = 'artist'")}
        lb = [(n, json.loads(d)) for n, d in c.execute("select name, data from similar")]
    loose = lambda n: match.squash(match.fold(n or ""))
    name, recs, genres = {}, Counter(), {}
    for a in albums:
        k = loose(a[2])
        if not k or key(a[2]) in NOT_ARTISTS or key(a[2]) in banned:
            continue
        name.setdefault(k, a[2])
        recs[k] += 1
        genres.setdefault(k, Counter()).update(a[8] or [])
    seeded = {loose(n) for st in rows for n in st["seeds"]}
    kin = {}

    def link(a, b):
        if a in name and b in name and a != b:
            kin.setdefault(a, set()).add(b)
            kin.setdefault(b, set()).add(a)
    for k in list(name):
        for x in ((get_profile(name[k])[0] or {}).get("qobuz") or {}).get("similar") or []:
            link(k, loose(x.get("name")))
    for n, lst in lb:
        for m, _ in lst:
            link(loose(n), loose(m))
    played = Counter()
    for k, (done, _) in ap_history().items():
        played[loose(k)] += done
    weight = {k: recs[k] + min(played[k], 200) / 20 for k in name}
    taken = {loose(st["name"]) for st in rows}
    used, found, hubs = set(seeded), [], ap_hubs()
    for a in sorted(name, key=lambda k: -(weight[k] + 0.3 * len(kin.get(k, ())))):
        if a in used or "artist:" + a in no or recs[a] < 2:
            continue
        near = [b for b in kin.get(a, ()) if b not in used]
        if len(near) < IDEAS_KIN:
            continue
        near.sort(key=lambda b: -(math.log1p(weight[b]) + 4 * len(kin.get(b, set()) & kin[a]) / len(kin.get(b, ())) ** 0.5) * min(h.get(autoplay.fold(name[b]), 1) for h in hubs.values()))  # the famous are like everyone: autoplay's hub weights
        seeds = [a] + near[:IDEAS_SEEDS - 1]
        found.append({"id": "artist:" + a, "around": a, "seeds": seeds, "w": sum(weight[k] for k in seeds)})
        used.update(seeds)
    by_genre = {}
    for k in name:
        for g in genres[k]:
            by_genre.setdefault(g, []).append(k)
    for g, ks in by_genre.items():
        if g in house_genres.BROAD or loose(g) in taken or "genre:" + g in no or len(ks) < 6 or sum(k in seeded for k in ks) > 0.15 * len(ks):
            continue
        free = [k for k in ks if k not in used]
        free = [k for k in free if len(kin.get(k, set()) & set(free)) >= 2]  # a genre's artists that are like each other, not just filed together
        seeds = sorted(free, key=lambda k: -weight[k])[:IDEAS_SEEDS]
        if len(seeds) >= 5:
            found.append({"id": "genre:" + g, "genre": g, "seeds": seeds, "w": sum(weight[k] for k in seeds)})
            used.update(seeds)
    found.sort(key=lambda x: -x["w"])
    rng = random.Random(day or time.strftime("%Y-%m-%d"))  # the day's six: a weighted draw (Efraimidis-Spirakis), the same all day
    today = sorted(found[:IDEAS_POOL], key=lambda x: -rng.random() ** (1 / max(x["w"], 0.1)))[:IDEAS_MOST]
    ideas = []
    for x in sorted(today, key=lambda x: -x["w"]):
        g = x.get("genre")
        if not g:  # the genre most of its artists share, if it's particular and free
            share = Counter(y for k in x["seeds"] for y in genres[k])
            g = next((y for y, n in share.most_common() if n * 2 >= len(x["seeds"]) and y not in house_genres.BROAD and loose(y) not in taken), "")
        if g:
            taken.add(loose(g))
        ideas.append({"id": x["id"], "genre": g, "around": name[x["around"]] if x.get("around") else "", "seeds": [name[k] for k in x["seeds"]]})
    return ideas


def tracks_by(name, exclude, ban_keys=frozenset()):
    """Every track in the library by the artist named just so (any role), less excluded albums and banned tracks: [url]."""
    found = rpc("", "artists", "0", "20", f"search:{name}").get("artists_loop") or []
    ids = [a["id"] for a in found if (a.get("artist") or "").lower() == name.lower()] or [a["id"] for a in found[:1]]
    out = []
    for i in ids:
        for t in rpc("", "titles", "0", "2000", f"artist_id:{i}", "tags:ula").get("titles_loop") or []:
            album = (t.get("album") or "").lower()
            if t.get("url") and not any(x.lower() in album for x in exclude) and ("track", ban_key("track", t.get("artist") or name, t.get("title") or "")) not in ban_keys:
                out.append(t["url"])
    return out


def spread_artists(items, artist_of, rng=random):
    """Items in a random order with no artist twice running, where the artists allow: each next one drawn from the
    artists with the most left (so the last few aren't one artist's), never the artist just played. The station's
    opening nine played Acetone twice and Imogen Heap three times running (2026-12-14)."""
    left = {}
    for x in items:
        left.setdefault(artist_of(x), []).append(x)
    for v in left.values():
        rng.shuffle(v)
    out, last = [], None
    while left:
        most = max(len(v) for a, v in left.items() if a != last) if any(a != last for a in left) else 0
        pool = [a for a, v in left.items() if a != last and len(v) == most] or list(left)
        a = rng.choice(pool)
        out.append(left[a].pop())
        if not left[a]:
            del left[a]
        last = a
    return out


def station_opening(st, ban_keys, plays=None, room="", now=None, rng=None):
    """A station's opening: three of its seed artists the shelves have (shuffled), three songs from each, chosen as
    Squatchmix chooses a library artist's (best_tracks: whole songs, never two from one album, the hearted and the
    finished first), under the house's rules (a song heard through in the last two weeks rests; each opening song counts
    for the next), then mixed so no artist plays twice running. Before, nine songs drawn from the three seeds' every
    track at random: the biggest catalogue took six of nine (Low, Tycho), and the songs of last night came again, as the
    rules weren't asked (a simulated Chill, 2026-12-15). Returns (picked, ["track:ID"], {"track:ID": seed})."""
    rng = rng or random.Random()
    rules = autoplay.Rules(ap_opts(), ap_plays(60) if plays is None else plays, room, now=now)
    names = [n for n in st["seeds"] if ("artist", ban_key("artist", n)) not in ban_keys]
    rng.shuffle(names)
    each = max(1, STATION_TRACKS // STATION_SEEDS)
    picked, first, by = [], [], {}
    for n in names:
        with lib_lock:
            here = key(n) in library["artists"]
        if not here:
            continue
        songs = [x for x in best_tracks(n, each * 4, random.Random(rng.random()), full=True) or [] if x.get("track_id") and rules.song_ok(x["artist"], x.get("title"), x.get("album"))]
        if not songs:
            continue
        for x in songs[:each]:
            rules.add(x["artist"], x.get("title"))
            u = f"track:{x['track_id']}"
            first.append(u)
            by[u] = n
        picked.append(n)
        if len(picked) == STATION_SEEDS:
            break
    return picked, spread_artists(first, lambda u: by.get(u, u)), by


def start_station(req):
    """A station on in a room. What it starts from: its seed artists (three that the library has, nine of their tracks),
    or, for one made from a dig, songs from the albums the dig finds now (the app works the dig out as it starts it, so
    "not heard in a year" is this year's). Then, Beyond your shelves: the radio (Don't Stop the Music, turned on if it is
    off) carries on with more like them. Not: Soundsquatch keeps the queue topped up from the shelves alone (shelf_keeper),
    from the dig's albums or the seed artists and the shelves' artists like them."""
    k, player = req.get("key") or "", req.get("player") or PLAYER
    st = next((x for x in station_rows() if x["key"] == k), None)
    if not st or not lms_qobuz.PLAYER.match(player):
        return {"error": "no such station or room"}
    with db() as c:
        ban_keys = {(kd, kk) for kd, kk in c.execute("select kind, k from bans")}
    ids = [int(i) for i in req.get("ids") or [] if str(i).lstrip("-").isdigit() and int(i) > 0]
    names = [n for n in st["seeds"] if ("artist", ban_key("artist", n)) not in ban_keys]  # a banned artist is never a seed
    by = {}  # each opening song's seed artist, to space them
    random.shuffle(names)
    if st["dig"] is not None and not ids:
        return {"error": "nothing in your library fits its dig now"}
    if st["dig"] is not None:
        pool = ["album:" + str(i) for i in ids]
        first = shelf_pick(pool, set(), STATION_TRACKS, ban_keys)
        picked = []
    elif st["beyond"] and ap_enabled():  # Squatchmix carries on: the opening by its rules (station_opening)
        picked, first, by = station_opening(st, ban_keys, room=player)
        if not first:
            return {"error": "none of its seed artists are in your library"}
        pool = first
    else:
        exclude, picked, urls = kv_get("exclude_albums", []), [], []
        for n in names:
            got = tracks_by(n, exclude, ban_keys)
            if got:
                picked.append(n)
                urls += got
                by.update({u: n for u in got})
            if len(picked) == STATION_SEEDS:
                break
        if not urls:
            return {"error": "none of its seed artists are in your library"}
        first = random.sample(urls, min(STATION_TRACKS, len(urls)))
        pool = urls
        if not st["beyond"]:  # its seeds and the shelves' artists like them
            for n in like_on_shelves(picked):
                pool += tracks_by(n, exclude, ban_keys)
    if not first:
        return {"error": "no songs to start from"}
    quiet_reset[player] = time.time() + 10
    rpc(player, "playlist", "clear")
    first = spread_artists(first, lambda u: by.get(u, u))  # mixed, never one artist twice running (not Lyrion's shuffle: see below)
    for u in first:
        shelf_add(player, u)
    radio_added[player] = {u for u in first if "://" in u}
    radio_keep()
    shelf_sessions.pop(player, None)
    autoplay_sessions.pop(player, None)
    if st["beyond"] and ap_enabled():  # Soundsquatch's own radio carries on, from the seeds (ap_keep_once)
        autoplay_sessions[player] = {"station": st["key"], "seeds": [n for n in st["seeds"] if ("artist", ban_key("artist", n)) not in ban_keys], "at": time.time(),
                                     "focus": picked}  # the seeds it opened with: today's centre (autoplay.rank)
        ap_wake.set()
    elif st["beyond"]:
        if (rpc(player, "playerpref", DSTM, "?").get("_p2") or "0") in ("0", ""):
            rpc(player, "playerpref", DSTM, "PLUGIN_LASTMIX_DSTM_ITEM")
    else:
        shelf_sessions[player] = {"station": st["key"], "pool": pool, "used": set(first), "at": time.time()}
    sessions_keep()
    rpc(player, "playlist", "shuffle", "0")  # in order: the opening songs are mixed here; Lyrion's shuffle reshuffles
    rpc(player, "playlist", "index", "0")     # what has played whenever more is added (Shaker twice, 2026-12-14)
    rpc(player, "mode", "play")
    return {"ok": True, "station": st["name"], "seeds": picked, "beyond": st["beyond"]}


# a station that stays on the shelves, playing in a room: what it may play ("album:ID" or a track's url) and what it has
shelf_sessions = {}  # player → {station, pool, used, at}


def like_on_shelves(names, most=8):
    """The shelves' artists like these (their profiles' similar artists that are on the shelves), for a station that
    stays home: theirs, and their kin's."""
    with lib_lock:
        shelf = {key(a[2]): a[2] for a in library["albums"]}
    out = []
    for n in names:
        for x in ((get_profile(n)[0] or {}).get("qobuz") or {}).get("similar") or []:
            k = key(x.get("name") or "")
            if k in shelf and shelf[k] not in out and key(shelf[k]) not in {key(m) for m in names}:
                out.append(shelf[k])
    return out[:most]


def shelf_pick(pool, used, n, ban_keys):
    """n songs from a station's pool, none used this session: from an album, one whole song at a time (no intros, no
    hidden tracks, none banned), each from a different album while there are albums enough."""
    rng = random.Random()
    left = [p for p in pool if p not in used]
    rng.shuffle(left)
    out = []
    for p in left:
        if p.startswith("album:"):
            songs = [t for t in album_tracks(int(p[6:])) if 100 <= t["duration"] <= 900 and not ASIDE.search(t["title"]) and not banned(t, ban_keys)
                     and "track:" + str(t["id"]) not in used]
            if songs:
                out.append("track:" + str(rng.choice(songs)["id"]))
        else:
            out.append(p)
        if len(out) >= n:
            break
    return out


def shelf_add(player, what):
    if what.startswith("track:"):
        rpc(player, "playlistcontrol", "cmd:add", "track_id:" + what[6:])
    else:
        rpc(player, "playlist", "add", what)


def shelf_keep_once():
    """One look at each room playing a station that stays on the shelves: fewer than four songs left, six more from its
    pool (so the queue never runs out, and the radio never takes over); the pool used up, it starts over (the session's
    memory let go). A room stopped six hours lets its station go."""
    for player, ses in list(shelf_sessions.items()):
        try:
            st = rpc(player, "status", "-", "1")
            if st.get("mode") != "play" and time.time() - ses["at"] > 6 * 3600:
                shelf_sessions.pop(player, None)
                continue
            left = int(st.get("playlist_tracks") or 0) - int(st.get("playlist_cur_index") or 0) - 1
            if left >= 4:
                continue
            with db() as c:
                ban_keys = {(kd, kk) for kd, kk in c.execute("select kind, k from bans")}
            more = shelf_pick(ses["pool"], ses["used"], 6, ban_keys)
            if not more:
                ses["used"] = set()
                more = shelf_pick(ses["pool"], ses["used"], 6, ban_keys)
            recent_cmd[player] = time.time()  # ours: not the radio's
            for u in more:
                shelf_add(player, u)
            ses["used"].update(more)
            ses["at"] = time.time()
        except Exception as e:
            note_error(f"shelf keeper: {type(e).__name__}: {e}"[:200])


def shelf_keeper():
    """Every twenty seconds, the rooms playing a station that stays on the shelves topped up (shelf_keep_once). A queue
    loaded or cleared by anyone else ends one (radio_event)."""
    time.sleep(30)
    while True:
        shelf_keep_once()
        sessions_keep()
        time.sleep(20)


def station_edit(req):
    """A station changed: a seed artist added or taken off, renamed, a new one made, or one deleted."""
    what, k = req.get("what"), req.get("key") or ""
    rows = {x["key"]: x for x in station_rows()}
    if what == "new":
        name = (req.get("name") or "").strip()[:60]
        if not name:
            return {"error": "no name"}
        k = re.sub(r"[^a-z]", "", name.lower())[:20] or "station"
        while k in rows:
            k += "x"
        with db_lock, db() as c:
            dig = req.get("dig") if isinstance(req.get("dig"), dict) else None  # made from a dig: {page, f}; it stays on the shelves to begin with
            seeds = list(dict.fromkeys(str(x).strip()[:120] for x in (req.get("seeds") or [])[:30] if str(x).strip()))  # an idea taken: its artists
            c.execute("insert into stations (key, name, blurb, seeds, pos, dig, beyond) values (?,?,?,?,?,?,?)",
                      (k, name, (req.get("blurb") or "").strip()[:120], json.dumps(seeds, ensure_ascii=False), len(rows), json.dumps(dig, ensure_ascii=False) if dig else None, 0 if dig else 1))
        if seeds:
            ap_wake.set()
        return {"ok": True, "key": k}
    if what == "noidea":  # a suggested station turned down: not offered again
        kv_set("station_ideas_no", list(dict.fromkeys((kv_get("station_ideas_no") or []) + [str(req.get("id") or "")[:200]])))
        return {"ok": True}
    if k not in rows:
        return {"error": "no such station"}
    st = rows[k]
    if what in ("add", "remove"):
        artist = (req.get("artist") or "").strip()[:120]
        if not artist and lms_qobuz.PLAYER.match(req.get("player") or ""):  # the artist the room is playing
            cur = (rpc(req["player"], "status", "-", "1", "tags:a").get("playlist_loop") or [{}])[0]
            artist = (split_artists(cur.get("artist") or "") or [""])[0]
        if not artist:
            return {"error": "no artist"}
        seeds = [x for x in st["seeds"] if key(x) != key(artist)] + ([artist] if what == "add" and artist else [])
        with db_lock, db() as c:
            c.execute("update stations set seeds = ? where key = ?", (json.dumps(seeds, ensure_ascii=False), k))
        ap_wake.set()  # the new seed's similar artists fetched now
        return {"ok": True, "artist": artist, "already": what == "add" and any(key(x) == key(artist) for x in st["seeds"])}
    elif what == "rename":
        with db_lock, db() as c:
            c.execute("update stations set name = ?, blurb = ? where key = ?", ((req.get("name") or st["name"]).strip()[:60], (req.get("blurb") if req.get("blurb") is not None else st["blurb"]).strip()[:120], k))
    elif what == "beyond":  # Beyond your shelves, on or off
        with db_lock, db() as c:
            c.execute("update stations set beyond = ? where key = ?", (1 if req.get("on") else 0, k))
    elif what == "deep":  # a deep dive: the least known of its kin, most of it from beyond (autoplay.obscurity)
        with db_lock, db() as c:
            c.execute("update stations set deep = ? where key = ?", (1 if req.get("on") else 0, k))
    elif what == "delete":
        with db_lock, db() as c:
            c.execute("delete from stations where key = ?", (k,))
    else:
        return {"error": "unknown"}
    return {"ok": True}


# ───────────────────────── never play: banned artists and tracks, kept out of what the radio brings ─────────────────────────
def ban_key(kind, artist, title=""):
    return key(artist) if kind == "artist" else key(title) + "|" + key(artist)


def taste(artist, title="", album=""):
    """What's set for a song, its album and its artist, for the queue's How often grid: each kind's key, whether it is
    Squatchblocked, and its lean ("less", "more" or "")."""
    first = (split_artists(artist) or [artist])[0] if artist else ""  # an artist's own marks by the first name; a song's and an album's by the whole credit, as they're made
    want = {kd: ban_key(kd, first if kd == "artist" else artist, t) for kd, t in (("track", title), ("album", album), ("artist", "")) if artist and (t or kd == "artist")}
    with db() as c:
        bs = {(kd, kk) for kd, kk in c.execute("select kind, k from bans")}
        ls = {(kd, kk): w for kd, kk, w in c.execute("select kind, k, way from leans")}
    return {kd: {"key": k, "ban": (kd, k) in bs, "lean": ("more" if ls[(kd, k)] > 0 else "less") if (kd, k) in ls else ""} for kd, k in want.items()}


def bans():
    with db() as c:
        return [{"kind": k, "key": kk, "label": l, "at": round(a)} for k, kk, l, a in c.execute("select * from bans order by at desc")]


def ban(req):
    """Never play an artist, or one track; a ban lifted. What is playing now, if it is what was banned, is skipped."""
    kind, artist, title, player = req.get("kind"), (req.get("artist") or "").strip(), (req.get("title") or "").strip(), req.get("player") or ""
    if req.get("unban"):  # by name: an artist, or a track as "title - artist" or by its two names
        if kind == "track" and not title and " - " in artist:
            title, _, artist = artist.rpartition(" - ")
        req["lift"] = ban_key(kind, artist, title)
    if req.get("lift"):
        with db_lock, db() as c:
            c.execute("delete from bans where kind = ? and k = ?", (kind, req["lift"]))
        return {"ok": True, "bans": bans()}
    if not artist and lms_qobuz.PLAYER.match(player):  # what the room is playing (the wall's and the panels' buttons)
        cur = (rpc(player, "status", "-", "1", "tags:at").get("playlist_loop") or [{}])[0]
        cur = (rpc(player, "status", "-", "1", "tags:atl").get("playlist_loop") or [{}])[0]
        artist, title = (split_artists(cur.get("artist") or "") or [""])[0] if kind == "artist" else (cur.get("artist") or ""), (cur.get("album") if kind == "album" else cur.get("title")) or ""
    if kind not in ("artist", "track", "album") or not artist or (kind in ("track", "album") and not title):
        return {"error": "nothing to ban"}
    k = ban_key(kind, artist, title)
    with db_lock, db() as c:
        c.execute("insert or replace into bans values (?,?,?,?)", (kind, k, artist if kind == "artist" else f"{title} — {artist}", time.time()))
    if lms_qobuz.PLAYER.match(player):
        cur = (rpc(player, "status", "-", "1", "tags:atl").get("playlist_loop") or [{}])[0]
        if banned(cur, {(kind, k)}):
            skip_ahead(player)  # banned while it plays: skipped, whoever put it on
        threading.Thread(target=sweep_room, args=(player,), daemon=True).start()
    return {"ok": True, "artist": artist, "title": title}


STALL_AFTER = 45  # seconds a song may sit "waiting to play" (a normal start takes a few)
STALL_CAP = 3  # skips a room may make so in a quarter of an hour, so a dead service doesn't empty a queue


def stall_watch():
    """A song whose stream never comes: Lyrion asks for it and waits, the player sits silent, and nothing moves on (a Qobuz
    track gone bad does it, now and then, for twenty minutes and more). Seen waiting well past a normal start, it goes on
    the never-play list and the room skips ahead; radio streams (no length) are left to themselves."""
    seen, acted, done = {}, {}, set()  # player → (the song, since when waiting); player → [when it skipped]; (player, song) acted on
    while True:
        time.sleep(5)
        try:
            players = [p for p in rpc("", "players", "0", "100").get("players_loop") or [] if p.get("connected")]
        except Exception:
            continue
        for p in players:
            pid = p.get("playerid") or ""
            try:
                st = rpc(pid, "status", "-", "1", "tags:atdu")
            except Exception:
                continue
            cur = (st.get("playlist_loop") or [{}])[0]
            meta = st.get("remoteMeta") or {}
            try:
                length = float(st.get("duration") or meta.get("duration") or cur.get("duration") or 0)
            except (TypeError, ValueError):
                length = 0
            song = (st.get("playlist_cur_index"), cur.get("url") or cur.get("title"))
            if st.get("mode") != "play" or not st.get("waitingToPlay") or length <= 0:
                seen.pop(pid, None)
                continue
            if not seen.get(pid) or seen[pid][0] != song:
                seen[pid] = (song, time.time())
                continue
            if time.time() - seen[pid][1] < STALL_AFTER:
                continue
            seen.pop(pid, None)
            if (pid, song) in done:
                continue  # acted on already, and the room didn't move on (the player itself wedged): once is enough
            done.add((pid, song))
            recent = [t for t in acted.get(pid, []) if time.time() - t < 900]
            what = f'{cur.get("title") or meta.get("title") or "?"} — {cur.get("artist") or meta.get("artist") or "?"}'
            if len(recent) >= STALL_CAP:
                note_error(f"{p.get('name')}: {what} won't start, and the room has skipped {STALL_CAP} already; left as it is"[:200])
                continue
            acted[pid] = recent + [time.time()]
            try:
                got = ban({"kind": "track", "player": pid})  # the song now playing, kept out from now on, and skipped
                if got.get("error"):
                    skip_ahead(pid)
                print(f"stalled: {p.get('name')}: {what} never started; on the never-play list, and skipped", flush=True)
                note_error(f"{p.get('name')}: {what} never started (its stream didn't come); put on the never-play list and skipped"[:200])
            except Exception as e:
                note_error(f"stall {p.get('name')}: {type(e).__name__}: {e}"[:200])


def skip_ahead(player):
    """The room on to the next song in its queue, by its place: Lyrion ignores "+1" while it waits on a stream that never
    comes, but not a place named outright. At the queue's end, the room stops."""
    st = rpc(player, "status", "-", "1")
    nxt = int(st.get("playlist_cur_index") or 0) + 1
    if nxt < int(st.get("playlist_tracks") or 0):
        rpc(player, "playlist", "index", str(nxt))
    else:
        rpc(player, "stop")


def banned(t, keys):
    a, ti, alb = t.get("artist") or "", t.get("title") or "", t.get("album") or ""
    if ("artist", ban_key("artist", a)) in keys or any(("artist", ban_key("artist", x)) in keys for x in split_artists(a)) or ("track", ban_key("track", a, ti)) in keys:
        return True
    # a whole album never played (Chad, 2026-12-21: albums first-class), by its album artist or the song's
    return bool(alb) and any(("album", ban_key("album", x, alb)) in keys for x in {t.get("albumartist") or "", a, *split_artists(a)} if x)


# what the radio put in each room's queue (and the tracks a station started it with): the only music a sweep may take out.
# Lyrion's event stream tells: a batch of tracks added with no command from any app just before it is the radio's own
# (Don't Stop the Music works inside Lyrion); anything an app asked for comes after its command ("playlistcontrol …",
# "playlist add …"). A new queue (loaded, cleared) starts the room's record afresh.
radio_added = {}  # player → {track url}; kept in kv too, so a restart of Soundsquatch mid-queue still knows the radio's songs
radio_loaded = []


def radio_keep():
    kv_set("radio_added", {p: sorted(u for u in v if u) for p, v in radio_added.items() if v})


def radio_load():
    """Once: what the radio had added before Soundsquatch last restarted (a queue keeps playing through a restart)."""
    if radio_loaded:
        return
    radio_loaded.append(1)
    for p, urls in (kv_get("radio_added", {}) or {}).items():
        radio_added.setdefault(p, set()).update(urls)
recent_cmd = {}  # player → when an app last put music in its queue
quiet_reset = {}  # player → until when its queue's being emptied is Soundsquatch's own doing (a station starting)
# only commands that put music in: a song taken out or moved (the played songs trimmed at each new song, a sweep) is no
# one's add, and one just before the radio's batch made that batch look an app's (Helloween played, 2026-12-10)
CMD = re.compile(r"^(playlistcontrol cmd:(add|insert|load|play)|playlist (add|insert|play|load|resume|append|inserttracks|playalbum|addalbum|loadalbum|insertalbum)\b)")


def cli_port():
    """Lyrion's command line's port: LMS_CLI_PORT where a house maps it elsewhere (Docker), else Lyrion's own setting."""
    if os.environ.get("LMS_CLI_PORT"):
        return int(os.environ["LMS_CLI_PORT"])
    try:
        return int(rpc("", "pref", "plugin.cli:cliport", "?", timeout=5).get("_p2") or 9090)
    except Exception:
        return 9090


def radio_events():
    """Lyrion's event stream (its CLI), kept open, for what the radio adds to each queue."""
    if backend_ma.ON:
        return  # Music Assistant in Lyrion's place: no Lyrion to find or listen to
    radio_load()
    while True:
        try:
            with socket.create_connection((urllib.parse.urlparse(LMS).hostname or "127.0.0.1", cli_port()), timeout=30) as sock:
                sock.sendall(cli_login() + b"listen 1\n")
                sock.settimeout(None)
                buf = b""
                while True:
                    data = sock.recv(65536)
                    if not data:
                        break
                    buf += data
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        try:
                            text = urllib.parse.unquote(line.decode("utf-8", "replace")).strip()
                            if text.startswith("rescan done"):  # a scan finished (files, or the online library after a favourite): the shelves read again now
                                threading.Thread(target=load_library, kwargs={"force": True}, daemon=True).start()
                            radio_event(text)
                        except Exception:
                            pass
        except Exception:
            pass
        time.sleep(5)


def radio_event(line):
    player, _, rest = line.partition(" ")
    if not lms_qobuz.PLAYER.match(player):
        return
    now = time.time()
    if CMD.match(rest):
        recent_cmd[player] = now
    elif rest.startswith("playlist addtracks") and "listRef" in rest and now - recent_cmd.get(player, 0) > 3:
        m = re.search(r"index:(\d+)", rest)
        start = int(m.group(1)) if m else 0
        def note():  # the batch, read once Lyrion has it in place
            time.sleep(1)
            got = rpc(player, "status", str(start), "100", "tags:u").get("playlist_loop") or []
            radio_added.setdefault(player, set()).update(t.get("url") for t in got if t.get("url"))
            radio_keep()
        threading.Thread(target=note, daemon=True).start()
    elif (rest.startswith("playlist loadtracks") or rest.startswith("playlist clear")) and now > quiet_reset.get(player, 0):
        radio_added[player] = set()
        radio_keep()
        shelf_sessions.pop(player, None)  # something else put on: the station that stayed home is over
        autoplay_sessions.pop(player, None)  # and one reaching beyond (the room's radio, if on, carries on from the new queue)


def sweep_room(player, radio=None):
    """Takes banned music, and excluded albums, out of a room's queue after what is playing, and skips one already
    playing: only what the radio brought (or a station started with). Music put on by hand plays whole. radio: the
    radio's songs, where not radio_added's (Music Assistant: its autoplay's too)."""
    radio = radio_added.get(player, ()) if radio is None else radio
    with db() as c:
        keys = {(k, kk) for k, kk in c.execute("select kind, k from bans")}
    exclude = [x.lower() for x in kv_get("exclude_albums", [])]
    st = rpc(player, "status", "0", "1000", "tags:atlu")
    cur = int(st.get("playlist_cur_index") or 0)
    gone = 0
    out = lambda t: t.get("url") in radio and ((keys and banned(t, keys)) or any(x in (t.get("album") or "").lower() for x in exclude))
    for t in reversed(st.get("playlist_loop") or []):
        i = int(t.get("playlist index") or 0)
        if i > cur and out(t):
            rpc(player, "playlist", "delete", str(i))
            gone += 1
    now = next((t for t in st.get("playlist_loop") or [] if int(t.get("playlist index") or 0) == cur), None)
    if now and st.get("mode") == "play" and out(now):  # one already playing (it began before the sweep came round): skipped
        rpc(player, "playlist", "index", "+1")
        gone += 1
    return gone


def trim_history(player):
    """The house's limit on what played a queue keeps (Settings, House: 0 keeps it all), counted as people would: a whole
    album one, a song on its own one. The oldest beyond it leave from the top, whole albums only, never half of one; the
    album playing (its played songs too) and what's to come untouched (Chad, 2026-12-21)."""
    keep = int(settings["house"].get("queue_history") or 0)
    if not keep or backend_ma.ON:
        return 0
    st, loop = queue_mgr.read(queue_ctx(), player)
    cur = int(st.get("playlist_cur_index") or 0)
    by_i = {queue_mgr.idx(t): t for t in loop}
    now_key = queue_mgr.block_key(by_i[cur]) if cur in by_i else None
    units, last = [], None
    for i in range(cur - 1, -1, -1):  # back from the song playing: its own album's played songs belong to it, not the history
        t = by_i.get(i)
        if t is None:
            break
        k = queue_mgr.block_key(t)
        if not units and k == now_key:
            continue
        if not units or k != last:
            units.append([])
        units[-1].append(i)
        last = k
    gone = sorted((i for u in units[keep:] for i in u), reverse=True)
    for i in gone:
        rpc(player, "playlist", "delete", str(i))
    return len(gone)


def sweeper():
    """Every half minute, the queues of the rooms playing: banned music the radio brought taken out."""
    time.sleep(60)
    radio_load()
    while True:
        try:
            for p in rpc("", "players", "0", "50").get("players_loop") or []:
                if not (p.get("connected") and p.get("isplaying")):
                    continue
                # Music Assistant marks nothing as its autoplay's: what Soundsquatch didn't put there, in a room with it on
                trim_history(p["playerid"])
                radio = set(radio_added.get(p["playerid"], ())) | (backend_ma.autoplay_uris(p["playerid"]) if backend_ma.ON else set())
                if radio:
                    n = sweep_room(p["playerid"], radio)
                    if n:
                        crawl_state["swept"] = crawl_state.get("swept", 0) + n
        except Exception as e:
            note_error(f"sweeper: {type(e).__name__}: {e}"[:200])
        time.sleep(30)


# ───────────────────────── autoplay: Soundsquatch's own radio (autoplay.py), in Don't Stop the Music's place ─────────────────────────
# Made after Last.fm's API went Pro-only (LastMix died with it). Turned on and off for the house in Settings, Squatchmix
# (until 0.21.1, SOUNDSQUATCH_AUTOPLAY in the compose file, read once more to carry a 0 over: load_settings), and each
# room by itself (room_radio). Off: stations and the Radio switch use Lyrion's Don't Stop the Music as before. Music
# Assistant has its own autoplay: none of this runs there.
def ap_enabled():
    return bool(settings["autoplay"].get("enabled", True))


autoplay.fold = key  # names compared as bans and marks compare them
AP_RANGE = {"outside": (0, 100), "agree": (1, 5), "rest_days": (0, 365), "spacing": (0, 50), "day_cap": (1, 50)}
AP_FILL, AP_LOW = 5, 2  # songs added at a time; added when this many or fewer are left after the one playing
autoplay_sessions = {}  # player → {station, seeds, at}: a station reaching beyond the shelves, playing in a room


def sessions_keep():
    """The rooms' stations kept through a restart (installing an update in the morning lost the office's Chill, which
    carried on as the room's radio from its own picks): in kv, written when they change."""
    got = {"ap": autoplay_sessions, "shelf": {p: dict(v, used=sorted(v["used"])) for p, v in shelf_sessions.items()}}
    if got != sessions_keep.last:
        kv_set("station_sessions", got)
        sessions_keep.last = json.loads(json.dumps(got))
sessions_keep.last = None


def sessions_load():
    got = kv_get("station_sessions") or {}
    for p, v in (got.get("ap") or {}).items():
        autoplay_sessions.setdefault(p, v)
    for p, v in (got.get("shelf") or {}).items():
        shelf_sessions.setdefault(p, dict(v, used=set(v.get("used") or [])))
    sessions_keep.last = json.loads(json.dumps(got)) if got else None
ap_wake = threading.Event()  # the fetcher, woken when seeds change
ap_wanted = deque(maxlen=200)  # artists asked about lately (previews, rooms' radios): their lists fetched too
ap_cache = {}  # what's worked out now and then: hubs, history → (when, value)


def ap_opts(over=None):
    o = dict(settings["autoplay"])
    for k, v in (over or {}).items():
        if k in autoplay.DEFAULTS and type(v) is type(autoplay.DEFAULTS[k]):
            o[k] = v
    return o


def ap_rooms():
    return kv_get("autoplay_rooms", {}) or {}


def ap_cached(name, ttl, make):
    at, v = ap_cache.get(name, (0, None))
    if time.time() - at > ttl:
        v = make()
        ap_cache[name] = (time.time(), v)
    return v


def ap_similar(mbid):
    """ListenBrainz's list for one artist, as kept: ([[name, mbid]] or None, when fetched)."""
    with db() as c:
        row = c.execute("select data, fetched from similar where mbid = ?", (mbid,)).fetchone()
    return (json.loads(row[0]), row[1]) if row else (None, 0)


def ap_members(d):
    """Members' other bands, from what MusicBrainz said of each member (kept by person pages; never asked for here)."""
    own, out = (d.get("mb") or {}).get("mbid") or "", []
    with db() as c:
        for r in (d.get("mb") or {}).get("rels") or []:
            if r.get("type") != "member of band" or not r.get("mbid"):
                continue
            row = c.execute("select data from persons where mbid = ?", (r["mbid"],)).fetchone()
            for b in (json.loads(row[0]).get("bands") or []) if row else []:
                if b.get("band") and b.get("name") and b.get("mbid") != own:
                    out.append(b["name"])
    return list(dict.fromkeys(out))


def ap_shelf_spellings():
    """The shelves' artists by a loose key (match.loose: case, accents, punctuation let go): the house's spelling."""
    def make():
        with lib_lock:
            names = [a["name"] for a in library["artists"].values()]
        return {match.loose(n): n for n in names}
    return ap_cached("shelf-spellings", 600, make)


def ap_lists(name):
    """An artist's kin by source, most alike first: {lb, qobuz, members: [names]} (autoplay.rank's lists_for). A name that
    is one of the house's own but for punctuation is given the house's spelling: ListenBrainz's "Carissa’s Wierd" was
    taken for someone new beside the shelves' "Carissa's Wierd" (a simulated Chill, 2026-12-15)."""
    d = get_profile(name)[0] or {}
    out = {"qobuz": [x.get("name") or "" for x in (d.get("qobuz") or {}).get("similar") or []], "members": ap_members(d)}
    mbid = (d.get("mb") or {}).get("mbid") or ""
    if mbid:
        house = house_ids()  # an entry named as one of the house's but with another id is a namesake: not them
        out["lb"] = [n for n, m in ap_similar(mbid)[0] or [] if not (m and house.get(autoplay.fold(n), m) != m)]
    spell = ap_shelf_spellings()
    return {src: [spell.get(match.loose(n), n) for n in names] for src, names in out.items()}


def ap_needs(name):
    """Whether an artist's ListenBrainz list is missing or old (and can be fetched: MusicBrainz knows them)."""
    mbid = ((get_profile(name)[0] or {}).get("mb") or {}).get("mbid") or ""
    if not mbid:
        return False
    got, at = ap_similar(mbid)
    return got is None or time.time() - at > (autoplay.KEEP if got else autoplay.KEEP_EMPTY)


def ap_fetch(name):
    """One artist's ListenBrainz list fetched, if missing or a month old. True when a request went out."""
    if not ap_needs(name):
        return False
    mbid = get_profile(name)[0]["mb"]["mbid"]
    try:
        got = autoplay.fetch_lb(mbid)
    except Exception as e:
        note_error(f"autoplay: ListenBrainz for {name}: {type(e).__name__}: {e}"[:200])
        time.sleep(20)  # turned away or not answering: the old list stays; tried again on the next round
        return True
    with db_lock, db() as c:
        c.execute("insert or replace into similar values (?,?,?,?)", (mbid, name, json.dumps(got, ensure_ascii=False), time.time()))
    ap_cache.pop("hubs", None)
    time.sleep(2)  # gently: one at a time
    return True


def autoplay_fetcher():
    """Ahead of need: every station's seeds, the rooms' radios', what previews asked about and the artists the pages ask
    kin of (Discover's, an artist's page, a genre's: kin) get their similar artists from ListenBrainz (a month kept), so
    nothing is fetched when a queue runs low or a page opens. Woken when seeds change. The lists are fetched whatever
    the music server and with Squatchmix off too, as the pages' kin come from them; only the stations' new artists'
    records, for Squatchmix to play, wait for it."""
    time.sleep(60)
    while True:
        try:
            names = ([n for st in station_rows() for n in st["seeds"]] + [n for ses in list(autoplay_sessions.values()) for n in ses["seeds"]] if ap_enabled() else []) + list(ap_wanted)
            for n in dict.fromkeys(names):
                ap_fetch(n)
            while ap_resolve_wanted:  # names only the service's lists give: their ids
                try:
                    ap_resolve(ap_resolve_wanted[0])
                except Exception as e:
                    note_error(f"squatchmix: who is {ap_resolve_wanted[0]}: {type(e).__name__}: {e}"[:200])
                ap_resolve_wanted.popleft()
            ap_fame_fetch()  # and how famous their kin are
            ap_fame_wanted.clear()
            ap_alias_names()  # a person's other names (Papa M's Pajo), one a round
        except Exception as e:
            note_error(f"autoplay fetcher: {type(e).__name__}: {e}"[:200])
        if ap_enabled() and not backend_ma.ON:
            try:
                for st in station_rows():  # ahead of need: each station's likeliest new artists' records
                    if st["beyond"] and st["seeds"] and not st.get("dig"):
                        ranked, _ = ap_choose(st["seeds"], 0)
                        for a in [a for a in ranked if not a.get("seed") and not a.get("further")][:autoplay.FURTHER_VIA]:
                            ap_fetch(a["name"])  # the nearest kin's own kin: the surprise slot's two steps out
                        for a in [a for a in ranked if not a["mine"] and not a.get("left") and not a.get("seed")][:30]:
                            m = ap_mbids().get(autoplay.fold(a["name"]))
                            if m and kv_get("mb-titles:" + m) is None and m not in ap_titles_wanted:
                                ap_titles_wanted.append(m)
                while ap_titles_wanted:  # new artists' records, to know their songs from a namesake's
                    try:
                        ap_titles(ap_titles_wanted[0], wait=True)
                    except Exception as e:
                        note_error(f"squatchmix: records of {ap_titles_wanted[0]}: {type(e).__name__}: {e}"[:200])
                    ap_titles_wanted.pop(0)
            except Exception as e:
                note_error(f"autoplay fetcher: {type(e).__name__}: {e}"[:200])
        ap_wake.wait(600)
        ap_wake.clear()


def ap_hubs():
    """How much each artist counts by how many lists they're in (the famous are in all of them): autoplay.hub_weights,
    for ListenBrainz's lists and the service's apart ({source: factors}), as each source has its own famous: Gorillaz is
    in 63 of ListenBrainz's 113 lists, and counted among the service's 1,400 as well, looked ordinary (2026-12-14).
    Worked out hourly."""
    def make():
        with db() as c:
            lb = [[n for n, _ in json.loads(d)] for (d,) in c.execute("select data from similar")]
        qobuz = [[x.get("name") or "" for x in ((p[0] or {}).get("qobuz") or {}).get("similar") or []] for p in list(profiles.values())]
        return {"lb": autoplay.hub_weights(lb), "qobuz": autoplay.hub_weights(qobuz)}
    return ap_cached("hubs", 3600, make)


def ap_plays(days):
    try:
        lc = sqlite3.connect(f"file:{LOG_DB}?mode=ro", uri=True, timeout=5)
        rows = [dict(zip(("player", "started", "played", "title", "artist", "album", "outcome"), r))
                for r in lc.execute("select player, started, played, title, artist, album, outcome from plays where started > ?", (time.time() - days * 86400,))]
        lc.close()
        return rows
    except Exception:
        return []


def ap_history():
    """The house's year of listening by artist: {key: (finished, early skips)}, worked out hourly."""
    def make():
        out = {}
        for p in ap_plays(365):
            for a in split_artists(p["artist"] or "")[:1]:
                f, e = out.get(key(a), (0, 0))
                out[key(a)] = (f + (p["outcome"] == "finished"), e + (p["outcome"] == "skipped" and (p["played"] or 0) < autoplay.EARLY))
        return out
    return ap_cached("history", 3600, make)


def ap_title_key(t):
    """An album's title as release lists are matched: no case, punctuation or (Deluxe Edition) asides."""
    return lms_qobuz.plain(re.sub(r"\s*[(\[].*?[)\]]", "", t or ""))


ap_titles_wanted = []  # MusicBrainz ids whose records the fetcher looks up (in the background, where MusicBrainz's busy spells are waited out)


def ap_titles(mbid, wait=False):
    """The titles of everything MusicBrainz has by one artist (by id: that artist and no namesake), as ap_title_key
    keys; kept two months. None when not known yet (asked for in the background, unless wait)."""
    k = "mb-titles:" + mbid
    got = kv_get(k)
    if got and time.time() - got[0] < 60 * 86400:
        return set(got[1])
    if not wait:
        if mbid not in ap_titles_wanted:
            ap_titles_wanted.append(mbid)
            ap_wake.set()
        return set(got[1]) if got else None
    titles, off = set(), 0
    while off < 500:
        page = mb_get("release-group", artist=mbid, limit=100, offset=off)
        rgs = page.get("release-groups") or []
        titles.update(ap_title_key(g.get("title")) for g in rgs)
        off += 100
        if len(rgs) < 100:
            break
    kv_set(k, [time.time(), sorted(t for t in titles if t)])
    return titles


def ap_service_songs(name, player=""):
    """An artist's ten best-known songs on the streaming service, best-known first, kept a month (none found, a week).
    Only when it's sure whose they are. The house's own artists: their page (the house's records say which, among
    namesakes). One new to the house: only one known by MusicBrainz id (ListenBrainz's lists give it), and only songs
    from their own records by that id: the service's one "Kramer" page holds several Kramers, and Galaxie 500's
    producer came as a French dance single, "No Fun (feat. Wynn)" (2026-12-14). None otherwise."""
    mine = key(name) in library["artists"]
    mbid = "" if mine else ap_mbids().get(autoplay.fold(name), "")
    if not mine and not mbid:
        return []  # a stranger only the service's similar artists name: who they are isn't known
    titles = None if mine else ap_titles(mbid)
    if not mine and titles is None:
        return []  # their records are being looked up: next time
    k = "top-songs10s:" + key(name)  # s: since namesakes are left out (2026-12-14)
    got = kv_get(k)
    if got and time.time() - got[0] < (STALE if got[1] else 7 * 86400):
        songs = got[1]
    else:
        s = svc()
        if not s or not hasattr(s, "top_songs"):
            return []
        try:
            who = player if lms_qobuz.PLAYER.match(player or "") else PLAYER
            # never a namesake's: with several of the name and none of their records here, none (lms_qobuz.top_songs_sure)
            songs = [dict(x, artist=name) for x in (s.top_songs_sure(name, who, 10) if hasattr(s, "top_songs_sure") else s.top_songs(name, who, 10))]
        except Exception as e:
            note_error(f"autoplay: songs for {name}: {type(e).__name__}: {e}"[:200])
            return []
        kv_set(k, [time.time(), songs])
    return songs if mine else [x for x in songs if ap_title_key(x.get("album")) in titles]


def ap_heard():
    """Your scrobbles by artist ({folded name: plays}), for Squatchmix to tell the new from the known: the scrobble
    server's (Maloja's artist chart; ListenBrainz's all-time artist stats) with the house's own year of plays, the more
    of the two. Read every six hours; the last good answer kept for when the server doesn't."""
    def make():
        out = Counter()
        for k, (fin, _) in ap_history().items():
            out[autoplay.fold(k)] += fin
        ext, base, token = {}, scrobble_base(), scrobble_token()
        try:
            if base.endswith("/apis/listenbrainz"):  # Maloja: its own API beside the ListenBrainz-style one
                req = urllib.request.Request(base[:-len("/apis/listenbrainz")] + "/apis/mlj_1/charts/artists", headers=AGENT)
                with urllib.request.urlopen(req, timeout=30) as r:
                    ext = {autoplay.fold(x.get("artist")): int(x.get("scrobbles") or 0) for x in json.load(r).get("list") or []}
            elif base and token:
                user = scrobble_call("validate-token", token).get("user_name") or ""
                for off in range(0, 10000, 1000):
                    req = urllib.request.Request(f"{base}/1/stats/user/{urllib.parse.quote(user)}/artists?range=all_time&count=1000&offset={off}", headers=dict(AGENT, Authorization="token " + token))
                    with urllib.request.urlopen(req, timeout=30) as r:
                        got = ((json.load(r) or {}).get("payload") or {}).get("artists") or []
                    ext.update({autoplay.fold(x.get("artist_name")): int(x.get("listen_count") or 0) for x in got})
                    if len(got) < 1000:
                        break
            if ext:
                kv_set("heard_artists", ext)
        except Exception as e:
            note_error(f"squatchmix: scrobbles by artist: {type(e).__name__}: {e}"[:200])
            ext = kv_get("heard_artists", {}) or {}
        for k, v in ext.items():
            out[k] = max(out[k], v)
        return dict(out)
    return ap_cached("heard", 6 * 3600, make)


def ap_mbids():
    """MusicBrainz ids by folded name: the house's own (house_ids), and for the rest ListenBrainz's lists' where they
    agree (a name they give two ids is left out: who is meant isn't known). Worked out hourly."""
    def make():
        house, seen = house_ids(), {}
        with db() as c:
            for (d,) in c.execute("select data from similar"):
                for n, m in json.loads(d):
                    if m and autoplay.fold(n) not in house:
                        seen.setdefault(autoplay.fold(n), set()).add(m)
        out = {f: next(iter(ms)) for f, ms in seen.items() if len(ms) == 1}  # a name the lists give two ids: which is meant isn't known
        for f, m in ap_name_ids().items():  # names the service's lists give, looked up (ap_resolve)
            if m and f not in out and f not in seen:
                out[f] = m
        out.update(house)  # the house's own id for its names, whatever a list says
        return out
    return ap_cached("mbids", 3600, make)


def ap_fame():
    def make():
        with db() as c:
            return {m: u for m, u in c.execute("select mbid, users from fame")}
    return ap_cached("fame", 3600, make)


def ap_fame_fetch():
    """Listener counts (ListenBrainz's popularity: only artist ids sent, nothing of yours) for the artists in the kept
    ListenBrainz lists that have none, or a year-old one; a hundred at a time, gently. True when any were asked."""
    with db() as c:
        have = {m: f for m, f in c.execute("select mbid, fetched from fame")}
        want = {m for (d,) in c.execute("select data from similar") for _, m in json.loads(d) if m}
    want |= {m for m in ap_name_ids().values() if m} | set(ap_fame_wanted)
    want = [m for m in want if time.time() - have.get(m, 0) > 365 * 86400]
    for i in range(0, len(want), 100):
        batch = want[i:i + 100]
        try:
            req = urllib.request.Request("https://api.listenbrainz.org/1/popularity/artist", json.dumps({"artist_mbids": batch}).encode(), dict(AGENT, **{"Content-Type": "application/json"}))
            with urllib.request.urlopen(req, timeout=30) as r:
                got = {x.get("artist_mbid"): x.get("total_user_count") for x in json.load(r) or []}
        except Exception as e:
            note_error(f"squatchmix: popularity: {type(e).__name__}: {e}"[:200])
            return bool(i)
        with db_lock, db() as c:
            c.executemany("insert or replace into fame values (?,?,?)", [(m, int(got.get(m) or 0), time.time()) for m in batch])
        ap_cache.pop("fame", None)
        time.sleep(2)
    return bool(want)


def ap_known():
    """known for autoplay.rank: folded name → (your scrobbles, ListenBrainz listeners or None)."""
    heard, mbids, fame = ap_heard(), ap_mbids(), ap_fame()
    def count_listed():  # how many lists name each artist, and the seeds of how many stations
        seed_st = {}
        for st in station_rows():
            for x in st["seeds"]:
                seed_st.setdefault(autoplay.fold(x), set()).add(st["key"])
        lists, spread = Counter(), {}
        with db() as c:
            for name, d in c.execute("select name, data from similar"):
                for n in {x[0] for x in json.loads(d)}:
                    f = autoplay.fold(n)
                    lists[f] += 1
                    spread.setdefault(f, set()).update(seed_st.get(autoplay.fold(name), ()))
        return {"lists": lists, "spread": {k: len(v) for k, v in spread.items()}, "stations": len(station_rows())}
    listed = ap_cached("listed", 3600, count_listed)

    def known(k):  # named across the house's stations: famous, whatever ListenBrainz's count (autoplay.SPREAD_FAMOUS)
        users = fame.get(mbids.get(k)) or None
        n = listed["stations"]
        wide_named = listed["spread"].get(k, 0) >= max(4, n * autoplay.SPREAD_FAMOUS) if n >= 4 else listed["lists"].get(k, 0) >= autoplay.LISTED_FAMOUS
        if wide_named:
            users = max(users or 0, autoplay.FAMOUS)
        return heard.get(k, 0), users
    return known


def ap_ties():
    """Who off the shelves belongs to an artist on them, from the profiles' MusicBrainz ties: {folded name: {"kind",
    "of"}}: "member" (a band's member: Wilco's Jeff Tweedy), "band" (a band a person on the shelves plays in: Alan
    Sparhawk's Retribution Gospel Choir) or "related" (a band sharing members with one on the shelves). Such an artist isn't new to the house, and is said to be
    whose they are rather than "like" someone. Worked out hourly."""
    def make():
        with lib_lock:
            shelf = {k: a["name"] for k, a in library["artists"].items()}
        out = {}
        for k, (d, _, _) in list(profiles.items()):
            if k not in shelf or not d:
                continue
            person = ((d.get("mb") or {}).get("type") or "") == "Person"
            for r in (d.get("mb") or {}).get("rels") or []:
                n = r.get("name") or ""
                if r.get("type") == "member of band" and n and key(n) not in shelf:
                    out.setdefault(autoplay.fold(n), {"kind": "band" if person else "member", "of": shelf[k]})  # Alan Sparhawk's band; Wilco's Jeff Tweedy
            for n in ap_members(d):
                if key(n) not in shelf:
                    out.setdefault(autoplay.fold(n), {"kind": "related", "of": shelf[k]})
            # one person's other names: Papa M is David Pajo, who also records as Pajo (a simulated Post-Rock took Pajo for
            # a discovery "like Papa M", 2026-12-15). The person's names, asked of MusicBrainz once (ap_alias_names)
            for r in (d.get("mb") or {}).get("rels") or []:
                if r.get("type") == "is person" and r.get("mbid"):
                    for n in [r.get("name") or ""] + (kv_get("aliases:" + r["mbid"]) or []):
                        if n and key(n) not in shelf:
                            out.setdefault(autoplay.fold(n), {"kind": "alias", "of": shelf[k]})
        return out
    return ap_cached("ties", 3600, make)


def ap_alias_names(wait=False):
    """For each artist on the shelves that is a person's name for their work (MusicBrainz's "is person"), the person's
    other names, asked once (kv aliases:<the person's id>). The fetcher asks ahead of need; wait: now, every one."""
    with lib_lock:
        shelf = set(library["artists"])
    todo = []
    for k, (d, _, _) in list(profiles.items()):
        if k in shelf and d:
            todo += [r["mbid"] for r in (d.get("mb") or {}).get("rels") or [] if r.get("type") == "is person" and r.get("mbid") and kv_get("aliases:" + r["mbid"]) is None]
    for m in dict.fromkeys(todo):
        a = mb_get(f"artist/{m}", inc="artist-rels")
        kv_set("aliases:" + m, [r["artist"]["name"] for r in a.get("relations") or [] if r.get("type") == "is person" and r.get("artist", {}).get("name")])
        ap_cache.pop("ties", None)
        if not wait:
            break  # one a round, gently


def ap_faces():
    """A picture for an artist by folded name: the service's, from the similar lists kept, else a profile's own."""
    def make():
        out = {}
        for k, (d, _, _) in list(profiles.items()):
            for x in ((d or {}).get("qobuz") or {}).get("similar") or []:
                if x.get("image") and x.get("name"):
                    out.setdefault(autoplay.fold(x["name"]), x["image"])
        for k, (d, _, _) in list(profiles.items()):
            if d and d.get("name"):
                ph = pick_photo(d, "thumb")
                if ph:
                    out[autoplay.fold(d["name"])] = ph
        return out
    return ap_cached("faces", 3600, make)


def kin(seeds, n=24, agree=None, cap=0, mine=False, familiar=False):
    """Artists like these, by the same rules Squatchmix plays by (autoplay.rank): every source the house has on (the
    service's similar artists, ListenBrainz's, members' other bands), the famous marked down, the house's bans and
    leans, the closest seeds counting most, and from beyond the shelves only who the seeds agree on (agree: how many
    must; the house's own setting else, never more than there are seeds). Discover's Beyond your library, a genre's
    and an artist's own similar artists all come from here, so no page offers someone Squatchmix wouldn't.
    mine: the shelves' own too (an artist's page lists them after the new). familiar: the famous ones the house
    passed on or avoided kept (an artist's page says who's alike, known or not); else left out, as Squatchmix does.
    cap: at most this many put down to the same seed, so one artist in heavy rotation doesn't fill the shelf.
    Seeds whose ListenBrainz list isn't kept yet are fetched in the background (asked again, they're there).
    [{name, image, mine, because (the seeds it's like, closest first), sources, heard, tie}]"""
    seeds = [x for x in dict.fromkeys(seeds) if x]
    if not seeds:
        return []
    want = [x for x in seeds if ap_needs(x)]
    if want:
        ap_wanted.extend(want)
        ap_wake.set()
    o = ap_opts({"agree": max(1, min(int(agree or settings["autoplay"].get("agree", 2)), len(seeds)))})
    with db() as c:
        bans = {kk for kd, kk in c.execute("select kind, k from bans") if kd == "artist"}
        leans = {kk: (autoplay.MORE if w > 0 else autoplay.LESS) for kd, kk, w in c.execute("select kind, k, way from leans") if kd == "artist"}
    with lib_lock:
        shelf = {k: a["name"] for k, a in library["artists"].items()}
    ranked = autoplay.rank(seeds, ap_lists, shelf, o, bans, leans, ap_history() if o.get("history", True) else {}, ap_hubs(), ap_known())
    ties, faces, out, per = ap_ties(), ap_faces(), [], Counter()
    # for one seed (an artist's page), one source alone isn't enough from beyond the shelves: what's truly alike comes in
    # clusters, so the artist's close kin on the shelves must list them too. ListenBrainz's sessions put Nile Rodgers,
    # Todd Edwards and Daft Punk first for Panda Bear (one song together), and none of Panda Bear's kin name them.
    support = None
    if len(seeds) == 1:
        support = set()
        for a in [a for a in ranked if a["mine"] and not a.get("seed")][:15]:
            for names in (ap_lists(a["name"]) or {}).values():
                support.update(autoplay.fold(x) for x in names[:autoplay.LIST_DEPTH])
    tied = 0
    loose = {match.loose(n): n for n in shelf.values()}  # "Carissa’s Wierd" is the shelves' "Carissa's Wierd"
    seen = set()
    for a in ranked:
        if not a["mine"] and match.loose(a["name"]) in loose:
            a = dict(a, mine=True, name=loose[match.loose(a["name"])])
        if a["name"] in seen:
            continue
        seen.add(a["name"])
        if a.get("seed") or (a["mine"] and not mine) or (a.get("left") and not familiar):
            continue
        tie = ties.get(autoplay.fold(a["name"]))
        if support is not None and not a["mine"] and not tie and (a.get("sources") or []) == ["lb"] and autoplay.fold(a["name"]) not in support:
            continue  # ListenBrainz's alone (its sessions are the noisy source; the service's lists are chosen by hand)
        if tie and not a["mine"]:
            tied += 1
            if tied > 3:
                continue  # a member's other bands: a few say so; Low's page was half Alan Sparhawk's projects
        f = autoplay.fold(a["name"])
        if not familiar and not a["mine"] and leans.get(f) == autoplay.LESS:
            continue  # Not for me (Beyond your library's): never suggested again; Squatchmix plays them less
        if f in NOT_ARTISTS or key(a["name"]) in NOT_ARTISTS:
            continue
        top = (a.get("why") or [""])[0]
        if cap and not a["mine"] and per[top] >= cap:
            continue
        per[top] += 1
        out.append({"name": a["name"], "image": faces.get(f, ""), "mine": a["mine"], "because": (a.get("why") or [])[:2],
                    "sources": a.get("sources") or [], "heard": a.get("heard", 0), "tie": tie})
        if len(out) >= n:
            break
    return out


# names only the streaming service's similar lists give (no MusicBrainz id, so never played): looked up by exact name,
# the id taken only when exactly one artist has that name (several: nobody's, who is meant isn't known). Kept, an
# unknown too (kv ap-mbid:<name>), and looked up ahead of need by the fetcher. Before, Qobuz's own similar artists
# (Townes Van Zandt for Tom Waits) could never play: only ListenBrainz's lists carry ids.
ap_resolve_wanted, ap_fame_wanted = deque(maxlen=400), set()


def ap_resolve_later(name):
    if kv_get("ap-mbid:" + autoplay.fold(name)) is None and name not in ap_resolve_wanted:
        ap_resolve_wanted.append(name)


def ap_resolve(name):
    f = autoplay.fold(name)
    got = kv_get("ap-mbid:" + f)
    if got is not None:
        return got
    found = mb_get("artist", query=f'artist:"{name}"', limit=10).get("artists") or []
    exact = [a for a in found if autoplay.fold(a.get("name")) == f]
    m = exact[0]["id"] if len(exact) == 1 else ""
    kv_set("ap-mbid:" + f, m)
    ap_cache.pop("mbids", None)
    if m:
        ap_fame_wanted.add(m)
    return m


def ap_name_ids():
    with db() as c:
        return {k[len("ap-mbid:"):]: json.loads(v) for k, v in c.execute("select k, v from kv where k like 'ap-mbid:%'")}


def ap_choose(seeds, n, player="", over=None, upcoming=(), focus=(), now=None, station=None, played=()):
    """For the seeds: the artists ranked, and n songs for a room's queue by the house's rules (autoplay.rank, pick). A
    station set to dive deep leans to the least known, mostly from beyond, a quarter of that further out."""
    o = ap_opts(over)
    sk = station if station is not None else (autoplay_sessions.get(player) or {}).get("station") if player else None
    if sk and next((r for r in station_rows() if r["key"] == sk and r.get("deep")), None):
        o.update(outside=max(o["outside"], autoplay.DEEP_OUTSIDE), obscure=True, surprise=autoplay.DEEP_SURPRISE, day_cap=min(o["day_cap"], autoplay.DEEP_CAP))
    with db() as c:
        bans = {(kd, kk) for kd, kk in c.execute("select kind, k from bans")}
        leans = {(kd, kk): w for kd, kk, w in c.execute("select kind, k, way from leans")}
    lean_of = lambda w: autoplay.MORE if w > 0 else autoplay.LESS
    with lib_lock:
        shelf = {k: a["name"] for k, a in library["artists"].items()}
    ranked = autoplay.rank(seeds, ap_lists, shelf, o, {kk for kd, kk in bans if kd == "artist"},
                           {kk: lean_of(w) for (kd, kk), w in leans.items() if kd == "artist"}, ap_history() if o["history"] else {}, ap_hubs(), ap_known(), focus, wide=True, further=True,
                           kept=ap_kept(station if station is not None else (autoplay_sessions.get(player) or {}).get("station")) if player or station else ())
    mbids, fame, ties = ap_mbids(), ap_fame(), ap_ties()
    for a in ranked:
        t = ties.get(autoplay.fold(a["name"])) if not a["mine"] else None
        if t:  # whose they are, said; and no discovery
            a["tie"] = {"member": f"of {t['of']}", "band": f"{t['of']}'s band", "alias": f"{t['of']} under another name"}.get(t["kind"], f"shares members with {t['of']}")
    for a in ranked:  # from beyond, only who's known by id (ap_service_songs): the rest can't be played, so aren't offered
        if not a["mine"] and not a.get("left") and autoplay.fold(a["name"]) not in mbids:
            a["left"] = "unknown"
            ap_resolve_later(a["name"])  # a name only the service's lists give: its id looked up for next time
        elif not a["mine"] and not a.get("left") and fame.get(mbids[autoplay.fold(a["name"])]) is None:
            a["left"] = "unknown"  # how famous isn't known yet: the famous you passed on couldn't be told apart (Ed Sheeran)
            ap_fame_wanted.add(mbids[autoplay.fold(a["name"])])
    if not o["outside"] or not svc():
        ranked = [a for a in ranked if a["mine"]]  # the shelves only
    rng = random.Random()
    rules = autoplay.Rules(o, ap_plays(60), player, upcoming, now=now, played=played)

    def weight(s):
        if banned(s, bans):
            return 0
        w = leans.get(("track", ban_key("track", s["artist"], s.get("title") or "")))
        wa = leans.get(("album", ban_key("album", s["artist"], s.get("album") or ""))) if s.get("album") else None
        return (1.0 if w is None else lean_of(w)) * (1.0 if wa is None else lean_of(wa))
    picks = autoplay.pick(ranked, n, o, rules, lambda a: best_tracks(a, 8, rng, full=True), lambda a: ap_service_songs(a, player), weight, rng)
    return ranked, picks


def ap_room_seeds(st, player=""):
    """A room radio's seeds: the artists of what it has just played that someone put on, newest first (five), the
    playing one with them. Not the radio's own songs: seeded by its picks, a room drifts (Chill in the office became The
    Strokes and Parquet Courts, 2026-12-14). Only when everything is the radio's, its own."""
    cur = int(st.get("playlist_cur_index") or 0)
    ours = radio_added.get(player, set())
    played = list(reversed([t for t in st.get("playlist_loop") or [] if int(t.get("playlist index") or 0) <= cur]))
    out = []
    for chosen in (True, False):
        for t in played:
            if chosen and t.get("url") in ours:
                continue
            a = (split_artists(t.get("artist") or "") or [""])[0]
            if key(a) not in NOT_ARTISTS and a not in out:
                out.append(a)
            if len(out) == 5:
                return out
        if out:
            return out
    return out


def ap_unshuffle(player):
    """A room the radio keeps going plays its queue in order. Lyrion's shuffle, left on, reshuffles the whole queue as
    songs are added, songs already played among them: the station's Shaker came round again twenty minutes later
    (2026-12-14). Turned off, with what has played (before the song now playing, in the shuffled order) taken out first
    so that the queue's own order doesn't bring it back."""
    st = rpc(player, "status", "0", "1000", "tags:u")
    if str(st.get("playlist shuffle") or "0") == "0":
        return False
    cur = int(st.get("playlist_cur_index") or 0)
    loop = st.get("playlist_loop") or []
    now = next((t.get("url") for t in loop if int(t.get("playlist index") or 0) == cur), None)
    played = {t.get("url") for t in loop if int(t.get("playlist index") or 0) < cur} - {now}
    rpc(player, "playlist", "shuffle", "0")
    after = rpc(player, "status", "0", "1000", "tags:u").get("playlist_loop") or []
    cur = int(rpc(player, "status", "-", "1").get("playlist_cur_index") or 0)
    for t in sorted(after, key=lambda t: -int(t.get("playlist index") or 0)):
        i = int(t.get("playlist index") or 0)
        if i != cur and t.get("url") in played:
            rpc(player, "playlist", "delete", str(i))
    return True


def ap_add(player, picks):
    """The songs put at the end of the room's queue, as the radio's (bans sweep them; why each came is kept). The room's
    shuffle off first (ap_unshuffle)."""
    recent_cmd[player] = time.time()  # ours: an app's add, not Lyrion's radio
    ap_unshuffle(player)
    before = int(rpc(player, "status", "-", "1").get("playlist_tracks") or 0)
    for s in picks:
        if s.get("track_id"):
            rpc(player, "playlistcontrol", "cmd:add", f"track_id:{s['track_id']}")
        else:
            rpc(player, "playlist", "add", s["url"])
    got = rpc(player, "status", str(before), str(len(picks) + 5), "tags:u").get("playlist_loop") or []
    why = kv_get("autoplay_why", {}) or {}
    for t, s in zip(got, picks):
        if t.get("url"):
            radio_added.setdefault(player, set()).add(t["url"])
            why[t["url"]] = s["why"]
    radio_keep()
    kv_set("autoplay_why", dict(list(why.items())[-500:]))
    now = time.time()
    station = (autoplay_sessions.get(player) or {}).get("station") or ""
    with db_lock, db() as c:  # what came from beyond, for keeps (squatch_keep)
        c.executemany("insert into ap_picks values (?,?,?,?,?,?,?)", [(now, key((split_artists(s.get("artist") or "") or [""])[0]), s.get("artist") or "", station,
                       json.dumps(s.get("like") or [], ensure_ascii=False), json.dumps(s.get("sources") or []), 1 if s.get("fresh") else 0) for s in picks if s.get("outside")])
        c.execute("delete from ap_picks where at < ?", (now - 366 * 86400,))
    with db_lock, db() as c:  # History's copy: matched to the play by its address and the time it was added
        c.executemany("insert into ap_why values (?, ?, ?)", [(t["url"], now, s["why"]) for t, s in zip(got, picks) if t.get("url")])
        c.execute("delete from ap_why where at < ?", (now - 366 * 86400,))


# ───────────────────────── Squatchmix by the album ─────────────────────────
# A room can take Squatchmix a record at a time: the same artists like what's playing (ap_choose), each pick's whole album
# in its order, from the shelves or the streaming service. Chad, 2026-12-21: "squatchmix… album support (rather than
# song-based)". Not a live record or a best-of; not one heard or added in the last two months.
AP_ALBUM_REST = 60 * 86400
NOT_A_RECORD = re.compile(r"\b(live|greatest hits|best of|the best|anthology|essential|collection|hits|remix(es)?|b-sides|rarities|sessions?)\b|^\d{4}-\d\d-\d\d", re.I)


def ap_room_mode(player):
    return ((kv_get("autoplay_room_mode", {}) or {}).get(player)) or settings.get("radio_default") or "songs"


def radio_answer(way):
    """The first visit's question answered: every room's radio when its queue runs out, Squatchmix by the song or by the
    album, or off; and the way new rooms turned on later go. Each room can still be changed on its own after."""
    if way not in ("songs", "albums", "off"):
        return {"error": "songs, albums or off"}
    settings["radio_asked"] = True
    if way != "off":
        settings["radio_default"] = way
    rooms, modes = ap_rooms(), kv_get("autoplay_room_mode", {}) or {}
    for p in rpc("", "players", "0", "100").get("players_loop") or []:
        pid = p.get("playerid") or ""
        if not p.get("connected") or not lms_qobuz.PLAYER.match(pid):
            continue
        rooms[pid] = way != "off"
        if way != "off":
            modes[pid] = way
            rpc(pid, "playerpref", DSTM, "0")  # never both: Lyrion's would add its own
    kv_set("autoplay_rooms", rooms)
    kv_set("autoplay_room_mode", modes)
    return {"ok": True, "way": way}


def ap_album_fill(player, seeds, played, upcoming):
    """One whole album for a room on Squatchmix by the album: the first of its picks whose record can be found and wasn't
    heard or added lately. True when one went in."""
    _, picks = ap_choose(seeds, 8, player, upcoming=upcoming, played=played)
    now = time.time()
    lately = {copies(p["artist"] or "", p["album"] or "") for p in ap_plays(60)} | {copies(t.get("artist") or "", t.get("album") or "") for t in list(played) + list(upcoming)}
    added = [x for x in ((kv_get("autoplay_albums", {}) or {}).get(player) or []) if now - x[0] < AP_ALBUM_REST]
    for s in picks:
        alb, who = s.get("album") or "", s.get("artist") or ""
        k = copies(who, alb)
        if not alb or NOT_A_RECORD.search(alb) or k in lately or k in {x[1] for x in added}:
            continue
        aid = s.get("album_id")
        if not aid:
            page = away_album(who, alb, player)
            aid = page.get("album_id")
            if not aid and not (page.get("term") or page.get("qid")):
                continue
        add = (lambda a=aid: rpc(player, "playlistcontrol", "cmd:add", f"album_id:{a}")) if aid else \
            (lambda pg=page: svc().play_release(pg.get("term") or "", int(pg.get("i") or 0), None, "add", player, qid=pg.get("qid")))
        if ap_add_album(player, add, s):
            allk = kv_get("autoplay_albums", {}) or {}
            allk[player] = (added + [[now, k]])[-200:]
            kv_set("autoplay_albums", allk)
            return True
    return False


def ap_add_album(player, add, s):
    """An album put at the end of the room's queue as the radio's, each of its songs carrying the pick's reason. A
    plugin adds a moment later, so the queue is read until it stops growing."""
    recent_cmd[player] = time.time()
    ap_unshuffle(player)
    before = int(rpc(player, "status", "-", "1").get("playlist_tracks") or 0)
    add()
    n, still = before, 0
    for _ in range(30):
        time.sleep(0.4)
        now_n = int(rpc(player, "status", "-", "1").get("playlist_tracks") or 0)
        if now_n > n:
            n, still = now_n, 0
        elif n > before:
            still += 1
            if still >= 2:
                break
    if n <= before:
        return False
    got = rpc(player, "status", str(before), str(n - before), "tags:u").get("playlist_loop") or []
    why = kv_get("autoplay_why", {}) or {}
    words = s["why"] + " · the whole album"
    for t in got:
        if t.get("url"):
            radio_added.setdefault(player, set()).add(t["url"])
            why[t["url"]] = words
    radio_keep()
    kv_set("autoplay_why", dict(list(why.items())[-500:]))
    at = time.time()
    with db_lock, db() as c:
        if s.get("outside"):
            c.execute("insert into ap_picks values (?,?,?,?,?,?,?)", (at, key((split_artists(s.get("artist") or "") or [""])[0]), s.get("artist") or "", "",
                      json.dumps(s.get("like") or [], ensure_ascii=False), json.dumps(s.get("sources") or []), 1 if s.get("fresh") else 0))
        c.executemany("insert into ap_why values (?, ?, ?)", [(t["url"], at, words) for t in got if t.get("url")])
    return True


def ap_stalled(st, plays, player, now=None):
    """A room stopped by a song that wouldn't open: Lyrion stops there rather than going on (a streaming song gone from
    the service: Acetone's How Sweet I Roamed left the Living Room silent at 1:57, 2026-12-14). Told from a stop asked
    for: stopped on a song not begun, more after it, and the song before finished playing within the last five minutes
    (a stop pressed mid-song leaves that one stopped or skipped, not finished)."""
    if st.get("mode") != "stop":
        return False
    cur, total = int(st.get("playlist_cur_index") or 0), int(st.get("playlist_tracks") or 0)
    if cur >= total - 1 or float(st.get("time") or 0) > 0:
        return False
    mine = [p for p in plays if p.get("player") == player]
    if not mine:
        return False
    last = max(mine, key=lambda p: p.get("started") or 0)
    ended = (last.get("started") or 0) + (last.get("played") or 0)
    return last.get("outcome") == "finished" and 0 <= (now or time.time()) - ended < 300


def ap_queue_split(st):
    """A room's queue as the rules see it: (the songs before the one playing, oldest first; that one and those after).
    Both count as heard for spacing: the log can't be waited for (it has a song only once it ends)."""
    cur = int(st.get("playlist_cur_index") or 0)
    loop = sorted(st.get("playlist_loop") or [], key=lambda t: int(t.get("playlist index") or 0))
    return [t for t in loop if int(t.get("playlist index") or 0) < cur], [t for t in loop if int(t.get("playlist index") or 0) >= cur]


def ap_keep_once():
    """One look at each room with autoplay: a station reaching beyond the shelves, or the room's radio on. Two songs or
    fewer left after the one playing: five more, by the house's rules. A station stopped six hours lets go. Not until the
    library is loaded: before, every artist would be taken for one from beyond it (just after a restart)."""
    if not library_ready():
        return
    rooms = ap_rooms()
    recent = None
    for player in set(autoplay_sessions) | set(shelf_sessions) | {p for p, on in rooms.items() if on}:
        try:
            st = rpc(player, "status", "0", "1000", "tags:alu")
            if (player in autoplay_sessions or player in shelf_sessions) and st.get("mode") == "stop":
                recent = ap_plays(1) if recent is None else recent
                if ap_stalled(st, recent, player):
                    rpc(player, "playlist", "index", str(int(st.get("playlist_cur_index") or 0) + 1))  # on to the next
                    note_error(f"squatchmix: {player}: a song wouldn't open; went on to the next")
                    continue
            if player in shelf_sessions:
                continue  # a station that stays on the shelves keeps its own queue
            ses = autoplay_sessions.get(player)
            if st.get("mode") != "play":
                if ses and time.time() - ses["at"] > 6 * 3600:
                    autoplay_sessions.pop(player, None)
                continue
            cur, total = int(st.get("playlist_cur_index") or 0), int(st.get("playlist_tracks") or 0)
            if total - cur - 1 > AP_LOW:
                continue
            now = next((t for t in st.get("playlist_loop") or [] if int(t.get("playlist index") or -1) == cur), {})
            if "/turntable." in (now.get("url") or "") or now.get("title") == "The turntable":
                continue  # the record playing in the room: nothing queued after it (Squatchmix came on at a side's end, 2026-12-22)
            seeds = ses["seeds"] if ses else ap_room_seeds(st, player)
            if not seeds:
                continue
            if not ses:
                ap_wanted.extend(seeds)
            # the song playing counts as heard too: the log has it only once it ends, so Parquet Courts, just begun, was
            # free to come again four songs on (2026-12-14)
            played, upcoming = ap_queue_split(st)
            if not ses and ap_room_mode(player) == "albums":  # a record at a time (a station keeps its songs)
                ap_album_fill(player, seeds, played, upcoming)
                continue
            _, picks = ap_choose(seeds, AP_FILL, player, upcoming=upcoming, focus=(ses or {}).get("focus") or (), played=played)
            if picks:
                ap_add(player, picks)
            if ses:
                ses["at"] = time.time()
        except Exception as e:
            note_error(f"autoplay: {type(e).__name__}: {e}"[:200])


def ap_lyrion_radio():
    """Lyrion's own radio (Don't Stop the Music) is the room's: Squatchmix never switches it off on its own. 0.21.0 did,
    in every room that had it on, and a tester found his rooms on Squatchmix after an automatic update (2026-12-18).
    Those rooms are put back once, as each is next seen: Lyrion's radio as it was, Squatchmix off there. Squatchmix
    plays in a room only when it is turned on there (room_radio), which turns Lyrion's off for that room alone."""
    was = kv_get("autoplay_dstm_was", {}) or {}
    if not was:
        return
    players = {p["playerid"] for p in rpc("", "players", "0", "50").get("players_loop") or []}
    rooms = ap_rooms()
    for p in [p for p in was if p in players]:
        if (rpc(p, "playerpref", DSTM, "?").get("_p2") or "0") in ("0", ""):
            rpc(p, "playerpref", DSTM, was[p])
        rooms.pop(p, None)  # one radio per room: Lyrion's, as it was or as chosen since
        was.pop(p)
    kv_set("autoplay_rooms", rooms)
    kv_set("autoplay_dstm_was", was)


def autoplay_keeper():
    """Every twenty seconds, the rooms with autoplay topped up (ap_keep_once), while Squatchmix is on for the house; every
    five minutes, the rooms 0.21.0 took Lyrion's radio from given it back (ap_lyrion_radio), until all have been. The stations playing before a restart
    carry on."""
    sessions_load()
    time.sleep(30)
    last = 0
    while True:
        if not backend_ma.ON:
            try:
                if time.time() - last > 300:
                    ap_lyrion_radio()
                    last = time.time()
                if ap_enabled():
                    ap_keep_once()
                sessions_keep()
            except Exception as e:
                note_error(f"autoplay keeper: {type(e).__name__}: {e}"[:200])
        time.sleep(20)


def autoplay_preview(req):
    """Autoplay as it would go now for some seeds (or a station's), played nowhere: the artists, best first, with why,
    and songs it might pick. Settings may be tried (opts) before they are kept. Seeds with no list yet are fetched now:
    pending says how many are on their way (ask again shortly)."""
    seeds = [str(x).strip()[:120] for x in req.get("seeds") or [] if str(x).strip()][:40]
    if not seeds and req.get("key"):
        st = next((x for x in station_rows() if x["key"] == req["key"]), None)
        seeds = st["seeds"] if st else []
    if not seeds:
        return {"error": "no seeds"}
    if not library_ready():
        return {"artists": [], "songs": [], "pending": len(seeds)}  # asked again shortly, as for lists on their way
    pending = [x for x in seeds if ap_needs(x)]
    if pending:
        ap_wanted.extend(pending)
        ap_wake.set()
    ranked, picks = ap_choose(seeds, max(1, min(int(req.get("n") or 12), 40)), "", over=req.get("opts") if isinstance(req.get("opts"), dict) else None, station=req.get("key") or None)
    return {"seeds": seeds, "pending": len(pending), "artists": [a for a in ranked if not a.get("left")][:60],
            "left": [{"name": a["name"], "heard": a.get("heard", 0), "why": a["left"]} for a in ranked if a.get("left") in ("passed", "avoided")][:12],
            "songs": [{k: x.get(k) for k in ("artist", "title", "album", "why", "outside", "cover", "track_id", "url")} for x in picks]}


def queue_ctx():
    """What queue_mgr borrows of the server (looked up as called, so each is the current one)."""
    with lib_lock:
        albums = list(library["albums"])
    return queue_mgr.Ctx(rpc, kv_get, kv_set, albums=lambda: albums, radio=lambda p: set(radio_added.get(p) or ()),
                         why=lambda: kv_get("autoplay_why", {}) or {}, playlist_add=playlist_add, away=queue_away)


def queue_away(t, player):
    """A streamed song's album, for the queue's Replace with the album: the library's copy if there is one, else the
    service's release (its songs in order, [{title, url}])."""
    artist = (split_artists(t.get("albumartist") or t.get("artist") or "") or [""])[0]
    page = away_album(artist, t.get("album") or "", player, cover=t.get("artwork_url") or "")
    if page.get("album_id"):
        return sorted(rpc("", "titles", "0", "500", "album_id:%d" % int(page["album_id"]), "tags:uti").get("titles_loop") or [], key=queue_mgr.track_order)
    return [{"title": x.get("title") or "", "url": x["url"]} for x in page.get("tracks") or [] if x.get("url")]


def queue_do(req):
    """A room's queue changed as albums (queue_mgr.do): moved, removed, sorted, gathered, kept, swapped, put back."""
    p = req.get("player") or ""
    if not lms_qobuz.PLAYER.match(p):
        return {"error": "no room"}
    REQ.quiet = True  # its tools keep the queue themselves (Put back undoes them, and a put-back mustn't be kept again)
    try:
        return queue_mgr.do(queue_ctx(), dict(req, player=p))
    finally:
        REQ.quiet = False


ADD_CMD = re.compile(r"^(playlistcontrol cmd:add|playlist add)\b")


def queue_next(req):
    """Music sent "next" (queue_mgr.add_next): a library album or songs (by Lyrion's add command, which must be one), or
    songs by their addresses. An album goes after the album playing (unit "album"), a song after the song playing;
    both after what was sent next before."""
    p, unit = req.get("player") or "", req.get("unit") if req.get("unit") in ("album", "end") else "song"
    if not lms_qobuz.PLAYER.match(p):
        return {"error": "no room"}
    cmd, urls = [str(c) for c in (req.get("cmd") or [])][:8], song_urls(req) if (req.get("urls") or req.get("url")) else []
    if cmd and ADD_CMD.match(" ".join(cmd)):
        add = lambda: rpc(p, *cmd)
    elif urls:
        add = lambda: [rpc(p, "playlist", "add", u) for u in urls]
    else:
        return {"error": "nothing to queue"}
    return queue_mgr.add_next(queue_ctx(), p, add, unit)


def room_radio(req):
    """A room's radio (autoplay when its queue runs low): read, or turned on or off."""
    p = req.get("player") or ""
    if not lms_qobuz.PLAYER.match(p):
        return {"error": "no room"}
    rooms = ap_rooms()
    if isinstance(req.get("on"), bool):
        rooms[p] = req["on"]
        kv_set("autoplay_rooms", rooms)
        if req["on"]:
            rpc(p, "playerpref", DSTM, "0")  # never both: Lyrion's would add its own
            if req.get("mode") in ("songs", "albums"):  # song by song, or a record at a time
                modes = kv_get("autoplay_room_mode", {}) or {}
                modes[p] = req["mode"]
                kv_set("autoplay_room_mode", modes)
    return {"on": bool(rooms.get(p)), "mode": ap_room_mode(p)}


def lean(req):
    """Less often, more often, or as before: an artist, or one song. Autoplay's chance of it; never a ban."""
    kind, way = req.get("kind"), req.get("way")
    artist, title = (req.get("artist") or "").strip()[:200], (req.get("title") or "").strip()[:300]
    if way == "none" and kind in ("artist", "track", "album") and isinstance(req.get("key"), str):  # undone from the list, by its key
        with db_lock, db() as c:
            c.execute("delete from leans where kind = ? and k = ?", (kind, req["key"]))
        return {"ok": True, "leans": leans_list()}
    if kind not in ("artist", "track", "album") or not artist or (kind in ("track", "album") and not title) or way not in ("less", "more", "none"):
        return {"error": "what, and which way?"}
    k = ban_key(kind, artist, title)
    with db_lock, db() as c:
        if way == "none":
            c.execute("delete from leans where kind = ? and k = ?", (kind, k))
        else:
            c.execute("insert or replace into leans values (?,?,?,?,?)", (kind, k, artist if kind == "artist" else f"{title} – {artist}", 1 if way == "more" else -1, time.time()))
    return {"ok": True, "leans": leans_list()}


def leans_list():
    with db() as c:
        return [{"kind": kd, "key": kk, "label": l, "way": "more" if w > 0 else "less", "at": round(a)} for kd, kk, l, w, a in c.execute("select * from leans order by at desc")]


# ───────────────────────── the Internet Archive, through Lyrion's ArchiveLMA plugin ─────────────────────────
archive_cache = {}


# ── the Internet Archive without the plugin (Music Assistant as the music server): archive.org's own search of its Live
# Music Archive, the house's favourites kept here, a show played from its own files. A show's ctx is {"id": identifier}.
LMA_FIELDS = ("identifier", "title", "date", "venue", "coverage", "creator", "downloads")


def lma_search(q, rows=500, sort="date desc"):
    """archive.org's search of the Live Music Archive (its etree collection): its shows, newest first (or by sort)."""
    u = "https://archive.org/advancedsearch.php?" + urllib.parse.urlencode([("q", f"collection:etree AND ({q})")] + [("fl[]", f) for f in LMA_FIELDS]
                                                                         + [("rows", str(rows)), ("sort[]", sort), ("output", "json")])
    return ((get_json(u, timeout=30) or {}).get("response") or {}).get("docs") or []


def lma_row(doc):
    """A show as the app draws them (archive_show_row's shape), from archive.org's own record of it."""
    one = lambda v: (v[0] if isinstance(v, list) and v else v) or ""
    ident = one(doc.get("identifier"))
    return {"ctx": {"id": ident}, "id": ident, "artist": one(doc.get("creator")), "venue": one(doc.get("venue")), "date": str(one(doc.get("date")))[:10],
            "title": one(doc.get("title")), "image": "https://archive.org/services/img/" + ident, "downloads": int(doc.get("downloads") or 0)}


def lma_shows(docs):
    """One recording a night (a show taped several times: the most downloaded), newest first."""
    best = {}
    for r in map(lma_row, docs):
        k = (key(r["artist"]), r["date"] or r["id"])
        if r["id"] and (k not in best or r["downloads"] > best[k]["downloads"]):
            best[k] = r
    return sorted(best.values(), key=lambda r: r["date"], reverse=True)


def lma_quote(term):
    return '"' + re.sub(r'["\\]', " ", term).strip() + '"'


lma_files_cache = {}  # identifier → (when, files)


def lma_files(identifier):
    """A show's songs as files to play, in order: its FLAC originals where it has them (24-bit too), else its MP3s,
    one of each song: [{title, url}]."""
    hit = lma_files_cache.get(identifier)
    if hit and time.time() - hit[0] < 3600:
        return hit[1]
    d = get_json("https://archive.org/metadata/" + identifier, timeout=30)
    files = d.get("files") or []
    # one format only (a show with 16- and 24-bit FLAC would otherwise play each song twice): the FLAC originals of
    # whichever kind has the most files, else the MP3s
    flac = Counter(f.get("format") for f in files if f.get("source") == "original" and re.search(r"\bflac\b", f.get("format") or "", re.I))
    want = flac.most_common(1)[0][0] if flac else next((m for m in ("VBR MP3", "MP3", "64Kbps MP3") if any(f.get("format") == m for f in files)), None)
    chosen = [f for f in files if want and f.get("format") == want]
    def order(f):
        n = re.match(r"\d+", str(f.get("track") or ""))
        return (int(n.group()) if n else 9999, f.get("name") or "")
    out = []
    for f in sorted(chosen, key=order):
        t = re.sub(r"\s+", " ", f.get("title") or os.path.splitext(f.get("name") or "")[0]).strip() or f.get("name") or ""
        out.append({"title": t, "url": "https://archive.org/download/" + urllib.parse.quote(identifier) + "/" + urllib.parse.quote(f["name"])})
    lma_files_cache[identifier] = (time.time(), out)
    return out


def lma_favorites():
    return kv_get("archive_favs", []) or []


def archive_items(player, item, term=None, count=300):
    cmd = ["archivelma", "items", "0", str(count)] + ([f"item_id:{item}"] if item != "" else []) + ([f"search:{term}"] if term else [])  # "": the top menu
    return rpc(player, *cmd, timeout=60).get("loop_loop") or []


def show_parts(name):
    """ "★ Low Live at Miramar Theatre on 2001-10-27" → (artist, venue, date)."""
    name = name.lstrip("★ ").strip()
    m = re.match(r"^(.*?) Live at (.*?)(?: on)? (\d{4}-\d{2}-\d{2})$", name)
    return (m.group(1), m.group(2), m.group(3)) if m else (name, "", "")


def archive_show_row(it, ctx):
    artist, venue, date = show_parts(it.get("name") or "")
    image = it.get("image") or ""
    m = re.search(r"archive\.org/services/img/([^/?#]+)", urllib.parse.unquote(image))
    return {"ctx": ctx, "id": m.group(1) if m else "", "artist": artist, "venue": venue, "date": date, "title": (it.get("name") or "").lstrip("★ "), "image": image}


def archive_favorites():
    """The plugin's own favourites (its ★ Favorites menu): the Archive's shows on the house's shelves."""
    if not feature("archive"):
        return {"shows": []}
    if backend_ma.ON:  # kept here: each with when it was added (Recently added)
        return {"shows": lma_favorites()}
    hit = archive_cache.get("fav")
    if hit and time.time() - hit[0] < 300:
        return hit[1]
    items = archive_items(PLAYER, "7")
    rows = [archive_show_row(it, {"item": it.get("id")}) for it in items if it.get("id")]
    # when each first appeared among the favourites (the plugin keeps no date): a new one leads Recently added
    with db_lock, db() as c:
        seen = dict(c.execute("select identifier, first_seen from archive_seen"))
        first_look = not seen
        for r in rows:
            r["id"] = r["id"] or r["title"]
            if r["id"] not in seen:
                seen[r["id"]] = 0 if first_look else time.time()  # the first look finds the old ones: undated
                c.execute("insert into archive_seen values (?,?)", (r["id"], seen[r["id"]]))
            r["added"] = seen[r["id"]]
    out = {"shows": rows}
    archive_cache["fav"] = (time.time(), out)
    return out


# Live Archive's shelves, as the plugin's own menus (v1.38 added On This Day, Most Popular and Popular This Month)
ARCHIVE_MENUS = {"today": "On This Day", "loved": "Most Popular", "month": "Popular This Month", "new": "Recently Added",
                 "later": "Listen Later", "years": "Browse by Year"}


def archive_term(ctx):
    """The search to send with a show's menu: none when its entry's id already carries it ("0_Low.3": Lyrion keeps the
    search in the id; sent again, the plugin's menus under it were a different path, and Play Entire Show did nothing)."""
    item = str((ctx or {}).get("item") or "")
    return None if "_" in item.split(".")[0] else (ctx or {}).get("term")


def archive_resolve(ctx):
    """A show known only by its archive.org identifier, as the plugin's own entry for it (its id: search, v1.38), so
    it plays and is made a favourite through the plugin, its gain and quality and all. Unchanged if it's an entry already."""
    ident = str((ctx or {}).get("id") or "")
    if (ctx or {}).get("item") or not re.fullmatch(r"[A-Za-z0-9._-]{1,120}", ident):
        return ctx or {}
    term = "id:" + ident
    hit = next((it for it in archive_items(PLAYER, "0", term=term, count=5) if it.get("type") == "link" and it.get("id")), None)
    return {"item": hit["id"], "term": term} if hit else ctx


def archive_top():
    """The plugin's top menu, {name: item id}, kept an hour."""
    hit = archive_cache.get("top")
    if hit and time.time() - hit[0] < 3600:
        return hit[1]
    got = {(it.get("name") or "").lstrip("★ ").strip(): it.get("id") for it in archive_items(PLAYER, "", count=40)}
    archive_cache["top"] = (time.time(), got)
    return got


def archive_browse(kind, arg=""):
    """Live Archive: a shelf at a time, from the plugin's own menus (so its collections, gain and favourites hold):
    on this day, most played this month, just added, listen later, most loved, a year's shows (years: the list of them),
    and close to home (artists like the house's, as Discover's Beyond your library finds them, through the plugin's
    artists: search). At most two shows an artist a shelf, a night once (a year's list kept whole). Music Assistant's
    edition has no plugin: archive.org's own search there."""
    if not settings["features"].get("archive") or kind not in list(ARCHIVE_MENUS) + ["near", "home"]:
        return {"shows": []}
    k = f"browse:{kind}:{arg}:{time.strftime('%Y-%m-%d')}"
    hit = archive_cache.get(k)
    if hit and time.time() - hit[0] < (3600 if kind in ("new", "later") else 6 * 3600):
        return hit[1]
    names = [b["name"] for b in ((HOME.get("body") or {}).get("beyond") or [])][:40] if kind == "near" else near_places() if kind == "home" else []
    if kind in ("near", "home") and not names:
        return {"shows": []}
    try:
        if backend_ma.ON:
            out = archive_browse_lma(kind, arg, names)
        else:
            if kind in ("near", "home"):  # kindred spirits: the artists:, close to home: the places: search (plugin 1.38)
                term = ("artists:" if kind == "near" else "places:") + "|".join(names)
                items, ctx = archive_items(PLAYER, "0", term=term, count=150), {"term": term}
            else:
                menu = archive_top().get(ARCHIVE_MENUS[kind])
                if not menu:
                    return {"shows": [], "missing": True}  # an older plugin without this menu
                if kind == "years" and not arg:
                    return {"years": [{"item": it["id"], "year": it.get("name")} for it in archive_items(PLAYER, menu, count=80) if it.get("id")]}
                if kind == "years" and not str(arg).startswith(menu + "."):
                    return {"shows": []}
                items, ctx = archive_items(PLAYER, arg if kind == "years" else menu, count=150), {}
            rows = [archive_show_row(it, dict(ctx, item=it["id"])) for it in items if it.get("type") == "link" and it.get("id")]
            out = {"shows": rows if kind == "years" else archive_spread(rows, per=3 if kind == "home" else 2)}
    except Exception as e:
        note_error(f"Live Archive {kind}: {type(e).__name__}: {e}"[:200])
        return {"shows": [], "error": "The Archive didn't answer"}
    archive_cache[k] = (time.time(), out)
    return out


def archive_spread(rows, per=2, most=40):
    """A shelf's shows, their order kept: a night once, at most `per` an artist."""
    out, nights, seen = [], set(), Counter()
    for r in rows:
        night, who = (key(r["artist"]), r["date"] or r["id"]), key(r["artist"])
        if not r["id"] or night in nights or seen[who] >= per:
            continue
        nights.add(night)
        seen[who] += 1
        out.append(r)
        if len(out) >= most:
            break
    return out


def archive_browse_lma(kind, arg, names):
    """Music Assistant's edition (no plugin): the same shelves from archive.org's own search of the Live Music Archive."""
    sort = {"loved": "downloads desc", "month": "month desc", "new": "addeddate desc"}.get(kind, "downloads desc")
    if kind == "today":
        md = time.strftime("-%m-%d")
        where = "date:(" + " OR ".join(f"{y}{md}" for y in range(1950, int(time.strftime("%Y")) + 1)) + ")"
    elif kind == "near":
        where = "creator:(" + " OR ".join(lma_quote(n) for n in names) + ")"
    elif kind == "home":
        where = "coverage:(" + " OR ".join(lma_quote(n) for n in names) + ")"
    elif kind == "years":
        if not arg:
            return {"years": [{"item": str(y), "year": str(y)} for y in range(int(time.strftime("%Y")), 1959, -1)]}
        if not re.fullmatch(r"(19|20)\d\d", arg):
            return {"shows": []}
        where = f"date:[{arg}-01-01 TO {arg}-12-31]"
    elif kind == "later":
        return {"shows": []}
    else:
        where = "mediatype:etree"
    rows = list(map(lma_row, lma_search(where, 300, sort)))
    return {"shows": rows[:150] if kind == "years" else archive_spread([r for r in rows if r["date"]])}

def archive_artist(name):
    """An artist's shows in the plugin's collections, newest first (its search, the shows named for them)."""
    if not feature("archive"):
        return {"shows": []}
    k = "artist:" + key(name)
    hit = archive_cache.get(k)
    if hit and time.time() - hit[0] < 6 * 3600:
        return hit[1]
    if backend_ma.ON:  # archive.org's own search, the artist's shows only (its search finds "Scott Low" for Low)
        out = {"shows": [r for r in lma_shows(lma_search("creator:" + lma_quote(name))) if key(r["artist"]) == key(name)]}
        archive_cache[k] = (time.time(), out)
        return out
    items = archive_items(PLAYER, "0", term=name)
    mine = [it for it in items if (it.get("name") or "").lower().startswith(name.lower() + " live")]
    rows = [archive_show_row(it, {"item": it.get("id"), "term": name}) for it in mine]
    out = {"shows": sorted(rows, key=lambda r: r["date"], reverse=True)}
    archive_cache[k] = (time.time(), out)
    return out


def archive_search(term):
    """The plugin's search of the house's Archive collections (artists and venues), for Search: shows by anyone, not
    only the shelves' artists. It finds nothing for "Spoon 2003", so a year at the end is kept out and matched here."""
    term = " ".join(term.split())[:120]
    if not feature("archive") or len(term) < 3:
        return {"shows": []}
    k = "search:" + term.lower()
    hit = archive_cache.get(k)
    if hit and time.time() - hit[0] < 3600:
        return hit[1]
    m = re.fullmatch(r"(.+?)\s+((?:19|20)\d\d)", term)
    ask, year = (m.group(1), m.group(2)) if m else (term, "")
    if backend_ma.ON:  # archive.org's own search: the artist or the venue
        q = f"creator:{lma_quote(ask)} OR venue:{lma_quote(ask)}" + (f") AND (year:{year}" if year else "")
        out = {"shows": [r for r in lma_shows(lma_search(q, 200)) if r["date"].startswith(year)]}
        archive_cache[k] = (time.time(), out)
        return out
    items = [it for it in archive_items(PLAYER, "0", term=ask) if it.get("type") == "link"]
    rows = [archive_show_row(it, {"item": it.get("id"), "term": ask}) for it in items]
    out = {"shows": sorted([r for r in rows if r["date"].startswith(year)], key=lambda r: r["date"], reverse=True)}
    archive_cache[k] = (time.time(), out)
    return out


def archive_show(ctx, player):
    """A show's menu: its setlist and the plugin's own actions on it (kept an hour: archive.org is slow to answer, and the
    front page asks for its shows ahead)."""
    k = "show:" + json.dumps(ctx, sort_keys=True)
    hit = archive_cache.get(k)
    if hit and time.time() - hit[0] < 3600:
        return hit[1]
    ctx = ctx if backend_ma.ON else archive_resolve(ctx)
    if backend_ma.ON:  # its own files, in the order they'll play (so "play from here" counts the same way)
        ident = str(ctx.get("id") or "")
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,120}", ident):
            return {"title": "", "tracks": [], "favorite": False}
        return {"title": "", "tracks": [f["title"] for f in lma_files(ident)], "favorite": any(f["id"] == ident for f in lma_favorites())}
    items = archive_items(player, ctx["item"], term=archive_term(ctx), count=200)
    tracks = [it.get("name") or "" for it in items if it.get("type") == "audio"]
    fav = any((it.get("name") or "").startswith("★ Remove") for it in items)
    title = next((it.get("name") for it in items if it.get("type") == "text"), "")
    out = {"title": title, "tracks": tracks, "favorite": fav}
    archive_cache[k] = (time.time(), out)
    return out


def archive_details(identifier):
    """What archive.org says of a show: where and when, the recording's source and lineage, its notes, and each track's
    length (the original audio files, in order); kept a month."""
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,120}", identifier or ""):
        return {"error": "no such show"}
    with db() as c:
        got = c.execute("select data, fetched from archive_details where id = ?", (identifier,)).fetchone()
    if got and time.time() - got[1] < STALE:
        return json.loads(got[0])
    d = get_json("https://archive.org/metadata/" + identifier, timeout=30)
    m = d.get("metadata") or {}
    one = lambda k: (m.get(k)[0] if isinstance(m.get(k), list) else m.get(k)) or ""
    files = [f for f in d.get("files") or [] if f.get("source") == "original" and re.search(r"flac|mp3|ogg|wav|shorten|aiff", f.get("format") or "", re.I)
             and not re.search(r"fingerprint|ffp|md5|spectrogram", f.get("format") or "", re.I)]
    seen, tracks = set(), []
    def order(f):
        n = re.match(r"\d+", str(f.get("track") or ""))
        return (int(n.group()) if n else 9999, f.get("name") or "")
    for f in sorted(files, key=order):
        t = re.sub(r"\s+", " ", f.get("title") or os.path.splitext(f.get("name") or "")[0]).strip()  # a file with no title: its name
        if t.lower() in seen or not t:
            continue
        seen.add(t.lower())
        try:
            length = float(f.get("length") or 0) if ":" not in str(f.get("length")) else sum(float(x) * 60 ** i for i, x in enumerate(reversed(str(f["length"]).split(":"))))
        except ValueError:
            length = 0
        tracks.append({"title": t, "length": round(length)})
    # the notes' own lines, kept: a list's items one to a line, a paragraph ending with a blank line
    text = re.sub(r"<li[^>]*>|<br\s*/?>|</div>|</h\d>", "\n", one("description"), flags=re.I)
    text = re.sub(r"</p>|</?[ou]l[^>]*>", "\n\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text).replace("&amp;", "&").replace("&nbsp;", " ").replace("&#39;", "'").replace("&quot;", '"')
    text = "\n".join(l.strip() for l in text.split("\n")).strip()
    text = re.sub(r"\n{3,}", "\n\n", text)
    out = {"id": identifier, "title": one("title"), "creator": one("creator"), "date": one("date")[:10], "venue": one("venue"), "place": one("coverage"),
           "source": one("source"), "lineage": one("lineage"), "taper": one("taper"), "transferer": one("transferer"), "runtime": one("runtime"),
           "notes": text, "setlist": setlist_from(text), "tracks": tracks, "url": "https://archive.org/details/" + identifier}
    with db_lock, db() as c:
        c.execute("insert or replace into archive_details values (?,?,?)", (identifier, json.dumps(out, ensure_ascii=False), time.time()))
    return out


NUMBERED = re.compile(r"^(?:d\d+)?(?:t(?:rack)?)?\s*(\d{1,2})\s*[.):\-]?\s+(.+)$", re.I)
HEADER = re.compile(r"^(track\s*list(ing)?|set\s*list|setlist|songs|tracks)\s*:?\s*(.*)$", re.I)
SECTION = re.compile(r"^(encore|set\s*(\d|one|two|i+)|disc\s*\d|cd\s*\d|d\d)\b[^a-z]*:?$", re.I)


def setlist_from(notes):
    """The songs a show's notes list, in order: the lines under a "Track listing:" / "Setlist:" heading, or else its
    numbered lines ("01 White Horses", "d1t03. Sunflower"); headings like "Encore:" are passed over, and a footnote or a
    sentence ends the list. Lengths in brackets come off."""
    lines = [l.strip() for l in notes.split("\n")]
    clean = lambda l: re.sub(r"\s*[\(\[]?\d{1,2}:\d{2}[\)\]]?\s*$|\s+-\s*$", "", NUMBERED.sub(lambda m: m.group(2), l)).strip()
    out = []
    at = next((i for i, l in enumerate(lines) if HEADER.match(l)), None)
    if at is not None:
        rest = HEADER.match(lines[at]).group(3).strip()
        for l in ([rest] if rest else []) + lines[at + 1:]:
            if not l:
                if out:
                    break
                continue
            if SECTION.match(l):
                continue
            if ";" in l or len(l) > 80 or l.endswith("."):
                break
            out.append(clean(l))
    else:
        out = [clean(l) for l in lines if NUMBERED.match(l)]
    return [x for x in out if x]


def archive_do(req):
    """A show played, queued, or made (or unmade) a favourite, by opening the plugin's own entry for it; a track from
    the setlist plays the whole show from there."""
    ctx, what, player = req.get("ctx") or {}, req.get("what"), req.get("player") or PLAYER
    if what in ("fav", "unfav"):  # its kept menu says whether it's a favourite: asked again next time
        archive_cache.pop("show:" + json.dumps(ctx, sort_keys=True), None)
    if backend_ma.ON:
        return lma_do(ctx, what, player, int(req.get("index") or 0))
    ctx = archive_resolve(ctx)  # a show known only by its identifier: found through the plugin (its id: search)
    if not lms_qobuz.PLAYER.match(player) or not isinstance(ctx.get("item"), str):
        return {"error": "no such show"}
    items = archive_items(player, ctx["item"], term=archive_term(ctx), count=200)
    want = {"play": "Play Entire Show", "queue": "Add Entire Show to Queue", "fav": "★ Add to Favorites", "unfav": "★ Remove", "track": "Play Entire Show"}.get(what)
    entry = next((it for it in items if (it.get("name") or "").startswith(want or "\0")), None)
    if not entry:
        return {"error": "the plugin offers no such thing for this show"}
    archive_items(player, entry["id"], term=archive_term(ctx), count=5)  # opening it is what does it
    if what == "track":
        time.sleep(1.5)
        rpc(player, "playlist", "index", str(int(req.get("index") or 0)))
    if what in ("fav", "unfav"):  # the favourites, and this show's own menu, change
        for k in [k for k in archive_cache if k == "fav" or k.startswith("show:")]:
            archive_cache.pop(k, None)
    return {"ok": True}


def lma_do(ctx, what, player, index=0):
    """A show played, queued, played from one of its songs, or made (or unmade) one of the house's favourites, through
    Music Assistant: the show's own files, by their archive.org addresses."""
    ident = str(ctx.get("id") or "")
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,120}", ident):
        return {"error": "no such show"}
    if what in ("fav", "unfav"):
        favs = [f for f in lma_favorites() if f["id"] != ident]
        if what == "fav":
            d = archive_details(ident)
            if d.get("error"):
                return d
            favs.insert(0, dict(lma_row({"identifier": ident, "title": d["title"], "date": d["date"], "venue": d["venue"], "creator": d["creator"]}), added=time.time()))
        kv_set("archive_favs", favs)
        archive_cache.pop("fav", None)
        return {"ok": True}
    if what not in ("play", "queue", "track") or not lms_qobuz.PLAYER.match(player):
        return {"error": "no such show"}
    files = lma_files(ident)
    urls = [f["url"] for f in files]
    if not urls:
        return {"error": "archive.org has no playable files for this show"}
    backend_ma.play_uri(player, urls, "add" if what == "queue" else "play")
    if what == "track" and index:
        time.sleep(1)
        backend_ma.client().call("player_queues/play_index", queue_id=player, index=index)
    return {"ok": True}


# ───────────────────────── pictures ─────────────────────────
def save(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{threading.get_ident()}.tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def shrink(data, width):
    """A picture no wider than width (nor taller than twice it), as a JPEG; as it was if it is smaller already."""
    im = Image.open(io.BytesIO(data))
    if im.width <= width and im.height <= width * 2 and im.format == "JPEG":
        return data
    im.draft("RGB", (width, width * 2))
    im = im.convert("RGB")
    im.thumbnail((width, width * 2), Image.LANCZOS)
    out = io.BytesIO()
    im.save(out, "JPEG", quality=84, optimize=True, progressive=True)
    return out.getvalue()


def picture(url, width=None):
    """A picture from one of the sites the profiles name, from the cache or fetched into it, at width when asked:
    (bytes, type) or None."""
    if url and "://" not in url:  # a picture in Lyrion itself: Music & Artist Information's local artwork, Lyrion's artist pictures
        url = LMS + "/" + url.lstrip("/")
    own = url.startswith(LMS + "/") or (backend_ma.ON and url.startswith(backend_ma.MA_URL + "/imageproxy"))  # the music server's own covers
    host = urllib.parse.urlparse(url).hostname or ""
    if url.startswith("http://") and host in PICTURE_HOSTS:
        url = "https://" + url[len("http://"):]  # the same picture over https (TIDAL's plugin names its covers by http)
    if not own and (not url.startswith("https://") or host not in PICTURE_HOSTS):
        return None
    path = os.path.join(IMG_CACHE, hashlib.sha1(url.encode()).hexdigest())
    if width:
        try:
            with open(f"{path}_{width}", "rb") as f:
                return f.read(), "image/jpeg"
        except OSError:
            pass
    try:
        with open(path, "rb") as f:
            data = f.read()
        os.utime(path)
    except OSError:
        try:
            if time.time() - os.path.getmtime(path + ".none") < 7 * 86400:
                return None  # the site had no such picture lately: not asked again for a week
        except OSError:
            pass
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=AGENT), timeout=5 if own else 20) as r:
                data = r.read(15 * 1024 * 1024)
        except urllib.error.HTTPError:  # none there, or the site failing over it (archive.org's thumbnails do): the page goes without
            save(path + ".none", b"")
            return None
        except (OSError, ValueError):  # no answer: Lyrion's local-artwork addresses last an hour, then hang; a site down just now
            if own:
                save(path + ".none", b"")
            return None
        save(path, data)
    if width:
        try:
            data = shrink(data, width)
            save(f"{path}_{width}", data)
            return data, "image/jpeg"
        except Exception:
            pass
    kind = "image/png" if data[:4] == b"\x89PNG" else "image/webp" if data[8:12] == b"WEBP" else "image/jpeg"
    return data, kind


FACE_MODEL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "face_detection_yunet_2023mar.onnx")


def focus(url):
    """Where the faces are in an artist's photograph, as fractions of its width and height ({"x", "y"}), so a crop
    keeps their heads; {} when there's none to be seen (or no OpenCV), and the page crops from near the top instead.
    Found once for each picture (YuNet, a small face finder, on this machine) and kept."""
    k = "focus:" + hashlib.sha1(url.encode()).hexdigest()[:20]
    had = kv_get(k)
    if had is not None:
        return had
    try:
        import cv2, numpy
        if url.startswith("/artist-photo/"):
            n = url[len("/artist-photo/"):]
            if not re.fullmatch(r"[a-z0-9]+-\d+(-320)?\.jpg", n):
                return {}
            with open(os.path.join(ARTIST_PICS, n), "rb") as f:
                data = f.read()
        else:
            got = picture(url, 1600)
            if not got:
                return {}
            data = got[0]
        img = cv2.imdecode(numpy.frombuffer(data, numpy.uint8), cv2.IMREAD_COLOR)
        h, w = img.shape[:2]
        scale = 640 / max(h, w)
        small = cv2.resize(img, (max(1, int(w * scale)), max(1, int(h * scale))))
        found = cv2.FaceDetectorYN.create(FACE_MODEL, "", (small.shape[1], small.shape[0]), 0.6).detect(small)[1]
        faces = [] if found is None else [(float(f[0] + f[2] / 2), float(f[1] + f[3] / 2), float(f[2] * f[3])) for f in found]
        out = {}
        if faces:
            big = max(f[2] for f in faces)
            near = [f for f in faces if f[2] >= big / 4]  # the band, not a face in the crowd
            wt = sum(f[2] for f in near)
            out = {"x": round(sum(f[0] * f[2] for f in near) / wt / small.shape[1], 3), "y": round(sum(f[1] * f[2] for f in near) / wt / small.shape[0], 3)}
    except ImportError:
        return {}
    except Exception as e:
        note_error(f"focus: {e}")
        return {}
    kv_set(k, out)
    return out


def cover_path(art, size):
    return os.path.join(COVERS, art[:2], f"{art}_{size}.jpg")


def cover_file(art, size):
    """An album's cover at size, from the cache; the first asking fetches Lyrion's at 800 and makes every size from it."""
    path = cover_path(art, size)
    if os.path.exists(path):
        return path
    if size > 800:  # as large as Lyrion has it, for a spread across the page
        with urllib.request.urlopen(f"{LMS}/music/{art}/cover_{size}x{size}_o.jpg", timeout=30) as r:
            save(path, shrink(r.read(), size))
        return path
    with urllib.request.urlopen(f"{LMS}/music/{art}/cover_800x800_o.jpg", timeout=30) as r:
        master = r.read()
    for s in COVER_SIZES:
        save(cover_path(art, s), master if s == 800 else shrink(master, s))
    return path


def trim_pictures():
    while True:
        try:
            files = [(e.stat().st_mtime, e.stat().st_size, e.path) for e in os.scandir(IMG_CACHE) if e.is_file()]
            total = sum(f[1] for f in files)
            for _, size, path in sorted(files):
                if total <= IMG_CAP:
                    break
                os.remove(path)
                total -= size
        except OSError:
            pass
        time.sleep(6 * 3600)


# ───────────────────────── serving ─────────────────────────
def lang_file(code):
    """The app's words in a language, app/lang/<code>.json (Lyrion's codes, lower case: nl, de, zh_cn), or None."""
    code = re.sub(r"[^a-z_]", "", str(code or "").lower())
    path = os.path.join(APP, "lang", code + ".json")
    return path if code and code != "en" and os.path.exists(path) else None


def stamped_index(lang=None):
    """The page, its script and styles stamped (kept for good by the browser until they change), and the words of the
    house's language (Lyrion's, or ?lang= to see another) put before the script."""
    with open(os.path.join(APP, "index.html")) as f:
        html = f.read()
    for name in ("app.js", "app.css"):
        with open(os.path.join(APP, name), "rb") as f:
            html = html.replace(f'"{name}"', f'"{name}?v={hashlib.sha1(f.read()).hexdigest()[:10]}"')
    path = lang_file(lang or HAVE.get("language"))
    if path:
        code = os.path.basename(path)[:-5]
        with open(path, "rb") as f:
            stamp = hashlib.sha1(f.read()).hexdigest()[:10]
        html = html.replace('<script src="app.js', f'<script src="lang/{code}.js?v={stamp}"></script>\n<script src="app.js', 1)
        html = html.replace('<html lang="en">', f'<html lang="{code.replace("_", "-")}">', 1)
    return html.encode()


STATIC = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".png": "image/png", ".json": "application/manifest+json", ".svg": "image/svg+xml", ".ico": "image/x-icon", ".woff2": "font/woff2"}


# ───────────────────────── the turntable: what the record player plays, heard ─────────────────────────
# A listener on a Pi sends the amplifier's record-out here (turntable.py's Ear). While the turntable's lid is open
# (Home Assistant's sensor, settings house.turntable_lid) what it hears is a record: each song is named (the house's own
# files first, then Shazam), the record found among the Discogs collection, and the spin kept: the songs heard, the
# sides. A record counts as played once two of its songs (or eight minutes of it) are heard: its plays go up, and on
# Discogs its "Plays" and "Last played" fields (when the collection has fields of those names). While it plays, and
# when a side ends, it suggests what to play next: the band's next record, and an artist that followed.
TT = {"state": "idle", "spin": None, "song": None, "side_over_at": 0, "lid": None, "lid_at": 0, "shazam_at": 0, "runs": {}, "error": ""}
tt_lock = threading.Lock()
SHAZAM_MAX, SHAZAM_WINDOW = 6, 1800  # at most six asks of Shazam in half an hour (two must agree; it throttled the house at hundreds an hour)
TT_INDEX = None
EAR = None


def tt_lid():
    """The lid: True (open: a record is on), False (closed), None (no sensor set), asked every ten seconds at most. When
    Home Assistant doesn't answer, the last answer stands for five minutes, then the lid counts as shut: a sensor that
    can't say it's open isn't a record playing (a missed answer once let the streamer be taken for one)."""
    entity = settings["house"].get("turntable_lid")
    if not entity or not HA_URL:
        return None
    if time.time() - TT["lid_at"] > 10:
        TT["lid_at"] = time.time()
        try:
            with open(HA_TOKEN) as f:
                token = f.read().strip()
            req = urllib.request.Request(f"{HA_URL}/api/states/{entity}", headers={"Authorization": "Bearer " + token})
            with urllib.request.urlopen(req, timeout=5) as r:
                TT["lid"], TT["lid_known_at"] = json.load(r).get("state") == "on", time.time()
        except Exception:
            if time.time() - TT.get("lid_known_at", 0) > 300:
                TT["lid"] = False
    return TT["lid"]


def tt_room_busy():
    """The turntable's room playing something from Lyrion (other than the turntable itself): the amplifier is on the
    streamer, so the record-out carries that, not a record. Asked every ten seconds at most."""
    room = settings["house"].get("turntable_room")
    if not room:
        return False
    if time.time() - TT.get("room_at", 0) > 10:
        TT["room_at"] = time.time()
        try:
            st = rpc(room, "status", "-", "1", "tags:u", timeout=5)
            url = (st.get("playlist_loop") or [{}])[0].get("url") or ""
            TT["room_busy"] = st.get("mode") == "play" and not url.endswith("/turntable.flac")
        except Exception:
            TT["room_busy"] = False
    return TT["room_busy"]


def tt_not_record():
    """What the listener hears isn't a record: the lid is shut, or the turntable's room is playing from Lyrion."""
    return tt_lid() is False or tt_room_busy()


def discogs_release(rid):
    """A release as Discogs has it (its tracklist and sides, credits, notes, identifiers, videos, the community's
    numbers), kept a month."""
    k = f"dr:{rid}"
    got = kv_get(k)
    if got and time.time() - got.get("_at", 0) < 30 * 86400:
        return got
    token = discogs_token()
    if not token:
        return got or {}
    try:
        d = discogs_get(f"/releases/{int(rid)}", token)
    except Exception:
        return got or {}
    out = {"_at": time.time(), "title": d.get("title") or "", "year": d.get("year") or 0, "released": d.get("released_formatted") or d.get("released") or "",
           "country": d.get("country") or "", "notes": d.get("notes") or "", "master": d.get("master_id") or 0, "uri": d.get("uri") or "",
           "tracks": [{"pos": t.get("position") or "", "title": t.get("title") or "", "dur": t.get("duration") or "", "type": t.get("type_") or "track",
                       "artists": ", ".join(re.sub(r" \(\d+\)$", "", a.get("name") or "") for a in t.get("artists") or []),
                       "credits": [[re.sub(r" \(\d+\)$", "", a.get("name") or ""), a.get("role") or ""] for a in t.get("extraartists") or []]} for t in d.get("tracklist") or []],
           "credits": [[re.sub(r" \(\d+\)$", "", a.get("name") or ""), a.get("role") or "", a.get("tracks") or ""] for a in d.get("extraartists") or []],
           "ids": [[i.get("type") or "", i.get("value") or "", i.get("description") or ""] for i in d.get("identifiers") or []],
           "videos": [[v.get("uri") or "", v.get("title") or "", v.get("duration") or 0] for v in d.get("videos") or []][:12],
           "labels": [[l.get("name") or "", l.get("catno") or ""] for l in d.get("labels") or []],
           "companies": [[c.get("name") or "", c.get("entity_type_name") or ""] for c in d.get("companies") or []],
           "genres": d.get("genres") or [], "styles": d.get("styles") or [],
           "community": {"have": (d.get("community") or {}).get("have") or 0, "want": (d.get("community") or {}).get("want") or 0,
                         "rating": ((d.get("community") or {}).get("rating") or {}).get("average") or 0, "votes": ((d.get("community") or {}).get("rating") or {}).get("count") or 0},
           "images": [i.get("uri") or "" for i in d.get("images") or []][:8]}
    kv_set(k, out)
    return out


def record_side(rec_id, title, heard=()):
    """Where a song is on a record: (position such as "B2", its side "B"), by its title in Discogs's tracklist. When a
    title is on the record twice (a side of live takes, a reprise), the one not yet heard this spin; a live take to a
    title that says live."""
    want, best = lms_qobuz.plain(title), None
    live = "live" in (title or "").lower()
    for i, t in enumerate(discogs_release(rec_id).get("tracks") or []):
        have = lms_qobuz.plain(t["title"])
        if t["type"] != "track" or not want or not (have == want or want in have or have in want):
            continue
        score = (2 if have == want else 0) + (2 if ("live" in t["title"].lower()) == live else 0) + (1 if t["pos"] not in heard else 0)
        if not best or score > best[0]:
            best = (score, t["pos"])
    if not best:
        return "", ""
    m = re.match(r"^([A-Za-z]+)", best[1])
    return best[1], (m.group(1).upper() if m else "")


def physical_now():
    with lib_lock:
        albums = list(library["albums"])
    return albums, physical_records(albums)


def find_record(song):
    """The record in the collection a named song is from: by the album the house's files matched, else by the artist
    and the album's name, else by the song in each candidate's tracklist."""
    albums, phys = physical_now()
    if song.get("album_id"):
        a = album_row(song["album_id"])
        ids = {song["album_id"]} | ({a[12]} if a and len(a) > 12 else set())
        for e in albums:  # the album's other versions count too
            if e[0] in ids or any(v[0] in ids for v in e[10]):
                ids.add(e[0])
        got = [r for r in phys if r[8] in ids]
        if got:
            return got[0]
    by = [r for r in phys if key(r[2]) == key(song["artist"])] or [r for r in phys if song.get("album") and lms_qobuz.plain(r[1]) == lms_qobuz.plain(song["album"])]
    if len(by) > 1 and song.get("album"):
        same = [r for r in by if lms_qobuz.plain(r[1]) == lms_qobuz.plain(song["album"]) or lms_qobuz.plain(song["album"]).startswith(lms_qobuz.plain(r[1]))]
        by = same or by
    if len(by) > 1:
        by = [r for r in by if record_side(r[0], song["title"])[0]] or by
    return by[0] if by else discogs_lookup(song)


def discogs_lookup(song):
    """A record not in the collection: the vinyl pressing on Discogs most people own, by the artist and the album (else
    the song) Shazam named, shaped as a collection row and marked new, so it is added to the collection once played."""
    token, album = discogs_token(), re.sub(r"\s*(- (EP|Single)|\((Deluxe|Remaster|Expanded)[^)]*\))\s*$", "", song.get("album") or "", flags=re.I).strip()
    if not token or not song.get("artist"):
        return None
    k = "dl:" + key(song["artist"]) + "|" + lms_qobuz.plain(album or song["title"])
    hit = kv_get(k)
    if hit is None:
        hit = {}
        for q in ([("release_title", album)] if album else []) + [("track", song["title"])]:
            try:
                got = discogs_get("/database/search?" + urllib.parse.urlencode({"type": "release", "format": "Vinyl", "artist": song["artist"], q[0]: q[1], "per_page": 25}), token).get("results") or []
            except Exception as e:
                note_error(f"discogs search: {e}")
                return None
            if got:
                hit = max(got, key=lambda r: (r.get("community") or {}).get("have") or 0)
                break
        kv_set(k, hit)
    if not hit.get("id"):
        return None
    row = discogs_row(hit)
    row[1] = row[1] or album
    row[2] = row[2] or song["artist"]
    return row


def discogs_row(r):
    """A Discogs release (a search hit, a master's version, or the release itself) as a collection row, marked new: it
    joins the collection once it has played."""
    if r.get("artists"):  # the release itself
        artist = ", ".join(re.sub(r" \(\d+\)$", "", a.get("name") or "") for a in r["artists"])
        title, fmts = r.get("title") or "", [x for f in r.get("formats") or [] for x in [f.get("name") or ""] + (f.get("descriptions") or [])]
        label, catno = ((r.get("labels") or [{}])[0].get("name") or ""), ((r.get("labels") or [{}])[0].get("catno") or "")
        cover = next((i.get("uri") for i in r.get("images") or [] if i.get("type") == "primary"), "") or ((r.get("images") or [{}])[0].get("uri") or "")
        genres, styles = r.get("genres") or [], r.get("styles") or []
    else:  # a search hit: "Artist - Title"
        artist, _, title = (r.get("title") or "").partition(" - ")
        artist = re.sub(r" \(\d+\)$", "", artist)
        fmts, label, catno = r.get("format") or [], (r.get("label") or [""])[0], r.get("catno") or ""
        cover, genres, styles = r.get("cover_image") or r.get("thumb") or "", r.get("genre") or [], r.get("style") or []
    return [int(r["id"]), title, artist, int(r.get("year") or 0), cover,
            " ".join(f for f in fmts if f in ("Vinyl", "LP", "EP", '7"', '10"', '12"', "Album")), " ".join(x for x in (label, catno) if x and x != "none"), "", 0,
            {"g": genres, "s": styles, "d": fmts, "t": "", "box": False, "r": 0, "i": None, "f": None, "ln": label, "n": {}, "new": True, "m": int(r.get("master_id") or 0)}]


def turntable_find(q):
    """Records on Discogs by name, for one the collection hasn't got (and Shazam couldn't name): one row a record (its
    master), each by its most-owned vinyl pressing."""
    token = discogs_token()
    if not token or len(q.strip()) < 2:
        return {"records": [], "discogs": bool(token)}
    try:
        got = discogs_get("/database/search?" + urllib.parse.urlencode({"type": "release", "format": "Vinyl", "q": q.strip(), "per_page": 60}), token).get("results") or []
    except Exception as e:
        note_error(f"discogs find: {e}")
        return {"records": [], "error": "Discogs didn't answer"}
    by = {}
    for r in got:
        k = r.get("master_id") or -r["id"]
        by.setdefault(k, []).append(r)
    have = lambda r: (r.get("community") or {}).get("have") or 0
    out = []
    for k, rs in by.items():
        top = max(rs, key=have)
        row = discogs_row(top)
        out.append({"id": top["id"], "master": k if k > 0 else 0, "title": row[1], "artist": row[2], "year": row[3], "image": top.get("thumb") or row[4],
                    "label": row[6], "country": top.get("country") or "", "have": sum(have(r) for r in rs)})
    return {"records": out[:15], "discogs": True}  # in Discogs's order: the best match first, not the most owned


def turntable_pressings(master):
    """A record's vinyl pressings on Discogs, the most owned first: label and catalogue number (on the spine and the
    label), country, year, what the format says, how many people have it."""
    token = discogs_token()
    if not token or not master:
        return {"pressings": []}
    k = f"dm:{int(master)}"
    hit = kv_get(k)
    if hit and time.time() - hit[0] < 7 * 86400:
        return {"pressings": hit[1]}
    out, page = [], 1
    try:
        while page <= 3:
            d = discogs_get(f"/masters/{int(master)}/versions?" + urllib.parse.urlencode({"format": "Vinyl", "per_page": 100, "page": page}), token)
            for v in d.get("versions") or []:
                out.append({"id": v["id"], "label": v.get("label") or "", "catno": v.get("catno") or "", "country": v.get("country") or "",
                            "year": (v.get("released") or "")[:4], "format": v.get("format") or "", "image": v.get("thumb") or "",
                            "have": ((v.get("stats") or {}).get("community") or {}).get("in_collection") or 0})
            if page >= ((d.get("pagination") or {}).get("pages") or 1):
                break
            page += 1
    except Exception as e:
        note_error(f"discogs pressings: {e}")
        if not out:
            return {"pressings": [], "error": "Discogs didn't answer"}
    out.sort(key=lambda v: -v["have"])
    kv_set(k, [time.time(), out])
    return {"pressings": out}


def discogs_record(rid):
    """A record by its Discogs release id: the collection's row when it's there, else the release shaped as one (new)."""
    _, phys = physical_now()
    rec = next((r for r in phys if r[0] == rid), None)
    if rec:
        return rec
    token = discogs_token()
    if not token:
        return None
    try:
        return discogs_row(discogs_get(f"/releases/{int(rid)}", token))
    except Exception as e:
        note_error(f"discogs release {rid}: {e}")
        return None


def turntable_pressing(req):
    """Another pressing of the record playing now (the one found was the most owned, not necessarily the house's): the
    spin carries on with it. Added to the collection already by this spin, the other pressing comes out of it again."""
    rid = int(req.get("record") or 0)
    with tt_lock:
        spin = TT["spin"] or (TT.get("done") if TT["state"] == "record over" else None)
    if not spin or not rid:
        return {"error": "no record playing"}
    old = spin["record"]
    details = old[9] if len(old) > 9 else {}
    if not (details.get("new") or spin.get("added")):
        return {"error": "that record is in the collection already"}
    rec = discogs_record(rid)
    if not rec:
        return {"error": "Discogs didn't answer"}
    if spin.get("added") and details.get("i"):  # this spin put the other pressing in the collection: out again
        d, token = kv_get("discogs", {}) or {}, discogs_token()
        try:
            urllib.request.urlopen(urllib.request.Request(
                f"{DISCOGS}/users/{urllib.parse.quote(d.get('user') or '')}/collection/folders/{details.get('f') or 1}/releases/{old[0]}/instances/{details['i']}",
                headers=dict(AGENT, Authorization="Discogs token=" + token), method="DELETE"), timeout=20).read()
        except Exception as e:
            note_error(f"discogs remove: {e}")
            return {"error": "Discogs wouldn't take the other pressing out"}
    with tt_lock:
        spin.update(id=rec[0], record=rec, artist=rec[2], title=rec[1].strip(), chosen=True)
        plays = kv_get("tt_plays", {}) or {}
        if str(old[0]) in plays and str(rec[0]) not in plays:  # the play goes with it
            plays[str(rec[0])] = plays.pop(str(old[0]))
            kv_set("tt_plays", plays)
        spins = kv_get("tt_spins", []) or []
        for x in spins:
            if x.get("id") == old[0] and x.get("start") == int(spin.get("start") or 0):
                x["id"] = rec[0]
        kv_set("tt_spins", spins)
        counted = spin.get("counted")
        tt_save()
    if counted:  # it has played: this pressing joins the collection now
        threading.Thread(target=tt_discogs_play, args=(rec, (kv_get("tt_plays", {}) or {}).get(str(rec[0])) or {"n": 1, "last": time.strftime("%Y-%m-%d")}, spin), daemon=True).start()
    return {"ok": True}


def tt_lengths(rec):
    """Each song's length on a record, {position: seconds}: Discogs's, else the house's own copy's, else MusicBrainz's
    (by title); kept once found."""
    k = f"tl:{rec[0]}"
    out = kv_get(k)
    if out and len(out) >= sum(1 for t in discogs_release(rec[0]).get("tracks") or [] if t["type"] == "track"):
        return out  # (one kept before partial lengths were asked again is asked again now)
    part = kv_get(k + ":part")  # some lengths found, not all: asked again a week later (MusicBrainz grows)
    if part and time.time() - part.get("at", 0) < 7 * 86400:
        return part.get("out") or {}
    tracks = [t for t in discogs_release(rec[0]).get("tracks") or [] if t["type"] == "track"]

    def secs(d):
        try:
            return float(sum(int(p) * 60 ** i for i, p in enumerate(reversed(d.split(":"))))) if d else 0.0
        except ValueError:
            return 0.0
    out = {t["pos"]: secs(t["dur"]) for t in tracks if secs(t["dur"])}
    if len(out) < len(tracks):
        others = {}
        if len(rec) > 8 and rec[8]:
            for x in rpc("", "titles", "0", "300", f"album_id:{rec[8]}", "tags:d", timeout=20).get("titles_loop") or []:
                others[lms_qobuz.plain(x.get("title") or "")] = float(x.get("duration") or 0)
        if sum(1 for t in tracks if others.get(lms_qobuz.plain(t["title"]))) < len(tracks):
            try:
                q = f'artist:"{rec[2].replace(chr(34), "")}" AND release:"{rec[1].strip().replace(chr(34), "")}"'
                rs = mb_get("release", query=q, limit=10).get("releases") or []
                want = {lms_qobuz.plain(t["title"]) for t in tracks} - set(others)
                # the edition whose songs best match (a reissue's bonus songs or a missing one no longer rule it out):
                # the closest in song count first, three at most, stopping once every song has a length
                for rel in sorted(rs, key=lambda x: abs((x.get("track-count") or 0) - len(tracks)))[:3]:
                    got = {}
                    for m in mb_get("release/" + rel["id"], inc="recordings").get("media") or []:
                        for t in m.get("tracks") or []:
                            if t.get("length"):
                                got.setdefault(lms_qobuz.plain(t.get("title") or ""), t["length"] / 1000)
                    for title, secs_ in got.items():
                        others.setdefault(title, secs_)
                    if not want - set(others):
                        break
            except Exception as e:
                note_error(f"song lengths: {e}")
        for t in tracks:
            if t["pos"] not in out and others.get(lms_qobuz.plain(t["title"])):
                out[t["pos"]] = others[lms_qobuz.plain(t["title"])]
    if out and len(out) >= len(tracks):
        kv_set(k, out)
    elif out:
        kv_set(k + ":part", {"at": time.time(), "out": out})
    return out


def tt_song_before(rec, pos):
    """The song before `pos` on the same side of a record, (position, title, seconds), from its tracklist and lengths;
    None when it's the side's first or a length isn't known."""
    tracks = [t for t in discogs_release(rec[0]).get("tracks") or [] if t["type"] == "track"]
    i = next((n for n, t in enumerate(tracks) if t["pos"] == pos), 0)
    if i < 1 or re.sub(r"\d.*", "", tracks[i - 1]["pos"]) != re.sub(r"\d.*", "", pos):
        return None
    secs = (tt_lengths(next((r for r in physical_now()[1] if r[0] == rec[0]), None) or list(rec)) or {}).get(tracks[i - 1]["pos"])
    return (tracks[i - 1]["pos"], tracks[i - 1]["title"], secs) if secs else None


def tt_began(spin, song):
    """When the song playing began, by the wall clock (seconds), while the side is followed by the clock; else None (the
    wall's Now Playing visual then reckons from when the song was named)."""
    try:
        if not spin.get("timeline") or not EAR:
            return None
        b = next((b for t, b in tt_schedule(spin) if t["pos"] == song.get("pos")), None)
        return None if b is None else round(time.time() - (EAR.clock - b), 1)
    except Exception:
        return None


def tt_schedule(spin):
    """The side playing, by the clock, from the song the house named and when it began: [(track, began)], the songs
    before it worked back from it, those after forward, each by its length and a two-second gap. It stops where a
    length isn't known."""
    tl = spin.get("timeline")
    if not tl or not EAR:
        return []
    tracks = [t for t in discogs_release(spin["id"]).get("tracks") or [] if t["type"] == "track"]
    side = [t for t in tracks if re.match(r"^([A-Za-z]+)", t["pos"]) and re.match(r"^([A-Za-z]+)", t["pos"]).group(1).upper() == tl["side"]]
    at = next((i for i, t in enumerate(side) if t["pos"] == tl["pos"]), None)
    if at is None:
        return []
    L, t0 = tt_lengths(spin["record"]), EAR.clock - (time.time() - tl["wall"])  # its start on the stream's clock
    out, b = [(side[at], t0)], t0
    for t in side[at + 1:]:  # forward
        prev = out[-1][0]
        if not L.get(prev["pos"]):
            break
        b += L[prev["pos"]] + 2
        out.append((t, b))
    b, back = t0, []
    for t in reversed(side[:at]):  # and back
        if not L.get(t["pos"]):
            break
        b -= L[t["pos"]] + 2
        back.insert(0, (t, b))
    return back + out


def tt_follow(spin, at):
    """A clip while the house's own naming holds: the song by the clock, no Shazam. A side over and sound again is the
    next side, from its first song."""
    tl = spin["timeline"]
    if TT["state"] in ("side over", "record over") or EAR.lifted_at > tl.get("since", 0):  # quiet, or the needle lifted
        tracks = [t for t in discogs_release(spin["id"]).get("tracks") or [] if t["type"] == "track"]
        on_side = [t for t in tracks if t["pos"].upper().startswith(tl["side"])]
        if on_side and (TT["song"] or {}).get("pos") != on_side[-1]["pos"]:
            # quiet before the side's last song: the needle lifted and set down again, not a flip. Which song it is
            # now isn't known: the clock lets go and the house is asked (the next in order as the guess)
            spin.pop("timeline", None)
            tt_save()
            return False
        sides = list(dict.fromkeys((re.match(r"^([A-Za-z]+)", t["pos"]) or re.match("", "")).group(0).upper() for t in tracks))
        nxt = sides[sides.index(tl["side"]) + 1] if tl["side"] in sides and sides.index(tl["side"]) + 1 < len(sides) else None
        if not nxt:  # the last side played: what plays now is another record
            with tt_lock:
                tt_end_spin()
            return False
        first = next(t for t in tracks if t["pos"].upper().startswith(nxt))
        start = EAR.run_start if EAR.run_start is not None else at
        spin["timeline"] = tl = {"side": nxt, "pos": first["pos"], "wall": time.time() - (EAR.clock - start), "since": time.time()}
    now = [x for x in tt_schedule(spin) if x[1] <= at]
    if not now:
        return False
    t, began = now[-1]
    if not TT["song"] or TT["song"].get("pos") != t["pos"]:
        rec = spin["record"]
        tt_heard({"title": t["title"], "artist": t["artists"] or rec[2], "album": rec[1].strip(), "how": "you", "at": time.time(), "run": EAR.run, "start": began})
    return True


def tt_clip(x8, wav, run_seconds, run, at=0):
    """A clip to name (from the Ear). Not while the lid is shut or the room streams: then it is the tuner, a tape or the streamer."""
    if tt_not_record() or TT_INDEX is None:
        return False
    spin = TT["spin"]
    if spin and spin.get("timeline") and spin.get("record"):  # the house named the record and a song: the rest by the clock
        return tt_follow(spin, at or EAR.clock)  # tt_heard takes the lock itself
    known = TT["runs"].get(run)
    song = None
    m = TT_INDEX.match(x8)
    if m:
        meta = (kv_get("tt_meta") or {}).get(str(m[0]))
        if meta:
            song = {"title": meta[0], "artist": meta[1], "album": meta[2], "album_id": meta[3], "duration": meta[4], "offset": m[1], "how": "house", "speed": m[3]}
    if not song:
        if known and known.get("how") == "shazam" and run_seconds < 60:
            return True  # named already this stretch; asked again only on the slow re-checks
        if time.time() - TT["shazam_at"] < TT.get("shazam_wait", 10):
            return False
        asks = [t for t in TT.get("shazam_asks", []) if time.time() - t < SHAZAM_WINDOW]
        if len(asks) >= SHAZAM_MAX:  # Shazam asked enough lately: the house is asked instead (tt_unnamed)
            TT["shazam_asks"] = asks
            return False
        TT["shazam_at"] = time.time()
        TT["shazam_asks"] = asks + [time.time()]
        got = turntable.shazam(wav)
        try:  # the last clip asked about, to hear (or ask again) when a song goes unnamed
            with open(os.path.join(DATA, "turntable", "last-clip.wav"), "wb") as f:
                f.write(wav)
        except OSError:
            pass
        if not got:
            TT["shazam_wait"] = min(60, TT.get("shazam_wait", 10) * 1.5)  # misses in a row: ask less often (Shazam throttles)
            print(f"turntable: nothing named {run_seconds:.0f}s into the stretch (next try in {TT['shazam_wait']:.0f}s at the soonest)", flush=True)
            return False
        TT["shazam_wait"] = 10
        spin = TT["spin"]
        same = spin and key(spin.get("artist") or "") == key(got["artist"])
        if spin and spin.get("chosen") and not same:
            print(f"turntable: Shazam's {got['artist']} - {got['title']} set aside: the house chose {spin.get('title')}", flush=True)
            return False
        maybe, TT["maybe"] = TT.get("maybe"), (key(got["artist"]), time.time())
        if not same and not (maybe and maybe[0] == key(got["artist"]) and time.time() - maybe[1] < 90):
            print(f"turntable: Shazam says {got['artist']} - {got['title']}; asking again to be sure", flush=True)
            return False
        song = dict(got, how="shazam")
    song["at"], song["run"] = time.time(), run
    if at:  # where the song began, by the stream's clock: the clip's start, less how far into the song it was
        song["start"] = at - len(x8) / turntable.RATE - float(song.get("offset") or 0)
    TT["runs"][run] = song
    for k in [k for k in TT["runs"] if k < run - 20]:
        TT["runs"].pop(k, None)
    tt_heard(song)
    spin = TT["spin"]
    m = re.match(r"^([A-Za-z]+)", song.get("pos") or "")
    if spin and spin.get("record") and m and song.get("start") and EAR and tt_lengths(spin["record"]):
        spin["timeline"] = {"side": m.group(1).upper(), "pos": song["pos"], "wall": time.time() - (EAR.clock - song["start"]), "since": time.time()}  # the rest by the clock
        tt_save()
    return True
    return True


def tt_heard(song):
    """A song named: into the spin (a new spin when it is another record)."""
    rec = find_record(song)
    with tt_lock:
        spin = TT["spin"]
        if spin and rec and spin["id"] and spin["id"] != rec[0]:
            tt_end_spin()
            spin = None
        if not spin:
            TT["done"] = None
            spin = TT["spin"] = {"id": rec[0] if rec else 0, "record": rec, "start": time.time(), "songs": [], "counted": False, "suggest": [],
                                 "artist": rec[2] if rec else song["artist"], "title": rec[1].strip() if rec else song.get("album") or ""}
            threading.Thread(target=tt_suggest, args=(spin,), daemon=True).start()
        last = spin["songs"][-1] if spin["songs"] else None
        if last and last["pos"] and lms_qobuz.plain(last["title"]) == lms_qobuz.plain(song["title"]):
            pos, side = last["pos"], last["side"]  # the same song named again
        else:
            pos, side = record_side(rec[0], song["title"], {x["pos"] for x in spin["songs"]}) if rec else ("", "")
        song.update(pos=pos, side=side, rec=[rec[0], rec[1].strip(), rec[2]] if rec else None)
        if song.get("start"):
            TT.setdefault("marks", []).append(dict(song))
            TT["marks"] = TT["marks"][-200:]
        last = spin["songs"][-1] if spin["songs"] else None
        if not last or lms_qobuz.plain(last["title"]) != lms_qobuz.plain(song["title"]):
            spin["songs"].append({k: song.get(k) for k in ("title", "artist", "pos", "side", "how", "at", "run")})
        TT.update(state="playing", song=song, side_over_at=0)
        tt_save()
        heard = len({lms_qobuz.plain(x["title"]) for x in spin["songs"]})
        if rec and not spin["counted"] and (heard >= 2 or time.time() - spin["start"] > 480):
            spin["counted"] = True
            threading.Thread(target=tt_count, args=(rec, spin), daemon=True).start()


def tt_quiet(seconds):
    """From the Ear while it is quiet. Half a minute after a song, a side is over; it's the record that's over (what to
    play next is wanted) when that side ended on the record's last song, or nothing follows for five minutes (it wasn't
    flipped), or the lid is shut. The spin ends with the lid shut or a quarter of an hour of quiet; "record over" is kept
    ten minutes, then the turntable is idle. The turntable's room starting to stream doesn't end it: that only stops
    the naming (tt_clip) while it plays, since the amplifier may well still be on the record (a 10:00 mix started in
    the room mid-side once ended the spin, lost the side's songs and said "That's the record")."""
    with tt_lock:
        spin = TT["spin"]
        if not spin:
            if TT["state"] == "record over" and time.time() - TT.get("over_at", 0) > 600:
                TT.update(state="idle", done=None)
            return
        if tt_lid() is False or seconds > 900:  # the lid shut, or a quarter of an hour of nothing: the record is done
            tt_end_spin()
        elif seconds > 30 and TT["state"] == "playing":
            last = tt_last_song(spin)
            TT.update(state="record over" if last else "side over", side_over_at=time.time(), over_at=time.time())
        elif seconds > 300 and TT["state"] == "side over":
            TT.update(state="record over", over_at=time.time())


def tt_last_song(spin):
    """Whether the song heard last is the record's last (by Discogs's tracklist): the side just ended was the final one."""
    tracks = [t for t in discogs_release(spin["id"]).get("tracks") or [] if t["type"] == "track"] if spin["id"] else []
    return bool(tracks and spin["songs"] and spin["songs"][-1]["pos"] == tracks[-1]["pos"])


def tt_end_spin():
    """The spin over: kept in the turntable's history (the newest 500)."""
    spin, TT["spin"] = TT["spin"], None
    TT.update(state="idle", song=None, side_over_at=0)
    tt_save()
    if not spin or not spin["songs"]:
        return
    TT.update(state="record over", done=spin, over_at=time.time())  # what to play next, for ten minutes
    hist = kv_get("tt_spins", []) or []
    hist.append({"id": spin["id"], "title": spin["title"], "artist": spin["artist"], "start": int(spin["start"]), "end": int(time.time()),
                 "songs": [[x["title"], x["pos"], x["how"]] for x in spin["songs"]], "counted": spin["counted"]})
    kv_set("tt_spins", hist[-500:])
    if TT.pop("captured", False):
        try:
            rpc("", "rescan")  # the songs the spin left, into the library
        except Exception:
            pass


def tt_count(rec, spin=None):
    """A record played: its count here, and on Discogs ("Plays", "Last played") when the collection has those fields."""
    plays = kv_get("tt_plays", {}) or {}
    d = kv_get("discogs", {}) or {}
    fields = {f["name"].strip().lower(): f["id"] for f in d.get("fields") or []}
    details = rec[9] if len(rec) > 9 else {}
    theirs = details.get("n") or {}
    p = plays.get(str(rec[0]), {"n": 0})
    try:
        on_discogs = int(re.sub(r"\D", "", str(theirs.get(str(fields.get("plays")), "")) or "0") or 0)
    except ValueError:
        on_discogs = 0
    p = {"n": max(p["n"], on_discogs) + 1, "last": time.strftime("%Y-%m-%d")}
    plays[str(rec[0])] = p
    kv_set("tt_plays", plays)
    tt_discogs_play(rec, p, spin)


def tt_discogs_play(rec, p, spin=None):
    """A play on Discogs: a record not in the collection yet added to it now (it has been listened to), then its "Plays"
    and "Last played" fields, when the collection has them."""
    d = kv_get("discogs", {}) or {}
    fields = {f["name"].strip().lower(): f["id"] for f in d.get("fields") or []}
    details = rec[9] if len(rec) > 9 else {}
    theirs = details.get("n") or {}
    token, user = discogs_token(), d.get("user")
    if token and user and details.get("new") and not details.get("i"):
        try:
            req = urllib.request.Request(f"{DISCOGS}/users/{urllib.parse.quote(user)}/collection/folders/1/releases/{rec[0]}", b"",
                                         dict(AGENT, Authorization="Discogs token=" + token), method="POST")
            got = json.load(urllib.request.urlopen(req, timeout=20))
            details.update(i=got.get("instance_id"), f=got.get("folder_id") or 1, new=False)
            if spin is not None:
                spin["added"] = True  # this spin put it there: another pressing chosen now takes its place
            threading.Timer(30, discogs_now.set).start()  # the collection read again, the record on the shelves
        except Exception as e:
            note_error(f"discogs add: {e}")
    if not (token and user and details.get("i")):
        return
    for name, value in (("plays", str(p["n"])), ("last played", p["last"])):
        if name not in fields:
            continue
        try:
            req = urllib.request.Request(f"{DISCOGS}/users/{urllib.parse.quote(user)}/collection/folders/{details.get('f') or 1}/releases/{rec[0]}/instances/{details['i']}/fields/{fields[name]}",
                                         json.dumps({"value": value}).encode(), dict(AGENT, Authorization="Discogs token=" + token, **{"Content-Type": "application/json"}), method="POST")
            urllib.request.urlopen(req, timeout=20).read()
            theirs[str(fields[name])] = value
        except Exception as e:
            note_error(f"discogs plays: {e}")
    with tt_lock:  # Discogs's own count as it now stands, so the next play counts on from it before the daily sync
        recs = (kv_get("discogs", {}) or {}).get("records", [])
        for r in recs:
            if r[0] == rec[0] and len(r) > 8:
                r[8]["n"] = theirs
        d["records"] = recs
        kv_set("discogs", d)


def tt_suggest(spin):
    """What to play next, for a spin: the band's next record (on the shelf, then among the digital albums, then one the
    house hasn't got), and an artist that followed (one of theirs on the shelf first)."""
    artist, rec = spin["artist"], spin["record"]
    albums, phys = physical_now()
    by_id = {a[0]: a for a in albums}
    year = (by_id[rec[8]][3] if rec and rec[8] in by_id else 0) or (rec[3] if rec else 0)
    here = lms_qobuz.plain(spin["title"])
    out = []
    theirs = [("vinyl", (by_id[r[8]][3] if r[8] in by_id else 0) or r[3], r) for r in phys if key(r[2]) == key(artist) and lms_qobuz.plain(r[1]) != here]
    theirs += [("digital", a[3], a) for a in albums if key(a[2]) == key(artist) and lms_qobuz.plain(a[1]) != here and not any(r[8] == a[0] for r in phys)]
    d = get_profile(artist)[0] or {}
    owned = {lms_qobuz.plain(x[2][1]) for x in theirs} | {here}
    theirs += [("new", int(g["date"][:4]), g) for g in d.get("rgs") or [] if g.get("type") == "Album" and not g.get("extra") and len(g.get("date") or "") >= 4
               and lms_qobuz.plain(g["title"]) not in owned]
    later = sorted((x for x in theirs if x[1] and year and x[1] > year), key=lambda x: (x[1], {"vinyl": 0, "digital": 1, "new": 2}[x[0]]))
    if later:
        out.append(suggestion(f"{artist}'s next record", *later[0]))
    # who came after them: the band's own people first (a member's own records are what followed the band most truly),
    # then only the closest of the artists like them (Qobuz's eight nearest), those who began later first
    members = list(dict.fromkeys(r.get("name") or "" for r in (d.get("mb") or {}).get("rels") or [] if "member" in (r.get("type") or "")))
    similar = [x["name"] for x in (d.get("qobuz") or {}).get("similar", [])][:8]
    begun = int(((d.get("mb") or {}).get("begin") or "0")[:4] or 0)

    def after(name):  # began later, as far as the house knows
        b = int((((get_profile(name)[0] or {}).get("mb") or {}).get("begin") or "0")[:4] or 0)
        return bool(begun and b and b > begun)

    def theirs_on(k, want):
        return [r for r in phys if key(r[2]) == key(k)] if want == "vinyl" else [a for a in albums if key(a[2]) == key(k)]
    picked = None
    solo = (d.get("mb") or {}).get("type") == "Person"  # a person's "members" are the bands they were in
    for group, why in ((members, lambda k: f"{artist}'s band {k}" if solo else f"{k}, of {artist}"), (sorted(similar, key=lambda k: not after(k)), lambda k: f"Came after {artist}" if after(k) else f"If you like {artist}")):
        for want in ("vinyl", "digital"):
            k = next((k for k in group if k and key(k) != key(artist) and theirs_on(k, want)), None)
            if k:
                pick = random.choice(theirs_on(k, "vinyl")) if want == "vinyl" else max(theirs_on(k, "digital"), key=lambda a: -a[5])
                year = ((by_id[pick[8]][3] if pick[8] in by_id else 0) or pick[3]) if want == "vinyl" else pick[3]  # the music's year, not a reissue's
                picked = suggestion(why(k), want, year, pick)
                break
        if picked:
            break
    if picked:
        out.append(picked)
    spin["suggest"] = out


def suggestion(why, where, year, x):
    """One suggestion, as the app, the phones and the wall show it."""
    if where == "vinyl":
        return {"why": why, "where": "On the shelf", "title": x[1].strip(), "artist": x[2], "year": year, "href": f"#/album/{x[8]}" if x[8] else f"#/record/{x[0]}", "image": x[4]}
    if where == "digital":
        return {"why": why, "where": "In the library", "title": x[1], "artist": x[2], "year": year, "href": f"#/album/{x[0]}", "image": f"/cover/{x[4]}/300.jpg" if x[4] else ""}
    return {"why": why, "where": "Not in the house yet", "title": x["title"], "artist": "", "year": year, "href": "", "image": ""}


def partial_take(have, known, new):
    """Whether a song already captured is only part of it, so a new take should replace it: shorter than 85% of the song's
    known length (else of the new take) and the new take at least ten seconds longer. Seconds; 0 for not known."""
    if not have:
        return True  # unreadable or empty: not a take
    whole = known or new
    return have < 0.85 * whole and new >= have + 10


def flac_seconds(path):
    try:
        from mutagen.flac import FLAC
        return float(FLAC(path).info.length)
    except Exception:
        return 0.0


TAKE_MARK = "capture_problem"  # in a captured song's tags: what went wrong in its take, so the next take replaces it


def dropout_in(dropout, a, b):
    """What a channel dropout (turntable.channel_dropout, by seconds of the side) did to the song from a to b, as the mark
    its file carries ("right channel dropped out"), or "" when the song is clear of it (ten seconds' overlap counts)."""
    if not dropout or min(b, dropout["until"]) - max(a, dropout["at"]) < 10:
        return ""
    return f"{dropout['ch']} channel dropped out"


def take_marked(path):
    """Whether a captured song's take is marked as spoiled (a channel dropped out in it): the next take replaces it."""
    try:
        from mutagen.flac import FLAC
        return bool(FLAC(path).get(TAKE_MARK))
    except Exception:
        return False


RECAPTURE = {}  # the records with a spoiled take, looked up a few minutes apart: {"at", "records"}


def recapture_list():
    """Records whose capture needs another play, each with why: a song spoiled (a channel dropped out: its mark says
    which), cut short (under 85% of its length on Discogs, as partial_take judges), or not captured (on a side that was,
    or a whole side). Looked up a few minutes apart; a record leaves once the next play puts it right."""
    if time.time() - RECAPTURE.get("at", 0) < 300:
        return RECAPTURE["records"]
    from mutagen.flac import FLAC
    root, out = capture_dir(), []
    recs = {}  # (artist, title) → every record of that name (two pressings of one record: the one the files fit is chosen below)
    for r in (kv_get("discogs", {}) or {}).get("records", []):
        recs.setdefault((key(r[2]), lms_qobuz.plain(r[1].strip())), []).append(r)
    secs = lambda d: (lambda m: int(m[1]) * 60 + int(m[2]) if m else 0)(re.match(r"^(\d+):(\d\d)$", d or ""))
    for d, _, files in os.walk(root) if os.path.isdir(root) else []:
        songs, heard = {}, set()  # its position → (spoiled why, seconds); the titles captured
        artist = album = ""
        for name in files:
            m = re.match(r"^([A-Z]{1,2}\d*) ", name)
            if not name.endswith(".flac") or not m:
                continue
            try:
                f = FLAC(os.path.join(d, name))
            except Exception:
                continue
            artist, album = artist or (f.get("albumartist") or f.get("artist") or [""])[0], album or (f.get("album") or [""])[0]
            why, got = (f.get(TAKE_MARK) or [""])[0], float(f.info.length)
            if m.group(1) not in songs or (songs[m.group(1)][0] and not why):  # a clean take beats a spoiled one
                songs[m.group(1)] = (why, got)
            heard.add(track_word(re.sub(r" \(take \d+\)$", "", name[len(m.group(0)):-5])))
        if not songs:
            continue
        cands = [(c, [t for t in (kv_get(f"dr:{c[0]}") or discogs_release(c[0]) or {}).get("tracks") or [] if t.get("type") == "track" and re.match(r"^[A-Z]{1,2}\d*$", t.get("pos") or "")])
                 for c in recs.get((key(artist), lms_qobuz.plain(album.strip())), [])]
        r, tracks = next(((c, t) for c, t in cands if t and all(p in {x["pos"] for x in t} for p in songs)), cands[0] if cands else (None, []))
        side = lambda pos: re.match(r"^[A-Z]+", pos).group(0)
        if any(p not in {t["pos"] for t in tracks} for p in songs):
            tracks = []  # the files' sides aren't this release's (another pressing's tracklist): only what's marked can be said
        tracks = [t for t in tracks if t["pos"] in songs or track_word(t.get("title") or "") not in heard]  # a song on two sides, captured once, is captured
        once = set()
        tracks = [t for t in tracks if t["pos"] in songs or not (track_word(t.get("title") or "") in once or once.add(track_word(t.get("title") or "")))]  # nor asked for twice
        spoiled, short, missed, unsides = {}, [], [], []
        for pos, (why, got) in songs.items():
            if why:
                spoiled.setdefault(why, []).append(pos)
        lens = (kv_get(f"tl:{r[0]}") or (kv_get(f"tl:{r[0]}:part") or {}).get("out") or {}) if r else {}  # tt_lengths's: Discogs, the house's copy, MusicBrainz
        for t in tracks:
            pos, want = t["pos"], lens.get(t["pos"]) or secs(t.get("dur"))
            if pos in songs:
                if not songs[pos][0] and want and partial_take(songs[pos][1], want, want + 10):
                    short.append(pos)
            elif any(side(p) == side(pos) for p in songs):
                missed.append(pos)
            elif side(pos) not in unsides:
                unsides.append(side(pos))
        reasons = []
        for why, ps in spoiled.items():
            reasons.append({"kind": "spoiled", "why": why, "songs": sorted(ps), "sides": sorted({side(p) for p in ps})})
        name = {t["pos"]: (t.get("title") or "").strip() for t in tracks}
        if short:
            reasons.append({"kind": "short", "songs": sorted(short), "names": [name[p] for p in sorted(short)], "sides": sorted({side(p) for p in short})})
        if missed:
            reasons.append({"kind": "missed", "songs": sorted(missed), "names": [name[p] for p in sorted(missed)], "sides": sorted({side(p) for p in missed})})
        if unsides:
            reasons.append({"kind": "side", "sides": unsides})
        if reasons:
            out.append({"artist": artist, "album": album, "id": r[0] if r else 0, "reasons": reasons})
    RECAPTURE.update(at=time.time(), records=out)
    return out


def takes_dir():
    """Where a repeat play's takes wait to be chosen: beside the removed files (outside the library: Lyrion doesn't
    scan it), /share/music-takes for /share/music-removed."""
    r = REMOVED_DIR.rstrip("/")
    return os.path.join(os.path.dirname(r), os.path.basename(r).replace("-removed", "") + "-takes")


def takes_review():
    """The sides with takes to choose between: each record side, the library's take (its songs, when it was captured,
    on what) and each held play's (with the signal check's figures for it)."""
    held = [t for t in kv_get("tt_takes", []) or [] if os.path.exists(t["path"])]
    sides = {}
    for t in held:
        sides.setdefault((t["rec"], t["side"]), []).append(t)
    rows = {h.get("at"): h for h in kv_get("tt_signal", []) or []}
    out = []
    from mutagen.flac import FLAC
    for (rec, side), takes in sides.items():
        t0 = takes[0]
        folder = os.path.join(capture_dir(), re.sub(r'[\\/:*?"<>|\t\r\n]+', "-", f"{t0['artist']} - {t0['album']}".strip()).strip(" .")[:120])
        lib = []
        for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
            m = re.match(r"^([A-Z]{1,2}\d*) ", name)
            if name.endswith(".flac") and m and side_of(m.group(1)) == side:
                try:
                    f = FLAC(os.path.join(folder, name))
                    lib.append({"pos": m.group(1), "title": (f.get("title") or [name])[0], "secs": round(f.info.length),
                                "day": (re.search(r"\d{4}-\d\d-\d\d", " ".join(f.get("comment") or [])) or [time.strftime("%Y-%m-%d", time.localtime(os.path.getmtime(os.path.join(folder, name))))])[0], "setup": (f.get("turntable_setup") or [""])[0]})
                except Exception:
                    continue
        plays = {}
        for t in takes:
            p = plays.setdefault(t.get("at") or t["day"], {"key": str(t.get("at") or t["day"]), "day": t["day"], "setup": t.get("setup", ""), "songs": [], "signal": rows.get(t.get("at"))})
            p["songs"].append({"pos": t["pos"], "title": t["title"], "secs": round(flac_seconds(t["path"]))})
        out.append({"rec": rec, "artist": t0["artist"], "album": t0["album"], "side": side,
                    "library": {"key": "library", "day": max((x["day"] for x in lib), default=""), "setup": next((x["setup"] for x in lib if x["setup"]), ""), "songs": lib},
                    "plays": sorted(plays.values(), key=lambda p: p["key"])})
    return out


def takes_choose(req):
    """The take to keep for a record side: the library's (the held ones set aside), or a held play's (its songs into the
    library in place of the library's, which are set aside, as are other held plays). Nothing is deleted."""
    rec, side, keep = int(req.get("rec") or 0), str(req.get("side") or ""), str(req.get("keep") or "")
    allt = kv_get("tt_takes", []) or []
    mine = [t for t in allt if t["rec"] == rec and t["side"] == side]
    if not mine or not keep:
        return {"error": "nothing to choose"}
    aside = os.path.join(REMOVED_DIR, "turntable other takes")
    lib = os.path.join(capture_dir(), os.path.basename(os.path.dirname(mine[0]["path"])))
    for d in (lib, os.path.dirname(mine[0]["path"]), REMOVED_DIR):  # all or nothing: never half a swap
        probe = d if os.path.isdir(d) else os.path.dirname(d)
        if os.path.isdir(probe) and not os.access(probe, os.W_OK):
            return {"error": f"can't write to {probe}"}
        for name in os.listdir(d) if os.path.isdir(d) and d == lib else []:
            if name.endswith(".flac") and not os.access(os.path.join(d, name), os.R_OK):
                return {"error": f"can't read {name}"}
    moved = 0
    for t in mine:
        if not os.path.exists(t["path"]):
            continue
        if keep != "library" and str(t.get("at") or t["day"]) == keep:
            folder = os.path.join(capture_dir(), os.path.basename(os.path.dirname(t["path"])))
            os.makedirs(folder, exist_ok=True)
            for name in os.listdir(folder):
                if name.startswith(t["pos"] + " ") and name.endswith(".flac"):
                    dest = os.path.join(aside, os.path.basename(folder))
                    os.makedirs(dest, exist_ok=True)
                    shutil.move(os.path.join(folder, name), os.path.join(dest, name.replace(".flac", time.strftime(" (until %Y-%m-%d).flac"))))
            shutil.move(t["path"], os.path.join(folder, re.sub(r" \(take [^)]*\)\.flac$", ".flac", os.path.basename(t["path"]))))
            moved += 1
        else:
            dest = os.path.join(aside, os.path.basename(os.path.dirname(t["path"])))
            os.makedirs(dest, exist_ok=True)
            shutil.move(t["path"], os.path.join(dest, os.path.basename(t["path"])))
    kv_set("tt_takes", [t for t in allt if not (t["rec"] == rec and t["side"] == side)])
    if moved:
        folder = os.path.join(capture_dir(), os.path.basename(os.path.dirname(mine[0]["path"])))
        try:
            tag_replaygain(folder)
        except Exception as e:
            note_error(f"turntable ReplayGain: {type(e).__name__}: {e}"[:200])
        try:
            rpc("", "rescan")
        except Exception:
            pass
    return {"ok": True, "into_library": moved}


def set_aside(path):
    """A file moved out of the library into music-removed (never deleted), beside where it was: a capture replaced."""
    rel = os.path.relpath(path, capture_dir())
    dest = os.path.join(REMOVED_DIR, "turntable partial takes", rel)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    shutil.move(path, dest)


def side_of(pos):
    return re.sub(r"\d.*", "", pos or "")


def fill_unnamed(songs, s0, s1, gaps, tracks, lengths):
    """Songs the naming missed, given their place on the side from the tracklist: after each named song, the songs the
    tracklist puts between it and the next one named (or the side's end) share what's left. A cut goes at a song's known
    length, moved to a quiet moment within 12 s when there is one; with no lengths, at the clearest quiet moments (the
    longest). Without this a missed last song was cut off at its neighbour's length and lost (Rex, Farther Along), or,
    with no lengths, ran into its neighbour (Shift, Current). songs: [(start, mark)] sorted, each mark with "pos";
    tracks: [(pos, title)] in order; lengths: {pos: seconds}; gaps: [(quiet began, quiet ended)]. Returns the songs."""
    order = [p for p, _ in tracks]
    title = dict(tracks)
    named = {(m or {}).get("pos") for _, m in songs}
    out = []
    for n, (start, m) in enumerate(songs):
        out.append((start, m))
        pos = (m or {}).get("pos")
        if not pos or pos not in order:
            continue
        end = songs[n + 1][0] if n + 1 < len(songs) else s1
        nxt = (songs[n + 1][1] or {}).get("pos") if n + 1 < len(songs) else None
        missing = []
        for p in order[order.index(pos) + 1:]:
            if side_of(p) != side_of(pos) or p == nxt or p in named:
                break
            missing.append(p)
        if not missing or (nxt and nxt not in order[order.index(pos) + 1:]):
            continue  # nothing missed, or the next one named isn't after this one on the tracklist (another side, a repeat)
        run = [pos] + missing
        cuts = []
        if all(lengths.get(p) for p in run[:-1]):
            t = start
            for p in run[:-1]:
                t += lengths[p]
                near = [g[1] for g in gaps if abs(g[1] - t) < 12 and start + 10 < g[1] < end - 10]
                t = min(near, key=lambda g: abs(g - t)) if near else t
                cuts.append(t)
        else:
            quiet = sorted((g for g in gaps if start + 30 < g[1] < end - 20), key=lambda g: g[1] - g[0], reverse=True)[:len(missing)]
            cuts = sorted(g[1] for g in quiet)
        for p, t in zip(missing, cuts):
            if end - t < 10 or (out and t - out[-1][0] < 10):
                break  # no room left for it: the side ended (or the arm lifted) before it
            out.append((t - 0.3, dict(m, title=title.get(p) or p, pos=p)))
    return out


def side_plan(s0, s1, gaps, marks):
    """Where a side's songs begin and end: [(start, end, mark or None, known length)], by the stream's clock, from the
    namings (marks) and the quiet moments (gaps). Only plans: tt_side cuts and files by it, and a kept side
    (keep_side) can be planned again to try a change."""
    here = Counter(m["rec"][0] for m in marks if m.get("rec") and m["start"] >= s0 - 30).most_common(1)
    if here:  # namings from another record (the one before, still in the look-back) aren't this side's: Rex's songs once
        marks = [m for m in marks if not m.get("rec") or m["rec"][0] == here[0][0]]  # split Tortoise's Djed with Rex's tracklist
    by = {}
    for m in marks:
        by.setdefault(lms_qobuz.plain(m["title"]), []).append(m)
    songs = []
    for ms in by.values():
        starts = sorted(m["start"] for m in ms)
        start = starts[len(starts) // 2]
        near = [g[1] for g in gaps if abs(g[1] - start) < 4]  # a quiet moment just before: the song starts as it ends
        start = min(near, key=lambda g: abs(g - start)) - 0.3 if near else start - 0.5
        songs.append((max(s0, start), ms[-1]))
    songs.sort(key=lambda x: x[0])
    first = songs[0][1] if songs else None
    if first and first.get("rec") and first.get("pos") and songs[0][0] - s0 > 8:
        try:  # a short song before the first one named (too short for Shazam): the tracklist says what it is
            prev = tt_song_before(first["rec"], first["pos"])
        except Exception:
            prev = None
        if prev and abs(songs[0][0] - s0 - prev[2]) < max(8, prev[2] * 0.25):
            songs.insert(0, (s0, dict(first, title=prev[1], pos=prev[0])))
    named = next((m for _, m in songs if m and m.get("rec") and m.get("pos")), None)
    if named:  # songs the naming missed, from the record's tracklist
        try:
            tracks = [(t["pos"], (t.get("title") or "").strip()) for t in discogs_release(named["rec"][0]).get("tracks") or [] if t["type"] == "track" and t.get("pos")]
            lens = tt_lengths(next((r for r in physical_now()[1] if r[0] == named["rec"][0]), None) or list(named["rec"])) or {}
            songs = fill_unnamed(songs, s0, s1, gaps, tracks, lens)
        except Exception as e:
            note_error(f"turntable missed songs: {type(e).__name__}: {e}"[:200])
    if songs and songs[0][0] - s0 > 30:  # a stretch nothing named, long enough to be a song
        songs.insert(0, (s0, None))
    out, lengths = [], {}
    for n, (start, m) in enumerate(songs):
        end = songs[n + 1][0] if n + 1 < len(songs) else s1
        rec0 = (m or {}).get("rec")
        if rec0 and m.get("pos"):  # never past the song's own length: a locked run-out groove plays on until the arm lifts
            if rec0[0] not in lengths:
                try:
                    lengths[rec0[0]] = tt_lengths(next((r for r in physical_now()[1] if r[0] == rec0[0]), None) or [rec0[0], rec0[1], rec0[2]])
                except Exception:
                    lengths[rec0[0]] = {}
        known = lengths.get(rec0[0], {}).get(m["pos"]) if rec0 and m.get("pos") else 0
        if known:
            end = min(end, start + known + 6)
        if end - start < (min(20, max(5, known - 4)) if known else 20):  # a fragment; a song known to be short is kept
            continue
        out.append((start, end, m, known))
    return out


def tt_side(path, s0, s1, gaps):
    """A side the Ear wrote whole (by the stream's clock, s0 to s1, with its quiet moments), cut into its songs: each
    song from where the naming says it began (the median of its matches, moved to the end of a quiet moment within a
    few seconds when there is one) to where the next began. Each is tagged and filed in its record's folder (CAPTURE_DIR,
    Artist - Record, "A2 Title.flac"). Sound before the first named song (the needle set down, a song nothing could
    name) is kept only when it's long enough to be one, as "Unnamed". The plan is side_plan's; the whole side is kept a
    while after (keep_side) so a change to the plan can be tried on it."""
    import shutil
    import subprocess
    try:
        if s1 - s0 < 20:
            return
        marks = [m for m in TT.get("marks", []) if s0 - 900 < m["start"] < s1 - 5]
        dropout, sig = None, {}
        try:
            sig = tt_signal(path, [m for m in marks if m["start"] > s0 - 30]) or {}
            dropout = sig.get("dropout")
        except Exception as e:
            note_error(f"turntable signal: {type(e).__name__}: {e}"[:200])
        cuts = side_plan(s0, s1, gaps, marks)
        safe = lambda t: re.sub(r'[\\/:*?"<>|\t\r\n]+', "-", t.strip()).strip(" .")[:120] or "-"
        try:
            gain = tt_side_gain(path) if settings["features"].get("capture_level", True) else 0.0
        except Exception as e:
            gain = 0.0
            note_error(f"turntable level: {type(e).__name__}: {e}"[:200])
        folders = set()
        songs = [(c[0], c[2]) for c in cuts]
        for n, (start, end, m, known) in enumerate(cuts):
            rec = (m or {}).get("rec") or (songs[-1][1] or {}).get("rec")
            artist = rec[2] if rec else (m or {}).get("artist") or "Unknown"
            album = rec[1] if rec else (m or {}).get("album") or time.strftime("Heard %Y-%m-%d")
            title = m["title"].strip() if m else time.strftime("Unnamed %H.%M")  # Discogs's titles can end in a tab
            pos = (m or {}).get("pos") or ""
            folder = os.path.join(capture_dir(), safe(f"{artist} - {album}"))
            have = [f for f in os.listdir(folder) if f.endswith(".flac")] if os.path.isdir(folder) else []
            hold = False
            if rec and pos:  # this record's song captured already: the library keeps one take, a whole one
                mine = [f for f in have if f.startswith(pos + " ")]
                if mine and not partial_take(flac_seconds(os.path.join(folder, mine[0])), known, end - start) and not take_marked(os.path.join(folder, mine[0])):
                    if not (settings["features"].get("keep_repeats", True) and TT.get("keep_off") != rec[0]):
                        continue  # a repeat play, not kept (Settings, or Now Playing's Don't keep this play)
                    hold = True  # a repeat play: kept beside the library's, until the house chooses (takes_review)
                else:
                    for f in mine:  # only a part of it (a restart cut it short): this longer take in its place, the part kept aside
                        set_aside(os.path.join(folder, f))
            elif rec and have:
                continue
            if hold:
                folder = os.path.join(takes_dir(), safe(f"{artist} - {album}"))
            os.makedirs(folder, exist_ok=True)
            dest = os.path.join(folder, safe(f"{pos + ' ' if pos else ''}{title}") + (time.strftime(" (take %Y-%m-%d %H.%M)") if hold else "") + ".flac")
            k = 2
            while os.path.exists(dest):  # the side played again: the next take beside the first
                dest = os.path.join(folder, safe(f"{pos + ' ' if pos else ''}{title} (take {k})") + ".flac")
                k += 1
            tmp = dest + ".part"
            subprocess.run(["ffmpeg", "-v", "quiet", "-y", "-ss", f"{start - s0:.3f}", "-to", f"{end - s0:.3f}", "-i", path] + (["-af", f"volume={gain:.2f}dB"] if gain > 0.5 else [])
                           + ["-c:a", "flac", "-sample_fmt", "s16", "-f", "flac", tmp], timeout=600)
            try:
                from mutagen.flac import FLAC
                f = FLAC(tmp)
                f.update(dict(capture_tags(), title=title, artist=(m or {}).get("artist") or artist, albumartist=artist, album=album))
                if pos:  # "B3": side B as the second disc, the third song on it (Lyrion keeps only numbers); the position kept as it is
                    try:
                        sides = record_sides(rec[0]) if rec else 0
                    except Exception:
                        sides = 0
                    f.update(vinyl_numbers(pos, sides))
                if rec:
                    f.update(record_tags(rec[0]))
                setup_now = (kv_get("tt_setup", {}) or {}).get("text", "")
                if setup_now:
                    f["turntable_setup"] = setup_now  # the cartridge and the rest, in the file: it travels with the take
                hit = dropout_in(dropout, start - s0, end - s0)
                if hit:
                    f[TAKE_MARK] = hit
                f.save()
            except Exception as e:
                note_error(f"turntable tags: {e}")
            shutil.move(tmp, dest)  # whole, and only then where Lyrion looks
            if hold:  # a take to choose: noted, and nothing more (not the library's folder, not rescanned)
                kv_set("tt_takes", (kv_get("tt_takes", []) or []) + [{"rec": rec[0], "artist": artist, "album": album, "side": side_of(pos), "pos": pos,
                                                                       "title": title, "path": dest, "at": (sig or {}).get("at"), "day": time.strftime("%Y-%m-%d"),
                                                                       "setup": (kv_get("tt_setup", {}) or {}).get("text", "")}])
                continue
            folders.add(folder)
            if rec:
                record_cover(rec[0], folder)
            TT["captured"] = True
        for folder in folders:  # the record's songs, its loudness worked out again with the new ones in it
            try:
                tag_replaygain(folder)
            except Exception as e:
                note_error(f"turntable ReplayGain: {type(e).__name__}: {e}"[:200])
    except Exception as e:
        note_error(f"turntable side: {type(e).__name__}: {e}"[:200])
    finally:
        try:
            keep_side(path, s0, s1, gaps, marks if "marks" in locals() else [], (sig if "sig" in locals() else {}).get("at"))
        except Exception as e:
            note_error(f"turntable keep side: {type(e).__name__}: {e}"[:200])
        if os.path.exists(path):
            os.remove(path)  # the side's own working copy: its songs are filed
    if TT.pop("captured", False):
        try:
            rpc("", "rescan")  # the side's songs into the library now, not when the spin ends (a restart before then would lose it)
        except Exception:
            pass


SIDES_GB = 10  # whole sides' recordings kept up to this much (about 130 sides), the oldest let go first; their plans and Squatchwave stay


def keep_side(path, s0, s1, gaps, marks, signal_at=None):
    """The whole side, as the Ear wrote it, kept beside the data with what cut it (its clock, quiet moments and the
    namings), the newest SIDES_KEPT only: a fix to tt_side can then be re-run on real sides."""
    import subprocess
    if not os.path.exists(path) or s1 - s0 < 60:
        return
    d = os.path.join(DATA, "turntable", "sides")
    os.makedirs(d, exist_ok=True)
    name = time.strftime("%Y-%m-%d %H.%M.%S")
    subprocess.run(["ffmpeg", "-v", "quiet", "-y", "-i", path, "-c:a", "flac", "-compression_level", "5", os.path.join(d, name + ".flac")], timeout=900)
    with open(os.path.join(d, name + ".json"), "w") as f:
        json.dump({"s0": s0, "s1": s1, "gaps": gaps, "signal_at": signal_at, "marks": [{k: v for k, v in m.items() if k in ("start", "title", "pos", "rec", "artist", "album")} for m in marks]}, f)
    if signal_at:  # the signal check's row for this side knows its recording (Squatchwave draws it)
        hist = kv_get("tt_signal", []) or []
        for h in hist:
            if h.get("at") == signal_at:
                h["kept"] = name
        kv_set("tt_signal", hist)
    flacs = sorted(n for n in os.listdir(d) if n.endswith(".flac"))
    size = sum(os.path.getsize(os.path.join(d, n)) for n in flacs)
    for old in flacs[:-1]:  # the oldest recordings go past SIDES_GB (never the one just kept); the small files stay
        if size <= SIDES_GB * (1 << 30):
            break
        size -= os.path.getsize(os.path.join(d, old))
        try:
            os.remove(os.path.join(d, old))
        except OSError:
            pass
    if signal_at:  # Squatchwave worked out now, while the recording is here: it stays after the recording goes
        threading.Thread(target=lambda: squatchwave(signal_at), name="squatchwave", daemon=True).start()


def tt_side_gain(path):
    """How much a captured side is raised, in dB: its loudest music (the level only one sample in 20,000 passes, so a
    click or two doesn't decide it) brought to -1 dBFS, at most +18 dB. The interface records a record-out's line level
    low (squatch-ear's peaked near -10 dBFS, about 15 dB under the same master on Qobuz), and has no gain of its own.
    One gain for the whole side: the record's own ups and downs are kept."""
    import numpy as np
    p = subprocess.Popen(["ffmpeg", "-v", "quiet", "-i", path, "-f", "s16le", "-ac", "2", "-"], stdout=subprocess.PIPE)
    counts = np.zeros(32769, dtype=np.int64)
    while True:
        buf = p.stdout.read(1 << 20)
        if not buf:
            break
        x = np.abs(np.frombuffer(buf[: len(buf) // 2 * 2], dtype=np.int16).astype(np.int32))
        counts += np.bincount(np.minimum(x, 32768), minlength=32769)
    p.wait()
    total = int(counts.sum())
    if not total:
        return 0.0
    level = int(np.searchsorted(np.cumsum(counts), total * (1 - 1 / 20000)))
    if level < 30:
        return 0.0  # silence: nothing to raise
    return float(max(0.0, min(18.0, 20 * math.log10(32767 * 10 ** (-1 / 20) / level))))


def loudness(path):
    """A file's loudness (EBU R128, LUFS), its sample peak (1.0 the most a file holds) and its length in seconds."""
    out = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", path, "-af", "ebur128=peak=sample", "-f", "null", "-"],
                         capture_output=True, text=True, timeout=600).stderr
    summary = out[out.rfind("Summary:"):]
    i = re.search(r"I:\s*(-?[\d.]+) LUFS", summary)
    pk = re.search(r"Sample peak:\s*Peak:\s*(-?[\d.inf]+) dBFS", summary.replace("\n", " "))
    dur = re.search(r"Duration: (\d+):(\d+):([\d.]+)", out)
    if not i:
        return None
    peak = 10 ** (float(pk.group(1)) / 20) if pk and "inf" not in pk.group(1) else 1.0
    return float(i.group(1)), min(peak, 1.0), (int(dur.group(1)) * 3600 + int(dur.group(2)) * 60 + float(dur.group(3))) if dur else 0.0


def tag_replaygain(folder):
    """ReplayGain for a captured record's songs (each its own, and the record's across them, -18 LUFS the reference),
    so a room levelling its volume plays the house's captures and the same albums streamed alike. The audio untouched."""
    from mutagen.flac import FLAC
    files = sorted(os.path.join(folder, f) for f in os.listdir(folder) if f.endswith(".flac"))
    got = {f: loudness(f) for f in files}
    got = {f: v for f, v in got.items() if v and v[0] > -70}
    if not got:
        return
    weight = sum(v[2] for v in got.values()) or len(got)
    album = 10 * math.log10(sum((v[2] or 1) * 10 ** (v[0] / 10) for v in got.values()) / weight)
    album_peak = max(v[1] for v in got.values())
    for f, (i, peak, _) in got.items():
        t = FLAC(f)
        t.update({"replaygain_track_gain": f"{-18 - i:+.2f} dB", "replaygain_track_peak": f"{peak:.6f}",
                  "replaygain_album_gain": f"{-18 - album:+.2f} dB", "replaygain_album_peak": f"{album_peak:.6f}"})
        t.save()


CAPTURE_NOTE = "Captured from vinyl by Soundsquatch"  # every capture's comment begins so: any Soundsquatch, on any server, knows it


def capture_tags(day=None):
    """What marks a song as the turntable's own recording, in the file itself so it travels with it: the comment (the one
    field Lyrion and Music Assistant both pass on, so any Soundsquatch reading either knows a capture wherever it was
    made), and the standard medium and encoder tags other software reads (Picard, Roon, Plex)."""
    return {"comment": f"{CAPTURE_NOTE}, {day or time.strftime('%Y-%m-%d')}", "media": "Vinyl", "encodedby": "Soundsquatch"}


def is_capture(comment):
    """A song's comment says it's a capture: the mark above, or the one captures carried before it ("From the
    turntable, 2026-11-21")."""
    c = " ".join(comment) if isinstance(comment, list) else str(comment or "")
    return bool(re.search(r"captured from vinyl by soundsquatch|^from the turntable, \d{4}-\d\d-\d\d", c.strip(), re.I))


def mark_captures():
    """Once: the captures made before the mark get it, their day kept (the old comment's, else the file's)."""
    if kv_get("captures-marked"):
        return
    from mutagen.flac import FLAC
    root, done = capture_dir(), 0
    for d, _, files in os.walk(root) if os.path.isdir(root) else []:
        for name in files:
            if not name.endswith(".flac"):
                continue
            path = os.path.join(d, name)
            try:
                f = FLAC(path)
                old = " ".join(f.get("comment") or [])
                if old.startswith(CAPTURE_NOTE) and f.get("media") and f.get("encodedby"):
                    continue
                m = re.search(r"\d{4}-\d\d-\d\d", old)
                f.update(capture_tags(m.group(0) if m else time.strftime("%Y-%m-%d", time.localtime(os.path.getmtime(path)))))
                f.save()
                done += 1
            except Exception as e:
                note_error(f"marking captures: {name}: {type(e).__name__}: {e}"[:200])
    kv_set("captures-marked", {"at": time.time(), "songs": done})
    if done:
        try:
            rpc("", "rescan")  # Lyrion reads the new comments
        except Exception:
            pass


def replaygain_captures():
    """Once: the captures made before ReplayGain was written for them get it (their audio as it was captured)."""
    if kv_get("captures-replaygain"):
        return
    root = capture_dir()
    done = 0
    for d in sorted(os.listdir(root)) if os.path.isdir(root) else []:
        folder = os.path.join(root, d)
        if os.path.isdir(folder) and not d.startswith("."):
            try:
                tag_replaygain(folder)
                done += 1
            except Exception as e:
                note_error(f"captures ReplayGain: {d}: {type(e).__name__}: {e}"[:200])
    kv_set("captures-replaygain", {"at": time.time(), "records": done})
    if done:
        try:
            rpc("", "rescan")  # Lyrion reads the new tags
        except Exception:
            pass


def tt_signal(path, marks):
    """A side's signal judged (turntable.analyse_side, with the turntable's speed from the songs matched on it) and kept
    (the newest 300 sides); then the chain judged across the sides, and anything worth looking into raised once."""
    got = turntable.analyse_side(path)
    speeds = [m["speed"] for m in marks if m.get("speed")]
    got["speed"] = round(float(sorted(speeds)[len(speeds) // 2]), 4) if speeds else None
    rec = next((m["rec"] for m in marks if m.get("rec")), None)
    side = next((m.get("side") for m in marks if m.get("side")), "")
    got.update(at=int(time.time()), id=rec[0] if rec else 0, title=rec[1] if rec else "", artist=rec[2] if rec else "", side=side,
               setup=(kv_get("tt_setup", {}) or {}).get("text", ""))
    hist = (kv_get("tt_signal", []) or []) + [got]
    kv_set("tt_signal", hist[-300:])
    for a in tt_judge(hist, got):
        alerts = kv_get("tt_alerts", []) or []
        if any(x["key"] == a["key"] and time.time() - x["at"] < 14 * 86400 for x in alerts):
            continue  # said once a fortnight at most
        a.update(at=int(time.time()), id=f"{a['key']}-{int(time.time())}")
        kv_set("tt_alerts", (alerts + [a])[-50:])
    return got


def turntable_keep(req):
    """Now Playing's Keep this play: off, the record playing's repeat takes aren't kept (until another record)."""
    spin = TT.get("spin") or TT.get("done") or {}
    rec = spin.get("record") if isinstance(spin, dict) else None
    rid = rec[0] if rec else 0
    if not rid:
        return {"error": "no record playing"}
    TT["keep_off"] = None if req.get("on") else rid
    return {"ok": True, "keep": bool(req.get("on"))}


def turntable_setup(req):
    """The turntable setup (cartridge, headshell, tracking force: free text), written when it changes; every side after
    carries it. The old ones are kept, with when each began."""
    text = str(req.get("text") or "").strip()[:200]
    old = str(req.get("rename") or "").strip()
    if old:  # a setup edited (its tracking force added, say): the new words everywhere it was, sides played on it too
        if not text:
            return {"error": "a setup needs words"}
        cur = kv_get("tt_setup", {}) or {}
        if cur.get("text") == old:
            kv_set("tt_setup", dict(cur, text=text))
        kv_set("tt_setups", [dict(x, text=text) if x.get("text") == old else x for x in kv_get("tt_setups", []) or []])
        hist = kv_get("tt_signal", []) or []
        for h in hist:
            if h.get("setup") == old:
                h["setup"] = text
        kv_set("tt_signal", hist)
        return {"ok": True, "setup": kv_get("tt_setup", {}) or {}, "setups": tt_setup_names()}
    cur = kv_get("tt_setup", {}) or {}
    if text != cur.get("text", ""):
        kv_set("tt_setup", {"text": text, "since": int(time.time())})
        kv_set("tt_setups", ((kv_get("tt_setups", []) or []) + [{"text": text, "since": int(time.time())}])[-50:])
    return {"ok": True, "setup": kv_get("tt_setup", {}) or {}, "setups": tt_setup_names()}


def tt_setup_names():
    """Every setup written so far, the newest first (the current one, the earlier ones, any a side was given by hand)."""
    names = [x.get("text", "") for x in reversed(kv_get("tt_setups", []) or [])] + [h.get("setup") or "" for h in reversed(kv_get("tt_signal", []) or [])]
    return [n for i, n in enumerate(names) if n and n not in names[:i]]


def turntable_side_note(req):
    """A captured side's notes (listening notes; its setup, when it differs from what was written then); or sides off
    the signal check (remove, with at or ats: several at once)."""
    hist = kv_get("tt_signal", []) or []
    if req.get("remove") and req.get("ats"):
        gone = {int(x) for x in req["ats"] if str(x).isdigit()}
        kv_set("tt_signal", [x for x in hist if x.get("at") not in gone])
        return {"ok": True, "n": len(gone)}
    at = int(req.get("at") or 0)
    h = next((x for x in hist if x.get("at") == at), None)
    if not h:
        return {"error": "no such side"}
    if req.get("remove"):  # off the signal check; its recording and Squatchwave stay (Chad, 2026-12-23), let go only by SIDES_GB
        kv_set("tt_signal", [x for x in hist if x.get("at") != at])
        return {"ok": True}
    if "notes" in req:
        h["notes"] = str(req.get("notes") or "").strip()[:4000]
    if "setup" in req:
        h["setup"] = str(req.get("setup") or "").strip()[:200]
    kv_set("tt_signal", hist)
    return {"ok": True}


WAVE_LOCK = threading.Lock()


def side_kept_name(h):
    """A signal check row's kept recording (its name in turntable/sides): the one it was told, else (a side kept before
    rows knew theirs) the recording written within minutes after it."""
    if h.get("kept"):
        return h["kept"]
    d = os.path.join(DATA, "turntable", "sides")
    for n in sorted(x[:-5] for x in os.listdir(d) if x.endswith(".json") and not x.endswith(".wave.json")) if os.path.isdir(d) else []:
        try:
            when = time.mktime(time.strptime(n, "%Y-%m-%d %H.%M.%S"))
        except ValueError:
            continue
        if 0 <= when - h.get("at", 0) < 900:
            return n
    return None


def squatchwave(at):
    """Squatchwave for a side of the signal check: its kept recording drawn (turntable.side_wave), set against the
    house's digital copy of one of its songs when there is one (a file in the library). Worked out once, kept beside
    the recording."""
    hist = kv_get("tt_signal", []) or []
    h = next((x for x in hist if x.get("at") == at), None)
    if not h:
        return {"error": "no such side"}
    base = {k: h.get(k) for k in ("at", "id", "title", "artist", "side", "setup", "notes", "dropout", "balance", "noise", "hum", "clicks", "speed", "peak")}
    base["clicks_rate"] = h.get("clicks")  # the signal check's own count, a minute (Squatchwave's ticks are only drawn)
    d = os.path.join(DATA, "turntable", "sides")
    name = side_kept_name(h)
    cache = os.path.join(d, (name or "-") + ".wave.json")
    if name and os.path.exists(cache):  # worked out once (when the side was kept): stays after the recording goes
        with open(cache) as f:
            got = json.load(f)
        if got.get("version", 1) >= turntable.WAVE_VERSION or not os.path.exists(os.path.join(d, name + ".flac")):
            return dict(base, kept=True, **got)
        os.remove(cache)  # older than what Squatchwave works out now, and the recording is still here: again
    if not name or not os.path.exists(os.path.join(d, name + ".flac")):
        return dict(base, kept=False)
    with WAVE_LOCK:
        if os.path.exists(cache):  # worked out by another request while this one waited
            with open(cache) as f:
                return dict(base, kept=True, **json.load(f))
        with open(os.path.join(d, name + ".json")) as f:
            side = json.load(f)
        s0 = side["s0"]
        songs, seen = [], set()
        for m in sorted(side.get("marks") or [], key=lambda m: m["start"]):
            t = (m.get("title") or "").strip()
            if m["start"] >= s0 - 30 and t and t not in seen and (not h.get("id") or (m.get("rec") or [0])[0] == h["id"]):
                seen.add(t)
                songs.append([round(max(0.0, m["start"] - s0), 1), t])
        ref = None
        try:  # a digital copy in the library: the record's own album's file for one of its songs, a minute or longer
            row = next((r for r in physical_now()[1] if r[0] == h.get("id")), None)
            aid = row[8] if row and len(row) > 8 and isinstance(row[8], int) else 0
            files = {}
            for ver in ([aid] + [v[0] for v in (next((a for a in library["albums"] if a[0] == aid), [None] * 11)[10] or [])]) if aid else []:
                for t in rpc("", "titles", "0", "200", f"album_id:{ver}", "tags:ud").get("titles_loop") or []:
                    u = t.get("url") or ""
                    if u.startswith("file://") and float(t.get("duration") or 0) >= 90 and not re.search(r"/From vinyl/", urllib.parse.unquote(u)):
                        files.setdefault(match.title_word(match.bare(t.get("title") or "")), urllib.parse.unquote(u[7:]))
            for at_s, title in songs:
                p = files.get(match.title_word(match.bare(title)))
                if p and os.path.exists(p):
                    ref = {"path": p, "at": at_s, "title": title}
                    break
        except Exception as e:
            note_error(f"Squatchwave copy: {type(e).__name__}: {e}"[:200])
        got = turntable.side_wave(os.path.join(d, name + ".flac"), [[g[0] - s0, g[1] - s0] for g in side.get("gaps") or []], ref, h.get("dropout"))
        got["songs"] = songs
        got["version"] = turntable.WAVE_VERSION
        meas = {k: got[k] for k in ("level", "width", "tone", "match") if got.get(k) is not None}
        if meas:  # the comparison's figures on the side's own row, for the table and Compare
            hist = kv_get("tt_signal", []) or []
            for x in hist:
                if x.get("at") == at:
                    x["measures"] = meas
            kv_set("tt_signal", hist)
        if ref and got.get("ref"):
            got["ref"]["title"] = ref["title"]
            got["ref"]["file"] = os.path.basename(ref["path"])
        with open(cache, "w") as f:
            json.dump(got, f)
        return dict(base, kept=True, **got)


def tt_judge(hist, now):
    """What the sides say, in plain words with what to try. The chain (balance, hum, speed) only from a pattern across
    many sides, so one odd pressing doesn't raise it; a record's own noise against the collection's usual."""
    out = []
    d = now.get("dropout")
    if d:  # one side is enough: the songs it hit are already spoiled
        mins = lambda s: f"{round(s / 60)} minute{'s' if round(s / 60) != 1 else ''}"
        where = "from the start" if d["at"] < 30 else f"about {mins(d['at'])} in"
        long = " and stayed out to the end of the side" if d["to_end"] else f" for about {mins(d['until'] - d['at'])}" if d["until"] - d["at"] >= 90 else f" for {d['until'] - d['at']} seconds"
        what = f"{now['title']}, side {now['side']}" if now.get("title") and now.get("side") else now.get("title") or "The last side"
        out.append({"key": f"dropout-{now.get('at', 0)}", "title": f"The {d['ch']} channel dropped out",
                    "text": f"{what}: the {d['ch']} channel went silent {where}{long}. Silence like that is a broken connection, not the record. If you heard it in the room too, it's at the turntable or amplifier end: the cartridge clips, the turntable's plugs, the amplifier's input. If not, it's the cable to the capture device. The songs it hit are marked, so playing the side again replaces them."})
    recent = [h for h in hist[-10:] if not h.get("dropout")]  # a dropout is the connection: it says nothing of the cartridge
    bal = [h["balance"] for h in recent if h.get("balance") is not None]
    for sign, quieter in ((1, "right"), (-1, "left")):
        off = [b for b in bal if b * sign > 1.0]
        if len(bal) >= 8 and len(off) >= 8:
            db = round(sum(off) / len(off) * sign, 1)
            text = (f"On {len(off)} of the last {len(bal)} sides, every record: far more than a cartridge does, so it's a connection. Check the plugs and cables from the turntable to the amplifier and on to the capture device." if db > 12 else
                    f"On {len(off)} of the last {len(bal)} sides, every record, so it's the chain, not the pressings. Check the cartridge's tracking force and azimuth (its tilt) and the stylus; then swap the turntable's left and right leads at the amplifier: if the quiet side moves, it's before the swap (cartridge, tonearm wiring, leads); if it stays, it's the amplifier or the interface.")
            out.append({"key": "balance", "title": f"The {quieter} channel is {db} dB quieter", "text": text})
    if now.get("corr") is not None and now["corr"] < -0.2:
        out.append({"key": "polarity", "title": "One channel looks wired backwards",
                    "text": "The two channels are moving in opposite directions. Check the cartridge's four pin connections (one channel's + and − swapped) and the leads."})
    if now.get("clipped", 0) > 50:
        out.append({"key": "clip", "title": "The recording is overloading",
                    "text": f"{now['clipped']} samples hit full scale on {now['title'] or 'the last side'}. The amplifier's record-out is too hot for the Behringer's input: turn down the interface's input, if it has one, or lower the source level."})
    hum = [h["hum"] for h in hist[-5:] if h.get("hum") is not None]
    if len(hum) >= 4 and sum(1 for x in hum if x > 15) >= 4:
        out.append({"key": "hum", "title": "There's hum in the quiet",
                    "text": "60 Hz hum and its multiples stand well above the surface noise between songs, side after side. Check the turntable's ground wire to the amplifier's GND post, and keep the turntable's leads away from power cables."})
    sp = [h["speed"] for h in recent if h.get("speed")]
    if len(sp) >= 6:
        m = sorted(sp)[len(sp) // 2]
        if abs(m - 1) > 0.005:
            out.append({"key": "speed", "title": f"The turntable runs {abs(m - 1) * 100:.1f}% {'fast' if m > 1 else 'slow'}",
                        "text": "Measured against the house's own copies of the songs, across the last sides. Check the speed setting and pitch control, and the belt (stretched or slipping) if it has one."})
    noise = sorted(h["noise"] for h in hist if h.get("noise") is not None)
    if len(noise) >= 10 and now.get("noise") is not None and now["noise"] > noise[len(noise) // 2] + 8:
        out.append({"key": f"noise-{now['id']}", "title": f"{now['title'] or 'That side'} is noisy",
                    "text": f"Its surface noise is {round(now['noise'] - noise[len(noise) // 2])} dB above the collection's usual. The record wants a clean (and if it stays noisy once clean, it may be worn)."})
    return out


def record_tags(rid):
    """What a captured record's songs say of it beside their names: the year the music came out (its album's among the
    digital ones, else the pressing's), Discogs's genres, and the release."""
    rec = next((r for r in physical_now()[1] if r[0] == rid), None)
    out = {"discogs_release_id": str(rid)}
    if rec:
        if tt_year(rec):
            out["date"] = str(tt_year(rec))
        if (rec[9] or {}).get("g"):
            out["genre"] = rec[9]["g"]
    return out


def record_cover(rid, folder):
    """The record's cover from Discogs as folder.jpg in its folder, for Lyrion and any other player (once)."""
    path = os.path.join(folder, "folder.jpg")
    rec = next((r for r in physical_now()[1] if r[0] == rid), None)
    if os.path.exists(path) or not rec or not rec[4]:
        return
    try:
        got = picture(rec[4])
        if got:
            with open(path + ".part", "wb") as f:
                f.write(got[0])
            os.replace(path + ".part", path)
    except Exception as e:
        note_error(f"turntable cover: {e}")


def vinyl_numbers(pos, sides=0):
    """A record's position ("B3", "A", "C12", "4") as the tags Lyrion orders by: the side as the disc (A 1, B 2…), the
    song's number on it, and the position itself. With the record's number of sides as the disc total: without it, a
    capture added to a library that already has the album (same title and artist, another folder, no disc tags) is put
    in that album by Lyrion's changes-only scan, every song twice (Tortoise, 2026-12-02)."""
    m = re.match(r"^([A-Za-z]*)(\d*)", pos or "")
    side, n = m.group(1).upper(), m.group(2)
    out = {"tracknumber": n or "1", "vinyl_position": pos}
    if side:
        out["discnumber"] = str(ord(side[0]) - 64)
        if sides:
            out["disctotal"] = out["totaldiscs"] = str(max(sides, int(out["discnumber"])))
    return out


def record_sides(rid):
    """How many sides a record's tracklist has (A and B: 2), or 0 when its positions name none."""
    sides = set()
    for t in discogs_release(rid).get("tracks") or []:
        m = re.match(r"^([A-Za-z])", t.get("pos") or "")
        if m and t.get("type", "track") == "track":
            sides.add(m.group(1).upper())
    return len(sides)


def capture_dir():
    read_music_dirs()
    return CAPTURE_DIR or os.path.join(MUSIC_DIRS[0], "From vinyl")


def tt_index_loop():
    """The house's own files for the records on the shelf, fingerprinted (new ones each night)."""
    global TT_INDEX
    TT_INDEX = turntable.Index(os.path.join(DATA, "turntable"))
    while True:
        try:
            albums, phys = physical_now()
            want = {r[8] for r in phys if r[8]}
            if not want:  # the shelves not read yet (just started), or no collection: look again in a minute
                time.sleep(60)
                continue
            ids = set()
            for a in albums:
                if a[0] in want:
                    ids |= {a[0]} | {v[0] for v in a[10] if v[5] == "local"}
            tracks, meta = {}, {}
            for i in ids:
                for t in rpc("", "titles", "0", "300", f"album_id:{i}", "tags:uadle", timeout=20).get("titles_loop") or []:
                    f = file_path(t.get("url") or "")
                    if f and os.path.exists(f):
                        tracks[int(t["id"])] = f
                        meta[str(t["id"])] = [t.get("title") or "", t.get("artist") or "", t.get("album") or "", int(t.get("album_id") or i), float(t.get("duration") or 0)]
            kv_set("tt_meta", meta)
            TT["indexing"] = [0, len(tracks)]
            TT_INDEX.build(tracks, progress=lambda n, of: TT.__setitem__("indexing", [n, of]))
            TT.pop("indexing", None)
        except Exception as e:
            note_error(f"turntable index: {e}")
        time.sleep(86400)


def tt_save():
    """The record on the turntable now, kept, so a restart (a deploy, a crash) doesn't forget it or the house's choice."""
    try:
        kv_set("tt_spin", {"spin": TT["spin"], "song": TT["song"], "state": TT["state"], "at": time.time()})
    except Exception as e:
        note_error(f"turntable save: {e}")


def start_turntable():
    global EAR
    import glob
    for f in glob.glob(os.path.join(DATA, "turntable", "songs", ".side-*.flac")):
        try:  # a side cut off by a restart or a crash: never whole, never filed, so not kept
            os.remove(f)
        except OSError:
            pass
    kept = kv_get("tt_spin") or {}
    if kept.get("spin") and time.time() - kept.get("at", 0) < 1200:  # back as it was, if it was playing in the last twenty minutes
        TT.update(spin=kept["spin"], song=kept.get("song"), state=kept.get("state") or "playing")
    EAR = turntable.Ear(TURNTABLE_PORT, tt_clip, tt_quiet, os.path.join(DATA, "turntable", "songs"), tt_side, lambda: settings["features"].get("turntable_capture") and not tt_not_record())
    EAR.start()
    threading.Thread(target=tt_index_loop, name="turntable-index", daemon=True).start()


def turntable_state():
    """What the turntable is doing, for the app, Home Assistant's sensor and the wall: idle, playing, "side over" (a
    flip likely) or "record over" (what to play next wanted); the record, the song, the songs heard, the suggestions,
    and its plays."""
    spin, song = TT["spin"] or (TT.get("done") if TT["state"] == "record over" else None), TT["song"]
    tt_lid()
    rec = spin and spin["record"]
    un = tt_unnamed()
    plays = (kv_get("tt_plays", {}) or {}).get(str(rec[0]), {}) if rec else {}
    # a record nothing has named yet is still playing: said so, with the question of what it is (it read "idle")
    return {"state": "playing" if un and TT["state"] == "idle" else TT["state"], "listener": bool(EAR and EAR.connected), "lid": TT["lid"], "level": round(EAR.level, 1) if EAR else None,
            "setup": (kv_get("tt_setup", {}) or {}).get("text", ""),  # the turntable setup now: Now Playing shows it, to change
            "keep": settings["features"].get("keep_repeats", True) and not (rec and TT.get("keep_off") == rec[0]),  # this play's takes kept (Now Playing)
            "record": {"id": rec[0], "title": rec[1].strip(), "artist": rec[2], "year": tt_year(rec), "image": rec[4], "album_id": rec[8],
                       "href": f"#/album/{rec[8]}" if rec[8] else f"#/record/{rec[0]}", "plays": plays.get("n", 0), "last": plays.get("last", ""),
                       "new": bool(len(rec) > 9 and (rec[9] or {}).get("new")), "label": rec[6],
                       # a record found on Discogs (by Shazam, or chosen there): its other pressings to choose from, until the collection has it
                       "master": (rec[9] or {}).get("m", 0) if len(rec) > 9 and ((rec[9] or {}).get("new") or spin.get("added")) else 0} if rec else
                      ({"id": 0, "title": spin["title"], "artist": spin["artist"]} if spin else None),
            "song": dict({k: song.get(k) for k in ("title", "artist", "pos", "side", "how")}, began=tt_began(spin, song)) if song and spin else None,
            "songs": [[x["title"], x["pos"]] for x in spin["songs"]] if spin else [],
            "side": song.get("side", "") if song and spin else "", "suggest": spin["suggest"] if spin else [], "side_over_at": TT["side_over_at"],
            "unnamed": {"guess": un[1] and {"pos": un[1]["pos"], "title": un[1]["title"]}} if un else None,
            "room": settings["house"].get("turntable_room", ""), "alert": tt_active_alert()}


def tt_active_alert():
    """The newest thing the signal check raised that no one has dismissed yet, for a month at most (then it's let go)."""
    done = set(kv_get("tt_alerts_done", []) or [])
    live = [a for a in kv_get("tt_alerts", []) or [] if a.get("id") not in done and time.time() - a.get("at", 0) < 30 * 86400]
    return live[-1] if live else None


FRONT_HIDE_DAYS = 45  # long enough for a month's story (Round numbers runs all month) to have moved on


def front_hidden():
    """The front page's stories set aside (their ✕): {key: when}, the ones still within FRONT_HIDE_DAYS."""
    cut = time.time() - FRONT_HIDE_DAYS * 86400
    return {k: t for k, t in (kv_get("front_hidden", {}) or {}).items() if t > cut}


def front_hide(req):
    """A front-page story set aside: not run again for FRONT_HIDE_DAYS, on any device (Chad: Hotel California sat in
    the column for a whole month). Keyed by what it's about (an album, a record on the shelf, a person, a show), so
    the same album doesn't come back under another department's heading."""
    k = str(req.get("key") or "")[:200]
    hidden = front_hidden()
    if k:
        if req.get("undo"):
            hidden.pop(k, None)
        else:
            hidden[k] = time.time()
        kv_set("front_hidden", hidden)
    return {"ok": True, "hidden": list(hidden)}


def turntable_dismiss(req):
    """An alert seen to ("Got it"): not raised on the Vinyl page again."""
    done = kv_get("tt_alerts_done", []) or []
    if req.get("id") and req["id"] not in done:
        kv_set("tt_alerts_done", (done + [str(req["id"])[:80]])[-100:])
    return {"ok": True, "alert": tt_active_alert()}


def tt_next_in_order(spin):
    """The record's next song after the last one heard, by its tracklist: what an unnamed song most likely is."""
    tracks = [t for t in discogs_release(spin["id"]).get("tracks") or [] if t["type"] == "track"] if spin and spin["id"] else []
    if not tracks:
        return None
    last = spin["songs"][-1]["pos"] if spin["songs"] else ""
    at = next((i for i, t in enumerate(tracks) if t["pos"] == last), -1)
    return tracks[at + 1] if at + 1 < len(tracks) else None


def tt_unnamed():
    """The stretch of sound playing now when nothing has named it for 25 s: (run, the likely song by the tracklist)."""
    if not EAR or EAR.run_start is None or EAR.run in TT["runs"] or EAR.clock - EAR.run_start < 25 or tt_not_record():
        return None
    if TT["spin"] and TT["spin"].get("timeline") and TT["spin"]["songs"]:
        return None  # the record is known and followed by the clock; a quiet bar on it isn't a new question
    return EAR.run, tt_next_in_order(TT["spin"])


def turntable_name(req):
    """The house naming what the turntable plays when nothing else could: the record (from the collection) and, if
    given, the song by its position; else the next in its tracklist."""
    albums, phys = physical_now()
    rec = next((r for r in phys if r[0] == int(req.get("record") or 0)), None)
    if not rec and TT["spin"] and TT["spin"]["id"] == int(req.get("record") or 0):
        rec = TT["spin"]["record"]  # a record found on Discogs, not yet in the collection
    if not rec and int(req.get("record") or 0):
        rec = discogs_record(int(req["record"]))  # one chosen from Discogs: it joins the collection once it has played
    if not rec:
        return {"error": "no such record"}
    run = EAR.run if EAR else 0
    with tt_lock:
        if TT["spin"] and TT["spin"]["id"] != rec[0]:
            tt_end_spin()
        if not TT["spin"]:
            TT["spin"] = {"id": rec[0], "record": rec, "start": time.time(), "songs": [], "counted": False, "suggest": [], "artist": rec[2], "title": rec[1].strip()}
            threading.Thread(target=tt_suggest, args=(TT["spin"],), daemon=True).start()
        else:
            TT["spin"].update(id=rec[0], record=rec, artist=rec[2], title=rec[1].strip())
        TT["spin"]["chosen"] = True  # Shazam no longer overrules it this spin
        tracks = [t for t in discogs_release(rec[0]).get("tracks") or [] if t["type"] == "track"]
        t = next((t for t in tracks if t["pos"] == req.get("pos")), None) or tt_next_in_order(TT["spin"])
    if t:
        # from here the rest of the record follows by the clock: this song began when this stretch of sound did (at most
        # its length ago), and the songs before it on the side are worked back from it
        m = re.match(r"^([A-Za-z]+)", t["pos"])
        if EAR and m:
            began = EAR.run_start if EAR.run_start is not None else EAR.clock
            L = tt_lengths(rec)
            if L.get(t["pos"]):
                began = max(began, EAR.clock - L[t["pos"]] + 5)
            TT["spin"]["timeline"] = {"side": m.group(1).upper(), "pos": t["pos"], "wall": time.time() - (EAR.clock - began), "since": time.time()}
            side_from = EAR.side[2] if EAR.side else began
            for x, b in tt_schedule(TT["spin"]):  # tt_heard takes the lock itself
                if x["pos"] == t["pos"]:
                    break
                if b >= side_from - 5:
                    tt_heard({"title": x["title"], "artist": x["artists"] or rec[2], "album": rec[1].strip(), "how": "you", "at": time.time(), "run": run, "start": b})
        song = {"title": t["title"], "artist": t["artists"] or rec[2], "album": rec[1].strip(), "how": "you", "at": time.time(), "run": run}
        if EAR and TT["spin"].get("timeline"):
            song["start"] = EAR.clock - (time.time() - TT["spin"]["timeline"]["wall"])
        TT["runs"][run] = song
        tt_heard(song)
    return {"ok": True}


def turntable_new(req):
    """A new record on: the spin closed (kept as far as it got), the clock let go, the next sound named afresh."""
    with tt_lock:
        tt_end_spin()
        TT["runs"].clear()
        TT.update(state="idle", done=None)  # not "record over": nothing to suggest, nothing to announce
        tt_save()
    return {"ok": True}


def turntable_play(req):
    """The turntable, live, in a room (any Lyrion player), as a stream from here."""
    player = req.get("player") or ""
    if not lms_qobuz.PLAYER.match(player):
        return {"error": "no such room"}
    host = BIND if BIND not in ("0.0.0.0", "") else socket.gethostbyname(socket.gethostname())
    rpc(player, "playlist", "play", f"http://{host}:{PORT}/turntable.flac", "The turntable")
    return {"ok": True}


def tt_year(rec):
    """The year a record's music came out: its album's among the digital ones when it's there (a reissue's pressing year
    says less), else the pressing's."""
    a = rec[8] and album_row(rec[8])
    return (a[3] if a else 0) or rec[3]


def turntable_for_settings():
    return {"lid": settings["house"].get("turntable_lid", ""), "room": settings["house"].get("turntable_room", ""), "listener": bool(EAR and EAR.connected), "heard_at": int(EAR.heard_at) if EAR else 0,
            "indexing": TT.get("indexing"), "indexed": len(TT_INDEX.tracks) if TT_INDEX else 0, "port": TURNTABLE_PORT, "port_busy": bool(EAR and EAR.port_busy), "capture": capture_dir(),
            "fields": [f["name"] for f in (kv_get("discogs", {}) or {}).get("fields") or [] if f["name"].strip().lower() in ("plays", "last played")]}


# ───────────────────────── screens: a small square screen in a room, showing the nearest music ─────────────────────────
SCREEN_ART = {}  # a cover's key → where it comes from (a cover id or a picture's address), for /api/screen/art
PAUSED_SINCE = {}  # a room → when a screen first saw it paused
SCREEN_PAUSE_HOLD = 180  # how long a paused room stays on a screen before the nearest one still playing takes over


def screen_text(s):
    """Text the wall screens' font can draw: Latin, Greek, Cyrillic and common punctuation.
    NFKC first (the micro sign becomes Greek mu, full-width letters plain ones), then
    anything still out of reach loses its accents, or failing that is dropped."""
    out = []
    for ch in unicodedata.normalize("NFKC", s or ""):
        if ord(ch) < 0x530 or 0x2010 <= ord(ch) <= 0x206F or ch in "\u20ac\u2122":
            out.append(ch)
        else:
            out.append("".join(c for c in unicodedata.normalize("NFKD", ch) if ord(c) < 0x530 and not unicodedata.combining(c)))
    return re.sub(r"\s+", " ", "".join(out)).strip()


TRAILCAMS = "trailcams"  # kv: a Trail Cam (by its MAC) → {name, room, then: [rooms], pick: a room chosen on the screen, seen}
CAM_ID = re.compile(r"^[0-9a-f]{12}$")
CAM_SEEN = {}  # a Trail Cam → when it last asked, and when that was last kept (kv written a few minutes apart, not every 2 s)


def cams():
    return kv_get(TRAILCAMS, {}) or {}


def cam_seen(cam, name, v=""):
    now = time.time()
    CAM_SEEN[cam] = now
    all_ = cams()
    c = all_.get(cam)
    v = v if re.match(r"^[0-9A-Za-z.\-]{1,20}$", v or "") else ""
    if c is None or now - c.get("seen", 0) > 300 or (name and c.get("name") != name) or (v and c.get("v") != v):
        c = all_.setdefault(cam, {})
        if v and c.get("v") and c["v"] != v:  # new firmware on it: any update asked for is done
            c.pop("update", None)
            c.pop("updating", None)
        c.update(seen=int(now), **({"name": name[:60]} if name else {}), **({"v": v} if v else {}))
        kv_set(TRAILCAMS, all_)


# ─── the Trail Cam firmware for this release, from its GitHub release (built there with it): for Settings' Update ───
CAM_FW = {}  # {"v", "bin", "md5"} once fetched; "tried": when last asked, so a release without one isn't asked every time
CAM_FW_LOCK = threading.Lock()


def fw_version():
    return VERSION.split()[0]


def cam_firmware(fetch=True):
    """This release's Trail Cam firmware ({"bin", "md5"}), kept beside the data once fetched; None if there isn't one
    (a build from source, a release before Trail Cams, offline)."""
    v = fw_version()
    if CAM_FW.get("v") == v:
        return CAM_FW
    if not fetch or time.time() - CAM_FW.get("tried", 0) < 3600:
        return None
    with CAM_FW_LOCK:
        if CAM_FW.get("v") == v:
            return CAM_FW
        CAM_FW["tried"] = time.time()
        path = os.path.join(DATA, f"trail-cam-{v}.ota.bin")
        try:
            if not os.path.exists(path):
                url = f"https://github.com/cdybdahl/soundsquatch/releases/download/v{v}/trail-cam-{v}.ota.bin"
                with urllib.request.urlopen(urllib.request.Request(url, headers=AGENT), timeout=60) as r:
                    data = r.read(8 << 20)
                if len(data) < 100000:
                    return None
                with open(path + ".part", "wb") as f:
                    f.write(data)
                os.replace(path + ".part", path)
                for old in os.listdir(DATA):  # an older release's
                    if old.startswith("trail-cam-") and old.endswith(".ota.bin") and old != os.path.basename(path):
                        os.remove(os.path.join(DATA, old))
            with open(path, "rb") as f:
                data = f.read()
            CAM_FW.update(v=v, bin=data, md5=hashlib.md5(data).hexdigest())
            return CAM_FW
        except Exception:
            return None


def cam_can_update(c):
    """A screen running an older release's firmware, when this release has one (a screen built from source says "dev")."""
    return bool(re.match(r"^\d+\.\d+\.\d+$", c.get("v") or "")) and c["v"] != fw_version() and cam_firmware(fetch=False) is not None


def trailcam_beacon():
    """A Trail Cam looking for Soundsquatch: it broadcasts "soundsquatch? <its id>" to this port (UDP), and is answered
    with this server's address, at its own port 8096."""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("", PORT))
    except OSError:
        return  # the port taken (another Soundsquatch on this machine answers)
    while True:
        try:
            data, (ip, _) = sock.recvfrom(256)
            if not data.startswith(b"soundsquatch? "):
                continue
            probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                probe.connect((ip, 9))  # nothing sent: just which of this machine's addresses reaches the screen
                me = probe.getsockname()[0]
            finally:
                probe.close()
            sock.sendto(f"soundsquatch http://{me}:{PORT}".encode(), (ip, 8096))
        except Exception:
            time.sleep(1)


def room_label(pid, fallback=""):
    return settings["house"]["rooms"].get(pid, {}).get("name") or fallback or pid


def cam_rooms(cam, rooms):
    """A screen's rooms in order: a room chosen on the screen alone; else its room and the ones after it (Settings,
    Trail Cams); else the rooms its own firmware names (the house's screens before Settings had them). follow: none
    chosen on the screen. fill: after its own rooms, any other room playing (its room set, no rooms after it)."""
    c = cams().get(cam) or {} if cam else {}
    if c.get("pick"):
        return [c["pick"]], False, False
    if c.get("room"):
        then = [p for p in c.get("then") or [] if p != c["room"]]
        return [c["room"]] + then, True, not then
    given = [p for p in (rooms or "").split(",") if lms_qobuz.PLAYER.match(p)][:8]
    return given, True, not given


def next_line(loop):
    """What comes after the song playing, as a screen says it: the next album when the album playing goes on (its own
    songs aren't news), the next song when what's next is a song on its own. loop: the queue from the song playing."""
    if len(loop) < 2:
        return ""
    cur, rest = loop[0], loop[1:]
    rest = [t for t in rest if (t.get("album") or "") != (cur.get("album") or "") or not t.get("album")] if cur.get("album") else rest
    if not rest:
        return ""
    a, b = rest[0], rest[1] if len(rest) > 1 else {}
    if a.get("album") and b.get("album") == a.get("album"):  # an album: two of its songs in a row
        return "Next: " + screen_text(a["album"]) + " · " + screen_text((split_artists(a.get("albumartist") or a.get("artist") or "") or [""])[0])
    return "Next: " + screen_text(a.get("title") or "") + " · " + screen_text((split_artists(a.get("artist") or "") or [""])[0])


def screen(rooms, cam="", name="", v=""):
    """What a room's screen shows: the first of its rooms (its own first, then the nearest) that's playing, or paused
    for less than SCREEN_PAUSE_HOLD; {"on": False} when none is, with what it can start in its room. Flat, for a screen
    that parses it in a few lines. cam: a Trail Cam's id, whose rooms Settings (or its own choice on the screen) gives."""
    if cam and CAM_ID.match(cam):
        cam_seen(cam, name, v)
    else:
        cam = ""
    out = screen_for(cam, rooms)
    c = cams().get(cam) if cam else None
    if c and c.get("update") and time.time() - c["update"] < 600 and cam_firmware(fetch=False):  # Update, from Settings: once
        all_ = cams()
        all_[cam].pop("update", None)
        all_[cam]["updating"] = int(time.time())
        kv_set(TRAILCAMS, all_)
        out["update"] = True
    return out


def screen_for(cam, rooms):
    order, follow, fill = cam_rooms(cam, rooms)
    if fill:  # its own rooms first, then whichever other room's song began most recently
        try:
            others = [p["playerid"] for p in rpc("", "players", "0", "50").get("players_loop") or [] if p.get("connected") and p.get("isplaying") and p["playerid"] not in order]
            order = order + others
        except Exception:
            pass
    def live(pid):  # (status, whether it may show): playing, or paused only a little while
        try:
            st = rpc(pid, "status", "-", "40", "tags:aAlcKNdju", timeout=4)
        except Exception:
            return None, False
        if st.get("mode") == "pause":
            paused = time.time() - PAUSED_SINCE.setdefault(pid, time.time())
        else:
            PAUSED_SINCE.pop(pid, None)
        return st, st.get("mode") == "play" or (st.get("mode") == "pause" and paused < SCREEN_PAUSE_HOLD)
    best = None
    for i, pid in enumerate(order[:12]):
        if fill and i > 0:  # past its own room, with none after it: of the others, the one whose song began last
            got = [(float(st.get("time") or 0), j, q, st) for j, q in enumerate(order[1:12], 1) for st, ok in [live(q)] if ok]
            if got:
                _, j, q, st = min(got, key=lambda x: x[0])
                best = (j, q, st)
            break
        st, ok = live(pid)
        if ok:
            best = (i, pid, st)
            break
    if not best:
        home = order[0] if order else ""
        out = {"on": False, "follow": follow}
        if home:
            out.update(player=home, room=screen_text(room_label(home)))
            try:
                out["resume"] = bool(queue_mgr.undo_list(queue_ctx(), home))
            except Exception:
                out["resume"] = False
            if settings["features"].get("stations", True):
                out["stations"] = [{"k": st_["key"], "n": screen_text(st_["name"])[:24]} for st_ in station_rows() if st_["seeds"] and not st_.get("dig")][:6]
        return out
    i, pid, st = best
    loop = sorted(st.get("playlist_loop") or [], key=lambda t: int(t.get("playlist index") or 0))
    t = loop[0] if loop else (st.get("remoteMeta") or {})
    title, artist, album, art = t.get("title") or t.get("remote_title") or "", t.get("artist") or "", t.get("album") or "", ""
    if "/turntable." in (t.get("url") or "") or title == "The turntable":  # the record on the turntable, as the app shows it
        tt = turntable_state()
        r, song = tt.get("record") or {}, tt.get("song") or {}
        title, artist, album, art = song.get("title") or (r.get("title") and "On the turntable") or "The turntable", r.get("artist") or song.get("artist") or "", r.get("title") or "", r.get("image") or ""
    elif str(t.get("coverid") or "-")[0] != "-":
        art = str(t["coverid"])
    elif t.get("artwork_url"):
        art = t["artwork_url"]
    k = hashlib.sha1(art.encode()).hexdigest()[:12] if art else ""
    if k:
        SCREEN_ART[k] = art
    room = settings["house"]["rooms"].get(pid, {})
    tid = int(t.get("id") or 0) if str(t.get("url") or "").startswith("file:") else 0
    mix = (ap_room_mode(pid) if ap_rooms().get(pid) else "off") if ap_enabled() and not backend_ma.ON else ""
    return {"on": True, "player": pid, "room": screen_text(room.get("name") or st.get("player_name") or ""), "here": i == 0, "playing": st.get("mode") == "play",
            "title": screen_text(title), "artist": screen_text(artist), "album": screen_text(album), "art": f"/api/screen/art?k={k}" if k else "",
            "pos": int(float(st.get("time") or 0)), "dur": int(float(t.get("duration") or 0)), "vol": int(st.get("mixer volume") or 0), "fixed": bool(room.get("fixed")),
            "next": next_line(loop), "rated": tid > 0 and bool(HAVE.get("ratings")), "stars": TRACK_RATINGS.get(tid, 0) // 20 if tid > 0 else 0, "mix": mix, "follow": follow}


def trailcam_set(req):
    """Settings, Trail Cams: a screen's room and the rooms after it, in order; forget: off the list (it comes back if it asks again)."""
    cam = str(req.get("cam") or "").lower()
    all_ = cams()
    if cam not in all_:
        return {"error": "no such Trail Cam"}
    if req.get("forget"):
        all_.pop(cam, None)
    elif req.get("update"):
        if not cam_can_update(all_[cam]):
            return {"error": "No update for this screen"}
        all_[cam]["update"] = int(time.time())
    else:
        room = req.get("room") or ""
        then = [p for p in req.get("then") or [] if lms_qobuz.PLAYER.match(str(p)) and p != room][:4]
        if room and not lms_qobuz.PLAYER.match(room):
            return {"error": "not a room"}
        all_[cam].update(room=room, then=then)
        if "name" in req and str(req["name"]).strip():
            all_[cam]["name"] = str(req["name"]).strip()[:60]
    kv_set(TRAILCAMS, all_)
    return {"ok": True}


def screen_rooms(cam, rooms):
    """A Trail Cam's room chooser: its rooms in order ("Office first", "then Living Room"), then every room with what's on."""
    c = cams().get(cam) or {} if cam and CAM_ID.match(cam) else {}
    base = [c["room"]] + [p for p in c.get("then") or [] if p != c["room"]] if c.get("room") else [p for p in (rooms or "").split(",") if lms_qobuz.PLAYER.match(p)][:8]
    out = []
    for p in sorted(rpc("", "players", "0", "50").get("players_loop") or [], key=lambda x: (x["playerid"] not in base, base.index(x["playerid"]) if x["playerid"] in base else 0, x.get("name") or "")):
        if not p.get("connected"):
            continue
        line = "Nothing playing"
        if p.get("isplaying"):
            try:
                cur = (rpc(p["playerid"], "status", "-", "1", "tags:a", timeout=4).get("playlist_loop") or [{}])[0]
                line = " · ".join(x for x in (screen_text(cur.get("title") or ""), screen_text((split_artists(cur.get("artist") or "") or [""])[0])) if x) or "Playing"
            except Exception:
                line = "Playing"
        out.append({"p": p["playerid"], "n": screen_text(room_label(p["playerid"], p.get("name") or ""))[:28], "l": line[:48]})
    names = [screen_text(room_label(p)) for p in base]
    line, sub = (names[0] + " first", ("then " + ", then ".join(names[1:3])) if names[1:] else "then any room playing") if names else ("Any room playing", "")
    return {"follow": not c.get("pick"), "line": line[:40], "sub": sub[:60], "pick": c.get("pick") or "", "rooms": out[:8]}


def screen_art(k):
    """A cover at 480 square, as a plain (baseline) JPEG: what a screen's decoder can read."""
    from PIL import ImageOps
    src = SCREEN_ART.get(k) or ""
    m = re.match(r"^/cover/([0-9a-f-]{1,40})/\d+\.jpg$", src)
    if re.match(r"^[0-9a-f-]{1,40}$", src) or m:
        with open(cover_file(m.group(1) if m else src, 600), "rb") as f:
            data = f.read()
    elif src.startswith("https://"):
        got = picture(src)
        if not got:
            return None
        data = got[0]
    elif src:
        with urllib.request.urlopen(LMS + "/" + src.lstrip("/"), timeout=15) as r:
            data = r.read()
    else:
        return None
    im = ImageOps.fit(Image.open(io.BytesIO(data)).convert("RGB"), (480, 480), Image.LANCZOS)
    out = io.BytesIO()
    im.save(out, "JPEG", quality=85)
    return out.getvalue()


def screen_do(req):
    """A screen's tap: play/pause, next, back, the volume up or down a step (not in a room whose volume is set on the
    device); a Trail Cam's too: rate the song, less or more often, Squatchblock it or its artist, the room's Squatchmix
    (off, songs, albums, in turn), and when nothing plays: pick up where it left off, a record at random, a station;
    and the room it shows (pick: a room, or "" to follow the music)."""
    pid, do = req.get("player") or "", req.get("do") or ""
    cam = str(req.get("cam") or "")
    if do == "room" and CAM_ID.match(cam):
        pick = req.get("room") or ""
        if pick and not lms_qobuz.PLAYER.match(pick):
            return {"error": "not a room"}
        all_ = cams()
        all_.setdefault(cam, {})["pick"] = pick
        kv_set(TRAILCAMS, all_)
        return {"ok": True}
    if not lms_qobuz.PLAYER.match(pid):
        return {"error": "not a player"}
    if do == "toggle":
        rpc(pid, "pause")
    elif do in ("next", "prev"):
        rpc(pid, "playlist", "index", "+1" if do == "next" else "-1")
    elif do in ("up", "down") and not settings["house"]["rooms"].get(pid, {}).get("fixed"):
        rpc(pid, "mixer", "volume", "+5" if do == "up" else "-5")
    elif do in ("rate", "less", "more", "block_song", "block_artist"):
        cur = (rpc(pid, "status", "-", "1", "tags:alu").get("playlist_loop") or [{}])[0]
        artist, title = cur.get("artist") or "", cur.get("title") or ""
        if do == "rate":
            return rate_track({"id": cur.get("id") if str(cur.get("url") or "").startswith("file:") else 0, "url": cur.get("url"), "artist": artist, "title": title, "stars": req.get("stars")})
        if do in ("less", "more"):
            return lean({"kind": "track", "artist": artist, "title": title, "way": do})
        return ban({"kind": "track" if do == "block_song" else "artist", "artist": artist if do == "block_song" else (split_artists(artist) or [artist])[0], "title": title, "player": pid})
    elif do == "mix":  # off → songs → albums → off
        now = ap_room_mode(pid) if ap_rooms().get(pid) else "off"
        nxt = {"off": "songs", "songs": "albums", "albums": "off"}[now]
        return room_radio({"player": pid, "on": nxt != "off", **({"mode": nxt} if nxt != "off" else {})})
    elif do == "resume":  # the room's last queue put back: where it left off
        last = (queue_mgr.undo_list(queue_ctx(), pid) or [None])[0]
        if not last:
            return {"error": "nothing to pick up"}
        return queue_do({"player": pid, "what": "undo", "id": last["id"]})
    elif do == "random":
        with lib_lock:
            pool = [a[0] for a in library["albums"] if a[0] > 0]
        if not pool:
            return {"error": "no albums"}
        rpc(pid, "playlistcontrol", "cmd:load", f"album_id:{random.choice(pool)}")
    elif do == "station":
        return start_station({"key": req.get("key") or "", "player": pid})
    else:
        return {"error": "not something a screen does"}
    return {"ok": True}


LYRION_WEB = "/lyrion-web"  # Lyrion's own settings pages, passed through (Handler.lyrion_web)
# a page's addresses of Lyrion's (in its markup, scripts and styles) pointed back through here; /jsonrpc.js stays: it's passed through already
# Lyrion's own addresses in its pages (links, scripts, styles), pointed through here. Never a form's value: a music folder
# of /music was shown, and saved, as /lyrion-web/music (Lyrion's Basic settings, through Soundsquatch's frame)
LW_PATHS = re.compile(r"""(?<!value=)(?<!value)(["'(=])/(html|plugins|settings|material|Default|imageproxy|music|server|player|skin\.css|slimserver\.css|[\w-]+\.html)(?=[/"'?.)])""")
LW_STYLE = """<style>/* Soundsquatch: Lyrion's chooser of settings pages left out (Settings lists them) */
#choose_setting, label[for=choose_setting] { display: none !important; } div:has(> #choose_setting), td:has(> #choose_setting) { display: none !important; }
/* and the page as tall as it is (Soundsquatch's frame grows to it): no block of its own sized to its window and scrolled */
html, body { height: auto !important; overflow: visible !important; } #innerSettingsBlock { height: auto !important; overflow: visible !important; }</style>"""


def lyrion_pages():
    """Each installed plugin's own settings page, by its folder (Qobuz, ListenLater…), from the links on Lyrion's Manage
    Plugins page: Settings opens a plugin's page from its own list, never by Lyrion's chooser."""
    if backend_ma.ON:
        return {}
    try:
        with urllib.request.urlopen(LMS + "/plugins/Extensions/settings/basic.html", timeout=20) as r:
            page = r.read().decode("utf-8", "replace")
    except Exception:
        return {}
    out = {}
    for m in re.finditer(r'href="(/plugins/(\w+)/settings[^"?]*)"', page):
        if m.group(2) != "Extensions":
            out.setdefault(m.group(2), m.group(1))
    return out


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def reply(self, body, kind="application/json; charset=utf-8", cache="no-cache", status=200, etag=None, extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        if etag and self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        zipped = len(body) > 1024 and "gzip" in (self.headers.get("Accept-Encoding") or "") and not kind.startswith(("image/", "application/octet-stream"))
        if zipped:
            body = gzip.compress(body, 5)
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        for h, v in (extra or {}).items():
            self.send_header(h, v)
        if getattr(REQ, "undo", None):  # this request replaced a queue: the one it kept, for the app's Put back
            self.send_header("X-Queue-Undo", REQ.undo)
            REQ.undo = None
        if etag:
            self.send_header("ETag", etag)
        if zipped:
            self.send_header("Content-Encoding", "gzip")
        self.end_headers()
        self.wfile.write(body)

    def reply_zipped(self, body, etag):
        """A body gzipped already (the library): sent as it is, or plain to a client that won't take gzip."""
        if self.headers.get("If-None-Match") == etag:
            return self.reply(b"", etag=etag)
        if "gzip" not in (self.headers.get("Accept-Encoding") or ""):
            return self.reply(gzip.decompress(body), etag=etag)
        self.send_response(200)
        for h, v in (("Content-Type", "application/json; charset=utf-8"), ("Content-Encoding", "gzip"), ("Content-Length", str(len(body))), ("Cache-Control", "no-cache"), ("ETag", etag)):
            self.send_header(h, v)
        self.end_headers()
        self.wfile.write(body)

    def lyrion_web(self, method, body=None):
        """Lyrion's own settings pages (its plugins and theirs, its music folders, a player's audio), passed through
        Soundsquatch so they open inside it: from its address (so off the network too, and Lyrion's login is
        Soundsquatch's), each page's own addresses pointed back through here, and Lyrion's chooser of settings pages left
        out (Settings lists each plugin and opens its page itself). A house with a PIN asks for it first (the app sets it
        as a cookie for these pages)."""
        if backend_ma.ON:
            return self.reply(b"", "text/plain", "no-store", 404)
        if settings["house"]["pin"]:
            given = re.search(r"(?:^|;\s*)sq_pin=([^;]*)", self.headers.get("Cookie") or "")
            if not pin_ok(urllib.parse.unquote(given.group(1)) if given else ""):
                return self.reply(b"<p style='font:16px sans-serif;color:#999'>This house has a PIN: open Lyrion's settings from Soundsquatch's Settings.</p>", "text/html; charset=utf-8", "no-store", 403)
        path = self.path[len(LYRION_WEB):] or "/"
        headers = {"Content-Type": self.headers.get("Content-Type") or "application/x-www-form-urlencoded"} if body is not None else {}
        req = urllib.request.Request(LMS + path, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                data, kind = r.read(), r.headers.get("Content-Type") or "application/octet-stream"
        except urllib.error.HTTPError as e:
            return self.reply(b"", "text/plain", "no-store", e.code)
        except Exception:
            return self.reply(b"", "text/plain", "no-store", 502)
        if re.search(r"text/html|javascript|text/css", kind):
            text = LW_PATHS.sub(lambda m: m.group(1) + LYRION_WEB + "/" + m.group(2), data.decode("utf-8", "replace"))
            if "text/html" in kind:
                text = text.replace("</head>", LW_STYLE + "</head>", 1)
            data = text.encode()
        return self.reply(data, kind, "no-store")

    def pass_to_lms(self, method, body=None):
        headers = {"Content-Type": self.headers.get("Content-Type") or "application/json"} if body is not None else {}
        req = urllib.request.Request(LMS + self.path, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                data, kind = r.read(), r.headers.get("Content-Type") or "application/octet-stream"
            cache = "max-age=2592000" if method == "GET" else "no-store"
            # the shelves' own tag on every reply the app's player bar already asks for: it reads the shelves again when it changes
            self.reply(data, kind, cache, extra={"X-Shelves": library.get("etag") or ""} if method == "POST" else None)
        except urllib.error.HTTPError as e:
            self.reply(b"", "text/plain", "no-store", e.code)
        except Exception:
            self.reply(b"", "text/plain", "no-store", 502)

    def do_GET(self):
        REQ.undo, REQ.quiet = None, False
        url = urllib.parse.urlparse(self.path)
        qs = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
        if url.path == LYRION_WEB or url.path.startswith(LYRION_WEB + "/"):
            return self.lyrion_web("GET")
        try:
            if url.path in ("/", "/index.html"):
                return self.reply(stamped_index(qs.get("lang")), "text/html; charset=utf-8")
            m = re.match(r"^/lang/([a-z_]{2,8})\.js$", url.path)
            if m and lang_file(m.group(1)):
                with open(lang_file(m.group(1)), "rb") as f:
                    return self.reply(b"window.SQ_LANG = " + f.read() + b";", "text/javascript; charset=utf-8", "max-age=31536000, immutable" if "v" in qs else "no-cache")
            if url.path.startswith("/music/") or url.path.startswith("/imageproxy/"):
                return self.pass_to_lms("GET")
            if re.match(r"^/(html/images|plugins/[A-Za-z0-9_]+/html)/[A-Za-z0-9_./-]+\.(png|jpe?g|gif|svg|webp)$", url.path) and ".." not in url.path:
                return self.pass_to_lms("GET")  # Lyrion's own and its plugins' menu icons (images only: not its web pages)
            if url.path == "/api/turntable":
                return self.reply(turntable_state())
            if url.path == "/api/screen":
                return self.reply(screen(qs.get("rooms", ""), qs.get("cam", "").lower()[:12], qs.get("name", "")[:60], qs.get("v", "")[:20]))
            if url.path == "/api/screen/rooms":
                return self.reply(screen_rooms(qs.get("cam", "").lower()[:12], qs.get("rooms", "")))
            if url.path == "/api/trailcams":
                if cams() and cam_firmware(fetch=False) is None:
                    threading.Thread(target=cam_firmware, name="trailcam-firmware", daemon=True).start()
                now = time.time()
                return self.reply({"cams": [dict(v, cam=k, live=now - CAM_SEEN.get(k, v.get("seen", 0)) < 120, can_update=cam_can_update(v),
                                                 updating=now - v.get("updating", 0) < 300 and v.get("v") != fw_version()) for k, v in cams().items()]})
            if url.path in ("/api/trailcam/firmware.bin", "/api/trailcam/firmware.md5"):
                fw = cam_firmware(fetch=False)
                if not fw:
                    return self.reply(b"", "text/plain", "no-store", 404)
                return self.reply(fw["bin"], "application/octet-stream", "no-store") if url.path.endswith(".bin") else self.reply(fw["md5"].encode(), "text/plain", "no-store")
            if url.path == "/api/screen/art":
                art = screen_art(qs.get("k", ""))
                return self.reply(art, "image/jpeg", "max-age=86400") if art else self.reply(b"", "text/plain", "no-store", 404)
            if url.path == "/api/turntable/recapture":
                return self.reply({"records": recapture_list()})
            if url.path == "/api/turntable/find":
                return self.reply(turntable_find(qs.get("q", "")[:120]))
            if url.path == "/api/turntable/pressings":
                return self.reply(turntable_pressings(int(qs.get("master") or 0)))
            if url.path == "/api/turntable/live":
                return self.turntable_live()
            if url.path == "/here.mp3":  # this device as a player: Lyrion's own web stream, passed through
                return self.here_stream(qs.get("player", ""), qs.get("then", ""), qs.get("n", ""))
            if url.path in ("/turntable.flac", "/turntable.mp3"):
                return self.turntable_stream(url.path.endswith(".mp3"))
            if url.path == "/api/turntable/signal":
                return self.reply({"sides": (kv_get("tt_signal", []) or [])[-60:], "alerts": kv_get("tt_alerts", []) or [], "setup": kv_get("tt_setup", {}) or {}, "done": kv_get("tt_alerts_done", []) or [], "setups": tt_setup_names()})
            if url.path == "/api/turntable/takes":
                return self.reply({"sides": takes_review()})
            if url.path == "/api/turntable/wave":
                return self.reply(squatchwave(int(qs.get("at") or 0)))
            if url.path == "/api/record":
                rid = int(qs.get("id") or 0)
                rec = next((r for r in (kv_get("discogs", {}) or {}).get("records", []) if r[0] == rid), None)
                return self.reply(dict(discogs_release(rid), plays=(kv_get("tt_plays", {}) or {}).get(str(rid), {}), review=review_of(rec[2], rec[1].strip()) if rec else "",
                                       spins=[x for x in kv_get("tt_spins", []) or [] if x["id"] == rid][-10:]))
            name = url.path.lstrip("/")
            if "/" not in name and os.path.splitext(name)[1] in STATIC and os.path.exists(os.path.join(APP, name)):
                path = os.path.join(APP, name)
                st = os.stat(path)
                tag = f'"{int(st.st_mtime)}-{st.st_size}"'  # asked again each time, but a phone that has it already (the logo, the fonts) gets "unchanged", not the file
                if self.headers.get("If-None-Match") == tag:
                    return self.reply(b"", etag=tag)
                with open(path, "rb") as f:
                    return self.reply(f.read(), STATIC[os.path.splitext(name)[1]], "max-age=31536000, immutable" if "v" in qs else "no-cache", etag=tag)
            m = re.match(r"^/cover/([0-9a-f-]{1,40})/(\d+)\.jpg$", url.path)
            if m and int(m.group(2)) in COVER_SIZES:
                try:
                    with open(cover_file(m.group(1), int(m.group(2))), "rb") as f:
                        return self.reply(f.read(), "image/jpeg", "max-age=31536000, immutable")
                except Exception:
                    return self.reply(b"", "text/plain", "no-store", 404)
            if url.path.startswith("/artist-photo/"):
                n = url.path[len("/artist-photo/"):]
                try:
                    if not re.fullmatch(r"[a-z0-9]+-\d+(-320)?\.jpg", n):
                        raise OSError
                    with open(os.path.join(ARTIST_PICS, n), "rb") as f:
                        return self.reply(f.read(), "image/jpeg", "max-age=31536000, immutable")
                except OSError:
                    return self.reply(b"", "text/plain", "no-store", 404)
            if url.path == "/api/focus":
                return self.reply(focus(qs.get("u", "")[:2000]), cache="max-age=86400")
            if url.path == "/api/artist-who":
                return self.reply(artist_who(qs.get("name", ""), qs.get("mbid", "")))
            if url.path == "/api/artist-photos":
                return self.reply(artist_photo_choices(qs.get("name", "")))
            if url.path == "/img":
                w = int(qs.get("w") or 0)
                got = picture(qs.get("u", ""), w if w in PICTURE_WIDTHS else None)
                return self.reply(*got, "max-age=31536000, immutable") if got else self.reply(b"", "text/plain", "no-store", 404)
            if url.path == "/api/queue":
                p = qs.get("player") or PLAYER
                if not lms_qobuz.PLAYER.match(p or ""):
                    return self.reply({"error": "no room"})
                try:
                    return self.reply(queue_mgr.state(queue_ctx(), p))
                except Exception as e:
                    return self.reply({"error": f"{type(e).__name__}: {e}"[:200]})
            if url.path == "/api/library":
                if not library["albums"]:
                    load_library()
                body, etag = library_payload()
                return self.reply_zipped(body, etag)
            if url.path == "/api/physical":
                if not library["albums"]:
                    load_library()
                library_payload()
                return self.reply_zipped(payload["phys"], payload["phys_etag"])
            if url.path == "/api/artist" and qs.get("name", "").strip():
                return self.reply(profile_for_app(qs["name"].strip()[:200], again=qs.get("again") == "1"))
            if url.path == "/api/album" and not library_ready():
                return self.reply({"error": "starting", "starting": True}, status=503)
            if url.path == "/api/album":
                return self.reply(album(int(qs.get("id", "0"))))
            if url.path == "/api/vinyl-qobuz":  # the shelf's records with nothing digital: whether Qobuz has each
                return self.reply({k: v[0] for k, v in (kv_get("vinyl-qobuz", {}) or {}).items()})
            if url.path == "/api/ratings":
                return self.reply(album_ratings(int(qs.get("album_id", "0"))) if HAVE.get("ratings") else {"error": "no Ratings Light"})
            if url.path == "/api/away" and not library_ready():
                return self.reply({"error": "starting", "starting": True}, status=503)
            if url.path == "/api/mb-stats":
                st = mb_stats(int(qs.get("days") or 30))
                return self.reply({"days": st, "summary": mb_summary(30), "agent": lms_qobuz.MB_AGENT["User-Agent"], "version": VERSION,
                                   "library": {"albums": len(library["albums"]), "artists": len(library["artists"])}})
            if url.path == "/api/mb-search" and not MB_EXTRAS:
                return self.reply({"error": "not in this release"}, status=404)
            if url.path == "/api/mb-search":
                return self.reply(mb_search(qs.get("q", "")))
            if url.path == "/api/lyrion-pages":  # each plugin's own settings page, as Lyrion's Manage Plugins links them: {its folder: page}
                return self.reply(lyrion_pages())
            if url.path == "/api/record-links":
                return self.reply({"links": kv_get("record_links", []) or []})
            if url.path == "/api/found":
                return self.reply(found_list())
            if url.path == "/api/explored":
                return self.reply(explored())
            if url.path == "/api/trail" and not MB_EXTRAS:
                return self.reply({"error": "not in this release"}, status=404)
            if url.path == "/api/trail":
                return self.reply(trail(qs.get("mbid", ""), qs.get("name", "")[:200], qs.get("player", "")))
            if url.path == "/api/label" and not MB_EXTRAS:
                return self.reply({"error": "not in this release"}, status=404)
            if url.path == "/api/label":
                return self.reply(label_page(qs.get("name", ""), qs.get("mbid", "")))
            if url.path == "/api/top-songs":
                return self.reply(top_songs(qs.get("name", "")[:200], qs.get("player", "")))
            if url.path == "/api/away":
                return self.reply(away_album(qs.get("artist", ""), qs.get("album", ""), qs.get("player", ""), fresh=qs.get("again") == "1", cover=qs.get("cover", "")[:500]))
            if url.path == "/api/review" and qs.get("album"):  # a record off the shelves, by its names
                text, why = review_lookup(qs.get("artist", "")[:200], qs["album"][:200], again=qs.get("again") == "1")
                return self.reply({"review": text or "", "why": why or "none"}, cache="max-age=86400" if text else "no-store")
            if url.path == "/api/review" and not library_ready():
                return self.reply({"error": "starting", "starting": True}, status=503)
            if url.path == "/api/review":
                got = review(int(qs.get("id", "0")), again=qs.get("again") == "1")
                return self.reply(got, cache="max-age=86400" if got["review"] else "no-store")  # none: asked again soon
            if url.path == "/api/story":
                name = qs.get("name", "")[:200]
                text, why = story(name, again=qs.get("again") == "1")
                return self.reply(story_reply(name, text, why))
            if url.path == "/api/cover":
                return self.reply(cover_stories())
            if url.path == "/api/home":
                return self.reply(dict(home_kept(), front_hidden=list(front_hidden())))
            if url.path == "/api/marks":
                return self.reply(marks())
            if url.path == "/api/lyrics":
                return self.reply(lyrics(qs.get("artist", "")[:200], qs.get("title", "")[:200], qs.get("album", "")[:200], float(qs.get("duration") or 0)))
            if url.path == "/api/credits" and not library_ready():
                return self.reply({"error": "starting", "starting": True}, status=503)
            if url.path == "/api/credits":
                return self.reply(credits_for(int(qs.get("id", "0"))))
            if url.path == "/api/tag-credits":
                return self.reply(tag_credits(int(qs.get("id", "0"))))
            if url.path == "/api/person-bands" and MB_EXTRAS:
                return self.reply(person_bands(qs.get("mbid", ""), qs.get("name", "")[:200]))
            if url.path == "/api/person":
                return self.reply(person(qs.get("mbid", ""), qs.get("name", "")[:200], local=qs.get("local") == "1"))
            if url.path == "/api/export":
                return self.reply(export())
            if url.path == "/api/backups":
                return self.reply(backup_list())
            if url.path == "/api/backup":  # the latest backup (made now), as a file to keep
                body = json.dumps(export(), ensure_ascii=False).encode()
                self.send_response(200)
                for h, v in (("Content-Type", "application/json"), ("Content-Length", str(len(body))), ("Cache-Control", "no-store"),
                             ("Content-Disposition", f'attachment; filename="soundsquatch-{time.strftime("%Y-%m-%d")}.json"')):
                    self.send_header(h, v)
                self.end_headers()
                return self.wfile.write(body)
            if url.path == "/api/ma/config" and backend_ma.ON:
                return self.reply({"groups": backend_ma.config_overview()})
            if url.path == "/api/ma/browse" and backend_ma.ON:
                return self.reply({"items": backend_ma.browse(qs.get("path") or None)})
            if url.path == "/api/ma/config/item" and backend_ma.ON:
                return self.reply(backend_ma.config_get(qs.get("kind", ""), qs.get("id", "")))
            if url.path == "/api/removals":
                return self.reply(removals())
            if url.path == "/api/missing":
                return self.reply({"missing": missing_albums()})
            if url.path == "/api/removal":
                return self.reply(removal_plan(int(qs.get("id", "0"))))
            if url.path == "/api/playlists":
                return self.reply(playlists())
            if url.path == "/api/playlist":
                return self.reply(playlist(playlist_ref(qs.get("id", "0"))))
            if url.path == "/api/share":
                return self.reply(share_link(int(qs.get("album_id", "0"))))
            if url.path == "/api/focuses":
                return self.reply(focuses())
            if url.path == "/api/sounds-like" and not library_ready():
                return self.reply({"error": "starting", "starting": True}, status=503)
            if url.path == "/api/sounds-like":
                return self.reply({"albums": sounds_like_album(int(qs.get("id") or 0))})
            if url.path == "/api/album-plays" and not library_ready():
                return self.reply({"error": "starting", "starting": True}, status=503)
            if url.path == "/api/album-plays":
                return self.reply(album_plays(int(qs.get("id") or 0)))
            if url.path == "/api/heard-albums":
                return self.reply(heard_albums())
            if url.path == "/api/art-choices":
                return self.reply(art_choices(int(qs.get("id") or 0)))
            if url.path == "/api/track-title":
                return self.reply(track_title_info(int(qs.get("id") or 0)))
            if url.path == "/api/album-genres":
                return self.reply(album_genres_info(int(qs.get("id") or 0)))
            if url.path in ("/api/genres", "/music-genres.json"):
                return self.reply(genres_file())
            if url.path == "/api/ma/radio" and backend_ma.ON:
                return self.reply(backend_ma.radio_page())
            if url.path == "/api/spoken":
                return self.reply(backend_ma.spoken() if backend_ma.ON else {"resume": [], "podcasts": [], "books": []})
            if url.path == "/api/podcast" and backend_ma.ON:
                return self.reply(backend_ma.podcast(qs.get("id", ""), qs.get("provider") or "library"))
            if url.path == "/api/bans":
                return self.reply({"bans": bans()})
            if url.path == "/api/taste":
                return self.reply(taste(qs.get("artist", "")[:200], qs.get("title", "")[:300], qs.get("album", "")[:300]))
            if url.path == "/api/settings":
                return self.reply(settings_for_app())
            if url.path == "/api/stations":
                return self.reply(stations())
            if url.path == "/api/sound":
                return self.reply(sound_api(qs))
            if url.path == "/api/sound-suspects":
                return self.reply(sound_suspects())
            if url.path == "/api/misfiled":
                return self.reply(misfiled())
            if url.path == "/api/fixes":
                return self.reply(fixes())
            if url.path == "/api/autoplay":  # its marks (less often, more often) and why each song the radio added came
                return self.reply({"leans": leans_list(), "why": kv_get("autoplay_why", {}) or {}, "on": ap_enabled() and not backend_ma.ON})
            if url.path == "/api/archive/favorites":
                return self.reply(archive_favorites())
            if url.path == "/api/archive/details":
                return self.reply(archive_details(qs.get("id", "")))
            if url.path == "/api/archive/artist":
                return self.reply(archive_artist(qs.get("name", "")[:200]))
            if url.path == "/api/archive/browse":
                return self.reply(archive_browse(qs.get("kind", ""), qs.get("arg", "")[:8]))
            if url.path == "/api/archive/search":
                return self.reply(archive_search(qs.get("q", "")))
            if url.path == "/api/heard-new":
                return self.reply(heard_new(min(60, int(qs.get("days") or 14))))
            if url.path == "/api/history":
                return self.reply(history(min(90, int(qs.get("days") or 14))))
            if url.path == "/api/diagnostics":
                return self.reply({"text": diagnostics()})
            if url.path == "/api/settling":
                return self.reply(settling())
            if url.path == "/api/crawl":
                return self.reply(dict(crawl_state, wanted=len(wanted)))
        except Exception as e:
            return self.reply({"error": f"{type(e).__name__}: {e}"[:200]}, status=500)
        self.reply(b"", "text/plain", "no-store", 404)

    def do_POST(self):
        REQ.undo, REQ.quiet = None, False
        size = int(self.headers.get("Content-Length") or 0)
        if size > 25 * 1024 ** 2:  # a picture sent from a device is the largest thing asked for
            self.close_connection = True
            return self.reply({"error": "too large: 25 MB at most"}, status=413)
        body = self.rfile.read(size)
        origin = self.headers.get("Origin")
        if origin and urllib.parse.urlparse(origin).netloc not in (self.headers.get("Host"), self.headers.get("X-Forwarded-Host")):
            return self.reply({"error": "another site"}, status=403)  # a page elsewhere on the web posting to the house's Soundsquatch
        if self.path.startswith(LYRION_WEB + "/"):  # a form on one of Lyrion's settings pages, saved
            return self.lyrion_web("POST", body)
        if self.path == "/jsonrpc.js":
            if backend_ma.ON:  # Lyrion's commands, answered from Music Assistant
                try:
                    q = json.loads(body or b"{}").get("params") or ["", []]
                except ValueError:
                    q = ["", []]
                try:
                    got = rpc(q[0] or "", *(q[1] if len(q) > 1 else []))
                except backend_ma.Trouble as e:  # the app is told: Music Assistant's reason, or that it isn't answering
                    return self.reply({"error": str(e)[:200], "said": e.said, "refused": bool(e.said)}, status=502)
                return self.reply({"id": 1, "result": got}, extra={"X-Shelves": library.get("etag") or ""})
            try:
                q = json.loads(body or b"{}").get("params") or ["", []]
                before_replace(q[0] or "", q[1] if len(q) > 1 and isinstance(q[1], list) else [])
            except (ValueError, AttributeError, TypeError):
                pass
            return self.pass_to_lms("POST", body)
        guarded = {"/api/ma/config/save", "/api/ma/config/action", "/api/settings", "/api/import", "/api/album-genres", "/api/track-title", "/api/track-titles", "/api/art", "/api/remove", "/api/restore", "/api/artist-photo",
                   "/api/ban", "/api/lean", "/api/station-edit", "/api/trailcam", "/api/turntable/setup", "/api/turntable/side", "/api/turntable/takes", "/api/turntable/keep", "/api/artist-tags", "/api/artist-who", "/api/story-pick"}  # what changes the house for everyone: settings, files, never-play, stations
        if self.path in guarded and not pin_ok(self.headers.get("X-Soundsquatch-PIN")):
            return self.reply({"error": "pin", "pin": True}, status=403)
        routes = {"/api/here-timing": lambda r: (print(f"here: heard {int(r.get('ms') or 0)} ms after {str(r.get('what') or '')[:30]!r} ({int(r.get('waits') or 0)} waits) from {(self.headers.get('User-Agent') or '')[:60]!r}", flush=True), {"ok": True})[1],
                  "/api/album-rg": album_rg, "/api/vinyl-link": vinyl_link, "/api/spoken-play": spoken_play, "/api/spoken-mark": spoken_mark, "/api/record-link": record_link, "/api/ban": ban, "/api/station-edit": station_edit, "/api/settings": save_settings, "/api/keep": keep_from_log, "/api/repair-options": repair_options, "/api/repair": repair_do,
                  "/api/ma/play": lambda r: backend_ma.play_uri(r.get("player"), r.get("uri"), r.get("how")) if backend_ma.ON and lms_qobuz.PLAYER.match(r.get("player") or "") and r.get("uri") else {"error": "nothing to play"},
                  "/api/ma/config/save": lambda r: (backend_ma.config_save(r.get("kind"), r.get("id"), r.get("values") or {}), {"ok": True})[1] if backend_ma.ON else {"error": "not Music Assistant"},
                  "/api/ma/config/action": lambda r: ({"ok": True, "result": backend_ma.config_action(r.get("kind"), r.get("id"), r.get("action"), r.get("values"))}) if backend_ma.ON else {"error": "not Music Assistant"}, "/api/shelves-follow": lambda r: (follow_shelves(rescan=True), {"ok": True})[1], "/api/station": start_station, "/api/archive/do": archive_do,
                  "/api/archive/show": lambda r: archive_show(r.get("ctx") or {}, r.get("player") if lms_qobuz.PLAYER.match(r.get("player") or "") else PLAYER),
                  "/api/import": import_, "/api/qobuz": qobuz, "/api/away-play": away_play, "/api/rate-album": rate_album, "/api/rate-track": rate_track, "/api/kexp-play": kexp_play, "/api/mark": mark, "/api/move": lambda r: move_room(r.get("from", ""), r.get("to", "")),
                  "/api/playlist-add": playlist_add, "/api/away-queue": away_queue, "/api/explored": explored, "/api/genre-beyond": genre_beyond, "/api/playlist-do": playlist_do, "/api/album-genres": album_genres_edit, "/api/track-title": track_title_edit, "/api/track-titles": track_titles_edit, "/api/album-edit": album_edit, "/api/regenre": regenre, "/api/name-overlay": name_overlay, "/api/story-pick": story_pick, "/api/year-overlay": year_overlay, "/api/art": album_art_edit, "/api/artist-photo": artist_photo_edit, "/api/artist-tags": artist_tags_edit, "/api/artist-who": artist_who_choose, "/api/artist-radio": artist_radio, "/api/autoplay/preview": autoplay_preview, "/api/misfiled-ok": misfiled_ok, "/api/room-radio": room_radio, "/api/queue-do": queue_do, "/api/queue-next": queue_next, "/api/lean": lean, "/api/play-albums": play_albums, "/api/turntable/play": turntable_play, "/api/turntable/name": turntable_name, "/api/turntable/pressing": turntable_pressing, "/api/turntable/new": turntable_new, "/api/turntable/dismiss": turntable_dismiss, "/api/front-hide": front_hide, "/api/afterwork": afterwork, "/api/afterwork/verdict": afterwork_verdict, "/api/focuses": focuses, "/api/screen": screen_do, "/api/trailcam": trailcam_set, "/api/turntable/setup": turntable_setup, "/api/turntable/side": turntable_side_note, "/api/turntable/takes": takes_choose, "/api/turntable/keep": turntable_keep,
                  "/api/restore": lambda r: restore(int(r.get("id") or 0), r.get("player") if lms_qobuz.PLAYER.match(r.get("player") or "") else PLAYER),
                  "/api/remove": lambda r: remove_album(int(r.get("id") or 0), r.get("player") if lms_qobuz.PLAYER.match(r.get("player") or "") else PLAYER)}
        if self.path in routes:
            try:
                out = routes[self.path](json.loads(body or b"{}"))
            except Exception as e:
                out = {"error": f"{type(e).__name__}: {e}"[:200]}
            return self.reply(out)
        self.reply(b"", "text/plain", "no-store", 404)

    def turntable_live(self):
        """The turntable's levels for visualisers, about thirty frames a second, as server-sent events (a band's level
        0-1, low to high, and the loudness in dB), until the page goes away."""
        self.send_response(200)
        for h, v in (("Content-Type", "text/event-stream"), ("Cache-Control", "no-store"), ("Connection", "close")):
            self.send_header(h, v)
        self.end_headers()
        self.close_connection = True
        q = []
        EAR.watchers.append(q)
        try:
            while True:
                if q:
                    frame, q[:] = q[-1], []
                    self.wfile.write(b"data: " + json.dumps(frame, separators=(",", ":")).encode() + b"\n\n")
                    self.wfile.flush()
                time.sleep(1 / 60)
        except Exception:
            pass
        finally:
            EAR.watchers.remove(q)

    def here_stream(self, player, then="", n=""):
        """Listen on this device: Lyrion's web stream (stream.mp3), which makes the device a player of Lyrion's own by
        the id it brings (one per device, as it keeps it), passed through until the device hangs up. Lyrion sends what
        that player plays, as MP3; the room picker, the queue and the rest work for it as for any room."""
        if backend_ma.ON or not re.fullmatch(r"02:5[0-9a-f](:[0-9a-f]{2}){4}", player or ""):
            return self.reply({"error": "no such player"}, status=404)
        quiet = here_silence()
        # Safari first asks for two bytes to see what it's dealing with: answered as a stream of no fixed length, two
        # bytes of it, without opening Lyrion (its real request follows); held open, it never got going (0:00)
        if re.fullmatch(r"bytes=0-1", (self.headers.get("Range") or "").strip()):
            self.send_response(206)
            for h, v in (("Content-Type", "audio/mpeg"), ("Content-Range", "bytes 0-1/*"), ("Content-Length", "2"), ("Cache-Control", "no-store")):
                self.send_header(h, v)
            self.end_headers()
            self.wfile.write(quiet[:2])
            return
        try:
            up = here_upstream(player)
        except Exception as e:
            return self.reply({"error": f"Lyrion didn't answer: {type(e).__name__}"}, status=502)
        # a skip, a song chosen, an album started or a jump, sent with a fresh stream: the stream is Lyrion's from here on,
        # so the command is given now and what was already on its way (the old song) is let go, and the device's old
        # buffer goes with its old stream. Heard in a second or two, not after what was queued plays out
        if then and n and HERE_DONE.get(player) != n:
            HERE_DONE[player] = n
            try:
                cmd = [str(x) for x in json.loads(then)][:6]
                if cmd and (cmd[0] in ("playlistcontrol", "time") or cmd[0] == "playlist" and cmd[1:2] and cmd[1] in ("index", "play", "jump")):
                    rpc(player, *cmd)
                    up.drain()
            except Exception as e:
                print(f"here: {player} command failed: {type(e).__name__}", flush=True)
        self.send_response(200)
        for h, v in (("Content-Type", "audio/mpeg"), ("Cache-Control", "no-store"), ("Connection", "close")):
            self.send_header(h, v)
        self.end_headers()
        self.close_connection = True
        # Lyrion sends as fast as it's read, and counts a song as played once it's sent: paced to the music's own rate
        # (320 kbps) with a few seconds in hand, so the song Lyrion says is playing is the one being heard
        rate, lead = HERE_RATE, HERE_LEAD
        allowed, last, began, sent = rate * lead, time.time(), time.time(), 0
        print(f"here: {player} opened by {(self.headers.get('User-Agent') or '')[:80]!r} range={self.headers.get('Range')!r}", flush=True)
        try:
            self.wfile.write(quiet)  # something to play at once, before Lyrion sends: a browser waits on a silent stream
            self.wfile.flush()
            while True:
                chunk = up.read(8192)
                if not chunk:
                    break
                while True:
                    now = time.time()
                    allowed, last = min(rate * lead, allowed + (now - last) * rate), now
                    if allowed >= len(chunk):
                        break
                    time.sleep(0.05)
                allowed -= len(chunk)
                self.wfile.write(chunk)
                self.wfile.flush()
                sent += len(chunk)
        except Exception as e:
            print(f"here: {player} stopped listening ({type(e).__name__})", flush=True)
        finally:
            up.close()
            print(f"here: {player} closed after {time.time() - began:.0f} s, {sent // 1000} kB sent", flush=True)

    def turntable_stream(self, mp3=False):
        """The turntable, live, for any player in the house: lossless FLAC (or MP3 for a player that wants it), from
        the moment it's asked for until the player hangs up."""
        import subprocess
        self.send_response(200)
        for h, v in (("Content-Type", "audio/mpeg" if mp3 else "audio/flac"), ("Cache-Control", "no-store"), ("Connection", "close"), ("icy-name", "The turntable")):
            self.send_header(h, v)
        self.end_headers()
        self.close_connection = True
        enc = subprocess.Popen(["ffmpeg", "-v", "quiet", "-f", "s16le", "-ar", str(turntable.SR), "-ac", str(turntable.CH), "-i", "-"]
                               + (["-c:a", "libmp3lame", "-b:a", "320k", "-f", "mp3"] if mp3 else ["-c:a", "flac", "-f", "flac"]) + ["-"],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        q, stop = [], threading.Event()
        EAR.streams.append(q)

        def feed():
            silence = bytes(turntable.BLOCK * turntable.CH * 2)
            while not stop.is_set():
                blocks, q[:] = q[:], []
                try:
                    enc.stdin.write(b"".join(blocks) if blocks else (silence if not EAR.connected else b""))
                    enc.stdin.flush()
                except Exception:
                    break
                time.sleep(1 / 30)
        threading.Thread(target=feed, daemon=True).start()
        try:
            while True:
                got = enc.stdout.read1(16384) if hasattr(enc.stdout, "read1") else enc.stdout.read(4096)
                if not got:
                    break
                self.wfile.write(got)
        except Exception:
            pass
        finally:
            stop.set()
            EAR.streams.remove(q)
            enc.kill()

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    # asked to stop (docker stop, systemctl stop): stop now. As a container's first process it would otherwise ignore
    # the request and be killed ten seconds later
    __import__("signal").signal(15, lambda *a: sys.exit(0))
    load_settings()
    setup()
    reach_lms()
    detect()
    chosen_photos.update(kv_get("artist-photos", {}))
    start_recorder()
    start_turntable()
    lapsed_local_artwork()
    for job in (lambda: (replaygain_captures(), mark_captures()), lambda: MB_EXTRAS and threading.Thread(target=vet_kept_similar, name="vetting", daemon=True).start(), lambda: threading.Thread(target=recheck_namesakes, name="namesakes", daemon=True).start(), lambda: (carry_ratings(), retire_hearts()), stall_watch, lyrion_pictures_loop, kexp_loop, home_loop, library_loop, crawler, watcher, warmer, trim_pictures, sweeper, shelf_keeper, autoplay_keeper, autoplay_fetcher, sound_loop, refresh_rgs_loop, backups_loop, radio_events, update_loop, discogs_loop, morning_loop, scrobble_loop, vinyl_qobuz_loop):
        threading.Thread(target=job, name=job.__name__, daemon=True).start()
    threading.Thread(target=credits_loop, name="credits", daemon=True).start()
    threading.Thread(target=trailcam_beacon, name="trailcam-beacon", daemon=True).start()
    threading.Thread(target=lifedates_loop, name="credits", daemon=True).start()  # stands aside at MusicBrainz as the credits pass does
    threading.Thread(target=genres_loop, name="credits", daemon=True).start()  # stands aside at MusicBrainz as the credits pass does  # the name mb_get knows: it stands aside for someone waiting
    ThreadingHTTPServer((BIND, PORT), Handler).serve_forever()
