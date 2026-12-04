"""Lyrion's pages through Soundsquatch: its addresses are pointed through /lyrion-web, but never a form's value (a music
folder of /music was shown, and would have been saved, as /lyrion-web/music)."""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from soundsquatch import LW_PATHS


def rewrite(html):
    return LW_PATHS.sub(lambda m: m.group(1) + "/lyrion-web/" + m.group(2), html)


class LyrionWeb(unittest.TestCase):
    def test_values_left_alone(self):
        for html in ('<input name="pref_mediadirs0" value="/music">', "<input value='/music/'>", '<option value="/settings/x.html">', "<input value=/music>"):
            self.assertEqual(rewrite(html), html)

    def test_addresses_rewritten(self):
        self.assertEqual(rewrite('<img src="/music/123/cover.jpg">'), '<img src="/lyrion-web/music/123/cover.jpg">')
        self.assertEqual(rewrite('<a href="/settings/server/basic.html">'), '<a href="/lyrion-web/settings/server/basic.html">')
        self.assertEqual(rewrite("url(/html/images/x.png)"), "url(/lyrion-web/html/images/x.png)")


if __name__ == "__main__":
    unittest.main()
