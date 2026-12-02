"""Matching (match.py and the app's match block, app.js between "match: begin" and "match: end"):

  1. every case in match_cases.json, on the server and in Safari's engine (JavaScriptCore), the artist page's
     record rules included;
  2. the two halves agree on every character: each of the first 65,536 (and some beyond) set between two letters,
     through plain, copies, title_word and loose;
  3. a plain-ASCII name keeps the key it always had: copies, title_word and loose give exactly what the old functions
     gave for thousands of made-up titles (so hearts, ratings, genres and credits stored under them stay put), and
     plain differs only where Volume/Part or an all-asides title is concerned.

Run: python3 tests/test_match.py (check.py runs it too). Without jsc (not a Mac) the engine's half is skipped."""
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import unicodedata
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import match  # noqa: E402

JSC = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc"
CASES = json.load(open(os.path.join(HERE, "tests", "match_cases.json")))


def app_block():
    code = open(os.path.join(HERE, "app", "app.js")).read()
    a, b = code.index("/* match: begin"), code.index("/* match: end */")
    return code[a:b]


def run_js(body, data):
    """The app's match block and body run in JavaScriptCore with DATA set; what it prints, as JSON."""
    with tempfile.TemporaryDirectory() as d:
        with open(os.path.join(d, "data.json"), "w") as f:
            json.dump(data, f, ensure_ascii=True)
        script = os.path.join(d, "t.js")
        with open(script, "w") as f:
            f.write(app_block() + f"\nconst DATA = JSON.parse(readFile({json.dumps(os.path.join(d, 'data.json'))}));\n" + body)
        out = subprocess.run([JSC, script], capture_output=True, text=True, timeout=300)
        if out.returncode or not out.stdout.strip():
            raise AssertionError("the app's match block failed in JavaScriptCore: " + (out.stderr or out.stdout)[-2000:])
        return json.loads(out.stdout)


# the old functions, as they were before match.py: what a plain-ASCII name must still give
def old_copies(artist, album):
    return re.sub(r"[^a-z0-9|]", "", re.sub(r"[(\[].*?[)\]]", "", f"{artist}|{album}".lower().replace("&", "and")))


def old_plain(title):
    return re.sub(r"[^a-z0-9]", "", re.sub(r"[(\[].*?[)\]]", "", (title or "").lower()).replace("&", "and"))


def old_title_word(title):
    return re.sub(r"[^a-z0-9]", "", re.sub(r"[(\[].*?[)\]]", "", str(title or "").lower()))


def old_loose(name):
    return re.sub(r"[^a-z0-9]", "", name.strip().lower().replace("&", "and"))


class Cases(unittest.TestCase):
    def test_server(self):
        for s, want in CASES["plain"]:
            self.assertEqual(match.plain(s), want, f"plain({s!r})")
        for a, t, want in CASES["copies"]:
            self.assertEqual(match.copies(a, t), want, f"copies({a!r}, {t!r})")
        for s, want in CASES["title_word"]:
            self.assertEqual(match.title_word(s), want, f"title_word({s!r})")
        for s, want in CASES["loose"]:
            self.assertEqual(match.loose(s), want, f"loose({s!r})")
        for s, want in CASES["bare"]:
            self.assertEqual(match.bare(s), want, f"bare({s!r})")
        for s, want in CASES["is_edition"]:
            self.assertEqual(match.is_edition(s), want, f"is_edition({s!r})")
        for s, want in CASES["credit_parts"]:
            self.assertEqual(match.credit_parts(s), want, f"credit_parts({s!r})")
        for s, known, want in CASES["credit_artist"]["cases"]:
            self.assertEqual(match.credit_artist(s, lambda n: n in known), want, f"credit_artist({s!r}, {known})")

    @unittest.skipUnless(os.path.exists(JSC), "JavaScriptCore's jsc is not on this machine")
    def test_app(self):
        got = run_js("""
          const r = { plain: DATA.plain.map(c => plain(c[0])), copies: DATA.copies.map(c => copiesKey(c[0], c[1])),
                      title_word: DATA.title_word.map(c => trackWord(c[0])), loose: DATA.loose.map(c => loose(c[0])),
                      other_script: DATA.other_script.map(c => otherScript(c[0])),
                      bare: DATA.bare.map(c => bare(c[0])), is_edition: DATA.is_edition.map(c => isEdition(c[0])),
                      credit_parts: DATA.credit_parts.map(c => creditParts(c[0])),
                      credit_artist: DATA.credit_artist.cases.map(c => creditArtist(c[0], n => c[1].indexOf(n) >= 0)),
                      kinds: DATA.kinds.cases.map(c => { const g = rgOf(c[0], c[4], c[1]); return recordKind({ tag: c[2], rg: g, exact: g && plain(g.title) === plain(c[0]), section: c[3], title: c[0] }); }),
                      records: DATA.records.cases.map(c => { const seen = new Set(); c[0].forEach(x => shelfKeys(x[0], x[1], c[1]).forEach(k => seen.add(k)));
                                                             return serviceOwned(seen, c[2][0], c[2][1], c[1]); }) };
          print(JSON.stringify(r));""", CASES)
        for i, (s, want) in enumerate(CASES["plain"]):
            self.assertEqual(got["plain"][i], want, f"app plain({s!r})")
        for i, (a, t, want) in enumerate(CASES["copies"]):
            self.assertEqual(got["copies"][i], want, f"app copiesKey({a!r}, {t!r})")
        for i, (s, want) in enumerate(CASES["title_word"]):
            self.assertEqual(got["title_word"][i], want, f"app trackWord({s!r})")
        for i, (s, want) in enumerate(CASES["loose"]):
            self.assertEqual(got["loose"][i], want, f"app loose({s!r})")
        for name in ("bare", "is_edition", "credit_parts"):
            for i, (s, want) in enumerate(CASES[name]):
                self.assertEqual(got[name][i], want, f"app {name}({s!r})")
        for i, (s, known, want) in enumerate(CASES["credit_artist"]["cases"]):
            self.assertEqual(got["credit_artist"][i], want, f"app creditArtist({s!r}, {known})")
        for i, (title, year, tag, section, rgs, want) in enumerate(CASES["kinds"]["cases"]):
            self.assertEqual(got["kinds"][i], want, f"app recordKind {title!r} ({year}, tag {tag!r}, section {section!r})")
        for i, (s, want) in enumerate(CASES["other_script"]):
            self.assertEqual(got["other_script"][i], want, f"app otherScript({s!r})")
        for i, (shelf, who, svc, want) in enumerate(CASES["records"]["cases"]):
            self.assertEqual(got["records"][i], want, f"artist page {who}: {svc[0]!r} ({svc[1]}) against {[x[0] for x in shelf]}")


