"""The app's words in other languages (app/lang/<code>.json, looked up by their English with app.js's T()): each table
reads, and each translation keeps what isn't the translator's to change: the names Soundsquatch and the squatch, every
{placeholder}, and the same HTML tags. Words the app no longer uses are reported, so a table doesn't fill with dead ones.

Run: python3 tests/test_lang.py (check.py runs it too); tests/strings.py says how much of each language is done."""
import glob
import json
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, "tests"))
import strings  # noqa: E402

TAGS = re.compile(r"</?([a-z]+)\b")
HOLES = re.compile(r"\{(\w+)\}")


class Lang(unittest.TestCase):
    def test_tables(self):
        keys = set(strings.words())
        for path in sorted(glob.glob(os.path.join(HERE, "app", "lang", "*.json"))):
            code = os.path.basename(path)[:-5]
            with open(path) as f:
                t = json.load(f)
            self.assertTrue(t.get("_locale"), f"{code}: no _locale")
            unused = [k for k in t if not k.startswith("_") and k not in keys]
            self.assertEqual(unused, [], f"{code}: words the app no longer uses (remove them)")
            for en, tr in t.items():
                if en.startswith("_"):
                    continue
                where = f"{code}: {en[:60]!r}"
                if en.startswith("#"):
                    self.assertIsInstance(tr, dict, where)
                    self.assertTrue(tr.get("other"), f"{where} needs an 'other' form")
                    continue
                self.assertIsInstance(tr, str, where)
                if not tr:
                    continue  # not translated yet: the English shows
                self.assertEqual(sorted(HOLES.findall(en)), sorted(HOLES.findall(tr)), f"{where}: placeholders")
                self.assertEqual(sorted(TAGS.findall(en)), sorted(TAGS.findall(tr)), f"{where}: HTML tags")
                if "Soundsquatch" in en:
                    self.assertIn("Soundsquatch", tr, f"{where}: Soundsquatch is a name, never translated")
                if re.search(r"\bsquatch", en, re.I) and "Soundsquatch" not in en:
                    self.assertRegex(tr, r"(?i)squatch", f"{where}: the squatch is a name, never translated")
            dead = sorted(k for k in t if not k.startswith("_") and k not in keys)
            if dead:
                print(f"\n{code}: {len(dead)} words the app no longer uses, e.g. {dead[:3]}", file=sys.stderr)


if __name__ == "__main__":
    unittest.main()
