import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import animal_shorts
import youtube_cuts as cuts
import youtube_rules

# Real time, not a fixed date: tick() pools clips from the last 72 h of the wall clock.
NOW = datetime.now(timezone.utc).replace(microsecond=0)


def row(tmp, i, hours_ago, mix='animals', score=7, status='facebook_published', kind=None, title=None):
    f = Path(tmp) / f'clip{i}.mp4'
    f.write_bytes(b'0')
    r = {'operation': f'op{i}', 'status': status, 'file': str(f), 'title': title or f'Clip {i} 😂 #funny',
         'finished_at': (NOW - timedelta(hours=hours_ago)).isoformat(),
         'source': {'game': 'animals', 'mix': mix, 'funny_score': score, 'views': 1000 + i,
                    'laughs': {'comments': 40, 'laughing': i, 'share': i / 40}}}
    if kind:
        r['kind'] = kind
    return r


CFG = animal_shorts.settings({'animal_shorts': {'query_mix': {'animals': 1}}})


def test_pool_takes_recent_posted_clips_not_used_yet(tmp_path):
    rows = [row(tmp_path, 1, 2), row(tmp_path, 2, 80), row(tmp_path, 3, 5, status='social_failed'),
            row(tmp_path, 4, 3), row(tmp_path, 5, 1, kind='cut')]
    state = {'uploads': rows, 'animal': {'cut_used': ['op4']}}
    assert [r['operation'] for r in cuts.pool(state, CFG, NOW.timestamp())] == ['op1']


def test_pick_prefers_one_group_and_puts_the_best_last(tmp_path):
    rows = [row(tmp_path, 1, 1, 'kids', 9), row(tmp_path, 2, 1, 'animals', 6), row(tmp_path, 3, 1, 'animals', 8),
            row(tmp_path, 4, 1, 'animals', 7), row(tmp_path, 5, 1, 'fails', 10)]
    best, label = cuts.pick(rows, 3)
    assert [r['operation'] for r in best] == ['op2', 'op4', 'op3'] and label == 'animal'
    assert cuts.pick(rows[:2], 3) is None
    best, label = cuts.pick([rows[0], rows[1], rows[4]], 3)
    assert label == 'mixed' and best[-1]['operation'] == 'op5'


def test_script_and_metadata_have_no_credit_and_read_cleanly(tmp_path):
    rows = [row(tmp_path, i, 1, title=t) for i, t in enumerate(['He chose gravity 😅', 'Bro tried the head method 🥕',
                                                                 'This kid is running the house 😭 #kids'])]
    lines = cuts.script(rows, 'kid')
    assert lines == ['Top three kid moments today. Number three: He chose gravity.',
                     'Number two: Bro tried the head method.', 'And number one: This kid is running the house.']
    text = cuts.description_for('kid', rows)
    assert text.splitlines()[2] == '#1 This kid is running the house' and 'credit' not in text.lower()
    assert cuts.title_for('mixed', 3, 0) == 'Top 3 funniest moments today 😂'


def test_overlay_and_segments():
    assert cuts.segment_window(40, 15) == (25, 15)
    assert cuts.segment_window(9.5, 15) == (0, 9.5)
    ass = cuts.overlay('TOP 3 FUNNIEST ANIMAL MOMENTS', [(0, 15, 3, 'Number three: x', 2.5), (15, 30, 2, 'y', 1)])
    assert 'TOP 3 FUNNIEST ANIMAL MOMENTS' in ass and '#3' in ass and '#2' in ass
    assert 'Dialogue: 2,0:00:00.00,0:00:30.00,Head' in ass


def test_pacing(tmp_path):
    cut = row(tmp_path, 9, 3, kind='cut', status='uploaded')
    cut['video_id'] = 'c1'
    state = {'uploads': [cut]}
    assert cuts.wait(state, CFG, NOW.timestamp()) == NOW.timestamp() + 7 * 3600
    assert cuts.wait({'uploads': []}, CFG, NOW.timestamp()) is None
    # a cut never holds back a single clip's slot
    assert youtube_rules.youtube_uploads(state) == []
    social = row(tmp_path, 1, 1)
    assert [r['operation'] for _, r in youtube_rules.youtube_uploads({'uploads': [cut, social]})] == ['op1']


