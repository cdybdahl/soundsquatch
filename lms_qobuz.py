#!/usr/bin/env python3
"""Qobuz from the Music page: its releases searched, played in a room, or added to the library, through Lyrion's Qobuz
plugin (which already holds the house's Qobuz sign-in), so the dashboard needs no Qobuz account of its own.

  lms_qobuz.py search TERM PLAYER             the first releases Qobuz finds for TERM (base64 of UTF-8); the plugin will
                                              only answer on behalf of a player, so a room is named
  lms_qobuz.py play TERM PLAYER INDEX         play the INDEXth of those releases in PLAYER (a Lyrion player's MAC)
  lms_qobuz.py queue TERM PLAYER INDEX        the same, queued after what is playing
  lms_qobuz.py keep TERM PLAYER INDEX         add it to the library: a Qobuz favourite, from the release's own menu ("Add
                                              Release '...' to Qobuz favorites"; a track's menu, as lms_keep_album.py uses,
                                              needs a track Lyrion has met, and a release found here has none)
  lms_qobuz.py artist NAME PLAYER             an artist's page: Qobuz's short biography, every release (grouped as its
                                              artist page groups them), similar artists, Qobuz's picture and what the
                                              listening log has heard of them
  lms_qobuz.py wiki NAME PLAYER               the artist's longer story (Wikipedia, through Music & Artist Information)
  lms_qobuz.py aplay|aqueue|akeep NAME PLAYER INDEX   play, queue or add the INDEXth release of the artist's page

The plugin's menus are walked as an app walks them: its Search, a new search for TERM, then Releases. Each command
searches again, since the plugin's item ids belong to the search that made them, and the order of the results is stable
from one search to the next. Prints JSON for the dashboard: search {"releases": [{"i", "artist", "album", "cover"}]};
play and queue {"result": "playing"|"queued", "album"}; keep as lms_keep_album.py does; or {"error"}.

Qobuz files same-named artists under one (Karate the Boston band, a Russian rapper, a Korean act), so an artist's page
keeps only the releases MusicBrainz credits to the right one: of MusicBrainz's artists named just so, the one whose
releases best match the albums on the shelves, then Qobuz's list. A release stays when its title, or a side of a split
title ("Cherry Coke b/w The Schwinn"), matches one of theirs (or one holds the other: "Frigid Stars" in "Frigid Stars LP"),
or it is on the shelves. An artist MusicBrainz cannot place
keeps everything. MusicBrainz's answers are kept a month (MB_CACHE); it asks for a second between requests.
Uses only the standard library, so it runs inside the Home Assistant container.
"""
import base64
import hashlib
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lms_keep_album import PLAYER, rpc  # noqa: E402
import match  # noqa: E402

LIMIT = 24  # releases a search shows
LOG = os.environ.get("LISTENING_URL", "")  # a listening log's own server, when the house runs one (standalone use only)
MB = "https://musicbrainz.org/ws/2/"
MB_CACHE = os.environ.get("MB_CACHE", "/tmp/lms_qobuz_mb")  # outside /config: nothing for the repo to see
# MusicBrainz asks every app to say who it is and how to reach its makers: "Name/version ( contact )"
MB_AGENT = {"User-Agent": "Soundsquatch/1.0 ( https://github.com/cdybdahl/soundsquatch )", "Accept": "application/json"}


def releases(term, player):
    """The releases a search for term finds: [(the plugin's item id, name, cover, path)]. Releases are the first of the
    search's sections (0.0 is a new search, its .0 the releases); asked for in one step, the ids it hands back open the
    release when asked again with the same search, where a step at a time nests the search into the ids and they open
    nothing. The path is the release's place from the top (0.0.0.N), for a step into its own menu (favourite)."""
    got = rpc(player, "qobuz", "items", "0", str(LIMIT), "item_id:0.0.0", f"search:{term}").get("loop_loop") or []
    return None, [(x.get("id"), x.get("name") or "", x.get("image") or "", f"0.0.0.{n}") for n, x in enumerate(got)]


