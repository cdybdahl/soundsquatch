#!/usr/bin/env python3
"""How a music file really sounds, read from the audio itself (ffmpeg decodes, numpy measures; nothing leaves the house):

  - its dynamic range, as the DR meter has it (the TT Dynamic Range algorithm everyone quotes: each channel cut into
    three-second blocks; the second-loudest block peak against the loudness of the loudest fifth of blocks, in dB). An
    album's is its tracks' average. 14 and up is wide (most older CDs, classical, jazz), 8 to 13 is usual, 7 and below
    is squashed loud (the remasters of the loudness war);
  - where its high frequencies stop. A lossy encoder (MP3, AAC) throws away everything above a cut-off it sets by bitrate:
    about 16 kHz at 128 kbps, 19 at 192, 20 at 320, and the cut is a sheer cliff. A lossless file made from one keeps
    the cliff. A CD rip's music runs on, thinning out, to 20-22 kHz. A high-resolution file (96 kHz) made from a CD
    has a cliff at 22 kHz. Old recordings, tape and some genres have little up there anyway, but tail off gently, not
    off a cliff: those are left as "can't tell", never accused.

Used by soundsquatch.py (sound_loop, /api/sound). Run on a file: python3 sound.py FILE..."""
import json
import math
import os
import subprocess
import sys

import numpy as np

BLOCK = 3.0  # seconds: the DR meter's block
FFT = 8192
MAX_FRAMES = 400  # spectrum frames averaged a track (spread through it)
CLIFF_DB = 30  # a lossy encoder's cut: this much quieter within CLIFF_HZ (real ones fall 44-92 dB; a gentle fade into the noise, ~22)
CLIFF_HZ = 700


