"""Each function or class the server defines has one name to itself: a second definition of a name silently takes the
first one's place for every caller (a new fold_keys did that to the one that folds an album's copies, and the shelves
stopped loading, 2026-12-02). The app's script the same: its top-level functions, and a function named like a const or
let (a new shelfName, the heading a tap was under, replaced the one that spells an artist's name as the shelves do, and
every artist link went to an artist with no name, 0.18.2).

Run: python3 tests/test_one_name_each.py (check.py runs it too)."""
import ast
import collections
import glob
import os
import re
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KNOWN = {("soundsquatch.py", "get_json")}  # two of these from before this test; the later (timeout 12, AGENT) is the one every caller gets


class OneNameEach(unittest.TestCase):
    def test_no_name_defined_twice(self):
        twice = []
        for path in sorted(glob.glob(os.path.join(HERE, "*.py"))):
            with open(path) as f:
                tree = ast.parse(f.read())
            names = collections.Counter(n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)))
            twice += [(os.path.basename(path), k) for k, v in names.items() if v > 1 and (os.path.basename(path), k) not in KNOWN]
        self.assertEqual(twice, [])

    def test_app_no_name_defined_twice(self):
        code = open(os.path.join(HERE, "app", "app.js")).read()
        # top level only: a line that starts with the declaration (the app's own style), nested ones are indented
        names = re.findall(r"(?m)^(?:async\s+)?function\s+([A-Za-z_$][\w$]*)|^(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=", code)
        seen = collections.Counter(a or b for a, b in names)
        self.assertEqual([k for k, v in seen.items() if v > 1], [])


if __name__ == "__main__":
    unittest.main()
