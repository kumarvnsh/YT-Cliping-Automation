import json
import sys
import types

import pytest

sys.modules.setdefault('msvcrt', types.SimpleNamespace(locking=lambda *a: None, LK_NBLCK=2, LK_UNLCK=0))
import sync_analytics  # noqa: E402


def _setup(tmp_path, monkeypatch, owner=True):
    (tmp_path/'channel.json').write_text(json.dumps({'name': 'Shotsnip', 'url': 'u', 'channel_id': 'UC1'}))
    if owner:
        (tmp_path/'analytics_token.json').write_text('{}')
    monkeypatch.setattr(sync_analytics, 'ROOT', tmp_path)
    monkeypatch.setitem(sys.modules, 'facebook_shotsnip', types.SimpleNamespace(enabled=lambda: False))
    monkeypatch.setitem(sys.modules, 'instagram_shotsnip', types.SimpleNamespace(enabled=lambda: False))
    def broken(config):
        raise RuntimeError("Sign in to confirm you're not a bot")
    monkeypatch.setattr(sync_analytics, 'public_snapshot', broken)


def test_public_page_failure_still_refreshes_youtube_from_owner_api(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    def owner(config, snapshot):
        assert snapshot['videos'] == []
        snapshot['videos'] = [{'id': 'O63-r98wv0Y', 'title': 't', 'views': 40,
                               'published_at': '2026-12-09T09:27:00Z'}]
        snapshot['owner_analytics'] = {'status': 'connected'}
    monkeypatch.setattr(sync_analytics, 'owner_snapshot', owner)
    snapshot = sync_analytics._sync()
    assert 'RuntimeError' in snapshot['public_error']
    saved = json.loads((tmp_path/'work/dashboard/analytics.json').read_text(encoding='utf-8'))
    assert saved['videos'][0]['id'] == 'O63-r98wv0Y'
    ages = json.loads((tmp_path/'work/dashboard/age-performance.json').read_text(encoding='utf-8'))
    assert ages['checked_at'] == snapshot['checked_at']


def test_public_page_failure_without_owner_api_still_raises(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, owner=False)
    with pytest.raises(RuntimeError):
        sync_analytics._sync()
    assert not (tmp_path/'work/dashboard/analytics.json').exists()


def test_both_sources_failing_does_not_save_an_empty_snapshot(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    def owner(config, snapshot):
        raise ValueError('quota')
    monkeypatch.setattr(sync_analytics, 'owner_snapshot', owner)
    with pytest.raises(RuntimeError):
        sync_analytics._sync()
    assert not (tmp_path/'work/dashboard/analytics.json').exists()


class _Req:
    def __init__(self, value): self.value = value
    def execute(self): return self.value


def test_owner_snapshot_lists_uploads_when_public_list_is_empty(monkeypatch):
    item = {'id': 'O63-r98wv0Y', 'status': {'privacyStatus': 'public'},
            'statistics': {'viewCount': '40'},
            'snippet': {'title': 'Baby', 'channelId': 'UC1', 'publishedAt': '2026-12-09T09:27:00Z'}}
    yt = types.SimpleNamespace(
        channels=lambda: types.SimpleNamespace(list=lambda **k: _Req({'items': [{'id': 'UC1', 'statistics': {},
            'contentDetails': {'relatedPlaylists': {'uploads': 'UU1'}}}]})),
        playlistItems=lambda: types.SimpleNamespace(list=lambda **k: _Req({'items': [{'contentDetails': {'videoId': 'O63-r98wv0Y'}}]})),
        videos=lambda: types.SimpleNamespace(list=lambda **k: _Req({'items': [item]})))
    reports = types.SimpleNamespace(reports=lambda: types.SimpleNamespace(query=lambda **k: _Req({})))
    monkeypatch.setitem(sys.modules, 'google.oauth2.credentials',
                        types.SimpleNamespace(Credentials=types.SimpleNamespace(from_authorized_user_file=lambda p: None)))
    monkeypatch.setitem(sys.modules, 'googleapiclient.discovery',
                        types.SimpleNamespace(build=lambda name, *a, **k: yt if name == 'youtube' else reports))
    snapshot = {'videos': []}
    sync_analytics.owner_snapshot({'channel_id': 'UC1'}, snapshot)
    assert snapshot['videos'][0]['id'] == 'O63-r98wv0Y'
    assert snapshot['videos'][0]['views'] == 40
    assert snapshot['videos'][0]['published_at'] == '2026-12-09T09:27:00Z'


def test_owner_snapshot_keeps_live_views_when_analytics_report_fails(monkeypatch):
    item = {'id': 'O63-r98wv0Y', 'status': {'privacyStatus': 'public'},
            'statistics': {'viewCount': '40'},
            'snippet': {'title': 'Baby', 'channelId': 'UC1', 'publishedAt': '2026-12-09T09:27:00Z'}}
    yt = types.SimpleNamespace(
        channels=lambda: types.SimpleNamespace(list=lambda **k: _Req({'items': [{'id': 'UC1', 'statistics': {},
            'contentDetails': {'relatedPlaylists': {'uploads': 'UU1'}}}]})),
        playlistItems=lambda: types.SimpleNamespace(list=lambda **k: _Req({'items': [{'contentDetails': {'videoId': 'O63-r98wv0Y'}}]})),
        videos=lambda: types.SimpleNamespace(list=lambda **k: _Req({'items': [item]})))
    def failing_query(**k):
        raise RuntimeError('HttpError 500 when requesting youtubeanalytics')
    reports = types.SimpleNamespace(reports=lambda: types.SimpleNamespace(query=failing_query))
    monkeypatch.setitem(sys.modules, 'google.oauth2.credentials',
                        types.SimpleNamespace(Credentials=types.SimpleNamespace(from_authorized_user_file=lambda p: None)))
    monkeypatch.setitem(sys.modules, 'googleapiclient.discovery',
                        types.SimpleNamespace(build=lambda name, *a, **k: yt if name == 'youtube' else reports))
    snapshot = {'videos': []}
    sync_analytics.owner_snapshot({'channel_id': 'UC1'}, snapshot)
    assert snapshot['videos'][0]['views'] == 40
    assert snapshot['videos'][0]['published_at'] == '2026-12-09T09:27:00Z'
    assert snapshot['owner_analytics']['status'] == 'error'
    assert 'HttpError 500' in snapshot['owner_analytics']['reason']


def test_both_sources_failing_records_why(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    def owner(config, snapshot):
        raise ValueError('quotaExceeded')
    monkeypatch.setattr(sync_analytics, 'owner_snapshot', owner)
    with pytest.raises(RuntimeError):
        sync_analytics._sync()
    health = json.loads((tmp_path/'work/dashboard/youtube-health.json').read_text(encoding='utf-8'))
    assert health['status'] == 'error'
    assert 'not a bot' in health['public_error']
    assert 'quotaExceeded' in health['owner_error']


def test_owner_snapshot_clears_stale_public_detail_errors_when_api_populates_details(monkeypatch):
    item = {'id': 'O63-r98wv0Y', 'status': {'privacyStatus': 'public'},
            'statistics': {'viewCount': '40', 'likeCount': '5', 'commentCount': '2'},
            'contentDetails': {'duration': 'PT35S'},
            'snippet': {'title': 'Baby', 'channelId': 'UC1', 'publishedAt': '2026-12-09T09:27:00Z'}}
    yt = types.SimpleNamespace(
        channels=lambda: types.SimpleNamespace(list=lambda **k: _Req({'items': [{'id': 'UC1', 'statistics': {},
            'contentDetails': {'relatedPlaylists': {'uploads': 'UU1'}}}]})),
        playlistItems=lambda: types.SimpleNamespace(list=lambda **k: _Req({'items': [{'contentDetails': {'videoId': 'O63-r98wv0Y'}}]})),
        videos=lambda: types.SimpleNamespace(list=lambda **k: _Req({'items': [item]})))
    reports = types.SimpleNamespace(reports=lambda: types.SimpleNamespace(query=lambda **k: _Req({})))
    monkeypatch.setitem(sys.modules, 'google.oauth2.credentials',
                        types.SimpleNamespace(Credentials=types.SimpleNamespace(from_authorized_user_file=lambda p: None)))
    monkeypatch.setitem(sys.modules, 'googleapiclient.discovery',
                        types.SimpleNamespace(build=lambda name, *a, **k: yt if name == 'youtube' else reports))
    snapshot = {'videos': [
        {'id': 'O63-r98wv0Y', 'title': None, 'views': 35, 'likes': None, 'comments': None,
         'published_at': None, 'url': 'https://www.youtube.com/shorts/O63-r98wv0Y',
         'detail_status': 'unavailable', 'detail_error': 'ValueError'},
        {'id': 'missing1234', 'title': 'Old', 'views': 10, 'likes': None, 'comments': None,
         'published_at': None, 'url': 'https://www.youtube.com/shorts/missing1234',
         'detail_status': 'unavailable', 'detail_error': 'ValueError'},
    ]}
    sync_analytics.owner_snapshot({'channel_id': 'UC1'}, snapshot)
    filled, missing = snapshot['videos']
    assert 'detail_status' not in filled
    assert 'detail_error' not in filled
    assert filled['title'] == 'Baby'
    assert filled['views'] == 40
    assert filled['likes'] == 5
    assert filled['comments'] == 2
    assert filled['duration'] == 35
    assert filled['published_at'] == '2026-12-09T09:27:00Z'
    assert missing['detail_status'] == 'unavailable'
    assert missing['detail_error'] == 'ValueError'


def test_public_snapshot_records_detail_error_message(monkeypatch):
    class _YDL:
        def __init__(self, opts):
            self.opts = opts
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def extract_info(self, url, download=False):
            if self.opts.get('extract_flat'):
                return {'channel_id': 'UC1', 'channel_follower_count': 10,
                        'entries': [{'id': 'O63-r98wv0Y', 'title': 'Baby', 'view_count': 12}]}
            return {'id': 'O63-r98wv0Y', 'channel_id': None}
    monkeypatch.setitem(sys.modules, 'yt_dlp', types.SimpleNamespace(YoutubeDL=_YDL))
    snapshot = sync_analytics.public_snapshot({'name': 'Shotsnip', 'url': 'u', 'channel_id': 'UC1'})
    assert len(snapshot['videos']) == 1
    video = snapshot['videos'][0]
    assert video['detail_status'] == 'unavailable'
    assert video['detail_error'].startswith('ValueError:')
    assert 'different channel' in video['detail_error']
