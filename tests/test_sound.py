"""The sound of an album (sound.py), read from the audio itself:
  - a real lossless file (its music up to 22 kHz) is genuine;
  - one made from an MP3 (cut sharply at the encoder's limit) is caught, with where it's cut;
  - a 96 kHz file made from a CD is upsampled; a real hi-res one (music past 25 kHz) isn't;
  - music that fades out gently up high (an old recording) is "can't tell", never accused;
  - the dynamic range (the DR meter's: peaks against the loudness of the loudest parts): a squashed loud track scores
    low, sharp peaks over quiet music high.

Run: python3 tests/test_sound.py (check.py runs it too). Needs ffmpeg; skipped without it."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sound  # noqa: E402

TMP = tempfile.mkdtemp()


def make(name, src, *steps):
    """A test file: ffmpeg's lavfi source (src), through each step's encode (a list of output args and extension)."""
    path = os.path.join(TMP, name + ".src.wav")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", src, "-t", "40", path], check=True)
    for i, (ext, args) in enumerate(steps):
        out = os.path.join(TMP, f"{name}.{i}.{ext}")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", path] + args + [out], check=True)
        path = out
    return path


NOISE = "anoisesrc=color=pink:amplitude=0.5:sample_rate={r}"


@unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
class Sound(unittest.TestCase):
    def verdict(self, path, rate=44100):
        return sound.verdict([sound.analyse(path)], True, rate)

    def test_genuine(self):
        self.assertEqual(self.verdict(make("real", NOISE.format(r=44100), ("flac", []))), ("genuine", 0))

    def test_from_an_mp3(self):
        v, cut = self.verdict(make("fake", NOISE.format(r=44100), ("mp3", ["-c:a", "libmp3lame", "-b:a", "128k", "-cutoff", "16000"]), ("flac", [])))
        self.assertEqual(v, "lossy")
        self.assertTrue(15000 <= cut <= 17500, cut)

    def test_upsampled_and_real_hires(self):
        up = make("up", NOISE.format(r=44100), ("flac", ["-ar", "96000", "-sample_fmt", "s32"]))
        self.assertEqual(self.verdict(up, 96000)[0], "upsampled")
        real = make("hires", NOISE.format(r=96000), ("flac", ["-sample_fmt", "s32"]))
        self.assertEqual(self.verdict(real, 96000)[0], "genuine")

    def test_gentle_fade_is_not_accused(self):  # an old recording: little up high, but no cliff
        old = make("old", NOISE.format(r=44100) + ",lowpass=f=9000,lowpass=f=9000", ("flac", []))
        self.assertIn(self.verdict(old)[0], ("unclear", "genuine"))

    def test_dynamic_range(self):
        loud = sound.analyse(make("loud", NOISE.format(r=44100) + ",volume=6,alimiter=limit=0.9:level=false", ("flac", [])))
        wide = sound.analyse(make("wide", "aevalsrc='0.9*eq(mod(n\\,22050)\\,0)+0.03*sin(2*PI*440*t)':s=44100", ("flac", [])))  # sharp peaks over quiet: drums in a quiet room
        self.assertLess(loud["dr"], 8)
        self.assertGreater(wide["dr"], 13)


if __name__ == "__main__":
    unittest.main()
