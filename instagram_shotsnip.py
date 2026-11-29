"""Cross-post a finished Shotsnip clip to the Shotsnip Instagram account as a Reel.

Uses Instagram's resumable upload, so the mp4 bytes go straight from the laptop to
Meta. No public URL is needed (Histold hosts its video on a GitHub Release only
because it runs in CI; this repo is private, so that trick would not work here).

Config: facebook.json {"instagram": true, "instagram_user_id": optional}.
        Without instagram_user_id the account linked to the Shotsnip Page is used.
Token:  the same SHOTSNIP_META_TOKEN as Facebook. The system user must also have the
        Shotsnip Instagram account assigned, and the token needs instagram_basic and
        instagram_content_publish on top of the Page permissions.

Check the setup without posting:  python instagram_shotsnip.py --check

Best-effort by contract: crosspost() never raises, so an Instagram failure can
never block or reverse the YouTube publish that already happened.
"""
from __future__ import annotations

import re
import sys
import time
from pathlib import Path

import requests

import facebook_shotsnip as fb

GRAPH = fb.GRAPH
MAX_TAGS = 5           # Instagram ignores captions with too many hashtags; 5 is its current cap
CAPTION_LIMIT = 2200


def enabled(root=None) -> bool:
    """Instagram follows the Facebook switch, plus its own flag, plus a token."""
    cfg = fb._cfg(root)
    return bool(cfg.get("enabled")) and bool(cfg.get("instagram")) and bool(fb._token())


def _ver(root=None) -> str:
    return str(fb._cfg(root).get("api_version", "v21.0")).strip()


def account_id(token: str, root=None) -> str:
    """The Instagram account to post to: the configured id, or the one linked to the Shotsnip Page."""
    cfg = fb._cfg(root)
    configured = str(cfg.get("instagram_user_id", "")).strip()
    if configured:
        return configured
    page_id = str(cfg.get("page_id", "")).strip()
    if not page_id:
        raise RuntimeError("facebook.json has no page_id")
    r = requests.get(f"{GRAPH}/{_ver(root)}/{page_id}", params={"fields": "instagram_business_account"},
                     headers={"Authorization": "Bearer " + token}, timeout=30)
    fb._raise(r, "IG account lookup")
    found = (r.json().get("instagram_business_account") or {}).get("id")
    if not found:
        raise RuntimeError("The Shotsnip Page has no linked Instagram professional account, or the token "
                           "cannot see it (assign the Instagram account to the system user and add "
                           "instagram_basic + instagram_content_publish to the token)")
    return str(found)


def caption(title: str, description: str) -> str:
    """Title, the hook, then at most 5 hashtags. YouTube-only bits (#shorts, subscribe, links) are dropped."""
    from public_metadata import description as clean
    tags, kept = [], []
    for line in clean(description).splitlines():
        if re.search(r"youtube|youtu\.be|subscribe|https?://", line, re.I):
            continue
        tags += re.findall(r"#\w+", line)
        kept.append(re.sub(r"\s*#\w+", "", line).strip())
    seen, chosen = set(), []
    for tag in tags:
        key = tag.casefold()
        if key not in seen and key not in ("#shorts", "#short", "#ytshorts") and len(chosen) < MAX_TAGS:
            seen.add(key)
            chosen.append(tag)
    body = re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()
    title = title.strip()
    if body.casefold() == title.casefold():
        body = ""
    parts = [title, body, " ".join(chosen)]
    return "\n\n".join(p for p in parts if p)[:CAPTION_LIMIT]


def post_reel(video, text: str, root=None, timeout_s: int = 600) -> str:
    """Publish `video` (path) as a Reel on the Shotsnip Instagram account. Returns the media id."""
    token = fb._token()
    if not token:
        raise RuntimeError("SHOTSNIP_META_TOKEN is not set")
    ver = _ver(root)
    ig_id = account_id(token, root)
    auth = {"Authorization": "Bearer " + token}
    data = Path(video).read_bytes()

    # 1. container with resumable upload, so Meta takes the bytes from us instead of a URL
    r = requests.post(f"{GRAPH}/{ver}/{ig_id}/media", headers=auth, data={
        "media_type": "REELS", "upload_type": "resumable", "caption": text, "share_to_feed": "true",
    }, timeout=60)
    fb._raise(r, "IG reel container")
    body = r.json()
    container = body["id"]
    upload_url = body.get("uri") or f"https://rupload.facebook.com/ig-api-upload/{ver}/{container}"

    # 2. upload the local bytes
    up = requests.post(upload_url, headers={"Authorization": f"OAuth {token}", "offset": "0",
                                            "file_size": str(len(data))},
                       data=data, timeout=max(300, timeout_s))
    fb._raise(up, "IG reel upload")

    # 3. Meta transcodes asynchronously; publishing before FINISHED fails
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        s = requests.get(f"{GRAPH}/{ver}/{container}", params={"fields": "status_code,status"},
                         headers=auth, timeout=30)
        fb._raise(s, "IG reel status")
        code = s.json().get("status_code")
        if code == "FINISHED":
            break
        if code in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"IG reel processing failed: {s.json()}")
        time.sleep(5)
    else:
        raise RuntimeError("IG reel did not finish processing in time")

    # 4. publish
    pub = requests.post(f"{GRAPH}/{ver}/{ig_id}/media_publish", headers=auth,
                        data={"creation_id": container}, timeout=60)
    fb._raise(pub, "IG media_publish")
    return str(pub.json()["id"])


def crosspost(record: dict, video, title: str, description: str = "", root=None) -> None:
    """Best-effort Shotsnip Instagram Reel. Writes record['instagram']; never raises, never posts twice."""
    if (record.get("instagram") or {}).get("status") == "published":
        return
    try:
        if not enabled(root):
            return
        media_id = post_reel(video, caption(title, description), root=root)
        record["instagram"] = {"status": "published", "media_id": media_id, "at": fb._now()}
    except Exception as exc:  # noqa: BLE001 — must not break the YouTube publish
        record["instagram"] = {"status": "error", "error": str(exc)[:250], "at": fb._now()}


def check(root=None) -> int:
    """Print whether posting would work, without posting anything."""
    cfg = fb._cfg(root)
    token = fb._token()
    if not token:
        print("SHOTSNIP_META_TOKEN is not set on this Windows account.")
        return 1
    if not cfg.get("instagram"):
        print("Instagram posting is switched off in facebook.json (\"instagram\": false).")
    try:
        ig_id = account_id(token, root)
        r = requests.get(f"{GRAPH}/{_ver(root)}/{ig_id}", params={"fields": "username"},
                         headers={"Authorization": "Bearer " + token}, timeout=30)
        fb._raise(r, "IG account read")
        limit = requests.get(f"{GRAPH}/{_ver(root)}/{ig_id}/content_publishing_limit",
                             params={"fields": "quota_usage,config"},
                             headers={"Authorization": "Bearer " + token}, timeout=30)
        fb._raise(limit, "IG publishing permission")
    except RuntimeError as exc:
        print(f"Not ready: {exc}")
        return 1
    usage = (limit.json().get("data") or [{}])[0].get("quota_usage")
    print(f"Ready to post Reels to @{r.json().get('username')} (account {ig_id}). Posts in the last 24h: {usage}")
    return 0


if __name__ == "__main__":
    if "--check" in sys.argv:
        sys.exit(check())
    print(__doc__)