def same_name(a, b):
    """Two spellings of one artist's name: no case, accents, punctuation or leading "The", "&" as "and", the words in any
    order ("Wilco & Billy Bragg"), and a slip of a letter or two in a longer name ("Amiee Mann")."""
    import difflib
    import unicodedata
    def words(s):
        s = s.lower().replace("&", " and ").translate(str.maketrans({"ø": "o", "æ": "ae", "ß": "ss", "ł": "l", "đ": "d"}))
        s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))
        return [w for w in re.findall(r"[a-z0-9]+", re.sub(r"^\s*the\s+", "", s)) if w != "and"]
    x, y = words(a), words(b)
    if not x or not y:
        return False
    if sorted(x) == sorted(y):
        return True
    j, k = "".join(x), "".join(y)
    return len(x) == len(y) and len(j) == len(k) >= 8 and difflib.SequenceMatcher(None, j, k).ratio() >= 0.88  # letters swapped or changed, none added


def artist_page(name, player):
    """The artist's page on Qobuz: (its place among the search's artists, its name, its picture, {section name: item id}),
    the artist being the one named just so (else none). As with releases, each part is asked for in one step from
    the top of a new search (0.0.1 its artists, 0.0.1.A the artist, 0.0.1.A.K a section), which keeps the ids usable."""
    found = rpc(player, "qobuz", "items", "0", "10", "item_id:0.0.1", f"search:{name}").get("loop_loop") or []
    if not found:
        return None
    named = [n for n, x in enumerate(found) if same_name(x.get("name") or "", name)]
    if not named:  # nobody of that name: none (better no story than someone else's)
        return None
    # several of the name (three Placebos: the London band, Marc Moulin's Belgian one, another): the house's one
    at = named[0] if len(named) == 1 else whose(name, [(n, lambda n=n: [split(r[2])[1] for r in artist_releases(name, player, (n, name, "", page_sections(n, name, player)))]) for n in named])
    return at, found[at].get("name") or name, found[at].get("image") or "", page_sections(at, name, player), named[0] if at != named[0] else None


def page_sections(at, name, player):
    """The sections of the search's artist at that place: {section name: item id}."""
    parts = rpc(player, "qobuz", "items", "0", "10", f"item_id:0.0.1.{at}", f"search:{name}").get("loop_loop") or []
    sections = {x.get("name"): f"0.0.1.{at}.{k}" for k, x in enumerate(parts)}
    if len(parts) >= 4 and "Releases" not in sections:  # a Lyrion in another language: the page's sections by their places
        sections.update({s: f"0.0.1.{at}.{k}" for k, s in enumerate(("Releases", "Songs", "Biography", "Similar Artists"))})
    return sections


def chosen(name):
    """The titles of the MusicBrainz artist the house chose for the name (Who this is); Soundsquatch sets this."""
    return set()


def wanted_titles(name):
    """What says who the house means by a name: its own albums of that name's, and the chosen artist's records."""
    return shelved(name) | chosen(name)


def whose(name, candidates):
    """Which of a streaming service's artists of one name is the house's: candidates [(the artist, a function giving
    their release titles)] in the service's order; the one with most of the house's titles (wanted_titles). The house
    knowing none of theirs (an artist only browsed to), the service's first, its best known."""
    want = wanted_titles(name)
    best, top = candidates[0][0], 0
    if want:
        for who, titles in candidates:
            got = len(want & set().union(*[sides(t) | old_sides(t) for t in titles()] or [set()]))
            if got > top:
                best, top = who, got
    return best


def artist_releases(name, player, page):
    """Every release on the artist's page, [(item id, group, name, cover, path)]: the page's headers ("Albums (14)") are
    groups; the path, its place from the top, as releases' (headers count in it)."""
    if not page[3].get("Releases"):
        return []
    got = rpc(player, "qobuz", "items", "0", "300", f"item_id:{page[3]['Releases']}", f"search:{name}").get("loop_loop") or []
    out, group = [], "Releases"
    for n, x in enumerate(got):
        if x.get("type") == "header":
            group = re.sub(r"\s*\(\d+\)$", "", x.get("name") or "")
        else:
            out.append((x.get("id"), group, x.get("name") or "", x.get("image") or "", f"{page[3]['Releases']}.{n}"))
    return out


