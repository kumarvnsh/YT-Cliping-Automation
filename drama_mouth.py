"""Moves a character's mouth with the words they say.

Why (owner, 24 Dec 2026): in the first episode the dialogue did not match the picture at all. The video model cannot
hear the voice, and lip sync models are trained on human faces. So the clip is made with a closed mouth, and this
animates one on top, the way a cartoon does it:
  1. PocketSphinx (small, offline) finds when each sound of the line is spoken.
  2. Every sound has a mouth shape: shut for M, B and P, round for OH and OO, wide for EE, wide open for AH.
  3. The jaw slides down by that much and the inside of a mouth is painted into the gap.
A first version only followed loudness; the owner called that "ok but not good".
An animal's lip line is an arch, so the mouth is given as points on the clip's first used frame: left corner, middle
of the top lip, right corner, and, when the mouth is already a little open, the middle of the lower lip. It is then
followed as the head moves.
"""
from __future__ import annotations

import re
import subprocess

import numpy as np

import drama_sound

DROP = 1.15                 # how far the jaw falls for the widest AH, as a share of half the mouth's width
LEAD = 0.05                 # seconds the mouth is ahead of the sound, as in hand drawn animation
THROAT, INSIDE, TONGUE = np.array((12, 6, 22)), np.array((40, 22, 84)), np.array((112, 96, 214))      # BGR

# sound: (jaw 0-1, width 0-1). Two shapes: the sound glides from one to the other.
SHAPES = {
    'AA': [(1, .55)], 'AE': [(.95, .8)], 'AH': [(.62, .5)], 'AO': [(.9, .28)],
    'AW': [(1, .55), (.35, .05)], 'AY': [(1, .6), (.4, .95)], 'EH': [(.7, .75)],
    'ER': [(.45, .3)], 'EY': [(.65, .85), (.35, 1)], 'IH': [(.48, .75)], 'IY': [(.36, 1)],
    'OW': [(.8, .25), (.35, .02)], 'OY': [(.85, .25), (.4, .95)], 'UH': [(.45, .25)],
    'UW': [(.34, 0)], 'M': [(0, .5)], 'B': [(0, .5)], 'P': [(0, .5)], 'F': [(.14, .5)],
    'V': [(.14, .5)], 'W': [(.24, 0)], 'R': [(.32, .18)], 'L': [(.42, .55)], 'S': [(.18, .8)],
    'Z': [(.18, .8)], 'SH': [(.26, .12)], 'ZH': [(.26, .12)], 'CH': [(.24, .15)],
    'JH': [(.24, .15)], 'TH': [(.26, .5)], 'DH': [(.26, .5)], 'T': [(.24, .6)], 'D': [(.24, .6)],
    'N': [(.24, .6)], 'K': [(.32, .55)], 'G': [(.32, .55)], 'NG': [(.3, .55)], 'HH': [(.4, .55)],
    'Y': [(.28, .85)], 'SIL': [(0, .5)]}
NEW_WORDS = {'flatmate': 'F L AE T M EY T', 'flatmates': 'F L AE T M EY T S', 'gerald': 'JH EH R AH L D'}     # not in PocketSphinx's list
SHUT = ('M', 'B', 'P')


def sounds(voice, line):
    """[(word, start, end, [(sound, start, end)])] in seconds, or None when the line cannot be matched."""
    try:
        from pocketsphinx import Decoder
    except ImportError:
        return None
    raw = np.clip(drama_sound._samples(voice), -32768, 32767).astype('<i2').tobytes()
    words = re.findall(r"[a-z']+", line.lower().replace('\u2019', "'"))
    finder = Decoder(samprate=16000, bestpath=False, loglevel='FATAL')
    for word, spoken in NEW_WORDS.items():
        if word in words and finder.lookup_word(word) is None:
            finder.add_word(word, spoken, True)
    if not words or any(finder.lookup_word(w) is None for w in words):
        return None

    def listen():
        finder.start_utt()
        finder.process_raw(raw, full_utt=True)
        finder.end_utt()
    try:
        finder.set_align_text(' '.join(words))
        listen()
        finder.set_alignment()
        listen()
        found = []
        for word in finder.get_alignment():
            parts = [(p.name, p.start / 100, (p.start + p.duration) / 100) for p in word]
            found.append((word.name, word.start / 100, (word.start + word.duration) / 100, parts))
    except (RuntimeError, TypeError):
        return None
    return found if sum(not w[0].startswith('<') for w in found) == len(words) else None


def _loudness(voice, frames, fps):
    audio, step = drama_sound._samples(voice) / 32768, 16000 / fps
    loud = np.array([np.sqrt(np.mean(part ** 2)) if len(part := audio[max(0, int(i * step - 160)):int((i + 1) * step + 160)])
                     else 0.0 for i in range(frames)])
    return loud / (np.percentile(loud[loud > 0], 90) if (loud > 0).any() else 1)


