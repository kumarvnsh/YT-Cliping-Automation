"""One story part a day on Shotsnip: YouTube, the Facebook Page and Instagram.

Owner, 24 Dec 2026: story videos replace the clips and the Top 3 Shorts, one a day, and a part goes out only after the
owner has watched and approved it. So nothing is posted unless scheduler.json has "stories": {"enabled": true} and the
part was added with --approve. The approved file is copied and fingerprinted: a new render never slips out in its place.

  python story_posts.py --approve work/drama-sample/zombie-flatmate-01.mp4 --meta work/dramas/<id>/metadata.json
  python story_posts.py --tick      (run every 30 minutes; it decides whether anything is due)
  python story_posts.py --status
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FOLDER = ROOT / 'work' / 'stories'
IST = timezone(timedelta(hours=5, minutes=30))
DEFAULTS = {'enabled': False, 'post_hour_ist': 19}
UNSETTLED = ('pending', 'uncertain')


def settings(config):
    return {**DEFAULTS, **(config.get('stories') or {})}


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def queue():
    path = FOLDER / 'queue.json'
    return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else []


def approve(video, meta):
    """Put a part the owner said yes to at the end of the line. Parts go out in the order they were approved."""
    import scheduled_clips as sc
    part, rows = meta['id'], queue()
    if not re.fullmatch(r'[a-z0-9-]+', part):
        raise ValueError('A part id may only have small letters, numbers and dashes')
    if any(row['id'] == part for row in rows):
        raise ValueError(f'{part} is already approved')
    if not meta.get('title') or len(meta['title']) > 100:
        raise ValueError('The title must have 1 to 100 characters')
    folder = FOLDER / part
    folder.mkdir(parents=True, exist_ok=True)
    kept = folder / 'part.mp4'
    shutil.copyfile(video, kept)
    sc.save(folder / 'metadata.json', meta)
    rows.append({'id': part, 'title': meta['title'], 'file': str(kept), 'sha256': digest(kept),
                 'approved_at': sc.now()})
    sc.save(FOLDER / 'queue.json', rows)
    return rows[-1]


def records(state):
    return [r for r in state.get('uploads', []) if r.get('kind') == 'story']


def waiting(state):
    posted = {r['part'] for r in records(state) if r['status'] == 'uploaded'}
    return [row for row in queue() if row['id'] not in posted]


def day(when):
    return datetime.fromisoformat(when).astimezone(IST).date()


def due(state, cfg, at):
    """The part to post now, or the reason there is none."""
    local = at.astimezone(IST)
    # A refused try counts too, so a bad file is tried once a day and not every half hour.
    if any(day(r['started_at']) == local.date() for r in records(state)):
        return None, 'done_today'
    if local.hour < cfg['post_hour_ist']:
        return None, 'too_early'
    rows = waiting(state)
    return (rows[0], 'due') if rows else (None, 'nothing_approved')


@contextmanager
def worker_lock(wait_seconds=1200):
    """The same lock as the clip worker and the video maker, so nobody else writes the ledger meanwhile."""
    import msvcrt
    import scheduled_clips as sc
    sc.WORK.mkdir(parents=True, exist_ok=True)
    deadline = time.time() + wait_seconds
    with (sc.WORK / 'worker.lock').open('a+b') as lock:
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
                    raise RuntimeError('The Shotsnip worker is busy; the story part waits for the next try') from None
                time.sleep(5)
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def post(row, state, yt=None, upload=None):
    import facebook_shotsnip as fb
    import instagram_shotsnip as ig
    import scheduled_clips as sc
    from youtube_cuts import _insert
    video = Path(row['file'])
    if digest(video) != row['sha256']:
        raise RuntimeError(f"{row['id']} changed after it was approved, so it was not posted")
    meta = {'description': '', 'tags': [], 'category': '23', **sc.read(video.parent / 'metadata.json', {})}
    yt = yt or sc.youtube()  # checks the login and the channel before anything is recorded
    record = {'operation': uuid.uuid4().hex, 'kind': 'story', 'part': row['id'], 'status': 'pending',
              'started_at': sc.now(), 'file': str(video), 'sha256': row['sha256'], 'title': meta['title'],
              'source': {'game': 'story', 'series': meta.get('series')}}
    state.setdefault('uploads', []).append(record)

    def keep():
        sc.save(sc.WORK / 'state.json', state)
    keep()
    try:
        video_id = (upload or _insert)(yt, video, meta)
    except Exception as exc:
        from googleapiclient.errors import HttpError
        refused = isinstance(exc, HttpError) and 400 <= exc.resp.status < 500 and exc.resp.status != 408
        record['status'] = 'rejected' if refused else 'uncertain'
        keep()
        raise RuntimeError(f"YouTube refused {row['id']}; it is tried again tomorrow" if refused else
                           f"YouTube never confirmed {row['id']}; posting is on hold so it can't go out twice") from None
    record.update(status='uploaded', video_id=video_id, finished_at=sc.now(), requested_privacy='public')
    state['last_upload_at'] = state['last_youtube_upload_at'] = time.time()
    keep()
    fb.crosspost(record, video, meta['title'], meta['description'], ROOT)
    keep()
    ig.crosspost(record, video, meta['title'], meta['description'], ROOT)
    keep()
    return record


def report(record, left):
    missed = [name for key, name in (('facebook', 'Facebook'), ('instagram', 'Instagram'))
              if (record.get(key) or {}).get('status') != 'published']
    text = f"🎬 Posted \"{record['title']}\"\nhttps://youtube.com/shorts/{record['video_id']}"
    if missed:
        text += f"\n⚠️ It did not reach {' or '.join(missed)}."
    if not left:
        text += '\nNo approved part is left for tomorrow.'
    return text


def tick(at=None, lock=worker_lock, tell=None, **kwargs):
    import instagram_shotsnip as ig
    import scheduled_clips as sc
    config = sc.read(ROOT / 'scheduler.json', {})
    cfg = settings(config)
    if cfg['enabled'] is not True:
        return {'status': 'disabled'}
    if tell is None:
        def tell(text):
            import animal_shorts
            return animal_shorts.tell_owner(animal_shorts.settings(config), text)
    with lock():
        state = sc.read(sc.WORK / 'state.json', {'uploads': []})
        stuck = next((r for r in state.get('uploads', []) if r.get('status') in UNSETTLED), None)
        if stuck:
            if not stuck.get('owner_told'):
                stuck['owner_told'] = sc.now()
                sc.save(sc.WORK / 'state.json', state)
                tell(f"⚠️ Shotsnip stories are on hold. YouTube never confirmed \"{stuck.get('title')}\". "
                     'Check if it is on the channel, then tell Claude.')
            return {'status': 'held', 'title': stuck.get('title')}
        # Story parts only: old clips that missed Instagram must stay off now that stories replaced them.
        again = ig.retry_missed({'uploads': records(state)}, lambda _: sc.save(sc.WORK / 'state.json', state), ROOT)
        row, why = due(state, cfg, at or datetime.now(timezone.utc))
        if not row:
            return {'status': why, **({'instagram_retry': again} if again else {})}
        try:
            record = post(row, state, **kwargs)
        except Exception as exc:  # no network, dead login or a missing file: tell the owner, try at the next tick
            note = [row['id'], str(exc)]
            if state.get('story_problem') != note:  # say it once, not every half hour
                state['story_problem'] = note
                sc.save(sc.WORK / 'state.json', state)
                tell(f'⚠️ {exc}')
            return {'status': 'failed', 'error': str(exc)}
        state.pop('story_problem', None)
        sc.save(sc.WORK / 'state.json', state)
        tell(report(record, waiting(state)))
        return {'status': 'published', 'part': row['id'], 'video_id': record['video_id'],
                **{key: (record.get(key) or {}).get('status') for key in ('facebook', 'instagram')}}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument('--approve', type=Path, metavar='VIDEO', help='a part the owner has watched and said yes to')
    choice.add_argument('--tick', action='store_true', help='post the next approved part if one is due')
    choice.add_argument('--status', action='store_true')
    parser.add_argument('--meta', type=Path, help="the part's metadata.json (with --approve)")
    args = parser.parse_args(argv)
    if args.approve:
        if not args.meta:
            parser.error('--approve needs --meta')
        result = approve(args.approve, json.loads(args.meta.read_text(encoding='utf-8')))
    elif args.tick:
        result = tick()
    else:
        import scheduled_clips as sc
        state = sc.read(sc.WORK / 'state.json', {'uploads': []})
        result = {'stories': settings(sc.read(ROOT / 'scheduler.json', {})),
                  'posted': [r['part'] for r in records(state) if r['status'] == 'uploaded'],
                  'waiting': [row['id'] for row in waiting(state)]}
    print(json.dumps(result, ensure_ascii=True))


if __name__ == '__main__':
    main()
