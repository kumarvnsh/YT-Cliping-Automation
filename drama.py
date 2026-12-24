"""Shotsnip's own AI short dramas: funny animal stories made on the laptop with local models.

Why (owner, 24 Dec 2026): Shotsnip should make its own AI videos and short dramas, on local models where possible.
A story file (dramas/*.json) lists the characters and shots. Each shot becomes a still picture, then a few seconds of
movement (both from ComfyUI on this laptop), then the voices, captions and cuts are put on top.

The laptop has 8 GB of VRAM and 16 GB of RAM, so shots are made one at a time and every finished picture, clip and
voice line is kept. Run the same command again after a crash and it carries on from the shot it stopped at.

  python drama.py dramas/paw-court-01.json            make the episode
  python drama.py dramas/paw-court-01.json --check    only check the story file
  python drama.py dramas/paw-court-01.json --pictures stop after the still pictures, to look at them first

A picture that came out wrong: give that shot "take": 1 (then 2, ...) in the story file and run again.
ComfyUI (in D:\\AI-Video, or COMFY_HOME) is started when it is not running, and closed again afterwards.
SHOTSNIP_ROOT points at the live checkout when this runs from another one.

This module never posts anything. It leaves episode.mp4 and metadata.json in work/dramas/<id>/.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import math
import os
import re
import subprocess
import time
from pathlib import Path

import requests

import drama_mouth
import drama_sound
from drama_sound import SOUNDS

ROOT = Path(__file__).resolve().parent
WORK = ROOT / 'work' / 'dramas'
TEMPLATES = ROOT / 'templates'
COMFY = 'http://127.0.0.1:8188'
COMFY_HOME = Path(os.environ.get('COMFY_HOME') or r'D:\AI-Video')
SHOTS = (5, 20)
MAX_WORDS = 14            # one breath, and it fits in two caption lines
MAX_SECONDS = 90         # a part of a series runs about a minute
SOUND_DELAY = {'gavel': 0.45}  # the knock lands after the first word instead of on top of it
MAX_STRETCH = 1.35        # a clip can be slowed this much before it looks like slow motion
FPS = 30
SKIP = 0.35               # Wan's first frames start pale and settle within this time (test clips, 24 Dec)
BATCH = 4                 # pictures or clips per turn: the model stays loaded, which is 2 to 3 times faster
TOO_HOT = 88              # this long at 88 C (HOT_SECONDS) stops the job
HOT_SECONDS = 20
COOL = 72                 # the test clips touched 88 C, so each piece starts from a cooler card
TAIL = 0.15               # quiet beat after each line; the first episode's 0.35 felt slow
CAPTION_WORDS = 3         # words on screen at once
ZOOMS = {'in': "1+0.10*on/{n}", 'punch': "if(lt(on,{n}*0.45),1,1.28)", 'still': '1'}
# Chatterbox has one voice, and stretching it into four characters sounded wrong (24 Dec). Kokoro has 28 English ones,
# is already on the laptop and runs on the processor, so it never waits for the graphics card.
VOICE = re.compile(r'[ab][fm]_[a-z]+')
VOICE_MODELS = Path(os.environ.get('HISTOLD_VOICE_DIR') or r'D:\histold\voice')
# YouTube stopped paying channels built on animals in distress being rescued (July 2026), so stories stay comedy.
# A story without animals says "animals": false.
DISTRESS = re.compile(r'\b(abandon\w*|starv\w*|abus\w*|bleed\w*|blood\w*|dying|dead|dies|drown\w*|injur\w*|wound\w*)\b', re.I)


class StoryError(ValueError):
    pass


def silent(shot):
    return not str(shot.get('line') or '').strip()


def check(story):
    """Every problem in a story file at once, so it is fixed in one go."""
    problems = []
    if not re.fullmatch(r'[a-z0-9-]+', str(story.get('id') or '')):
        problems.append('id must be lower case letters, digits and dashes')
    for key in ('title', 'style', 'series'):
        if not str(story.get(key) or '').strip():
            problems.append(f'{key} is missing')
    cast = story.get('characters') or {}
    shots = story.get('shots') or []
    for name, person in cast.items():
        if not VOICE.fullmatch(str(person.get('voice') or '')):
            problems.append(f'{name} needs a Kokoro voice such as bm_fable')
    if not SHOTS[0] <= len(shots) <= SHOTS[1]:
        problems.append(f'{len(shots)} shots, needs {SHOTS[0]} to {SHOTS[1]}')
    for i, shot in enumerate(shots, 1):
        line = str(shot.get('line') or '')
        if shot.get('sound') and shot['sound'] not in SOUNDS:
            problems.append(f'shot {i}: unknown sound {shot["sound"]!r}, use one of {", ".join(SOUNDS)}')
        if shot.get('zoom', 'in') not in ZOOMS:
            problems.append(f'shot {i}: unknown zoom {shot["zoom"]!r}, use one of {", ".join(ZOOMS)}')
        if silent(shot):  # a reaction shot: nobody speaks, "seconds" says how long it lasts
            if not 0.5 <= float(shot.get('seconds') or 0) <= 4:
                problems.append(f'shot {i}: a shot without a line needs "seconds", 0.5 to 4')
        elif shot.get('mouth') and not (len(shot['mouth']) in (6, 8) and all(0 < n < 1 for n in shot['mouth'])):
            problems.append(f'shot {i}: "mouth" is x, y of the left corner, top lip middle and right corner, 0 to 1')
        elif not shot.get('mouth') and not shot.get('offscreen'):
            problems.append(f'shot {i}: say where the "mouth" is, or "offscreen": true when nobody is seen talking')
        if not silent(shot) and shot.get('who') not in cast:
            problems.append(f'shot {i}: unknown character {shot.get("who")!r}')
        if len(line.split()) > MAX_WORDS:
            problems.append(f'shot {i}: the line can have {MAX_WORDS} words at most')
        for key in ('image', 'motion'):
            text = str(shot.get(key) or '')
            if not text.strip():
                problems.append(f'shot {i}: {key} is missing')
            for name in re.findall(r'\{(\w+)\}', text):
                if not (cast.get(name) or {}).get('look'):
                    problems.append(f'shot {i}: {{{name}}} has no look')
        if story.get('animals', True) and DISTRESS.search(' '.join(str(shot.get(k) or '') for k in ('line', 'image', 'motion'))):
            problems.append(f'shot {i}: animal suffering is not allowed, keep it funny')
    if problems:
        raise StoryError('; '.join(problems))
    return story


def picture_prompt(story, shot):
    """The full look of each character goes in every prompt: that is what keeps them the same from shot to shot."""
    text = re.sub(r'\{(\w+)\}', lambda m: story['characters'][m.group(1)]['look'], shot['image'])
    return f"{story['style']}. {text}. No text, no letters."


def motion_prompt(shot):
    # The video model cannot hear the line. Its own mouth movement never fits (owner, 24 Dec), so the mouth stays
    # shut here and drama_mouth.py moves it with the voice.
    shut = '. The mouth stays closed the whole time' if shot.get('mouth') else ''
    return shot['motion'] + shut + '. Lively natural movement, the same characters, stable camera.'


def seed_for(story, index, take=0):
    return int(hashlib.sha256(f"{story['id']}:{index}:{take}".encode()).hexdigest()[:8], 16)


# ---------- ComfyUI ----------

def fill(workflow, values):
    """Put values into a ComfyUI API workflow. Nodes are found by title: "PROMPT.text" sets input `text` of the node
    titled PROMPT. A missing title is an error, so a changed template cannot silently ignore the prompt."""
    graph = json.loads(json.dumps(workflow))
    for target, value in values.items():
        title, field = target.split('.')
        nodes = [n for n in graph.values() if (n.get('_meta') or {}).get('title') == title]
        if not nodes:
            raise RuntimeError(f'Workflow template has no node titled {title}')
        for node in nodes:
            node['inputs'][field] = value
    return graph


def gpu_heat():
    """The graphics card's temperature in C, or None when it cannot be read."""
    try:
        return int(subprocess.run(['nvidia-smi', '--query-gpu=temperature.gpu', '--format=csv,noheader'],
                                  capture_output=True, text=True, timeout=20, check=True).stdout.split()[0])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def comfy_up():
    try:
        return requests.get(f'{COMFY}/system_stats', timeout=5).ok
    except requests.RequestException:
        return False