def shapes(voice, line, frames, fps):
    """[(jaw, width)] for every video frame of a spoken line."""
    loud, found = _loudness(voice, frames, fps), sounds(voice, line)
    if not found:  # a word PocketSphinx does not know: loudness alone still beats a still face
        jaw = np.clip((loud - 0.12) / 0.88, 0, 1) ** 0.75
        return [(float(j), 0.5) for j in jaw]
    keys = []
    for _, _, _, parts in found:
        for name, start, end in parts:
            shape = SHAPES.get(re.sub(r'\d', '', name), SHAPES['AH'])
            for k, pose in enumerate(shape):
                keys.append((start + (end - start) * (k + 0.5) / len(shape) - LEAD, pose))
            if name == 'SIL' and end - start > 0.12:  # stay shut for the whole pause, not only its middle
                keys += [(start + 0.05 - LEAD, shape[0]), (end - 0.05 - LEAD, shape[0])]
    keys.sort(key=lambda k: k[0])
    at = np.array([k[0] for k in keys])
    now = (np.arange(frames) + 0.5) / fps
    out = np.stack([np.interp(now, at, [k[1][i] for k in keys]) for i in range(2)], axis=1)
    out[now > found[-1][2]] *= 0
    out[:, 0] *= np.clip(0.7 + 0.4 * loud, 0.7, 1.1)       # a shout opens wider than a mumble
    for _, _, _, parts in found:                            # shut lips must be seen, however short the sound is
        for name, start, end in parts:
            if name in SHUT:
                out[min(frames - 1, max(0, int(((start + end) / 2 - LEAD) * fps))), 0] = 0
    return [tuple(float(n) for n in row) for row in np.clip(out, 0, 1.1)]


def lip_line(mouth, wide, high):
    """(x, y, half, angle, (left, right, bend, rest)) from the mouth's points. x, y is the middle of the top lip; the last
    four are shares of `half`: reach to each corner, how far the corners hang, and how open the mouth already is."""
    points = np.array(mouth, float).reshape(-1, 2) * (wide, high)
    left, middle, right = points[:3]
    angle = float(np.arctan2(*(right - left)[::-1]))
    along, down = np.array((np.cos(angle), np.sin(angle))), np.array((-np.sin(angle), np.cos(angle)))
    to_left, to_right = float((middle - left) @ along), float((right - middle) @ along)
    half = (to_left + to_right) / 2
    rest = float((points[3] - middle) @ down) if len(points) > 3 else 0.0
    return (float(middle[0]), float(middle[1]), half, angle,
            (to_left / half, to_right / half, float((left - middle) @ down) / half, max(0.0, rest) / half))


