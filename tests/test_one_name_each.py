"""Each function or class the server defines has one name to itself: a second definition of a name silently takes the
first one's place for every caller (a new fold_keys did that to the one that folds an album's copies, and the shelves
stopped loading, 2026-12-02).

Run: python3 tests/test_one_name_each.py (check.py runs it too)."""
import ast
import collections
import glob
import os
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


if __name__ == "__main__":
    unittest.main()
