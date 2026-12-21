#!/usr/bin/env python3
"""Before a release: every kind of page opened in a real browser, in both looks, at a desktop's size and a phone's, and
anything wrong with it said. Not a unit test (check.py doesn't run it): it needs a running Soundsquatch and Chrome.

What counts as wrong on a page:
  - a script error, or an error written to the console
  - a request of Soundsquatch's own that failed (400 and up)
  - one of the app's own words for failing on the page ("Couldn't reach the artist desk", "The presses jammed", "… didn't
    answer"), or a page left empty
  - a link that goes nowhere: an artist, album, genre… link with no name or id, or "undefined" / "null" in it
    (0.18.2 shipped with every artist link "#/artist/")

The pages are found the way a person finds them: from the tabs, then one of each kind of link they hold (an album, an
artist, a genre, a label, a person, a show, a record, an album off the shelves, a playlist…), and the same from those.
A kind not reached is listed, so a missing one is seen rather than passed over.

Run it against the test rig (rig.sh puts this tree there first):
    ./rig.sh && python3 tests/pages.py                    # http://sasquatch:8098, the default
    python3 tests/pages.py --url http://sasquatch:8097 --house
--house: the house's own Soundsquatch; pages that note what was explored there (an album off the shelves, an artist not
on them) are left out, so the check leaves nothing behind. Exit status 1 when anything is wrong."""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request

try:
    import websocket  # websocket-client
except ImportError:
    sys.exit("pages.py needs websocket-client: pip install websocket-client")

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
MA = False  # Music Assistant is the music server (from its settings)
SPOKEN = False  # the house has podcasts or audiobooks (Music Assistant's): their tab, and a podcast's page from it
TABS = ["#/", "#/albums", "#/vinyl", "#/artists", "#/genres", "#/playlists", "#/stations", "#/history", "#/settings", "#/search", "#/found", "#/missing", "#/removed", "#/fixes", "#/lyrion", "#/spoken", "#/queue"]
KINDS = ["discover", "albums", "album", "away", "artist", "artists", "genres", "genre", "label", "person", "show", "record", "vinyl",
         "playlists", "playlist", "history", "settings", "search", "found", "missing", "removed", "fixes", "lms", "lyrion", "spoken", "podcast"]
FAILING = re.compile(r"Couldn't reach|Couldn't load|presses jammed|didn't answer|isn't answering|went wrong|knocked twice", re.I)
# a link that names nothing: "#/artist/", "#/album/undefined", "#/genre/null"
EMPTY_LINK = re.compile(r"^#/(artist|album|genre|label|person|show|record|playlist|away|podcast)/(undefined|null|NaN)?$")
SIZES = [("desktop", 1400, 1000, False), ("ipad portrait", 820, 1180, True), ("ipad landscape", 1180, 820, True), ("phone", 390, 844, True)]  # the iPad both ways: it sits between the desktop and the phone, where the narrower layouts begin


