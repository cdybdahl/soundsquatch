"""MusicBrainz use is counted: every request mb_get sends (and every one it holds back while resting) lands in
mb_stats by day, what asked and how it went. These counts are what we show MetaBrainz, so they must not quietly stop.

Run: python3 tests/test_mb_stats.py (check.py runs it too)."""
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

os.environ["SOUNDSQUATCH_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soundsquatch as ss  # noqa: E402


class Answer(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def credits_loop():  # a caller named as the background pass is, so mb_why can tell what asked
    return ss.mb_get("release/x", inc="labels")


class MbStats(unittest.TestCase):
    def setUp(self):
        ss.DB = os.path.join(tempfile.mkdtemp(), "cache.db")
        ss.setup()
        ss.note_error = lambda *a: None

    def counts(self):
        with ss.db() as c:
            return {(w, k, o): n for w, k, o, n in c.execute("select why, kind, outcome, n from mb_stats")}

    def test_ok_is_counted_with_what_asked(self):
        with mock.patch("urllib.request.urlopen", return_value=Answer(json.dumps({"id": "x"}).encode())), mock.patch("time.sleep"):
            credits_loop()
        self.assertEqual(self.counts(), {("album credits", "release", "ok"): 1})

    def test_a_page_asks_a_few_times_then_gives_up(self):
        refuse = urllib.error.HTTPError("u", 503, "busy", None, None)
        with mock.patch("urllib.request.urlopen", side_effect=refuse), mock.patch("time.sleep"):
            with self.assertRaises(urllib.error.HTTPError):
                ss.mb_get("label", query="label:\"x\"")
        self.assertEqual(self.counts(), {(ss.threading.current_thread().name, "label search", "refused"): ss.MB_PAGE_TRIES})

    def test_a_background_pass_keeps_asking_until_answered(self):  # as MetaBrainz asked, 2026-11-30
        refuse = urllib.error.HTTPError("u", 503, "busy", None, None)
        answers = [refuse] * 7 + [Answer(b"{}")]
        out = {}

        def run():
            with mock.patch("urllib.request.urlopen", side_effect=answers), mock.patch("time.sleep"):
                out["got"] = credits_loop()
        t = ss.threading.Thread(target=run, name="credits")
        t.start()
        t.join(10)
        self.assertEqual(out.get("got"), {})
        self.assertEqual(self.counts(), {("album credits", "release", "refused"): 7, ("album credits", "release", "ok"): 1})

    def test_no_answer_is_counted(self):
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("down")), mock.patch("time.sleep"):
            with self.assertRaises(urllib.error.URLError):
                credits_loop()
        self.assertEqual(self.counts(), {("album credits", "release", "failed"): 1})

    def test_summary_reads_the_counts(self):
        with mock.patch("urllib.request.urlopen", side_effect=lambda *a, **k: Answer(b"{}")), mock.patch("time.sleep"):
            credits_loop()
            credits_loop()
        days = ss.mb_stats(1)
        self.assertEqual(days[0]["sent"], 2)
        self.assertIn("2 requests", ss.mb_summary(1)[0])


if __name__ == "__main__":
    unittest.main(verbosity=1)