def decode(path, rate=None):
    """The file as float32 stereo at its own rate (or rate): a pipe read a block at a time, so a long hi-res file
    doesn't sit in memory."""
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-i", path, "-map", "0:a:0", "-ac", "2", "-f", "f32le"]
    if rate:
        cmd += ["-ar", str(rate)]
    return subprocess.Popen(cmd + ["-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, preexec_fn=lambda: os.nice(15))  # the house's other work first


def probe_rate(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=sample_rate,codec_name,bits_per_raw_sample,bits_per_sample",
                          "-of", "json", path], capture_output=True, text=True, timeout=60).stdout
    s = (json.loads(out or "{}").get("streams") or [{}])[0]
    return int(s.get("sample_rate") or 44100), s.get("codec_name") or ""


def analyse(path):
    """One file: {dr, peak_db, rms_db, cutoff (Hz, or 0 when nothing is cut), cliff (dB fall at it), rate, secs}."""
    rate, codec = probe_rate(path)
    if codec.startswith("dsd"):
        rate = 88200  # DSD read as PCM at a rate ffmpeg can make of it
        proc = decode(path, rate)
    else:
        proc = decode(path)
    n = int(rate * BLOCK)
    rms2, peaks, spec, frames, total = [], [], np.zeros(FFT // 2 + 1), 0, 0
    win = np.hanning(FFT).astype(np.float32)
    try:
        while True:
            raw = proc.stdout.read(n * 8)
            if not raw:
                break
            x = np.frombuffer(raw, dtype=np.float32)[: len(raw) // 8 * 2].reshape(-1, 2)
            total += len(x)
            if len(x) < n // 2:
                break  # a scrap at the end: the DR meter leaves it out
            rms2.append(2 * np.mean(x.astype(np.float64) ** 2, axis=0))  # per channel, the meter's RMS (sine at full scale = 0 dB)
            peaks.append(np.max(np.abs(x), axis=0))
            m = x.mean(axis=1)
            if frames < MAX_FRAMES and len(m) >= FFT:
                for s in range(0, len(m) - FFT + 1, max(FFT, len(m) // 3)):
                    seg = m[s:s + FFT]
                    if np.max(np.abs(seg)) > 0.01:  # not silence
                        spec += np.abs(np.fft.rfft(seg * win)) ** 2
                        frames += 1
    finally:
        proc.stdout.close()
        proc.wait()
    if not rms2:
        return None
    rms2, peaks = np.array(rms2), np.array(peaks)
    drs = []
    for ch in range(2):
        r = np.sort(rms2[:, ch])[::-1]
        top = r[: max(1, int(round(len(r) * 0.2)))]
        p = np.sort(peaks[:, ch])[::-1]
        peak2 = p[1] if len(p) > 1 else p[0]
        loud = math.sqrt(float(np.mean(top)))
        if loud > 0 and peak2 > 0:
            drs.append(20 * math.log10(peak2 / loud))
    cut, cliff = cutoff(spec / max(frames, 1), rate) if frames else (0, 0)
    pk = float(peaks.max())
    return {"dr": round(sum(drs) / len(drs), 1) if drs else None, "peak_db": round(20 * math.log10(pk), 1) if pk > 0 else None,
            "rms_db": round(10 * math.log10(float(rms2.mean()) / 2), 1) if rms2.mean() > 0 else None,
            "cutoff": cut, "cliff": cliff, "rate": rate, "secs": round(total / rate, 1)}


def cutoff(power, rate):
    """Where the music's high end stops, and how sheer the fall is there: (Hz, dB). (0, 0) when it runs to the top."""
    db = 10 * np.log10(power + 1e-20)
    hz = np.arange(len(db)) * rate / FFT
    k = max(1, int(200 / (rate / FFT)))  # smoothed over 200 Hz
    sm = np.convolve(db, np.ones(k) / k, mode="same")
    floor = np.median(sm[(hz > rate / 2 * 0.96) & (hz < rate / 2 * 0.995)])  # what lies at the very top: the noise floor
    band = (hz > 2000) & (hz < 8000)
    music = np.median(sm[band]) if band.any() else sm.max()
    if music - floor < 30:
        return 0, 0  # music all the way up (or too quiet to tell): nothing cut
    above = np.where((sm > max(floor + 12, music - 75)) & (hz > 4000) & (hz < rate / 2 * 0.98))[0]  # music, not a resampler's faint leavings
    if not len(above):
        return 0, 0
    top = above[-1]
    f = float(hz[top])
    if f > rate / 2 * 0.955:
        return 0, 0
    span = int(CLIFF_HZ / (rate / FFT))
    before = np.median(sm[max(0, top - 3 * span): max(1, top - span)])  # just below the cut
    after = np.median(sm[top + span // 2: top + 2 * span]) if top + 2 * span < len(sm) else floor
    return int(round(f / 100) * 100), round(float(before - after), 1)


def verdict(tracks, lossless, rate, bits=16):
    """An album's tracks (analyse's) → what its lossless copy really is:
    "genuine" (its music runs as high as its format holds), "lossy" (a lossy encoder's cliff, on most tracks: made from
    an MP3 or the like), "upsampled" (a hi-res file with a CD's cliff at 20-22 kHz), "unclear" (a gentle fall: the
    recording itself, likely) or "" for a lossy file (it's lossy by its name already)."""
    if not lossless:
        return "", 0
    cuts = [t for t in tracks if t]
    if not cuts:
        return "unclear", 0
    sheer = [t["cutoff"] for t in cuts if t["cutoff"] and t["cliff"] >= CLIFF_DB]
    if len(sheer) * 2 > len(cuts):
        top = int(np.median(sheer))
        if rate > 48000 and 19500 <= top <= 26500:  # a CD's 22 kHz (or a 48 kHz master's 24), and the resampler's edge (~26)
            return "upsampled", top
        if top <= min(20500, rate / 2 * 0.93):
            return "lossy", top
    if sum(1 for t in cuts if t["cutoff"]) * 2 > len(cuts):
        return "unclear", int(np.median([t["cutoff"] for t in cuts if t["cutoff"]]))
    return "genuine", 0


def album_dr(tracks):
    drs = [t["dr"] for t in tracks if t and t.get("dr") is not None]
    return int(round(sum(drs) / len(drs))) if drs else None


if __name__ == "__main__":
    for p in sys.argv[1:]:
        print(p, json.dumps(analyse(p)))
