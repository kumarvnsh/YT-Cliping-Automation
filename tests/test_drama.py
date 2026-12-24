import contextlib
import copy
import json
import subprocess
from pathlib import Path

import pytest

import drama
import drama_mouth
import drama_sound

STORY = json.loads((Path(drama.ROOT) / 'dramas' / 'paw-court-01.json').read_text(encoding='utf-8'))


def test_every_story_file_is_valid():
    for path in (Path(drama.ROOT) / 'dramas').glob('*.json'):
        assert drama.check(json.loads(path.read_text(encoding='utf-8')))['id'] == path.stem


def test_check_lists_every_problem_at_once():
    story = copy.deepcopy(STORY)
    story['shots'][0]['who'] = 'ghost'
    story['shots'][1]['line'] = 'word ' * 20
    story['shots'][2]['image'] = 'an abandoned {dragon}'
    with pytest.raises(drama.StoryError) as err:
        drama.check(story)
    for part in ("shot 1: unknown character 'ghost'", 'shot 2: the line can have', 'shot 3: {dragon} has no look',
                 'shot 3: animal suffering'):
        assert part in str(err.value)


def test_characters_are_described_in_full_in_every_picture():
    prompt = drama.picture_prompt(STORY, STORY['shots'][1])
    assert STORY['characters']['judge']['look'] in prompt and '{' not in prompt


def test_fill_sets_nodes_by_title_and_refuses_a_missing_one():
    flow = {'3': {'inputs': {'text': 'old'}, '_meta': {'title': 'PROMPT'}}}
    assert drama.fill(flow, {'PROMPT.text': 'new'})['3']['inputs']['text'] == 'new'
    assert flow['3']['inputs']['text'] == 'old'
    with pytest.raises(RuntimeError, match='SAMPLER'):
        drama.fill(flow, {'SAMPLER.seed': 1})


def test_plan_slows_a_clip_then_holds_and_trims_long_ones():
    slowed, held, trimmed, reaction = drama.plan([3.0, 3.0, 5.0, 3.0], [3.45, 5.25, 2.25, 0], [None, None, None, 1.3])
    assert slowed[1] == 3.6 and slowed[2] == 1.2 and slowed[3] == 0
    assert held[2] == drama.MAX_STRETCH and held[3] == pytest.approx(1.35)
    assert trimmed[1] == 2.4 and trimmed[2] == 1.0
    assert trimmed[0] == pytest.approx(slowed[1] + held[1])
    assert reaction[1] == 1.3


def test_captions_show_a_few_words_at_a_time_for_the_whole_line():
    groups = drama.word_groups('I only eat shoes and socks', 3.0)
    assert [g[2] for g in groups] == ['I only eat', 'shoes and socks']
    assert groups[0][0] == 0 and groups[0][1] == groups[1][0] and groups[1][1] == pytest.approx(3.0)


def test_only_changed_shots_are_made_again(tmp_path):
    drama.fresh(STORY, tmp_path)
    for shot in ('01', '02'):
        for kind in ('png', 'mp4', 'wav'):
            (tmp_path / f'shot-{shot}.{kind}').write_bytes(b'x')
    story = copy.deepcopy(STORY)
    story['shots'][0]['line'] = 'A new line.'
    story['shots'][1]['take'] = 1
    drama.fresh(story, tmp_path)
    assert sorted(p.name for p in tmp_path.glob('shot-*')) == ['shot-01.mp4', 'shot-01.png', 'shot-02.wav']


def test_make_joins_shots_and_resumes(tmp_path, monkeypatch):
    from live_clipper import ffmpeg
    drawn, spoken = [], []

    def lavfi(source, out, *more):
        subprocess.run([ffmpeg(), '-y', '-v', 'error', '-f', 'lavfi', '-i', source, *more, str(out)], check=True)

    def picture(story, i, folder):
        (folder / f'shot-{i + 1:02}.png').write_bytes(b'x')

    def clip(story, i, folder):
        drawn.append(i)
        lavfi('testsrc2=size=120x208:rate=24:duration=1.4', folder / f'shot-{i + 1:02}.mp4', '-pix_fmt', 'yuv420p')

    def speak(lines):
        for line in lines:
            spoken.append((line['text'], line['voice']))
            lavfi('sine=frequency=300:duration=1', line['output'])

    monkeypatch.setattr(drama, 'WORK', tmp_path)
    monkeypatch.setattr(drama, 'draw_picture', picture)
    monkeypatch.setattr(drama, 'draw_clip', clip)
    monkeypatch.setattr(drama, 'cool_down', lambda: None)
    monkeypatch.setattr(drama, 'comfy_free', lambda: None)
    reaction = {'image': 'a cat', 'motion': 'it blinks', 'seconds': 1.2, 'zoom': 'punch'}
    story = {**STORY, 'shots': [*STORY['shots'][:4], reaction]}
    video, seconds = drama.make(story, speak=speak, turn=contextlib.nullcontext, server=contextlib.nullcontext)
    from commentary import media_seconds
    assert media_seconds(video) == pytest.approx(seconds, abs=0.05)
    assert json.loads((video.parent / 'metadata.json').read_text(encoding='utf-8'))['ai_generated'] is True
    drama.make(story, speak=speak, turn=contextlib.nullcontext, server=contextlib.nullcontext)
    assert drawn == list(range(5)) and len(spoken) == 4 and spoken[1][1] == 'am_onyx'


