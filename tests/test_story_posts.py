import json
import sys
import types
from contextlib import nullcontext
from datetime import datetime, timezone

import pytest

sys.modules.setdefault('msvcrt', types.SimpleNamespace(locking=lambda *a: None, LK_NBLCK=1, LK_UNLCK=2))
import facebook_shotsnip
import instagram_shotsnip
import scheduled_clips as sc
import story_posts as stories

EVENING = datetime.now(timezone.utc).replace(hour=14, minute=0)  # 7:30 PM IST


@pytest.fixture
def shop(tmp_path, monkeypatch):
    monkeypatch.setattr(stories, 'ROOT', tmp_path)
    monkeypatch.setattr(stories, 'FOLDER', tmp_path / 'stories')
    monkeypatch.setattr(sc, 'WORK', tmp_path / 'scheduler')
    # Uploads are stamped with the same clock the test hands to tick().
    clock = {'now': EVENING}
    monkeypatch.setattr(sc, 'now', lambda: clock['now'].isoformat())
    went = []
    for module, key in ((facebook_shotsnip, 'facebook'), (instagram_shotsnip, 'instagram')):
        monkeypatch.setattr(module, 'crosspost', lambda record, *a, key=key: (
            went.append((key, record['part'])), record.update({key: {'status': 'published'}})))
    monkeypatch.setattr(instagram_shotsnip, 'retry_missed', lambda state, save, root: went.append(
        ('retry', [r.get('kind') for r in state['uploads']])) if state['uploads'] else None)

    def switch(on):
        (tmp_path / 'scheduler.json').write_text(json.dumps({'enabled': False, 'stories': {'enabled': on}}))

    def add(number):
        video = tmp_path / f'{number}.mp4'
        video.write_bytes(b'video %d' % number)
        return stories.approve(video, {'id': f'part-{number}', 'title': f'Part {number}'})

    def upload(yt, video, meta):
        went.append(('youtube', meta['id']))
        return 'yt-' + meta['id']

    def run(at=EVENING, upload=upload):
        clock['now'] = at
        return stories.tick(at=at, lock=nullcontext, tell=lambda text: told.append(text), yt=object(), upload=upload)
    told = []
    switch(True)
    return types.SimpleNamespace(add=add, run=run, switch=switch, went=went, told=told, path=tmp_path)


def later(days):
    from datetime import timedelta
    return EVENING + timedelta(days=days)


def test_nothing_goes_out_while_stories_are_off_or_nothing_is_approved(shop):
    assert shop.run()['status'] == 'nothing_approved'
    shop.add(1)
    shop.switch(False)
    assert shop.run()['status'] == 'disabled'
    assert shop.went == []


def test_one_part_a_day_in_order_on_all_three(shop):
    shop.add(1)
    shop.add(2)
    assert shop.run(EVENING.replace(hour=6))['status'] == 'too_early'
    assert shop.run() == {'status': 'published', 'part': 'part-1', 'video_id': 'yt-part-1',
                          'facebook': 'published', 'instagram': 'published'}
    assert shop.run()['status'] == 'done_today'
    assert 'left for tomorrow' not in shop.told[0]
    assert shop.run(later(1))['part'] == 'part-2'
    assert 'left for tomorrow' in shop.told[1]
    assert shop.run(later(2))['status'] == 'nothing_approved'
    assert [w for w in shop.went if w[0] != 'retry'] == [
        (place, part) for part in ('part-1', 'part-2') for place in ('youtube', 'facebook', 'instagram')]


def test_an_unconfirmed_upload_is_never_sent_again(shop):
    shop.add(1)

    def drops(*_):
        raise ConnectionError('lost')
    assert shop.run(upload=drops)['status'] == 'failed'
    assert shop.run(later(1))['status'] == 'held'
    assert shop.run(later(2))['status'] == 'held'
    assert shop.went == [] and len(shop.told) == 2


def test_a_refused_upload_waits_a_day(shop):
    from googleapiclient.errors import HttpError
    shop.add(1)

    def refuses(*_):
        raise HttpError(types.SimpleNamespace(status=400, reason='bad'), b'{}')
    assert shop.run(upload=refuses)['status'] == 'failed'
    assert shop.run()['status'] == 'done_today'
    assert shop.run(later(1))['part'] == 'part-1'


def test_a_file_changed_after_approval_is_not_posted(shop):
    row = shop.add(1)
    open(row['file'], 'wb').write(b'another render')
    assert 'changed after it was approved' in shop.run()['error']
    shop.run()
    assert shop.went == [] and len(shop.told) == 1


def test_a_part_is_approved_once(shop):
    shop.add(1)
    with pytest.raises(ValueError):
        shop.add(1)


def test_old_clips_are_left_out_of_the_instagram_retry(shop):
    shop.add(1)
    sc.save(sc.WORK / 'state.json', {'uploads': [{'status': 'facebook_published', 'instagram': {'status': 'error'}}]})
    assert shop.run()['status'] == 'published'
    shop.run()
    assert [w for w in shop.went if w[0] == 'retry'] == [('retry', ['story'])]
