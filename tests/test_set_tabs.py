"""Every Settings tab (app.js SET_TABS) has its rule in app.css to show it: Autoplay's was missing, and its tab opened
on nothing (2026-12-13). Run: python3 tests/test_set_tabs.py (check.py runs it too)."""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class SetTabs(unittest.TestCase):
    def test_each_tab_is_shown(self):
        js = open(os.path.join(ROOT, "app", "app.js"), encoding="utf-8").read()
        css = open(os.path.join(ROOT, "app", "app.css"), encoding="utf-8").read()
        line = re.search(r"const SET_TABS = \[(.*?)\];", js).group(1)
        tabs = re.findall(r'\["(\w+)"', line)
        self.assertIn("autoplay", tabs)
        for t in tabs + ["ma"]:
            self.assertIn(f'.settings[data-on="{t}"] .set-tab[data-tab="{t}"]', css, f"Settings' {t} tab has nothing to show it")


if __name__ == "__main__":
    unittest.main()
