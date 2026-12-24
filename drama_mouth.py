"""Moves a character's mouth with their voice.

Why (owner, 24 Dec 2026): in the first episode the dialogue did not match the picture at all. The video model cannot
hear the voice, and lip sync models are trained on human faces. So the clip is made with a closed mouth, and this
opens the jaw on every syllable: the picture below the mouth line slides down and a mouth is painted into the gap.
The mouth's place is given once, on the clip's first used frame, and followed as the head moves.
"""
from __future__ import annotations

import subprocess

import numpy as np

import drama_sound

OPEN = 0.95         # how far the jaw drops at full volume, as a share of half the mouth's width
INSIDE = (38, 18, 72)       # BGR
TONGUE = (112, 92, 214)


def openness(voice, frames, fps):
    """[(open 0-1, wide 0-1)] per video frame, from the loudness and brightness of the voice. Bright sounds (ee, s)
    are wide and flat, dark sounds (oh, oo) are narrow and tall."""
    audio = drama_sound._samples(voice) / 32768
    step, size = 16000 / fps, 640
    loud, bright = np.zeros(frames), np.full(frames, 0.5)
    for i in range(frames):
        middle = int((i + 0.5) * step)
        part = audio[max(0, middle - size // 2):middle + size // 2]
        if len(part) < 64:
            continue
        loud[i] = np.sqrt(np.mean(part ** 2))
        power = np.abs(np.fft.rfft(part * np.hanning(len(part)))) ** 2
        hz = np.fft.rfftfreq(len(part), 1 / 16000)
        bright[i] = power[hz > 1500].sum() / (power.sum() + 1e-9)
    full = np.percentile(loud[loud > 0], 90) if (loud > 0).any() else 1
    drop = np.clip((loud / full - 0.12) / 0.88, 0, 1) ** 0.75
    for i in range(1, frames):      # opens at once, closes a little slower, like a jaw
        drop[i] = max(drop[i], drop[i - 1] * 0.45)
    return list(zip(drop, np.clip(bright * 2, 0, 1)))


def open_mouth(frame, x, y, half, angle, drop, wide):
    """One frame with the mouth opened by `drop`. (x, y) is the middle of the mouth line, `half` half its width."""
    import cv2
    gap = drop * half * OPEN
    if gap < 1:
        return frame
    reach = int(half * 3.2)
    x0, x1 = max(0, int(x - reach)), min(frame.shape[1], int(x + reach))
    y0, y1 = max(0, int(y - reach)), min(frame.shape[0], int(y + reach))
    area = frame[y0:y1, x0:x1]
    gy, gx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
    c, s = np.cos(angle), np.sin(angle)
    u = (gx - x) * c + (gy - y) * s         # along the mouth
    v = -(gx - x) * s + (gy - y) * c        # down the chin
    width = half * (0.6 + 0.3 * wide + 0.18 * min(1, drop * 2))      # a barely open mouth is narrower too
    lip = gap * np.sqrt(np.clip(1 - (u / width) ** 2, 0, 1))        # lower edge of the opening
    chin = gap * np.exp(-(u / (half * 1.5)) ** 2)                   # the jaw moves over a wider area than the mouth
    push = np.maximum(lip, chin * np.clip(v / (half * 0.35), 0, 1))
    fade = np.clip(1 - (v - push) / (half * 2.2), 0, 1)
    fade = fade * fade * (3 - 2 * fade)
    move = np.where(v > 0, push * fade, 0).astype(np.float32)
    warped = cv2.remap(area, (gx - x0 + move * s).astype(np.float32), (gy - y0 - move * c).astype(np.float32),
                       cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
    top = -0.16 * gap * np.sqrt(np.clip(1 - (u / width) ** 2, 0, 1))
    inside = np.clip(np.minimum(v - top, lip - v) / 1.3 + 0.5, 0, 1) * (np.abs(u) < width)
    tongue = np.clip((1 - (u / (width * 0.62)) ** 2 - ((v - gap * 1.02) / (gap * 0.5)) ** 2) * 3, 0, 1)
    shade = np.clip(0.55 + 0.45 * v / gap, 0.45, 1)[..., None]
    paint = (np.array(INSIDE) * (1 - tongue[..., None]) + np.array(TONGUE) * tongue[..., None]) * shade
    out = frame.copy()
    out[y0:y1, x0:x1] = (warped * (1 - inside[..., None]) + paint * inside[..., None]).astype(np.uint8)
    return out


class Follow:
    """Follows the muzzle from frame to frame: place, size and tilt."""

    def __init__(self, frame, x, y, half):
        import cv2
        self.cv2, self.grey = cv2, cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        self.x, self.y, self.half, self.angle = float(x), float(y), float(half), 0.0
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


def speak(clip, voice, out, mouth, fps=30):
    """Write `clip` again with the mouth following `voice`. `mouth` = [x, y, half width] as shares of the picture's
    width, height and width, on the first frame. The clip must already run at its final speed."""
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
    follow = Follow(frames[0], mouth[0] * wide, mouth[1] * high, mouth[2] * wide)
    writer = subprocess.Popen([ffmpeg(), '-y', '-v', 'error', '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-s',
                               f'{wide}x{high}', '-r', str(fps), '-i', '-', '-c:v', 'libx264', '-preset', 'fast',
                               '-crf', '12', '-pix_fmt', 'yuv420p', str(out)], stdin=subprocess.PIPE)
    for i, (frame, (drop, bright)) in enumerate(zip(frames, openness(voice, len(frames), fps))):
        place = follow.step(frame) if i else (follow.x, follow.y, follow.half, follow.angle)
        writer.stdin.write(open_mouth(frame, *place, drop, bright).tobytes())
    writer.stdin.close()
    if writer.wait(timeout=120):
        raise RuntimeError('Writing the talking clip failed')
    return out