def plain(title):
    """A title as releases are matched: no case or accents, no (Deluxe Edition) or [Remastered] asides, "&" as "and",
    Volume and Vol. alike, letters only (match.py)."""
    return match.plain(title)


def sides(title):
    """A title and, for a split one ("A b/w B", "A / B"), each side of it."""
    parts = re.split(r"\s+b/w\s+|\s*/\s*|\s+-\s+", title or "", flags=re.I)
    return {plain(t) for t in [title] + parts if len(plain(t)) >= 3}


def mb_get(path, **query):
    with urllib.request.urlopen(urllib.request.Request(MB + path + "?" + urllib.parse.urlencode(dict(query, fmt="json")), headers=MB_AGENT), timeout=15) as r:
        time.sleep(1.05)  # MusicBrainz's one request a second
        return json.load(r)


def mb_namesakes(name):
    """How many MusicBrainz artists are named just so (there are 22 Rexes); a month."""
    path = os.path.join(MB_CACHE, "n-" + hashlib.sha1(name.lower().encode()).hexdigest() + ".json")
    try:
        if time.time() - os.path.getmtime(path) < 30 * 86400:
            with open(path) as f:
                return json.load(f)
    except OSError:
        pass
    n = sum(1 for a in mb_get("artist", query=f'artist:"{name}"', limit=100).get("artists", []) if (a.get("name") or "").lower() == name.lower())
    os.makedirs(MB_CACHE, exist_ok=True)
    with open(path + ".tmp", "w") as f:
        json.dump(n, f)
    os.replace(path + ".tmp", path)
    return n


def mb_releases(name, kept_only=False):
    """Every MusicBrainz artist named just so, with the titles of their releases: [(id, what they are, {titles})]; a month.
    kept_only: only what is kept (None when nothing is), MusicBrainz not asked."""
    path = os.path.join(MB_CACHE, hashlib.sha1(name.lower().encode()).hexdigest() + ".json")
    try:
        if time.time() - os.path.getmtime(path) < 30 * 86400:
            with open(path) as f:
                return [(i, d, set(t)) for i, d, t in json.load(f)]
    except OSError:
        pass
    if kept_only:
        return None
    found = [a for a in mb_get("artist", query=f'artist:"{name}"', limit=10).get("artists", []) if a.get("name", "").lower() == name.lower()][:4]
    out = []
    for a in found:
        titles, offset = set(), 0
        while offset < 400:
            got = mb_get("release-group", artist=a["id"], limit=100, offset=offset)
            for g in got.get("release-groups", []):
                titles |= sides(g.get("title"))
            offset += 100
            if offset >= got.get("release-group-count", 0):
                break
        out.append((a["id"], a.get("disambiguation", ""), titles))
    os.makedirs(MB_CACHE, exist_ok=True)
    with open(path + ".tmp", "w") as f:
        json.dump([(i, d, sorted(t)) for i, d, t in out], f)
    os.replace(path + ".tmp", path)
    return out


def shelved(name):
    """The titles of the artist's albums on the shelves (Lyrion's library)."""
    got = rpc("", "artists", "0", "20", f"search:{name}").get("artists_loop") or []
    titles = set()
    for a in got:
        if (a.get("artist") or "").lower() == name.lower():
            for al in rpc("", "albums", "0", "500", f"artist_id:{a['id']}", "tags:l").get("albums_loop") or []:
                titles |= sides(al.get("album")) | old_sides(al.get("album"))  # both ways, to meet MusicBrainz's kept titles (theirs)
    return titles


VET_HERE = True  # standalone, the releases are kept to the artist's own here; Soundsquatch turns this off and does it itself


