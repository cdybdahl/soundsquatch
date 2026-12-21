"""Songs Lyrion named by their file (no title tag): the title Fixes offers (soundsquatch.title_from_file). QA 2026-12-20:
108 at the house, "01 - Fourth of July.mp3", "Mogwai - Like Herod.mp3".

Run: python3 tests/test_file_titles.py (check.py runs it too)."""
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import match  # noqa: E402

src = open(os.path.join(HERE, "soundsquatch.py")).read()
ns = {"re": re, "match": match}
exec(re.search(r"^FILE_EXT = .*?(?=^def file_named_songs)", src, re.S | re.M).group(0), ns)
title = ns["title_from_file"]


class FileTitles(unittest.TestCase):
    def test_number_and_extension_go(self):
        self.assertEqual(title("01 - Fourth of July.mp3", "Galaxie 500"), "Fourth of July")
        self.assertEqual(title("02 - a noite do meu bem.mp3", "Tom Zé"), "a noite do meu bem")
        self.assertEqual(title("1-03 Spook.flac", "Galaxie 500"), "Spook")
        self.assertEqual(title("07. Blue Thunder.MP3", "Galaxie 500"), "Blue Thunder")

    def test_the_artist_in_front_goes(self):
        self.assertEqual(title("Mogwai - Like Herod.mp3", "Mogwai"), "Like Herod")
        self.assertEqual(title("Mogwai - Stereo Donut - Bedroom Ambiance.MP3", "Mogwai"), "Stereo Donut - Bedroom Ambiance")

    def test_a_title_that_is_a_number_keeps_its_words(self):
        self.assertEqual(title("01 1 samuel 15_23.mp3", "Mountain Goats"), "1 samuel 15_23")
        self.assertEqual(title("1979.mp3", "Smashing Pumpkins"), "1979")


if __name__ == "__main__":
    unittest.main()
