"""Short-lived delivery of Instagram video bytes via an unpublished GitHub draft.

The draft stays unpublished. Only its expiring asset URL is sent to Meta, and the
draft is deleted after Meta processes the video. Credentials/URLs are not logged.
"""
from contextlib import contextmanager
import shutil
import subprocess
import uuid
import logging

import requests

REPO = 'kumarvnsh/YT-Cliping-Automation'
API = 'https://api.github.com'


@contextmanager
def hosted_video(data):
    gh = shutil.which('gh') or 'C:/Program Files/GitHub CLI/gh.exe'
    result = subprocess.run([gh, 'auth', 'token', '--hostname', 'github.com'], capture_output=True,
                            text=True, timeout=30, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if result.returncode or not result.stdout.strip():
        raise RuntimeError('Instagram delivery needs the existing GitHub CLI sign-in')
    auth = {'Authorization': 'Bearer '+result.stdout.strip(), 'Accept': 'application/vnd.github+json',
            'X-GitHub-Api-Version': '2022-11-28'}
    release_id = None
    try:
        label = 'instagram-delivery-'+uuid.uuid4().hex
        response = requests.post(f'{API}/repos/{REPO}/releases', headers=auth,
                                 json={'tag_name': label, 'name': label, 'draft': True}, timeout=30)
        if response.status_code != 201:
            raise RuntimeError(f'Instagram draft delivery creation failed ({response.status_code})')
        release_id = int(response.json()['id'])
        response = requests.post(f'https://uploads.github.com/repos/{REPO}/releases/{release_id}/assets',
                                 params={'name':'instagram.mp4'}, headers={**auth, 'Content-Type':'video/mp4'},
                                 data=data, timeout=300)
        if response.status_code != 201:
            raise RuntimeError(f'Instagram draft delivery upload failed ({response.status_code})')
        asset_id = int(response.json()['id'])
        response = requests.get(f'{API}/repos/{REPO}/releases/assets/{asset_id}',
                                headers={**auth, 'Accept':'application/octet-stream'},
                                params={'fresh': uuid.uuid4().hex}, allow_redirects=False, timeout=30)
        from urllib.parse import urlsplit
        url = response.headers.get('Location', '')
        parsed = urlsplit(url)
        if response.status_code != 302 or parsed.scheme != 'https' or parsed.hostname != 'release-assets.githubusercontent.com':
            raise RuntimeError('Instagram delivery did not return a temporary download URL')
        yield url
    finally:
        if release_id is not None:
            try:
                reply=requests.delete(f'{API}/repos/{REPO}/releases/{release_id}',headers=auth,timeout=30)
                if reply.status_code not in (204,404):
                    logging.warning('Instagram delivery draft cleanup needs attention: release %s',release_id)
            except requests.RequestException:
                logging.warning('Instagram delivery draft cleanup needs attention: release %s',release_id)