def theirs(name, releases):
    """The releases that are the artist's own (see the top): the same list, less what belongs to their namesakes."""
    try:
        candidates = mb_releases(name)
    except Exception:
        return releases  # MusicBrainz not answering: everything, as Qobuz has it
    own = shelved(name)
    first = releases[0][1] if releases else ""  # the page's first group is its albums, whatever the language calls them
    albums = set().union(*[sides(r[2]) for r in releases if r[1] == "Albums" or r[1] == first]) if releases else set()
    score = lambda c: (len(c[2] & own), len(c[2] & albums))
    best = max(candidates, key=score, default=None)
    if not best or sum(score(best)) < 2:
        return releases  # MusicBrainz can't place them: everything
    keep = best[2] | own
    same = lambda a, b: a == b or (min(len(a), len(b)) >= 6 and (a in b or b in a))  # "Frigid Stars" is "Frigid Stars LP"
    # MusicBrainz's titles are kept a month as they were made then: until 2027-01 some were made the old way (accents
    # and Volume as they were), so a title is looked for both ways
    return [r for r in releases if any(same(a, b) for a in sides(split(r[2])[1]) | old_sides(split(r[2])[1]) for b in keep)]


def old_sides(title):
    """sides() as titles were made before match.py (to 0.17): for MusicBrainz's titles kept from then (see theirs)."""
    old = lambda t: re.sub(r"[^a-z0-9]", "", re.sub(r"[(\[].*?[)\]]", "", (t or "").lower()).replace("&", "and"))
    parts = re.split(r"\s+b/w\s+|\s*/\s*|\s+-\s+", title or "", flags=re.I)
    return {old(t) for t in [title] + parts if len(old(t)) >= 3}


def heard(name):
    """What the listening log has heard of an artist, or {} if it is not answering."""
    if not LOG:
        return {}
    try:
        with urllib.request.urlopen(f"{LOG}/artist?name={urllib.parse.quote(name)}", timeout=5) as r:
            return json.load(r)
    except Exception:
        return {}


def artist_sheet(name, player):
    page = artist_page(name, player)
    if not page:
        return {"error": "Qobuz knows no such artist"}
    _, title, img, parts, first = page
    every = artist_releases(name, player, page)  # its numbering is the one aplay, aqueue and akeep go by
    own = {r[0] for r in (theirs(title, every) if VET_HERE else every)}  # Soundsquatch vets them itself (vet_releases)
    bio, similar = page_story(parts, name, player)
    if first is not None:  # a namesake: Qobuz gives some the first one's story (word for word) and similar artists (most
        # of the same, in another order: made by the name) — the Belgian Placebo the London band's; those are the first one's
        bio0, similar0 = page_story(page_sections(first, name, player), name, player)
        bio = "" if bio and bio == bio0 else bio
        ours, theirs = {x.get("name") for x in similar}, {x.get("name") for x in similar0}
        similar = [] if ours and len(ours & theirs) * 2 >= len(ours) else similar
    photo = cover(img).replace("/covers/small/", "/covers/medium/")  # Qobuz's own; Music & Artist Information's photo lookup hangs as often as not
    out = {"name": title, "bio": bio.strip(), "photo": photo, "heard": heard(title),
           "releases": [{"i": i, "group": g, "artist": split(n)[0], "album": split(n)[1], "cover": cover(c)} for i, (item, g, n, c, _) in enumerate(every) if item in own],
            "similar": [{"name": x.get("name") or "", "image": cover(x.get("image") or "")} for x in similar if x.get("name")]}
    if VET_HERE:
        out["shared"] = len(own) < len(every)  # other artists' releases on it: namesakes, one page (Soundsquatch: vet_releases says)
    return out


def page_story(parts, name, player):
    """An artist page's biography and similar artists."""
    bio = ""
    if parts.get("Biography"):
        got = rpc(player, "qobuz", "items", "0", "1", f"item_id:{parts['Biography']}", f"search:{name}").get("loop_loop") or []
        bio = (got[0].get("name") if got else "") or ""
    similar = (rpc(player, "qobuz", "items", "0", "24", f"item_id:{parts['Similar Artists']}", f"search:{name}").get("loop_loop") or []) if parts.get("Similar Artists") else []
    return bio, similar


