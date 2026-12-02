"""A cover's colour as the page's accent (app.js readable): light enough to read on the dark page whatever the cover,
judged by how bright it looks. More's deep blue used to pass as bright (its blue channel was high) and left Now
Playing's headings and the artist's name unreadable."""
import json
import os
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JSC = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc"


@unittest.skipUnless(os.path.exists(JSC), "JavaScriptCore's jsc is not on this machine")
class Accent(unittest.TestCase):
    def test_readable(self):
        code = open(os.path.join(HERE, "app", "app.js")).read()
        body = code[code.index("const lum = c =>"):code.index("function tint(img, el)")]
        cases = [[30, 40, 200], [40, 20, 160], [200, 60, 40], [60, 160, 80], [120, 30, 140], [216, 178, 106], [230, 200, 60], [24, 24, 30]]
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "t.js")
            open(f, "w").write(body + f"\nprint(JSON.stringify({json.dumps(cases)}.map(c => {{ const o = readable(c[0], c[1], c[2]); return [o, lum(o)]; }})));")
            got = json.loads(subprocess.run([JSC, f], capture_output=True, text=True, timeout=60).stdout)
        for c, (out, l) in zip(cases, got):
            self.assertGreaterEqual(l, 0.4, f"{c} → {out} is too dark to read")
        self.assertEqual(got[5][0], [216, 178, 106])  # the house amber, already light: as it was
        b = got[0][0]
        self.assertTrue(b[2] > b[0] and b[2] > b[1], f"the blue stays blue: {b}")


if __name__ == "__main__":
    unittest.main()
