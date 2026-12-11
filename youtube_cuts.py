"""Narrated "Top 3" countdown Shorts for Shotsnip's YouTube channel.

Why (owner, 6 Dec 2026): since 21 Nov almost every Shotsnip Short got 0 to 40 views. Each one was a viral YouTube
Short uploaded again whole, so YouTube matched it to the original and kept it out of the Shorts feed, while the
same clips did well on Facebook and Instagram. The owner chose to stop raw reuploads on YouTube and test edited
cuts instead: the single clips keep going to the Facebook Page and Instagram only, and YouTube gets this.

A cut takes the three best clips Shotsnip already posted in the last few days (funny score, then laughing comments),
plays the last few seconds of each as #3, #2, #1 with a narrator, a countdown badge and a fixed title, and uploads it
as one Short. About two a day (cut_max_per_day, cut_gap_hours). No source credit anywhere, by the owner's choice.
"""
from __future__ import annotations

import re
import subprocess
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
WORK = ROOT / 'work' / 'cuts'
POSTED = ('uploaded', 'facebook_published')
CUT_RETRY_SECONDS = 3600  # rest after a failed cut (11 Dec: a failed narration was retried every tick)
LABEL = {'animals': 'animal', 'kids': 'kid', 'fails': 'fail'}
NUMBER_WORD = {1: 'one', 2: 'two', 3: 'three', 4: 'four', 5: 'five'}
TITLES = ['Top {n} funniest {label} moments today 😂', 'Ranking the {n} funniest {label} clips today 😂',
          '{n} {label} moments that broke me 😭', 'Try not to laugh: {n} {label} moments 😂']
TAGS = {'animal': ['funny animals', 'funny animal video', 'top 3', 'ranking', 'Shorts', 'Shotsnip'],
        'kid': ['funny kids', 'kids being kids', 'top 3', 'ranking', 'Shorts', 'Shotsnip'],
        'fail': ['funny fails', 'fails', 'top 3', 'ranking', 'Shorts', 'Shotsnip'],
        'mixed': ['funny moments', 'try not to laugh', 'top 3', 'ranking', 'Shorts', 'Shotsnip']}
HASHTAGS = {'animal': '#funnyanimals', 'kid': '#funnykids', 'fail': '#funnyfails', 'mixed': '#trynottolaugh'}
CATEGORY = {'animal': '15', 'kid': '23', 'fail': '23', 'mixed': '23'}
TOP_MARGIN = 230      # under the Shorts top bar
BOTTOM_MARGIN = 470   # above the Shorts title/channel band


def _time(row):
    for key in ('finished_at', 'started_at'):
        try:
            return datetime.fromisoformat(str(row.get(key))).timestamp()
        except (TypeError, ValueError):
            continue
    return None


def youtube_mode(cfg):
    return str(cfg.get('youtube_mode') or 'raw')


def cuts(state):
    return [r for r in state.get('uploads', []) if r.get('kind') == 'cut' and r.get('status') == 'uploaded']


def wait(state, cfg, at=None):
    """When the next cut may go out; None if now."""
    at = at or time.time()
    times = sorted(t for t in (_time(r) for r in cuts(state)) if t)
    waits = []
    if times and at - times[-1] < cfg['cut_gap_hours'] * 3600:
        waits.append(times[-1] + cfg['cut_gap_hours'] * 3600)
    day = [t for t in times if at - t < 86400]
    if len(day) >= cfg['cut_max_per_day']:
        waits.append(day[len(day) - cfg['cut_max_per_day']] + 86400)
    return max(waits) if waits else None


def pool(state, cfg, at=None):
    """Clips already posted (YouTube or social-only) in the last cut_pool_hours, not yet in a cut, file on disk."""
    at = at or time.time()
    used = set((state.get('animal') or {}).get('cut_used') or [])
    out = []
    for r in state.get('uploads', []):
        source = r.get('source') or {}
        when = _time(r)
        if (r.get('kind') == 'cut' or r.get('status') not in POSTED or source.get('game') != 'animals'
                or not when or at - when > cfg['cut_pool_hours'] * 3600 or r.get('operation') in used):
            continue
        if not Path(r.get('file', '')).is_file():
            continue
        out.append(r)
    return out