def top_songs(name, player, n=3):
    """An artist's best-known songs: the first n of the Songs section of their Qobuz page (most played first) that
    stream and are theirs (a shared page's namesakes' left out), one of each title: [{title, album, url, cover}]."""
    page = artist_page(name, player)
    if not page or not page[3].get("Songs"):
        return []
    who, out, seen = page[1], [], set()
    for x in rpc(player, "qobuz", "items", "0", "40", f"item_id:{page[3]['Songs']}", f"search:{name}", "want_url:1").get("loop_loop") or []:
        nm, url = (x.get("name") or "").lstrip("* ").strip(), x.get("url") or ""
        m = re.match(r"(.+) by (.+?) from (.+)$", nm)
        if not url or not m or not (same_name(m.group(2), who) or same_name(m.group(2), name)):
            continue  # a song Qobuz won't stream (marked *), or someone else's
        k = plain(re.sub(r"\s+-\s+.*$", "", m.group(1)))  # "Song - Remastered 2011" is Song
        if k in seen:
            continue
        seen.add(k)
        out.append({"title": m.group(1), "album": m.group(3), "url": url, "cover": cover(x.get("image") or "")})
        if len(out) >= n:
            break
    return out


def namesakes(name, player):
    """How many of the search's artists are named just so (three Placebos: 3)."""
    found = rpc(player, "qobuz", "items", "0", "10", "item_id:0.0.1", f"search:{name}").get("loop_loop") or []
    return sum(1 for x in found if same_name(x.get("name") or "", name))


def top_songs_sure(name, player, n=3):
    """top_songs, only when there's no doubt whose they are: an artist the house has no records of (Squatchmix's new
    ones) and several of that name on Qobuz could be any of them (Hammock, Idaho, Spokane), so none."""
    if not wanted_titles(name) and namesakes(name, player) > 1:
        return []
    return top_songs(name, player, n)


def songs(term, player, n=20):
    """Songs a search finds on Qobuz (the search's third section, 0.0.2), one of each title by each artist, none it
    won't stream (marked *): [{title, artist, album, url, cover}]. A song's name is "Title by Artist from Album"."""
    out, seen = [], set()
    for x in rpc(player, "qobuz", "items", "0", "50", "item_id:0.0.2", f"search:{term}", "want_url:1").get("loop_loop") or []:
        nm, url = (x.get("name") or "").strip(), x.get("url") or ""
        m = re.match(r"(.+) by (.+?) from (.+)$", nm)
        if not url or not m or nm.startswith("*"):
            continue
        k = plain(re.sub(r"\s+-\s+.*$", "", re.sub(r"\s*[(\[].*?[)\]]", "", m.group(1)))) + "|" + plain(m.group(2))  # "Song (2004 Remaster)" is Song
        if k in seen:
            continue
        seen.add(k)
        out.append({"title": m.group(1).strip(), "artist": m.group(2).strip(), "album": m.group(3).strip(), "url": url, "cover": cover(x.get("image") or "")})
        if len(out) >= n:
            break
    return out


def cover(img):
    """The cover's own address on Qobuz, out of Lyrion's image proxy, so it loads wherever the page is read."""
    m = re.match(r"^/imageproxy/([^/]+)/", img)
    return urllib.parse.unquote(m.group(1)) if m else ""


def album_id(img):
    """Qobuz's own id for a release, from its cover's address (…/images/covers/wa/fk/gt2xqlvjffkwa_600.jpg, through
    Lyrion's image proxy or not): what identifies it exactly, whatever the plugin calls it. None when it isn't Qobuz's."""
    m = re.search(r"/images/covers/[^/]+/[^/]+/([A-Za-z0-9]+)_[a-z0-9]+\.jpg", urllib.parse.unquote(img or ""))
    return m.group(1) if m else None


