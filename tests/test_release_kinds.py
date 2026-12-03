"""The house's release types (Lyrion's RELEASETYPE) as the artist page files them: the kinds Soundsquatch knows as
its own sections, any other as a section of its own ("BOOTLEG" is "t:BOOTLEG", the way Material shows a Prince
collection's bootlegs apart from its albums), and the app names that section from the tag."""
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
JSC = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc"


class ReleaseKinds(unittest.TestCase):
    def test_server(self):
        import soundsquatch
        k = soundsquatch.release_kind
        for t, want in [("ALBUM", "album"), ("album", "album"), ("EP", "ep"), ("SINGLE", "ep"), ("BESTOF", "comp"), ("COMPILATION", "comp"),
                        ("LIVE", "live"), ("BOOTLEG", "t:BOOTLEG"), ("Bootleg", "t:BOOTLEG"), ("BOXSET", "t:BOXSET"),
                        ("field recording", "t:FIELD_RECORDING"), ("", ""), (None, ""), ("  ", "")]:
            self.assertEqual(k(t), want, f"release_kind({t!r})")

    @unittest.skipUnless(os.path.exists(JSC), "JavaScriptCore's jsc is not on this machine")
    def test_app_names(self):
        code = open(os.path.join(HERE, "app", "app.js")).read()
        a, b = code.index("const KIND_WORDS"), code.index("const kindsIn")
        b = code.index("\n", b)
        body = "const T = s => s;\n" + code[a:b] + """
          print(JSON.stringify([kindWord("t:BOOTLEG"), kindWord("t:BOOTLEG", true), kindWord("t:BOXSET"), kindWord("t:SOUNDTRACK"),
            kindWord("t:DEMO"), kindWord("t:FIELD_RECORDING"), kindWord("t:MIX"), kindWord("t:RARITY"),
            kindsIn({ album: [1], "t:DEMO": [1], "t:BOOTLEG": [1] }, [["album", "Albums"]]).map(k => k[1])]));"""
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "t.js")
            open(f, "w").write(body)
            out = subprocess.run([JSC, f], capture_output=True, text=True, timeout=60)
        import json
        self.assertEqual(json.loads(out.stdout), ["Bootlegs", "bootleg", "Box sets", "Soundtracks", "Demos", "Field recordings", "Mixes", "Rarities",
                                                  ["Albums", "Bootlegs", "Demos"]], out.stderr)


if __name__ == "__main__":
    unittest.main()