def test_tick_renders_uploads_and_marks_clips_used(tmp_path):
    import scheduled_clips as sc
    rows = [row(tmp_path, i, 2 + i, score=6 + i) for i in range(1, 5)]
    state = {'uploads': rows, 'animal': {}}
    sent = []

    def fake_render(best, lines, header, folder, cfg, speak=None):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'cut.mp4').write_bytes(b'0')
        sent.append((header, lines))
        return folder / 'cut.mp4', 45.0

    with patch.object(sc, 'WORK', tmp_path), patch.object(sc, 'progress', lambda *a: None), \
            patch.object(cuts, 'WORK', tmp_path / 'cuts'), patch.object(cuts, 'render', fake_render):
        result = cuts.tick(state, {'animal_shorts': {'query_mix': {'animals': 1}}}, yt=object(),
                           upload=lambda yt, video, meta: sent.append(meta) or 'cutvid')
        again = cuts.tick(state, {'animal_shorts': {'query_mix': {'animals': 1}}}, yt=object(),
                          upload=lambda *a: 1 / 0)
    assert result == {'status': 'cut_published', 'video_id': 'cutvid', 'clips': 3}
    assert again is None  # the 10 h gap
    header, lines = sent[0]
    meta = sent[1]
    assert header == 'TOP 3 FUNNIEST ANIMAL MOMENTS' and lines[-1].startswith('And number one: Clip 4')
    assert meta['category'] == '15' and set(state['animal']['cut_used']) == {'op2', 'op3', 'op4'}
    cut = state['uploads'][-1]
    assert (cut['kind'], cut['status'], cut['video_id']) == ('cut', 'uploaded', 'cutvid')


def test_raw_mode_makes_no_cuts(tmp_path):
    state = {'uploads': [row(tmp_path, i, 1) for i in range(3)]}
    assert cuts.tick(state, {'animal_shorts': {'youtube_mode': 'raw', 'query_mix': {'animals': 1}}}) is None


def test_a_failed_cut_rests_an_hour(tmp_path):
    import time
    state = {'uploads': [row(tmp_path, i, 2) for i in range(1, 5)], 'animal': {'cut_failed_at': time.time() - 60}}
    with patch.object(cuts, 'render', lambda *a, **k: 1 / 0):
        assert cuts.tick(state, {'animal_shorts': {'query_mix': {'animals': 1}}}, yt=object()) is None


def test_chatterbox_failure_switches_the_rest_to_edge(tmp_path, monkeypatch):
    import commentary
    calls = []
    monkeypatch.setattr(commentary, '_chatterbox_down_until', 0.0)
    monkeypatch.setattr(commentary, '_chatterbox', lambda *a: calls.append('cb') or (_ for _ in ()).throw(TimeoutError()))

    async def edge(text, path, voice, rate):
        calls.append('edge')
        Path(path).write_bytes(b'0' * 2000)
        return [{'word': 'hi', 'start': 0, 'end': 1}]
    monkeypatch.setattr(commentary, '_speak', edge)
    monkeypatch.setattr(commentary, 'media_seconds', lambda p: 1.0)
    commentary.speak('one', tmp_path / 'a.mp3', 'chatterbox:0.7:0.4')
    commentary.speak('two', tmp_path / 'b.mp3', 'chatterbox:0.7:0.4')
    assert calls == ['cb', 'edge', 'edge']


def test_edge_failure_keeps_its_cause(tmp_path, monkeypatch):
    import commentary
    import pytest

    async def broken(*a):
        raise ConnectionError('403 Forbidden')
    monkeypatch.setattr(commentary, '_speak', broken)
    monkeypatch.setattr(commentary.time, 'sleep', lambda s: None)
    with pytest.raises(RuntimeError, match='403 Forbidden'):
        commentary.speak('x', tmp_path / 'a.mp3', commentary.DEFAULT_VOICE)