def real_title(title):
    """A release's title as Qobuz has it, without what the plugin adds to its name: " (Hi-Res)" (every language
    has it so), the year on a line of its own, " [E]", " [AI]", and the "* " of one not streamable. Qobuz's search knows
    none of them: "Solar Fields Ourdom (Hi-Res)" finds nothing."""
    t = re.sub(r"\s*\n\(\d{4}\)", "", title or "")
    t = re.sub(r"^\*\s+", "", t)
    for _ in range(3):  # in the order the plugin adds them, from the end
        t = re.sub(r"\s+(?:\[E\]|\[AI\]|\(Hi-Res\))$", "", t)
    return t.strip()


def split(name):  # "Mogwai - The Bad Fire" → ("Mogwai", "The Bad Fire")
    artist, _, album = name.partition(" - ")
    return (artist, album) if album else ("", name)


def main(args):
    if len(args) < 2:
        return {"error": "usage: search|play|queue|keep TERM PLAYER [INDEX]"}
    try:
        term = base64.b64decode(args[1], validate=True).decode("utf-8").strip()[:120]
    except ValueError:
        return {"error": "the search is not base64"}
    if not term:
        return {"error": "nothing to search for"}
    if len(args) < 3 or not PLAYER.match(args[2]):
        return {"error": "no such player"}
    if args[0] == "artist":
        return artist_sheet(term, args[2])
    if args[0] == "wiki":
        return {"wiki": (rpc("", "musicartistinfo", "biography", f"artist:{term}").get("biography") or "").strip()}
    if args[0] in ("aplay", "aqueue", "akeep"):  # a release from the artist's page: as a search's, from there on
        page = artist_page(term, args[2])
        found = [(i, n, c, p) for i, g, n, c, p in artist_releases(term, args[2], page)] if page else []
        args = [args[0][1:]] + args[1:]
    else:
        rel, found = releases(term, args[2])
    if args[0] == "search":  # the releases, and the artists (the search's second section, 0.0.1)
        people = rpc(args[2], "qobuz", "items", "0", "12", "item_id:0.0.1", f"search:{term}").get("loop_loop") or []
        return {"releases": [{"i": i, "artist": split(n)[0], "album": split(n)[1], "cover": cover(img)} for i, (_, n, img, _p) in enumerate(found)],
                "artists": [{"name": x.get("name") or "", "image": cover(x.get("image") or "")} for x in people if x.get("name")]}
    if len(args) < 4 or not args[3].isdigit() or int(args[3]) >= len(found):
        return {"error": "no such release"}
    item, name, _, path = found[int(args[3])]
    artist, album = split(name)
    if args[0] in ("play", "queue"):
        rpc(args[2], "qobuz", "playlist", "play" if args[0] == "play" else "add", f"item_id:{item}", f"search:{term}")
        return {"result": "playing" if args[0] == "play" else "queued", "album": album, "artist": artist}
    if args[0] == "keep":  # the release's own menu: "Remove Release" there means a favourite already
        entries = rpc(args[2], "qobuz", "items", "0", "60", f"item_id:{path}", f"search:{term}").get("loop_loop") or []
        names = [x.get("name") or "" for x in entries]
        if any(n.startswith("Remove Release ") for n in names):
            return {"result": "already", "album": album, "artist": artist}
        add = next((k for k, n in enumerate(names) if n.startswith("Add Release ")), None)
        if add is None:
            return {"error": "Lyrion's Qobuz menu offers no Add Release for this release"}
        rpc(args[2], "qobuz", "items", "0", "10", f"item_id:{path}.{add}", f"search:{term}")  # opening the entry is what adds it
        rpc("", "rescan", "onlinelibrary")
        return {"result": "added", "album": album, "artist": artist}
    return {"error": "unknown command"}


if __name__ == "__main__":
    try:
        out = main(sys.argv[1:])
    except Exception as e:  # the dashboard is told, whatever went wrong
        out = {"error": f"{type(e).__name__}: {e}"[:200]}
    print(json.dumps(out, ensure_ascii=False))