def _laugh(r):
    signal = (r.get('source') or {}).get('laughs') or {}
    return signal.get('share') or 0 if isinstance(signal, dict) else 0


def pick(rows, n):
    """The n best clips, one mix group if it has enough of them, best last (it is #1)."""
    def rank(r):
        s = r.get('source') or {}
        return (s.get('funny_score') or 0, _laugh(r), s.get('views') or 0)
    groups = {}
    for r in rows:
        groups.setdefault((r.get('source') or {}).get('mix') or 'animals', []).append(r)
    full = [g for g in groups.values() if len(g) >= n]
    chosen = max(full, key=lambda g: sum(rank(r)[0] for r in sorted(g, key=rank)[-n:])) if full else rows
    best = sorted(chosen, key=rank)[-n:]
    if len(best) < n:
        return None
    mixes = {(r.get('source') or {}).get('mix') for r in best}
    label = LABEL.get(mixes.pop(), 'mixed') if len(mixes) == 1 else 'mixed'
    return best, label  # ascending: the first plays as #n, the last as #1


def spoken(title):
    """A clip's title as a narrator would say it: no emoji, hashtags or trailing dots."""
    text = re.sub(r'#\w+', '', str(title or ''))
    text = ''.join(ch for ch in text if ch.isalnum() or ch in " '’,.!?-&")
    return re.sub(r'\s+', ' ', text).strip(" .,-")


def script(best, label):
    n = len(best)
    lines = []
    for i, r in enumerate(best):
        place = n - i
        name = spoken(r.get('title')) or 'this one'
        if i == 0:
            group = {'animal': 'animal', 'kid': 'kid', 'fail': 'fail'}.get(label, 'funny')
            lines.append(f"Top {NUMBER_WORD.get(n, n)} {group} moments today. Number {NUMBER_WORD.get(place, place)}: {name}.")
        elif place == 1:
            lines.append(f"And number one: {name}.")
        else:
            lines.append(f"Number {NUMBER_WORD.get(place, place)}: {name}.")
    return lines


def title_for(label, n, count):
    template = TITLES[count % len(TITLES)]
    text = template.format(n=n, label='' if label == 'mixed' else label)
    return re.sub(r'\s+', ' ', text).strip()[:100]


def description_for(label, best):
    hooks = [spoken(r.get('title')) for r in reversed(best)]
    lines = [f'#{i + 1} {h}' for i, h in enumerate(hooks) if h]
    tags = ' '.join(dict.fromkeys([HASHTAGS[label], '#funny', '#top3', '#shorts']))
    return 'Which one got you? 👇\n\n' + '\n'.join(lines) + '\n\n' + tags


def _esc(text):
    return str(text).replace('\\', '＼').replace('{', '｛').replace('}', '｝').replace('\n', ' ')


def _stamp(seconds):
    cs = max(0, round(seconds * 100))
    s, c = divmod(cs, 100)
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    return f'{h}:{m:02}:{s:02}.{c:02}'


