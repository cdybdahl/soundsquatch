"""app.js: nothing at the top level uses ACT before `const ACT = {` (an ACT.x = … above it stops the app at
"Opening your library…": the camUpdate line did, 2026-12-22)."""
import os, re, unittest

APP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "app.js")


class ActOrder(unittest.TestCase):
    def test_no_act_before_its_const(self):
        src = open(APP, encoding="utf-8").read()
        at = src.index("\nconst ACT = {")
        early = [m.group(0) for m in re.finditer(r"(?m)^ACT\.\w+\s*=", src[:at])]
        self.assertEqual(early, [], "ACT used before const ACT is declared")


if __name__ == "__main__":
    unittest.main()