def test_templates_take_the_prompt_seed_and_picture(tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(drama, 'comfy_run', lambda graph, output, timeout: sent.append(graph))
    monkeypatch.setattr(drama, 'comfy_upload', lambda picture, name: name)
    drama.draw_picture(STORY, 1, tmp_path)
    drama.draw_clip(STORY, 1, tmp_path)
    picture, clip = ({n['_meta']['title']: n['inputs'] for n in g.values()} for g in sent)
    assert 'orange tabby' in picture['PROMPT']['text'] and picture['SAMPLER']['seed'] == drama.seed_for(STORY, 1)
    assert 'bangs the wooden gavel' in clip['PROMPT']['text'] and clip['START']['image'] == 'paw-court-01-02.png'


class Reply:
    ok, status_code = True, 200

    def __init__(self, body):
        self.body = body

    def json(self):
        return self.body


def test_a_card_that_stays_hot_stops_the_job(tmp_path, monkeypatch):
    clock, posts = [0.0], []
    monkeypatch.setattr(drama.time, 'time', lambda: clock[0])
    monkeypatch.setattr(drama.time, 'sleep', lambda s: clock.__setitem__(0, clock[0] + s))
    monkeypatch.setattr(drama, 'gpu_heat', lambda: 90)
    monkeypatch.setattr(drama.requests, 'get', lambda *a, **k: Reply({}))
    monkeypatch.setattr(drama.requests, 'post', lambda url, **k: posts.append(url) or Reply({'prompt_id': 'x'}))
    with pytest.raises(RuntimeError, match='stayed at 88 C'):
        drama.comfy_run({}, tmp_path / 'a.png', 900)
    assert posts[-1].endswith('/interrupt') and clock[0] < 60


def test_a_running_comfyui_is_used_and_left_running(monkeypatch):
    monkeypatch.setattr(drama, 'comfy_up', lambda: True)
    monkeypatch.setattr(drama.subprocess, 'Popen', lambda *a, **k: pytest.fail('started a second ComfyUI'))
    with drama.comfy_server():
        pass


def test_voice_pitch_is_read_and_moved_to_the_character(tmp_path):
    t = drama_sound._t(1.0)
    line = drama_sound.write(tmp_path / 'line.wav', sum(drama_sound.np.sin(2 * 3.14159265 * 180 * n * t) / n
                                                        for n in range(1, 6)), 0.5)
    assert drama_sound.voice_hz(line) == pytest.approx(180, rel=0.03)
    assert drama_sound.pitch_for(line, 150) == pytest.approx(150 / 180, rel=0.03)
    assert drama_sound.pitch_for(line, None) == 1.0
    out = tmp_path / 'deep.wav'
    from live_clipper import ffmpeg
    subprocess.run([ffmpeg(), '-y', '-v', 'error', '-i', str(line), '-af',
                    'aresample=48000,' + drama.pitch_filter(drama_sound.pitch_for(line, 150)), str(out)], check=True)
    assert drama_sound.voice_hz(out) == pytest.approx(150, rel=0.05)


def test_quiet_and_loud_lines_end_up_equal(tmp_path):
    tone = drama_sound.np.sin(2 * 3.14159265 * 200 * drama_sound._t(1.0))
    quiet = drama_sound.level_gain(drama_sound.write(tmp_path / 'quiet.wav', tone, 0.1))
    loud = drama_sound.level_gain(drama_sound.write(tmp_path / 'loud.wav', tone, 0.4))
    assert quiet == pytest.approx(4 * loud, rel=0.01)


def test_every_line_says_who_is_seen_talking():
    story = copy.deepcopy(STORY)
    del story['shots'][1]['mouth']
    story['shots'][2]['mouth'] = [300, 200, 40]
    with pytest.raises(drama.StoryError) as err:
        drama.check(story)
    assert 'shot 2: say where the "mouth" is' in str(err.value) and 'shot 3: "mouth" is x, y' in str(err.value)


def test_the_mouth_follows_the_voice(tmp_path, monkeypatch):
    t = drama_sound._t(0.5)
    tone = sum(drama_sound.np.sin(2 * 3.14159265 * 150 * n * t) / n for n in range(1, 5))
    voice = drama_sound.write(tmp_path / 'v.wav', drama_sound.np.concatenate([tone, tone * 0, tone]), 0.5)
    # a made-up word cannot be matched to sounds: the mouth then follows loudness
    jaws = [jaw for jaw, _ in drama_mouth.shapes(voice, 'Zzqx!', 45, 30)]
    assert min(jaws[2:13]) > 0.6 and max(jaws[21:29]) < 0.05 and min(jaws[32:43]) > 0.6
    # "mama": shut on both Ms, open on both AHs, shut in the pause after it
    monkeypatch.setattr(drama_mouth, 'sounds', lambda *_: [
        ('mama', 0, 0.8, [('M', 0, 0.1), ('AA', 0.1, 0.4), ('M', 0.4, 0.5), ('AA', 0.5, 0.8)]),
        ('<sil>', 0.8, 1.5, [('SIL', 0.8, 1.5)])])
    jaws = [jaw for jaw, _ in drama_mouth.shapes(voice, 'mama', 45, 30)]
    assert jaws[0] == jaws[12] == 0 and jaws[6] > 0.6 and jaws[18] > 0.4 and max(jaws[25:]) < 0.05


def test_the_mouth_opens_at_the_lip_line():
    np = drama_sound.np
    *place, lips = drama_mouth.lip_line([0.4, 0.52, 0.5, 0.5, 0.6, 0.52], 300, 400)
    assert place == pytest.approx([150, 200, 30, 0]) and lips == pytest.approx((1, 1, 8 / 30, 0))
    frame = np.random.default_rng(2).integers(60, 200, (400, 300, 3), dtype=np.uint8)
    assert drama_mouth.open_mouth(frame, *place, lips, 0, 0.5) is frame
    opened = drama_mouth.open_mouth(frame, *place, lips, 1, 0.5)
    assert (opened[:180] == frame[:180]).all() and (opened[345:] == frame[345:]).all()
    assert opened[206, 150].max() < 100  # the dark inside of the mouth
