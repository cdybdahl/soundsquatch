#!/usr/bin/env python3
"""The app's words, for translating: every T("…") in app/app.js, and every word nn() counts with (its plural forms, as
"#album"). With a language, what its table (app/lang/<code>.json) lacks, as JSON ready to fill in.

    python3 tests/strings.py            # how many words, and each language's share of them
    python3 tests/strings.py nl         # Dutch's missing words, {"English": ""}, to translate and add

test_lang.py checks every table against this list."""
import glob
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LANG_DIR = os.path.join(HERE, "app", "lang")


def js_unescape(s):
    return json.loads('"' + s.replace("\n", "\\n") + '"')


def words():
    """The keys the app looks up: its T("…") words, and "#word" for each word it counts."""
    code = open(os.path.join(HERE, "app", "app.js")).read()
    keys = {js_unescape(m) for m in re.findall(r'\bT\(\s*"((?:[^"\\]|\\.)*)"', code)}
    # T(cond ? "One thing" : "Another"): both are looked up
    for a, b in re.findall(r'\bT\([^()"]*\?\s*"((?:[^"\\]|\\.)*)"\s*:\s*"((?:[^"\\]|\\.)*)"', code):
        keys |= {js_unescape(a), js_unescape(b)}
    page = open(os.path.join(HERE, "app", "index.html")).read()  # the tabs, written in the page (app.js start() looks them up)
    keys |= set(re.findall(r'<a href="#/[^"]*" data-tab="[^"]+"><i data-icon="[^"]+"></i><span>([^<]+)</span>', page))
    keys |= {"#" + w for w in re.findall(r'\bnn\([^,()]*(?:\([^()]*\))?[^,()]*,\s*"([^"]+)"\)', code)}
    return sorted(keys)


def table(code):
    with open(os.path.join(LANG_DIR, code + ".json")) as f:
        return json.load(f)


def main():
    keys = words()
    if len(sys.argv) > 1:
        t = table(sys.argv[1]) if os.path.exists(os.path.join(LANG_DIR, sys.argv[1] + ".json")) else {}
        missing = {k: ({"one": "", "other": ""} if k.startswith("#") else "") for k in keys if k not in t}
        print(json.dumps(missing, ensure_ascii=False, indent=1))
        return
    print(f"{len(keys)} words in the app")
    for path in sorted(glob.glob(os.path.join(LANG_DIR, "*.json"))):
        code = os.path.basename(path)[:-5]
        t = table(code)
        have = sum(1 for k in keys if k in t)
        print(f"  {code}: {have} of {len(keys)} ({100 * have // max(1, len(keys))}%)")


if __name__ == "__main__":
    main()
