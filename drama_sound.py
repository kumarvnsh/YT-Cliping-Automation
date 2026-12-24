"""Sounds for the AI dramas, all generated here so there is nothing to license: a gavel, a dramatic sting, a pop,
a light sneaky music bed, and the pitch reading that gives every character their own voice."""
from __future__ import annotations

import subprocess
import wave

import numpy as np

RATE = 48000


def _t(seconds):
    return np.arange(int(RATE * seconds)) / RATE


def gavel():
    """Two wooden knocks."""
    t = _t(0.18)
    noise = np.random.default_rng(1).normal(0, 1, len(t))
    knock = (np.sin(2 * np.pi * 210 * t) + 0.6 * np.sin(2 * np.pi * 540 * t)) * np.exp(-t * 38)
    knock += 0.35 * noise * np.exp(-t * 160)
    out = np.zeros(int(RATE * 0.5))
    for at, gain in ((0.0, 1.0), (0.22, 0.85)):
        start = int(at * RATE)
        out[start:start + len(knock)] += gain * knock
    return out


def sting():
    """Dun, dun, duuun."""
    out = np.zeros(int(RATE * 1.7))
    for at, length, root in ((0.0, 0.26, 98.0), (0.3, 0.26, 98.0), (0.6, 1.1, 77.8)):
        t = _t(length)
        chord = sum(np.sin(2 * np.pi * root * ratio * n * t) / n for ratio in (1, 1.189, 1.414, 2) for n in (1, 2, 3))
        start = int(at * RATE)
        out[start:start + len(t)] += chord * np.minimum(t / 0.015, 1) * np.minimum((length - t) / 0.08, 1)
    return out


def pop():
    t = _t(0.12)
    return np.sin(2 * np.pi * (380 * t + 2600 * t ** 2)) * np.exp(-t * 32)


SOUNDS = {'gavel': gavel, 'sting': sting, 'pop': pop}


def bed(seconds):
    """Tiptoe plucks in a minor key."""
    out = np.zeros(int(RATE * seconds))
    step = 60 / 112 / 2
    notes = [110, 0, 164.81, 0, 130.81, 0, 164.81, 155.56, 110, 0, 164.81, 0, 146.83, 130.81, 123.47, 0]
    t = _t(0.3)
    for i in range(int(seconds / step)):
        note = notes[i % len(notes)]
        if note:
            pluck = sum(np.sin(2 * np.pi * note * n * t) / n ** 1.6 for n in (1, 2, 3, 4)) * np.exp(-t * 15)
            start = int(i * step * RATE)
            end = min(len(out), start + len(pluck))
            out[start:end] += pluck[:end - start]
    return out


def write(path, audio, peak):
    audio = audio / max(np.abs(audio).max(), 1e-9) * peak
    with wave.open(str(path), 'wb') as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(RATE)
        handle.writeframes((audio * 32767).astype('<i2').tobytes())
    return path


def _samples(path):
    from live_clipper import ffmpeg
    raw = subprocess.run([ffmpeg(), '-v', 'error', '-i', str(path), '-ac', '1', '-ar', '16000', '-f', 's16le', '-'],
                         capture_output=True, check=True, timeout=60).stdout
    return np.frombuffer(raw, '<i2').astype(float)


def level_gain(path, target=0.12):
    """How much to turn a line up or down so every character speaks equally loud. Pauses are left out."""
    audio = _samples(path) / 32768
    frames = audio[:len(audio) // 800 * 800].reshape(-1, 800)
    power = np.sqrt((frames ** 2).mean(axis=1)) if len(frames) else np.zeros(1)
    speech = power[power > power.max() * 0.2]
    return round(float(min(4.0, target / np.sqrt((speech ** 2).mean()))), 3) if len(speech) else 1.0


def voice_hz(path):
    """The median pitch of a spoken line, or None when no voice is found."""
    audio = _samples(path)
    size, found = 800, []
    loud = np.sqrt(np.mean(audio ** 2)) if len(audio) else 0
    for at in range(0, len(audio) - size, 400):
        frame = audio[at:at + size] - audio[at:at + size].mean()
        if np.sqrt(np.mean(frame ** 2)) < loud * 0.6:
            continue
        match = np.correlate(frame, frame, 'full')[size - 1:]
        match = match / np.arange(size, 0, -1)          # otherwise short lags (high notes) always win
        lags = match[40:229]                             # 400 Hz down to 70 Hz
        best = lags.max()
        if best < 0.5 * match[0]:
            continue
        # The first lag nearly as good as the best one: its multiples match too and would read an octave low.
        peaks = [i for i in range(1, len(lags) - 1) if lags[i] >= lags[i - 1] and lags[i] >= lags[i + 1]
                 and lags[i] >= 0.9 * best]
        if peaks:
            found.append(16000 / (40 + peaks[0]))
    return float(np.median(found)) if found else None


def pitch_for(path, target):
    """How far to shift a line so it is spoken at `target` Hz. A voice's pitch wanders from line to line, so a
    fixed shift left the deep cat sounding just like the narrator (first episode, 24 Dec)."""
    heard = voice_hz(path) if target else None
    return 1.0 if not heard else round(min(1.35, max(0.75, target / heard)), 3)
