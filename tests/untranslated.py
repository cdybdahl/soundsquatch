#!/usr/bin/env python3
"""Every page opened in another language (as pages.py opens them), and the app's own English still on screen listed:
each piece of text (and button label, placeholder) that is word for word in app.js, where a translation would have
changed it. Names, titles and genres come from the music, not the app, so they aren't listed.

    python3 tests/untranslated.py --lang nl                 # the test rig
    python3 tests/untranslated.py --lang nl --url http://sasquatch:8097 --house"""
import argparse
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, "tests"))
import pages  # noqa: E402

TEXTS = r"""(function () {
  const v = document.querySelector("#main > .view:not([hidden])"), out = [];
  const roots = [v, document.getElementById("bar"), document.getElementById("rail")].filter(Boolean);
  roots.forEach(root => {
    const tw = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    for (let n = tw.nextNode(); n; n = tw.nextNode()) {
      const t = n.nodeValue.replace(/\s+/g, " ").trim();
      if (t && n.parentElement && n.parentElement.offsetParent !== null) out.push(t);
    }
    root.querySelectorAll("[aria-label],[placeholder],[title]").forEach(e => ["aria-label", "placeholder", "title"].forEach(a => { const t = e.getAttribute(a); if (t) out.push(t.trim()); }));
  });
  return { hash: location.hash, texts: out, links: v ? Array.from(v.querySelectorAll("a[href^='#/']")).map(a => a.getAttribute("href")) : [] };
})()"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lang", required=True)
    ap.add_argument("--url", default="http://sasquatch:8098")
    ap.add_argument("--house", action="store_true")
    ap.add_argument("--port", type=int, default=9341)
    a = ap.parse_args()
    code = open(os.path.join(HERE, "app", "app.js")).read() + open(os.path.join(HERE, "app", "index.html")).read()
    base = a.url.rstrip("/")
    b = pages.Browser(a.port)
    found = {}
    try:
        for look in ("classic", "magazine"):
            b.call("Emulation.setDeviceMetricsOverride", width=1400, height=1000, deviceScaleFactor=1, mobile=False)
            b.call("Page.navigate", url=f"{base}/?lang={a.lang}&look={look}#/")
            time.sleep(8)
            todo, seen, done = list(pages.TABS) + ["#/settings/device", "#/settings/discover", "#/settings/house", "#/settings/help"], set(), set()
            while todo:
                h = todo.pop(0)
                k = pages.kind_of(h)
                if h in done or (k in seen and h not in pages.TABS and not h.startswith("#/settings")) or (a.house and k == "away"):
                    continue
                done.add(h)
                seen.add(k)
                b.js(f"location.hash = {json.dumps(h)}")
                time.sleep(3.5)
                st = b.js(TEXTS) or {}
                b.drain()
                for t in st.get("texts") or []:
                    if len(re.findall(r"[A-Za-z]", t)) < 3 or not re.search(r"[a-z]{2}", t):
                        continue
                    # the app's English, as written in its code: between tags, in quotes, or after an icon
                    if re.search(r'(>\s*|"|\}\s)' + re.escape(t) + r'(\s*<|"|\s*\$)', code):
                        found.setdefault(t, set()).add(f"{look} {k}")
                for x in st.get("links") or []:
                    kx = pages.kind_of(x)
                    if kx not in seen and x not in done and not pages.EMPTY_LINK.match(x) and not (a.house and kx == "away"):
                        todo.append(x)
    finally:
        b.close()
    for t in sorted(found):
        print(f"{t!r}\t{', '.join(sorted(found[t]))}")
    print(f"{len(found)} pieces of the app's English on screen in {a.lang}", file=sys.stderr)


if __name__ == "__main__":
    main()