@unittest.skipUnless(os.path.exists(JSC), "JavaScriptCore's jsc is not on this machine")
class BothHalves(unittest.TestCase):
    def test_every_character(self):
        # every character this Python's Unicode knows (one newer than it may be one Safari knows and it doesn't: U+1C89)
        chars = [chr(n) for n in range(1, 0x10000) if not 0xD800 <= n <= 0xDFFF and unicodedata.category(chr(n)) != "Cn"]
        chars += ["\U0001F3B5", "\U0001D400", "\U0001D41A", "\U00020000", "\U0001F1EF\U0001F1F5"]
        # with accents to come off, and the whole of each string's journey: x, then x set inside a word and an aside
        samples = [f"a{c}b" for c in chars] + [f"{c}" for c in chars[:0x800]] + ["é", "ö", "Å", "i̇", "Ǆ", "ǅ", "ẞ", "İstanbul", "ΣΊΣΥΦΟΣ"]
        got = run_js("""
          print(JSON.stringify(DATA.map(s => [plain(s), copiesKey(s, "x" + s + " (y)"), trackWord(s), loose(s),
            bare("Ab" + s + " - Deluxe" + s), bare("Ab:" + s + "Remaster"), isEdition(s + "deluxe"), creditParts("A" + s + " feat. B" + s + "& C")])));""", samples)
        wrong = []
        for s, g in zip(samples, got):
            want = [match.plain(s), match.copies(s, "x" + s + " (y)"), match.title_word(s), match.loose(s),
                    match.bare("Ab" + s + " - Deluxe" + s), match.bare("Ab:" + s + "Remaster"), match.is_edition(s + "deluxe"), match.credit_parts("A" + s + " feat. B" + s + "& C")]
            if g != want:
                wrong.append(f"U+{ord(s[1] if len(s) == 3 else s[0]):04X} {s!r}: app {g}, server {want}")
        self.maxDiff = None; self.assertEqual(wrong[:40], [], f"{len(wrong)} strings the halves disagree on")


class OldKeysKept(unittest.TestCase):
    def test_ascii_names_keep_their_keys(self):
        rnd = random.Random(1956)
        pieces = ["the", "art", "of", "trio", "vol.", "Volume", "Part", "pt", "II", "&", "and", "-", "–", ":", "/", "(Deluxe)", "[Live]", "'", "!", "?",
                  "1999", "12", "Mogwai", "Young", "Team", "  ", "AC/DC", "R.E.M.", "+", "#", "...", "(", ")", "[", "]", "O'Brien", "Sigur", "Ros"]
        titles = [" ".join(rnd.choice(pieces) for _ in range(rnd.randint(1, 7))) for _ in range(6000)]
        titles += ["".join(chr(rnd.randint(32, 126)) for _ in range(rnd.randint(0, 24))) for _ in range(6000)]
        for t in titles:
            a = titles[hash(t) % len(titles)]
            self.assertEqual(match.copies(a, t), old_copies(a, t), f"copies({a!r}, {t!r})")
            self.assertEqual(match.title_word(t), old_title_word(t), f"title_word({t!r})")
            self.assertEqual(match.loose(t), old_loose(t), f"loose({t!r})")
            if not re.search(r"\b(vol|volume|part|pt)\b", t, re.I) and old_plain(t):
                self.assertEqual(match.plain(t), old_plain(t), f"plain({t!r})")


if __name__ == "__main__":
    unittest.main()