class Browser:
    def __init__(self, port):
        self.chrome = subprocess.Popen([CHROME, "--headless=new", f"--remote-debugging-port={port}", f"--user-data-dir={tempfile.mkdtemp()}",
                                        "--window-size=1400,1000", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json"))
                break
            except Exception:
                time.sleep(0.2)
        self.ws = websocket.create_connection([t for t in tabs if t["type"] == "page"][0]["webSocketDebuggerUrl"], timeout=120)
        self.n, self.events = 0, []
        for m in ("Page.enable", "Runtime.enable", "Network.enable"):
            self.call(m)

    def call(self, method, **params):
        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        while True:
            r = json.loads(self.ws.recv())
            if "method" in r:
                self.events.append(r)
            if r.get("id") == self.n:
                return r

    def js(self, expr):
        r = self.call("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
        return r.get("result", {}).get("result", {}).get("value")

    def drain(self):
        self.call("Runtime.evaluate", expression="0")
        ev, self.events = self.events, []
        return ev

    def close(self):
        self.chrome.terminate()
        try:
            self.chrome.wait(timeout=10)  # gone, and its port free, before another starts on it
        except Exception:
            self.chrome.kill()


def problems_in(events, base):
    out = []
    for e in events:
        m, p = e["method"], e["params"]
        if m == "Runtime.exceptionThrown":
            d = p["exceptionDetails"]
            out.append("script error: " + ((d.get("exception") or {}).get("description") or d.get("text") or "")[:240])
        elif m == "Runtime.consoleAPICalled" and p["type"] == "error":
            out.append("console error: " + " ".join(str(a.get("value", a.get("description", ""))) for a in p["args"])[:240])
        elif m == "Network.responseReceived":
            u, st = p["response"]["url"], p["response"]["status"]
            if u.startswith(base) and st >= 400 and not (st == 404 and re.match(r"/(img|cover|artist-photo)", u[len(base):])):  # a picture that isn't there: the app draws without it
                out.append(f"request failed: {st} {u[len(base):][:160]}")
    return out


PAGE_STATE = r"""(function () {
  const v = document.querySelector("#main > .view:not([hidden])");
  if (!v) return { empty: true, text: "", links: [], hash: location.hash };
  const links = Array.from(v.querySelectorAll("a[href^='#/']")).map(a => a.getAttribute("href"));
  const loose = typeof A !== "undefined" && A.artistInfo ? n => A.artistInfo.has(ak(n)) : () => true;
  return { hash: location.hash, text: v.innerText.slice(0, 20000) + (v.querySelector("iframe") ? " [a page of Lyrion's own, framed]" : ""), links: links,
           offShelf: links.filter(h => /^#\/artist\//.test(h) && !loose(decodeURIComponent(h.slice(9)))) };
})()"""


# anything that runs past the screen's edge (0.20's Now Playing queue on an iPhone): the page scrolling sideways, or a
# box sticking out of it. A rail made to scroll sideways (overflow-x auto) or a box that clips its content is fine:
# what's inside it is measured against it, not the screen. Only the outermost box sticking out is named.
TOO_WIDE = r"""(function (root) {
  const vw = document.documentElement.clientWidth, out = [];
  if (document.documentElement.scrollWidth > vw + 1) out.push("the page scrolls sideways (" + document.documentElement.scrollWidth + "px on a " + vw + "px screen)");
  // a layer of its own (Now Playing) can scroll sideways while the page doesn't: its blurred backdrop did, on an iPhone
  if (root !== document.documentElement && root.scrollWidth > root.clientWidth + 1 && getComputedStyle(root).overflowX !== "hidden")
    out.push(name0(root) + " scrolls sideways (" + root.scrollWidth + "px in " + root.clientWidth + "px)");
  const name0 = e => e.tagName.toLowerCase() + (e.id ? "#" + e.id : "");
  const name = e => e.tagName.toLowerCase() + (e.id ? "#" + e.id : "") + (typeof e.className === "string" && e.className.trim() ? "." + e.className.trim().split(/\s+/).slice(0, 3).join(".") : "");
  const walk = (e, l, r, inside) => {  // art cropped by its box (a blurred backdrop, a hero) is meant: only content is counted
    for (const c of e.children) {
      const s = getComputedStyle(c);
      if (s.display === "none" || s.visibility === "hidden" || s.position === "fixed" || c.closest("[hidden]")) continue;
      const b = c.getBoundingClientRect();
      if (b.width > 1 && b.height > 1 && (b.right > r + 1 || b.left < l - 1) && !(inside && /^(IMG|CANVAS|VIDEO|PICTURE)$/.test(c.tagName))) {
        out.push(name(c) + " runs " + Math.round(Math.max(b.right - r, l - b.left)) + "px past " + (inside || "the screen") + " (" + (c.innerText || "").trim().slice(0, 40).replace(/\s+/g, " ") + ")");
        continue;
      }
      if (s.overflowX === "auto" || s.overflowX === "scroll") continue;  // a rail made to scroll sideways
      if (s.overflowX === "hidden" || s.overflowX === "clip") walk(c, Math.max(l, b.left), Math.min(r, b.right), "the edge of " + name(c) + ", which cuts it off");
      else walk(c, l, r, inside);
    }
  };
  walk(root, 0, vw);
  return out.slice(0, 8);
})(%s)"""


def kind_of(h):
    parts = h[2:].split("/")
    return parts[0] or "discover"


def run(base, house, port):
    b = None
    wrong, reached = [], set()
    try:
        for look in ("classic", "magazine"):
            for size, w, hgt, mobile in SIZES:
                # a fresh Chrome for each look and size: one session through every page at four sizes gave out on the
                # house's pages (the browser itself went, 2026-12-20)
                if b:
                    b.close()
                    time.sleep(1)
                b = Browser(port)
                before = len(wrong)
                b.call("Emulation.setDeviceMetricsOverride", width=w, height=hgt, deviceScaleFactor=2 if mobile else 1, mobile=mobile)
                b.call("Page.navigate", url=f"{base}/?look={look}#/")
                time.sleep(8)
                b.drain()
                todo, seen_kinds, done = [t for t in TABS if not (MA and t == "#/lyrion") and (SPOKEN or t != "#/spoken")], set(), set()  # no Lyrion page under Music Assistant; podcasts only where there are some
                while todo:
                    h = todo.pop(0)
                    k = kind_of(h)
                    if h in done or (k in seen_kinds and h not in TABS):
                        continue
                    if house and k == "away":
                        continue
                    done.add(h)
                    seen_kinds.add(k)
                    b.js(f"location.hash = {json.dumps(h)}")
                    time.sleep(4 if k in ("artist", "album", "away", "person", "label", "show", "record") else 2.5)
                    st = b.js(PAGE_STATE) or {}
                    where = f"{look}, {size}, {h[:90]}"
                    probs = problems_in(b.drain(), base)
                    if st.get("empty") or len((st.get("text") or "").strip()) < 20:
                        probs.append("the page is empty")
                    m = FAILING.search(st.get("text") or "")
                    if m:
                        line = next((x for x in (st.get("text") or "").split("\n") if m.group(0) in x), m.group(0))
                        probs.append("says: " + line.strip()[:160])
                    bad = sorted({x for x in st.get("links") or [] if EMPTY_LINK.match(x) or "undefined" in x or "/null" in x})
                    if bad:
                        probs.append("links to nothing: " + ", ".join(bad[:6]))
                    if mobile:
                        probs += ["too wide: " + x for x in b.js(TOO_WIDE % 'document.querySelector("#main > .view:not([hidden])") || document.body') or []]
                    wrong += [f"{where}: {p}" for p in probs]
                    reached.add(k)
                    off = set(st.get("offShelf") or [])
                    for x in st.get("links") or []:  # one of each kind it leads to
                        kx = kind_of(x)
                        if kx in seen_kinds or x in done or EMPTY_LINK.match(x):
                            continue
                        if house and (kx == "away" or x in off):
                            continue  # these note what was explored: not at the house
                        todo.append(x)
                if mobile:  # Now Playing, each of its tabs (it is drawn over the page, so it isn't one of the pages above)
                    if b.js("typeof curTrack === 'function' && !!curTrack()"):
                        b.js("openNp()")
                        time.sleep(2)
                        for tab in b.js("[...document.querySelectorAll('#np .np-tabs button[data-v]')].map(x => x.dataset.v)") or []:
                            b.js(f"document.querySelector('#np .np-tabs button[data-v={tab}]').click()")
                            time.sleep(3)
                            wrong += [f"{look}, {size}, Now Playing ({tab}): too wide: {x}" for x in b.js(TOO_WIDE % 'document.querySelector("#np")') or []]
                        b.js("document.querySelector('#np .np-tabs button[data-v=next]').click()")
                        time.sleep(2)
                        sheets = {"Playing through": "document.querySelector('#np .np-q').click()", "each room's volume (rooms played together only)": "volEachSheet()",
                                  "a song's menu": "document.querySelector('#np .qm .qb [data-act=qbMore]').click()", "an album's menu in the queue": "(document.querySelector('#np .qm .qb:not(.single) [data-act=qbMore]') || document.querySelector('#np .qm .qb [data-act=qbMore]')).click()"}  # only sheets that change nothing by opening
                        for what, opener in sheets.items():
                            b.js(f"try {{ {opener} }} catch (e) {{}}")
                            time.sleep(2.5)
                            if b.js("!document.querySelector('#sheet').hidden"):
                                wrong += [f"{look}, {size}, the {what} sheet: too wide: {x}" for x in b.js(TOO_WIDE % 'document.querySelector("#sheet")') or []]
                            else:
                                print(f"{look}, {size}: the {what} sheet didn't open")
                            b.js("closeSheet()")
                            time.sleep(0.5)
                        b.js("closeNp()")
                    else:
                        print(f"{look}, {size}: nothing playing, so Now Playing wasn't looked at")
                print(f"{look}, {size}: looked at{'' if len(wrong) == before else f' ({len(wrong) - before} wrong)'}", flush=True)
    finally:
        if b:
            b.close()
    return wrong, [k for k in KINDS if k not in reached]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--url", default="http://sasquatch:8098", help="the Soundsquatch to check (default: the test rig)")
    ap.add_argument("--house", action="store_true", help="the house's own: leave out pages that note what was explored")
    ap.add_argument("--phone", action="store_true", help="only the phone's size")
    ap.add_argument("--port", type=int, default=9340, help="Chrome's debugging port")
    a = ap.parse_args()
    if not os.path.exists(CHROME):
        sys.exit("pages.py needs Google Chrome")
    base = a.url.rstrip("/")
    try:
        global MA, SPOKEN
        with urllib.request.urlopen(base + "/api/settings", timeout=10) as r:
            got = json.load(r)
        MA, have = got.get("backend") == "ma", got.get("have") or {}
        SPOKEN = (have.get("podcasts") or 0) > 0 or (have.get("audiobooks") or 0) > 0
    except Exception as e:
        sys.exit(f"{base} isn't answering: {e}")
    if a.phone:
        SIZES[:] = [x for x in SIZES if x[0] == "phone"]
    wrong, missed = run(base, a.house, a.port)
    for w in wrong:
        print("WRONG", w)
    if missed:
        print("not reached (nothing on the shelves leads there):", ", ".join(missed))
    print(f"{len(wrong)} wrong" if wrong else "every page reached opened cleanly, in both looks, at every size")
    sys.exit(1 if wrong else 0)


if __name__ == "__main__":
    main()