def overlay(header, segments):
    """ASS: a fixed header for the whole cut, a big countdown badge per clip, and the spoken line as a caption.
    segments = [(start, end, place, line, voice_seconds)]."""
    total = segments[-1][1] if segments else 0
    head = ('[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\nWrapStyle: 0\n\n[V4+ Styles]\n'
            'Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, '
            'Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, '
            'Alignment, MarginL, MarginR, MarginV, Encoding\n'
            f'Style: Head,Arial Black,58,&H00FFFFFF,&H000000FF,&H00000000,&H96000000,1,0,0,0,100,100,0,0,3,14,0,8,90,90,{TOP_MARGIN},1\n'
            f'Style: Badge,Arial Black,170,&H0000E5FF,&H000000FF,&H00000000,&H64000000,1,0,0,0,100,100,0,0,1,10,4,7,70,70,{TOP_MARGIN + 140},1\n'
            f'Style: Line,Arial Black,56,&H00FFFFFF,&H000000FF,&H00000000,&H64000000,1,0,0,0,100,100,0,0,1,6,3,2,150,150,{BOTTOM_MARGIN},1\n\n'
            '[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n')
    rows = [f'Dialogue: 2,{_stamp(0)},{_stamp(total)},Head,,0,0,0,,{_esc(header)}']
    for start, end, place, line, voice in segments:
        rows.append(f'Dialogue: 3,{_stamp(start)},{_stamp(end)},Badge,,0,0,0,,{{\\fad(120,0)}}#{place}')
        if line:
            rows.append(f'Dialogue: 1,{_stamp(start)},{_stamp(min(end, start + max(voice, 2.0) + 0.4))},Line,,0,0,0,,'
                        f'{{\\fad(120,250)}}{_esc(line)}')
    return head + '\n'.join(rows) + '\n'


def segment_window(duration, seconds):
    """The part of a posted clip to use: its last `seconds`, where the punchline usually is and the clip's own
    hook caption (first 5 s) is gone. A clip shorter than that plays whole."""
    if duration <= seconds:
        return 0.0, round(duration, 2)
    start = duration - seconds
    return round(start, 2), round(seconds, 2)


def render(best, lines, header, folder, cfg, speak=None):
    """One 1080x1920 cut: clips in countdown order, narrator over each, clip sound ducked while the narrator talks."""
    from commentary import media_seconds, speak as default_speak
    from live_clipper import ffmpeg
    speak = speak or default_speak
    folder.mkdir(parents=True, exist_ok=True)
    inputs, segments, at, voices = [], [], 0.0, []
    for i, (row, line) in enumerate(zip(best, lines)):
        start, length = segment_window(media_seconds(row['file']), cfg['cut_segment_seconds'])
        voice = folder / f'voice-{i}.mp3'
        voice_seconds, _ = speak(line, voice, cfg['cut_voice'])
        place = len(best) - i
        segments.append((at, at + length, place, line, voice_seconds))
        voices.append((voice, at, voice_seconds))
        inputs += ['-ss', f'{start:.2f}', '-t', f'{length:.2f}', '-i', str(row['file'])]
        at += length
    for voice, _, _ in voices:
        inputs += ['-i', str(voice)]
    (folder / 'cut.ass').write_text(overlay(header, segments), encoding='utf-8')
    n = len(best)
    fmt = 'aformat=sample_rates=48000:channel_layouts=stereo'
    graph = ''.join(f'[{i}:v]scale=1080:1920,setsar=1,fps=30[v{i}];[{i}:a]{fmt}[a{i}];' for i in range(n))
    graph += ''.join(f'[v{i}][a{i}]' for i in range(n)) + f'concat=n={n}:v=1:a=1[vc][ac];'
    graph += '[vc]ass=cut.ass[vout];'
    duck = ','.join(f"volume=enable='between(t,{s:.2f},{s + d + 0.3:.2f})':volume=0.22" for _, s, d in voices)
    graph += f'[ac]{duck}[bed];'
    for k, (_, s, _) in enumerate(voices):
        ms = int(s * 1000)
        graph += f'[{n + k}:a]{fmt},volume=1.6,adelay={ms}|{ms}[n{k}];'
    graph += '[bed]' + ''.join(f'[n{k}]' for k in range(len(voices)))
    graph += f'amix=inputs={len(voices) + 1}:duration=first:normalize=0,loudnorm=I=-14:TP=-1.5:LRA=11[aout]'
    out = folder / 'cut.mp4'
    r = subprocess.run([ffmpeg(), '-y', '-v', 'error', *inputs, '-filter_complex', graph,
                        '-map', '[vout]', '-map', '[aout]', '-c:v', 'libx264', '-preset', 'medium', '-crf', '20',
                        '-pix_fmt', 'yuv420p', '-maxrate', '8M', '-bufsize', '16M',
                        '-c:a', 'aac', '-b:a', '160k', '-ar', '48000', '-movflags', '+faststart', out.name],
                       cwd=folder, capture_output=True, timeout=900)
    if r.returncode != 0 or not out.is_file():
        raise RuntimeError('Cut render failed: ' + r.stderr.decode(errors='replace')[-800:])
    return out, round(at, 2)