@contextlib.contextmanager
def comfy_server(wait_seconds=300):
    """ComfyUI for as long as it is needed. One that was already running is used and left running."""
    if comfy_up():
        yield
        return
    cache = COMFY_HOME / 'cache'
    env = {**os.environ, 'HF_HOME': str(cache / 'hf'), 'TORCH_HOME': str(cache / 'hf' / 'torch'),
           'TEMP': str(cache / 'tmp'), 'TMP': str(cache / 'tmp'), 'PYTHONUTF8': '1', 'HF_HUB_OFFLINE': '1'}
    (cache / 'tmp').mkdir(parents=True, exist_ok=True)
    with (cache / 'comfyui.log').open('wb') as log:
        server = subprocess.Popen(
            [str(COMFY_HOME / 'venv' / 'Scripts' / 'python.exe'), '-u', 'main.py', '--listen', '127.0.0.1',
             '--port', '8188', '--disable-auto-launch', '--offline', '--disable-partner-nodes',
             '--output-directory', str(COMFY_HOME / 'output')],
            cwd=COMFY_HOME / 'ComfyUI', env=env, stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.time() + wait_seconds
            while not comfy_up():
                if server.poll() is not None or time.time() > deadline:
                    raise RuntimeError(f"ComfyUI did not start, see {cache / 'comfyui.log'}")
                time.sleep(3)
            yield
        finally:
            server.terminate()
            try:
                server.wait(timeout=30)
            except subprocess.TimeoutExpired:
                server.kill()


def comfy_run(graph, output, timeout):
    """Queue one workflow, wait for it and download its one output file."""
    reply = requests.post(f'{COMFY}/prompt', json={'prompt': graph}, timeout=30)
    if reply.status_code != 200:
        raise RuntimeError('ComfyUI refused the workflow: ' + reply.text[:500])
    job = reply.json()['prompt_id']
    deadline, hot_since, missed = time.time() + timeout, None, 0
    while time.time() < deadline:
        try:
            done = requests.get(f'{COMFY}/history/{job}', timeout=30).json().get(job)
            missed = 0
        except requests.RequestException:  # with the RAM full ComfyUI skips an answer now and then
            missed += 1
            if missed >= 10:
                raise RuntimeError('ComfyUI stopped answering') from None
            time.sleep(5)
            continue
        if done:
            if (done.get('status') or {}).get('status_str') == 'error':
                raise RuntimeError('ComfyUI failed: ' + json.dumps(done['status'].get('messages', []))[-500:])
            for node in (done.get('outputs') or {}).values():
                for kind in ('images', 'gifs', 'videos'):
                    for item in node.get(kind) or []:
                        if item.get('type') == 'output':
                            data = requests.get(f'{COMFY}/view', timeout=120, params={
                                k: item.get(k, '') for k in ('filename', 'subfolder', 'type')})
                            data.raise_for_status()
                            part = output.with_name(output.name + '.part')
                            part.write_bytes(data.content)
                            part.replace(output)
                            return output
            raise RuntimeError('ComfyUI finished without an output file')
        hot_since = (hot_since or time.time()) if (gpu_heat() or 0) >= TOO_HOT else None
        if hot_since and time.time() - hot_since >= HOT_SECONDS:
            requests.post(f'{COMFY}/interrupt', json={}, timeout=10)
            raise RuntimeError(f'Stopped: the graphics card stayed at {TOO_HOT} C. Run again once it has cooled')
        time.sleep(2)
    requests.post(f'{COMFY}/interrupt', json={}, timeout=10)
    raise RuntimeError(f'ComfyUI took longer than {timeout} s')


def comfy_upload(picture, name):
    with picture.open('rb') as handle:
        reply = requests.post(f'{COMFY}/upload/image', files={'image': (name, handle, 'image/png')},
                              data={'overwrite': 'true'}, timeout=60)
    reply.raise_for_status()
    return reply.json()['name']


def comfy_free():
    """Give the memory back, so Chatterbox and the bots' Qwen model can use the graphics card."""
    with contextlib.suppress(requests.RequestException):
        requests.post(f'{COMFY}/free', json={'unload_models': True, 'free_memory': True}, timeout=30)


@contextlib.contextmanager
def gpu_turn(wait_seconds=3600):
    """Hold the Shotsnip worker's lock for one batch. A clip being made or posted always goes first, and the worker
    gets a chance to run between any two batches."""
    import msvcrt
    from commentary import _free_gpu
    path = Path(os.environ.get('SHOTSNIP_ROOT') or ROOT) / 'work' / 'scheduler' / 'worker.lock'
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.time() + wait_seconds
    with path.open('a+b') as lock:
        if lock.tell() == 0:
            lock.write(b'0')
            lock.flush()
        while True:
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                if time.time() > deadline:
                    raise RuntimeError('The Shotsnip worker stayed busy for an hour') from None
                time.sleep(10)
        try:
            _free_gpu()
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def cool_down(limit=COOL, wait_seconds=240):
    """Wait for the graphics card to cool before the next piece. No reading (no NVIDIA tool) means no wait."""
    deadline = time.time() + wait_seconds
    while time.time() < deadline:
        heat = gpu_heat()
        if heat is None:
            return
        if heat <= limit:
            return
        time.sleep(10)


def draw_picture(story, index, folder):
    shot = story['shots'][index]
    graph = json.loads((TEMPLATES / 'drama-image.json').read_text(encoding='utf-8'))
    values = {'PROMPT.text': picture_prompt(story, shot), 'SAMPLER.seed': seed_for(story, index, shot.get('take', 0))}
    comfy_run(fill(graph, values), folder / f'shot-{index + 1:02}.png', 900)


def draw_clip(story, index, folder):
    shot = story['shots'][index]
    graph = json.loads((TEMPLATES / 'drama-video.json').read_text(encoding='utf-8'))
    name = comfy_upload(folder / f'shot-{index + 1:02}.png', f"{story['id']}-{index + 1:02}.png")
    values = {'PROMPT.text': motion_prompt(shot), 'START.image': name,
              'SAMPLER.seed': seed_for(story, index, shot.get('clip_take', 0))}
    comfy_run(fill(graph, values), folder / f'shot-{index + 1:02}.mp4', 1800)


def draw_missing(story, folder, kind, draw, turn, server):
    """Every missing picture (png) or clip (mp4), a few per turn. All pictures come before all clips, because
    swapping between the two models is the slow part."""
    todo = [i for i in range(len(story['shots'])) if not (folder / f'shot-{i + 1:02}.{kind}').is_file()]
    for at in range(0, len(todo), BATCH):
        with turn(), server():
            try:
                for i in todo[at:at + BATCH]:
                    cool_down()
                    began = time.time()
                    draw(story, i, folder)
                    print(f'Shot {i + 1} {kind} done in {time.time() - began:.0f} s', flush=True)
            finally:
                comfy_free()  # for a ComfyUI that was already running and stays open


# ---------- voices, captions, edit ----------

def pitch_filter(pitch):
    """Shift the pitch without changing the speed: a deeper cat, a squeakier hamster."""
    if abs(pitch - 1) < 0.01:
        return 'anull'
    return f'asetrate={round(48000 * pitch)},aresample=48000,atempo={1 / pitch:.5f}'


def plan(clip_seconds, voice_seconds, fixed=None):
    """[(start, length, stretch, hold)] per shot. The clip is slowed a little to cover its line; if that is not
    enough the last frame holds. A clip longer than its line is trimmed."""
    out, at = [], 0.0
    for clip, voice, seconds in zip(clip_seconds, voice_seconds, fixed or [None] * len(clip_seconds)):
        # Whole frames only: picture and sound of every shot end together, so nothing drifts over the episode.
        length = math.ceil(round((seconds or max(voice + TAIL, 1.0)) * FPS, 3)) / FPS
        stretch = min(MAX_STRETCH, max(1.0, length / clip))
        hold = max(0.0, length - clip * stretch)
        out.append((round(at, 4), round(length, 4), round(stretch, 4), round(hold, 3)))
        at += length
    return out


def _stamp(seconds):
    cs = max(0, round(seconds * 100))
    return f'{cs // 360000}:{cs // 6000 % 60:02}:{cs // 100 % 60:02}.{cs % 100:02}'


def _esc(text):
    return str(text).replace('\\', '＼').replace('{', '｛').replace('}', '｝').replace('\n', ' ')


def _colour(rgb):
    return f'&H00{rgb[4:6]}{rgb[2:4]}{rgb[0:2]}'


def word_groups(line, seconds):
    """[(start, end, words)]: a few words at a time, each on screen for its share of the letters. The voice gives no
    word times, and for lines this short the share lands close enough."""
    words = line.split()
    groups = [words[i:i + CAPTION_WORDS] for i in range(0, len(words), CAPTION_WORDS)]
    weights = [sum(len(w) + 2 for w in g) for g in groups]
    out, at = [], 0.0
    for group, weight in zip(groups, weights):
        end = at + seconds * weight / sum(weights)
        out.append((at, end, ' '.join(group)))
        at = end
    return out


def captions(story, timing, voice_seconds):
    """Big captions in the speaker's colour, a few words at a time, and the hook on top for the first shot."""
    head = ('[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\nWrapStyle: 0\n\n[V4+ Styles]\n'
            'Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, '
            'Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, '
            'Alignment, MarginL, MarginR, MarginV, Encoding\n'
            'Style: Hook,Arial Black,64,&H00000000,&H000000FF,&H00FFFFFF,&H00FFFFFF,1,0,0,0,100,100,0,0,3,18,0,8,110,110,250,1\n'
            'Style: Line,Arial Black,96,&H00FFFFFF,&H000000FF,&H00000000,&H64000000,1,0,0,0,100,100,0,0,1,10,4,2,90,90,500,1\n\n'
            '[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n')
    hook = story.get('hook') or story['series']
    rows = [f"Dialogue: 2,{_stamp(0)},{_stamp(max(2.5, timing[0][1]))},Hook,,0,0,0,,{{\\fad(0,150)}}{_esc(hook)}"]
    for shot, (start, _, _, _), voice in zip(story['shots'], timing, voice_seconds):
        if silent(shot):
            continue
        colour = _colour(story['characters'][shot['who']].get('color', 'FFFFFF'))
        for begin, end, words in word_groups(shot['line'], voice):
            rows.append(f"Dialogue: 1,{_stamp(start + begin)},{_stamp(start + end)},Line,,0,0,0,,"
                        f"{{\\c{colour}&\\fscx82\\fscy82\\t(0,90,\\fscx100\\fscy100)}}{_esc(words.upper())}")
    return head + '\n'.join(rows) + '\n'


def timed(clip, timing, out):
    """The clip at its final speed and length, without the pale first frames."""
    from live_clipper import ffmpeg
    _, length, stretch, hold = timing
    subprocess.run([ffmpeg(), '-y', '-v', 'error', '-i', str(clip), '-an', '-vf',
                    f'trim=start={SKIP},setpts={stretch}*(PTS-STARTPTS),fps={FPS},'
                    f'tpad=stop_mode=clone:stop_duration={hold + 0.5:.2f},trim=duration={length}',
                    '-c:v', 'libx264', '-preset', 'fast', '-crf', '12', '-pix_fmt', 'yuv420p', str(out)],
                   check=True, timeout=300)
    return out


def edit(story, clips, voices, folder, seconds=None):
    """Join the shots into one 1080x1920 episode with voices and captions."""
    from live_clipper import ffmpeg
    if seconds is None:
        from commentary import media_seconds as seconds
    voice_seconds = [seconds(v) if v else 0.0 for v in voices]
    timing = plan([seconds(c) - SKIP for c in clips], voice_seconds, [s.get('seconds') for s in story['shots']])
    total = sum(t[1] for t in timing)
    if total > MAX_SECONDS:
        raise StoryError(f'The episode is {total:.0f} s, the limit is {MAX_SECONDS}')
    (folder / 'episode.ass').write_text(captions(story, timing, voice_seconds), encoding='utf-8')
    n = len(clips)
    extras = [(drama_sound.write(folder / 'bed.wav', drama_sound.bed(total), 0.5), 0.0, 0.16)]
    for shot, (start, _, _, _) in zip(story['shots'], timing):
        if shot.get('sound'):
            path = folder / f"sound-{shot['sound']}.wav"
            extras.append((drama_sound.write(path, SOUNDS[shot['sound']](), 0.6), start + SOUND_DELAY.get(shot['sound'], 0), 0.32))
    quiet = drama_sound.write(folder / 'quiet.wav', drama_sound.np.zeros(drama_sound.RATE // 10), 0)
    sounds = [v or quiet for v in voices]
    ready = []
    for i, shot in enumerate(story['shots']):
        clip = timed(clips[i], timing[i], folder / f'timed-{i + 1:02}.mp4')
        if shot.get('mouth') and voices[i]:
            clip = drama_mouth.speak(clip, voices[i], shot['line'], folder / f'talking-{i + 1:02}.mp4', shot['mouth'], FPS)
        ready.append(clip)
    inputs = [part for path in [*ready, *sounds, *(e[0] for e in extras)] for part in ('-i', str(path))]
    graph = ''
    for i, (_, length, _, _) in enumerate(timing):
        zoom = ZOOMS[story['shots'][i].get('zoom', 'in')].format(n=max(1, round(length * FPS)))
        graph += (f'[{i}:v]scale=1620:2880:force_original_aspect_ratio=increase:flags=lanczos,crop=1620:2880,setsar=1,'
                  f"zoompan=z='{zoom}':x='(iw-iw/zoom)/2':y='(ih-ih/zoom)*0.42':d=1:s=1080x1920:fps={FPS},setsar=1[v{i}];")
        pitch, gain = 1.0, 1.0
        if voices[i]:
            pitch = drama_sound.pitch_for(voices[i], story['characters'][story['shots'][i]['who']].get('voice_hz'))
            gain = drama_sound.level_gain(voices[i])
        graph += (f'[{n + i}:a]aresample=48000,{pitch_filter(pitch)},volume={gain},'
                  f'aformat=channel_layouts=stereo,apad,'
                  f'atrim=duration={length},asetpts=PTS-STARTPTS[a{i}];')
    graph += ''.join(f'[v{i}][a{i}]' for i in range(n)) + f'concat=n={n}:v=1:a=1[vc][ac];'
    graph += '[vc]ass=episode.ass[vout];'
    for k, (_, start, gain) in enumerate(extras):
        graph += (f'[{2 * n + k}:a]aformat=sample_rates=48000:channel_layouts=stereo,volume={gain},'
                  f'adelay={round(start * 1000)}:all=1[x{k}];')
    graph += '[ac]' + ''.join(f'[x{k}]' for k in range(len(extras)))
    graph += (f'amix=inputs={len(extras) + 1}:duration=first:normalize=0,'
              'loudnorm=I=-14:TP=-1.5:LRA=11[aout]')
    out = folder / 'episode.mp4'
    done = subprocess.run([ffmpeg(), '-y', '-v', 'error', *inputs, '-filter_complex', graph, '-map', '[vout]',
                           '-map', '[aout]', '-t', f'{total:.4f}', '-c:v', 'libx264', '-preset', 'medium', '-crf', '19',
                           '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '160k', '-ar', '48000',
                           '-movflags', '+faststart', out.name], cwd=folder, capture_output=True, timeout=900)
    if done.returncode or not out.is_file():
        raise RuntimeError('Episode render failed: ' + done.stderr.decode(errors='replace')[-800:])
    return out, round(total, 2)


def fresh(story, folder):
    """Forget the pieces of any shot whose words or pictures changed since the last run, keep the rest."""
    path = folder / 'made-from.json'
    before = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
    now = {}
    for i, shot in enumerate(story['shots']):
        key = f'{i + 1:02}'
        now[key] = {'png': [picture_prompt(story, shot), shot.get('take', 0)], 'mp4': [motion_prompt(shot), shot.get('clip_take', 0)],
                    'wav': None if silent(shot) else
                    [shot['line'], *(story['characters'][shot['who']].get(k) for k in ('voice', 'speed'))]}
        old = before.get(key) or {}
        stale = [kind for kind in now[key] if old.get(kind) != now[key][kind]]
        if 'png' in stale:
            stale.append('mp4')  # the clip starts from the picture
        for kind in stale:
            (folder / f'shot-{key}.{kind}').unlink(missing_ok=True)
    path.write_text(json.dumps(now, indent=1, ensure_ascii=False), encoding='utf-8')


def speak_lines(lines):
    """[{text, voice, speed, output}]: every line in one go, so the voice model loads once."""
    request = lines[0]['output'].with_name('voices.json')
    request.write_text(json.dumps({'models': str(VOICE_MODELS), 'lines': [
        {**line, 'output': str(line['output'])} for line in lines]}, ensure_ascii=False), encoding='utf-8')
    python = os.environ.get('KOKORO_PYTHON') or str(COMFY_HOME / 'venv' / 'Scripts' / 'python.exe')
    done = subprocess.run([python, str(ROOT / 'kokoro_lines.py'), str(request)], capture_output=True, timeout=600)
    if done.returncode:
        raise RuntimeError('Kokoro voices failed: ' + done.stderr.decode(errors='replace')[-500:])


def make(story, speak=speak_lines, turn=gpu_turn, server=comfy_server, pictures_only=False):
    check(story)
    folder = WORK / story['id']
    folder.mkdir(parents=True, exist_ok=True)
    fresh(story, folder)
    draw_missing(story, folder, 'png', draw_picture, turn, server)
    if pictures_only:
        return folder, None
    draw_missing(story, folder, 'mp4', draw_clip, turn, server)
    names = [f'shot-{i + 1:02}' for i in range(len(story['shots']))]
    clips, voices = [folder / f'{n}.mp4' for n in names], [
        None if silent(shot) else folder / f'{n}.wav' for n, shot in zip(names, story['shots'])]
    lines = []
    for shot, voice in zip(story['shots'], voices):
        if voice and not voice.is_file():
            person = story['characters'][shot['who']]
            lines.append({'text': shot['line'], 'voice': person['voice'], 'speed': person.get('speed', 1),
                          'output': voice})
    if lines:
        speak(lines)
    video, seconds = edit(story, clips, voices, folder)
    meta = {k: story.get(k) for k in ('id', 'series', 'title', 'description', 'tags')}
    meta.update(duration_seconds=seconds, ai_generated=True, category='23')
    (folder / 'metadata.json').write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding='utf-8')
    return video, seconds


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('story', type=Path)
    parser.add_argument('--check', action='store_true', help='only check the story file')
    parser.add_argument('--pictures', action='store_true', help='stop after the still pictures')
    args = parser.parse_args(argv)
    story = check(json.loads(args.story.read_text(encoding='utf-8')))
    if args.check:
        print(f"{story['id']}: {len(story['shots'])} shots, looks good")
        return
    video, seconds = make(story, pictures_only=args.pictures)
    print(f'{video} ({seconds} s)' if seconds else f'Pictures are in {video}')


if __name__ == '__main__':
    main()
