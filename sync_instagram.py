"""Read-only Shotsnip Instagram metrics for the Studio HQ dashboard.

Uses the same SHOTSNIP_META_TOKEN as posting. Reading insights needs the
instagram_manage_insights permission on that token on top of instagram_basic.
Without it the account and post counts still load (likes and comments come with
instagram_basic) and the dashboard says plainly that insights need the permission.

Run on the laptop:  .\\.venv\\Scripts\\python.exe sync_instagram.py
Never writes tokens or paging URLs to disk.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

import facebook_shotsnip as fb
import instagram_shotsnip as ig

ROOT = Path(__file__).resolve().parent
# Meta rejects the whole request when one metric is unknown for that media type or
# API version, so each tier is tried in order and the first that works is used.
REEL_TIERS = (
    ('views', 'reach', 'likes', 'comments', 'shares', 'saved', 'total_interactions',
     'ig_reels_avg_watch_time', 'ig_reels_video_view_total_time'),
    ('plays', 'reach', 'likes', 'comments', 'shares', 'saved', 'total_interactions'),
    ('reach', 'saved', 'shares'),
)
POST_TIERS = (
    ('views', 'reach', 'likes', 'comments', 'shares', 'saved', 'total_interactions'),
    ('reach', 'saved'),
)
ACCOUNT_TOTALS = ('views', 'reach', 'accounts_engaged', 'total_interactions', 'likes', 'comments',
                  'shares', 'saves', 'profile_links_taps', 'follows_and_unfollows')
PERMISSION_HINT = ('The Meta token cannot read Instagram insights. Add instagram_manage_insights to the '
                   'Shotsnip system user token, then save it again with setup_shotsnip_facebook.ps1 -FromClipboard.')


class GraphError(RuntimeError):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


def is_permission(exc) -> bool:
    return isinstance(exc, GraphError) and (exc.code in (10, 200) or 'permission' in str(exc).lower())


def number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0 else None


def media_insights(get, media):
    """Per-post metrics. Missing stays None, never zero."""
    tiers = REEL_TIERS if media.get('media_product_type') == 'REELS' else POST_TIERS
    values, errors, permission = {}, [], False
    for names in tiers:
        try:
            report = get(media['id'] + '/insights', metric=','.join(names))
        except GraphError as exc:
            errors.append(str(exc))
            permission = permission or is_permission(exc)
            if permission:
                break
            continue
        for row in report.get('data', []):
            raw = row.get('values') or [{}]
            value = number((row.get('total_value') or {}).get('value', raw[-1].get('value')))
            if value is not None:
                values[row.get('name')] = value
        break
    views_metric = 'views' if 'views' in values else 'plays' if 'plays' in values else None
    row = {**media,
           'views': values.get(views_metric) if views_metric else None, 'views_metric': views_metric,
           'reach': values.get('reach'),
           'likes': values.get('likes', media.get('like_count')),
           'comments': values.get('comments', media.get('comments_count')),
           'shares': values.get('shares'), 'saves': values.get('saved'),
           'interactions': values.get('total_interactions'),
           # Meta reports both watch-time metrics in milliseconds.
           'avg_watch_seconds': round(values['ig_reels_avg_watch_time'] / 1000, 1) if 'ig_reels_avg_watch_time' in values else None,
           'total_watch_minutes': round(values['ig_reels_video_view_total_time'] / 60000, 1) if 'ig_reels_video_view_total_time' in values else None,
           'insight_status': 'available' if values else 'permission_missing' if permission else 'unavailable'}
    if not values:
        row['error'] = PERMISSION_HINT if permission else ('; '.join(errors)[:300] or 'Meta has not returned insights for this post yet.')
    row.pop('like_count', None); row.pop('comments_count', None)
    return row


def account_totals(get, ig_id, since, until):
    """28-day account totals. One combined call, then one call per metric if Meta rejects the list."""
    params = dict(period='day', metric_type='total_value', since=since, until=until)
    values, errors = {}, []
    def read(report):
        for row in report.get('data', []):
            value = number((row.get('total_value') or {}).get('value'))
            if value is not None:
                values[row.get('name')] = value
            for item in (row.get('total_value') or {}).get('breakdowns', []):
                for result in item.get('results', []):
                    kind = (result.get('dimension_values') or [''])[0]
                    if row.get('name') == 'follows_and_unfollows' and kind:
                        values[kind.lower()] = number(result.get('value'))
    try:
        read(get(ig_id + '/insights', metric=','.join(ACCOUNT_TOTALS[:-1]), **params))
    except GraphError as exc:
        if is_permission(exc):
            raise
        for name in ACCOUNT_TOTALS[:-1]:
            try:
                read(get(ig_id + '/insights', metric=name, **params))
            except GraphError as inner:
                errors.append(name + ': ' + str(inner)[:120])
    try:
        read(get(ig_id + '/insights', metric='follows_and_unfollows', breakdown='follow_type', **params))
    except GraphError as exc:
        errors.append('follows_and_unfollows: ' + str(exc)[:120])
    return values, errors


def daily_series(get, ig_id, metric, since, until):
    report = get(ig_id + '/insights', metric=metric, period='day', since=since, until=until)
    for row in report.get('data', []):
        return [{'day': v.get('end_time', '')[:10], 'value': number(v.get('value'))} for v in row.get('values', [])]
    return []


def tracked_uploads(root):
    """media_id -> the scheduler upload that posted it, so Instagram rows link back to YouTube."""
    path = root / 'work/scheduler/state.json'
    try:
        state = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    except (OSError, ValueError):
        state = {}
    found = {}
    for upload in state.get('uploads', []):
        media_id = (upload.get('instagram') or {}).get('media_id')
        if media_id:
            found[str(media_id)] = upload
    return found


def sync(max_media=100):
    cfg = fb._cfg(); ver = str(cfg.get('api_version', 'v21.0')).strip(); token = fb._token()
    if not token:
        raise RuntimeError('SHOTSNIP_META_TOKEN is not set')

    def get(node, **params):
        r = requests.get(fb.GRAPH + '/' + ver + '/' + node, params={k: v for k, v in params.items() if v is not None},
                         headers={'Authorization': 'Bearer ' + token}, timeout=25)
        try:
            data = r.json()
        except ValueError:
            raise GraphError('Instagram returned a non-JSON response') from None
        if not r.ok or data.get('error'):
            err = data.get('error') or {}
            # Meta's message is safe to keep (no token) and tells you which permission is missing.
            raise GraphError('Instagram metrics unavailable (code ' + str(err.get('code', r.status_code)) + '): '
                             + str(err.get('message', ''))[:180], err.get('code'))
        return data

    ig_id = ig.account_id(token)
    profile = get(ig_id, fields='id,username,name,followers_count,follows_count,media_count')
    if str(profile.get('id')) != str(ig_id):
        raise RuntimeError('Instagram account identity mismatch')
    now = datetime.now(timezone.utc)
    until = int(now.timestamp()); since = until - 28 * 86400
    result = {'status': 'connected', 'account_id': ig_id, 'username': profile.get('username'),
              'name': profile.get('name'), 'checked_at': now.isoformat(),
              'followers': profile.get('followers_count'), 'following': profile.get('follows_count'),
              'posts': profile.get('media_count'), 'insights_status': 'available',
              'window_days': 28, 'totals': {}, 'daily_reach': [], 'daily_followers': [], 'videos': [], 'errors': [],
              'source': 'Instagram Graph API (Meta)', 'coverage': 'Latest ' + str(max_media) + ' posts plus 28-day account insights',
              'view_definition': 'Instagram views count every time the Reel starts playing, replays included. '
                                 'Reach counts unique accounts. Neither is the same as a YouTube view.'}
    try:
        result['totals'], errors = account_totals(get, ig_id, since, until)
        result['errors'] += errors
        result['daily_reach'] = daily_series(get, ig_id, 'reach', since, until)
    except GraphError as exc:
        if is_permission(exc):
            result['insights_status'] = 'permission_missing'
            result['errors'].append(PERMISSION_HINT)
        else:
            result['errors'].append(str(exc))
    if result['insights_status'] == 'available':
        try:
            # Meta only returns this for accounts with 100+ followers; empty is normal before that.
            result['daily_followers'] = daily_series(get, ig_id, 'follower_count', since, until)
        except GraphError:
            pass

    media, after = [], None
    while len(media) < max_media:
        page = get(ig_id + '/media', fields='id,caption,media_type,media_product_type,permalink,timestamp,'
                   'like_count,comments_count', limit=min(50, max_media - len(media)), after=after)
        media += page.get('data', [])
        after = page.get('paging', {}).get('cursors', {}).get('after')
        if not page.get('paging', {}).get('next') or not after:
            break
    tracked = tracked_uploads(ROOT)
    for item in media[:max_media]:
        upload = tracked.get(str(item['id'])) or {}
        caption = (item.pop('caption', None) or '').strip()
        item['title'] = upload.get('title') or caption.split('\n')[0][:140] or 'Shotsnip post ' + item['id']
        item['creator'] = (upload.get('source') or {}).get('channel')
        item['youtube_id'] = upload.get('video_id')
        if result['insights_status'] == 'permission_missing':
            row = {**item, 'likes': item.pop('like_count', None), 'comments': item.pop('comments_count', None),
                   'views': None, 'reach': None, 'shares': None, 'saves': None, 'insight_status': 'permission_missing'}
        else:
            row = media_insights(get, item)
            if row['insight_status'] == 'permission_missing' and result['insights_status'] == 'available':
                result['insights_status'] = 'permission_missing'; result['errors'].append(PERMISSION_HINT)
        row['checked_at'] = now.isoformat()
        result['videos'].append(row)
        time.sleep(0.1)  # stay well inside Meta's per-hour call budget
    reels = [v for v in result['videos'] if v.get('media_product_type') == 'REELS']
    result['reels'] = len(reels)
    result['measured_videos'] = sum(v.get('views') is not None for v in reels)
    result['missing_videos'] = len(reels) - result['measured_videos']
    result['reel_views_total'] = sum(v['views'] for v in reels) if reels and not result['missing_videos'] else None
    result['metrics_status'] = 'complete' if not result['missing_videos'] and result['insights_status'] == 'available' else 'partial'

    from sync_analytics import save
    save(ROOT / 'work/dashboard/instagram-analytics.json', result)
    save(ROOT / 'work/dashboard/instagram-analytics-history' / f'{now.strftime("%Y%m%dT%H%M%SZ")}.json', result)
    save(ROOT / 'work/dashboard/instagram-health.json', {'status': 'connected', 'checked_at': result['checked_at'],
         'insights_status': result['insights_status'], 'metrics_status': result['metrics_status']})
    return result


if __name__ == '__main__':
    r = sync()
    print(f"Instagram metrics refreshed: @{r['username']} · {r['followers']} followers · {len(r['videos'])} posts "
          f"· insights {r['insights_status'].replace('_', ' ')}")
    for line in r['errors']:
        print('  ' + line)