def tick(state, config, yt=None, speak=None, upload=None):
    """Make and upload one cut when one is due and enough clips are waiting. Returns None when nothing is due."""
    import animal_shorts
    import scheduled_clips as sc
    cfg = animal_shorts.settings(config)
    if youtube_mode(cfg) != 'edited':
        return None
    # After a failed cut, rest an hour instead of retrying (and re-rendering) on every 5 min tick.
    if time.time() - ((state.get('animal') or {}).get('cut_failed_at') or 0) < CUT_RETRY_SECONDS:
        return None
    if wait(state, cfg):
        return None
    chosen = pick(pool(state, cfg), cfg['cut_clips'])
    if not chosen:
        return None
    best, label = chosen
    lines = script(best, label)
    count = len(cuts(state))
    n = len(best)
    header = f'TOP {n} ' + {'mixed': 'FUNNIEST MOMENTS'}.get(label, f'FUNNIEST {label.upper()} MOMENTS')
    folder = WORK / f'{datetime.now():%Y%m%d-%H%M%S}-cut'
    sc.progress(state, 'finishing', f'Making a Top {n} cut for YouTube from {n} posted clips')
    video, duration = render(best, lines, header, folder, cfg, speak=speak)
    meta = {'title': title_for(label, n, count), 'description': description_for(label, best),
            'tags': TAGS[label], 'category': CATEGORY[label], 'label': label, 'lines': lines,
            'parts': [r.get('operation') for r in best], 'duration_seconds': duration}
    sc.save(folder / 'metadata.json', meta)
    record = {'operation': uuid.uuid4().hex, 'kind': 'cut', 'status': 'pending', 'started_at': sc.now(),
              'file': str(video), 'title': meta['title'], 'parts': meta['parts'],
              'source': {'game': 'cut', 'mix': label}}
    state.setdefault('uploads', []).append(record)
    animal = state.setdefault('animal', {})
    animal['cut_used'] = ((animal.get('cut_used') or []) + meta['parts'])[-300:]
    sc.save(sc.WORK / 'state.json', state)
    sc.progress(state, 'uploading', f'Uploading cut "{meta["title"]}"')
    try:
        video_id = (upload or _insert)(yt or sc.youtube(), video, meta)
    except Exception as exc:
        from googleapiclient.errors import HttpError
        rejected = isinstance(exc, HttpError) and 400 <= exc.resp.status < 500 and exc.resp.status != 408
        record['status'] = 'rejected' if rejected else 'uncertain'
        sc.save(sc.WORK / 'state.json', state)
        raise RuntimeError('YouTube rejected the cut' if rejected else
                           'Cut upload response uncertain; publishing held to prevent duplicates') from None
    record.update(status='uploaded', video_id=video_id, finished_at=sc.now(), requested_privacy='public')
    state['last_youtube_upload_at'] = time.time()
    sc.save(sc.WORK / 'state.json', state)
    sc.progress(state, 'published', f'Published cut "{meta["title"]}" on YouTube')
    return {'status': 'cut_published', 'video_id': video_id, 'clips': len(best)}


def _insert(yt, video, meta):
    from googleapiclient.http import MediaFileUpload
    return yt.videos().insert(part='snippet,status', body={
        'snippet': {'title': meta['title'], 'description': meta['description'], 'tags': meta['tags'],
                    'categoryId': meta['category']},
        'status': {'privacyStatus': 'public', 'selfDeclaredMadeForKids': False}},
        media_body=MediaFileUpload(str(video), mimetype='video/mp4', resumable=True)).execute(num_retries=0)['id']