def open_mouth(frame, x, y, half, angle, lips, jaw, wide):
    """One frame with the mouth in one shape. The place comes from lip_line."""
    import cv2
    gap = jaw * half * DROP
    if gap < 0.8:
        return frame
    to_left, to_right, bend, rest = lips
    reach = int(half * 4)
    x0, x1 = max(0, int(x - reach)), min(frame.shape[1], int(x + reach))
    y0, y1 = max(0, int(y - reach)), min(frame.shape[0], int(y + reach))
    area = frame[y0:y1, x0:x1].astype(np.float32)
    gy, gx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
    c, s = np.cos(angle), np.sin(angle)
    u = (gx - x) * c + (gy - y) * s         # along the mouth
    t = u / (half * np.where(u < 0, to_left, to_right))                      # -1 and 1 are the corners
    straight = -(gx - x) * s + (gy - y) * c
    arch = (np.sqrt(np.minimum(np.abs(t), 1.4) ** 2 + 0.06) - 0.245) / 0.785    # rounded at the top, 1 at the corners
    v = straight - bend * half * arch       # down from the lip line
    width = max(0.55 + 0.45 * wide, 0.75 if rest else 0)       # a round OH is narrower than an EE
    across = np.clip(1 - np.abs(t / width) ** 2.2, 0, 1)
    was = rest * half * np.clip(1 - np.abs(t / 0.62) ** 2, 0, 1)             # the opening that is already in the picture
    lip = np.maximum(was, rest * half * across ** 1.5 + gap * across ** 0.6)
    # right under the lip the skin moves with the lip; further down it becomes one smooth, wide chin movement
    chin = 0.9 * gap * np.exp(-(t / 1.15) ** 2)
    below = np.clip((v - lip) / (half * 0.7), 0, 1)
    push = np.maximum(lip - was, chin * np.clip(v / (half * 1.2), 0, 1)) * (1 - below) + chin * below
    fade = np.clip(1 - (v - lip) / (half * 2.6), 0, 1)
    move = np.where(v > 0, push * fade * fade * (3 - 2 * fade), 0)
    warped = cv2.remap(area, (gx - x0 + move * s).astype(np.float32), (gy - y0 - move * c).astype(np.float32),
                       cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
    soft = max(1.5, half * 0.05)
    edge = np.minimum(v, lip - v)
    inside = (np.clip(edge / soft + 0.5, 0, 1) * (np.abs(t) < width))[..., None]
    rim = (0.35 * np.exp(-np.clip(-edge, 0, None) / (half * 0.08)) * np.clip((width - np.abs(t)) * 8, 0, 1))[..., None]
    depth = np.clip(v / np.maximum(lip, 1), 0, 1)[..., None]
    paint = THROAT * (1 - depth) + INSIDE * depth
    floor, tall = rest * half + gap, gap * 0.5
    tongue = np.clip((1 - (t / (width * 0.6)) ** 2 - ((straight - floor * 1.03) / tall) ** 2) * 2, 0, 1)[..., None]
    shine = 1 + 0.15 * np.exp(-((t / (width * 0.22)) ** 2 + ((straight - floor + tall * 0.6) / (tall * 0.25)) ** 2))[..., None]
    paint = paint * (1 - tongue) + np.clip(TONGUE * shine, 0, 255) * (0.6 + 0.4 * depth) * tongue
    paint = paint * float(np.clip(area.mean() / 125, 0.55, 1.0))             # a dark scene has a darker mouth
    out = frame.copy()
    out[y0:y1, x0:x1] = np.clip(warped * (1 - rim) * (1 - inside) + paint * inside + 0.5, 0, 255).astype(np.uint8)
    return out


class Follow:
    """Follows the muzzle from frame to frame: place, size and tilt."""

    def __init__(self, frame, x, y, half, angle):
        import cv2
        self.cv2, self.grey = cv2, cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        self.x, self.y, self.half, self.angle = float(x), float(y), float(half), float(angle)
        self.points = self._find()

    def _find(self):
        mask = np.zeros_like(self.grey)
        self.cv2.circle(mask, (int(self.x), int(self.y - self.half * 0.5)), int(self.half * 2.2), 255, -1)
        return self.cv2.goodFeaturesToTrack(self.grey, 80, 0.005, 4, mask=mask)

    def step(self, frame):
        cv2 = self.cv2
        grey = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        if self.points is not None and len(self.points) >= 6:
            moved, ok, _ = cv2.calcOpticalFlowPyrLK(self.grey, grey, self.points, None, winSize=(31, 31), maxLevel=3)
            ok = ok.ravel() == 1
            if ok.sum() >= 6:
                m, _ = cv2.estimateAffinePartial2D(self.points[ok], moved[ok], ransacReprojThreshold=2)
                if m is not None:
                    scale = float(np.hypot(m[0, 0], m[1, 0]))
                    if 0.8 < scale < 1.25:
                        self.x, self.y = (float(n) for n in m @ np.array([self.x, self.y, 1]))
                        self.half *= scale
                        self.angle += float(np.arctan2(m[1, 0], m[0, 0]))
        self.grey = grey
        self.points = self._find()
        return self.x, self.y, self.half, self.angle


def speak(clip, voice, line, out, mouth, fps=30):
    """Write `clip` again with the mouth saying `line` as `voice` speaks it. `mouth` is the points for
    lip_line, as shares of the picture's width and height, on the first frame. The clip must already run at its final speed."""
    import cv2
    from live_clipper import ffmpeg
    video = cv2.VideoCapture(str(clip))
    frames = []
    while True:
        ok, frame = video.read()
        if not ok:
            break
        frames.append(frame)
    video.release()
    if not frames:
        raise RuntimeError(f'No frames in {clip}')
    high, wide = frames[0].shape[:2]
    *start, lips = lip_line(mouth, wide, high)
    follow = Follow(frames[0], *start)
    writer = subprocess.Popen([ffmpeg(), '-y', '-v', 'error', '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-s',
                               f'{wide}x{high}', '-r', str(fps), '-i', '-', '-c:v', 'libx264', '-preset', 'fast',
                               '-crf', '12', '-pix_fmt', 'yuv420p', str(out)], stdin=subprocess.PIPE)
    for i, (frame, shape) in enumerate(zip(frames, shapes(voice, line, len(frames), fps))):
        place = follow.step(frame) if i else (follow.x, follow.y, follow.half, follow.angle)
        writer.stdin.write(open_mouth(frame, *place, lips, *shape).tobytes())
    writer.stdin.close()
    if writer.wait(timeout=120):
        raise RuntimeError('Writing the talking clip failed')
    return out
