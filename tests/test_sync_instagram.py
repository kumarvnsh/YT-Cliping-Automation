import json

import facebook_shotsnip as fb
import instagram_shotsnip as ig
import sync_instagram as collector


class Response:
    def __init__(self, data, ok=True):
        self.data, self.ok, self.status_code = data, ok, 200 if ok else 400

    def json(self):
        return self.data


def setup(tmp_path, monkeypatch, handler):
    monkeypatch.setattr(collector, 'ROOT', tmp_path)
    monkeypatch.setattr(fb, '_cfg', lambda *a: {'page_id': '123', 'api_version': 'v21.0', 'instagram': True})
    monkeypatch.setattr(fb, '_token', lambda: 'private-token')
    monkeypatch.setattr(ig, 'account_id', lambda *a, **k: '999')
    monkeypatch.setattr(collector.time, 'sleep', lambda s: None)
    calls = []
    def get(url, params=None, **kw):
        calls.append((url.rsplit('/v21.0/', 1)[1], dict(params or {})))
        return handler(*calls[-1])
    monkeypatch.setattr(collector.requests, 'get', get)
    return calls


PROFILE = {'id': '999', 'username': 'shotsnipclips', 'followers_count': 12, 'follows_count': 0, 'media_count': 1}
REEL = {'id': 'm1', 'caption': 'Dog steals the remote\n#dog', 'media_type': 'VIDEO', 'media_product_type': 'REELS',
        'permalink': 'https://www.instagram.com/reel/abc/', 'timestamp': '2026-11-29T08:00:00+0000',
        'like_count': 3, 'comments_count': 1}


def denied():
    return Response({'error': {'code': 10, 'message': 'Application does not have permission for this action'}}, ok=False)


def test_reel_metrics_and_youtube_link(tmp_path, monkeypatch):
    folder = tmp_path / 'work/scheduler'; folder.mkdir(parents=True)
    (folder / 'state.json').write_text(json.dumps({'uploads': [{'video_id': 'yt1', 'title': 'Dog steals the remote',
        'source': {'channel': 'Pets'}, 'instagram': {'status': 'published', 'media_id': 'm1'}}]}))
    def handler(node, params):
        if node == '999': return Response(PROFILE)
        if node == '999/media': return Response({'data': [REEL]})
        if node == '999/insights':
            if params['metric'] == 'reach' and 'metric_type' not in params:
                return Response({'data': [{'name': 'reach', 'values': [{'value': 40, 'end_time': '2026-11-29T08:00:00+0000'}]}]})
            if params['metric'] == 'follower_count': return Response({'data': []})
            if params.get('breakdown'):
                return Response({'data': [{'name': 'follows_and_unfollows', 'total_value': {'breakdowns': [{'results': [
                    {'dimension_values': ['FOLLOWER'], 'value': 5}, {'dimension_values': ['NON_FOLLOWER'], 'value': 1}]}]}}]})
            return Response({'data': [{'name': 'views', 'total_value': {'value': 120}}, {'name': 'reach', 'total_value': {'value': 40}}]})
        if node == 'm1/insights':
            return Response({'data': [{'name': 'views', 'values': [{'value': 0}]}, {'name': 'reach', 'values': [{'value': 0}]},
                                      {'name': 'ig_reels_avg_watch_time', 'values': [{'value': 4500}]}]})
        raise AssertionError(node)
    setup(tmp_path, monkeypatch, handler)
    r = collector.sync()
    row = r['videos'][0]
    assert row['views'] == 0 and row['insight_status'] == 'available'  # a real zero stays zero
    assert row['youtube_id'] == 'yt1' and row['creator'] == 'Pets' and row['likes'] == 3
    assert row['avg_watch_seconds'] == 4.5
    assert r['totals']['views'] == 120 and r['totals']['follower'] == 5
    assert r['daily_reach'] == [{'day': '2026-11-29', 'value': 40}]
    assert r['reel_views_total'] == 0 and r['metrics_status'] == 'complete'
    saved = (tmp_path / 'work/dashboard/instagram-analytics.json').read_text()
    assert 'private-token' not in saved


def test_missing_insights_permission_keeps_counts_and_says_why(tmp_path, monkeypatch):
    def handler(node, params):
        if node == '999': return Response(PROFILE)
        if node == '999/media': return Response({'data': [REEL]})
        return denied()
    calls = setup(tmp_path, monkeypatch, handler)
    r = collector.sync()
    assert r['status'] == 'connected' and r['insights_status'] == 'permission_missing'
    assert any('instagram_manage_insights' in e for e in r['errors'])
    row = r['videos'][0]
    assert row['likes'] == 3 and row['comments'] == 1 and row['views'] is None
    assert r['reel_views_total'] is None and r['metrics_status'] == 'partial'
    assert not any(node == 'm1/insights' for node, _ in calls)  # no wasted per-post calls


def test_older_api_falls_back_to_plays():
    def get(node, metric):
        if 'views' in metric: raise collector.GraphError('(#100) metric views is not supported', 100)
        return {'data': [{'name': 'plays', 'values': [{'value': 77}]}]}
    row = collector.media_insights(get, {'id': 'm', 'media_product_type': 'REELS'})
    assert row['views'] == 77 and row['views_metric'] == 'plays'


def test_no_data_is_unavailable_not_zero():
    row = collector.media_insights(lambda *a, **k: {'data': []}, {'id': 'm', 'media_product_type': 'REELS'})
    assert row['views'] is None and row['insight_status'] == 'unavailable' and row['error']
