"""Cross-post a finished Shotsnip clip to the Shotsnip Instagram account as a Reel.

Delivers the finished video through a temporary, unpublished GitHub draft asset
so Meta can fetch and process it asynchronously. The asset is removed after
processing, and signed URLs/tokens are never saved in the publishing ledger.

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
from instagram_delivery import hosted_video

GRAPH = fb.GRAPH
MAX_TAGS = 5           # Instagram ignores captions with too many hashtags; 5 is its current cap
CAPTION_LIMIT = 2200
UPLOAD_REVISION = 2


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


def post_reel(video, text: str, root=None, timeout_s: int = 600, tries: int = 2) -> str:
    """Publish `video` (path) as a Reel on the Shotsnip Instagram account. Returns the media id.

    Meta fetches an expiring URL and processes the video asynchronously, avoiding
    the direct byte-upload processing failures seen on longer clips. Retries are
    confined to transient failures before publishing; an uncertain publish is held.
    """
    for attempt in range(tries):
        try:
            # A retry always gets the lighter re-encode: a refused upload is most often a heavy file.
            return _post_reel_once(video, text, root, timeout_s, lighter=attempt > 0)
        except _BeforePublish as exc:
            if not exc.retryable or attempt == tries - 1:
                raise
            time.sleep(30)


class _BeforePublish(RuntimeError):
    """Failed before media_publish was called, so nothing can be live on Instagram."""

    def __init__(self, message, retryable=True):
        super().__init__(message)
        self.retryable = retryable


class _PublishUncertain(RuntimeError):
    """Publishing was attempted; never automatically create a second post."""

    def __init__(self, container):
        super().__init__('Instagram publish outcome needs verification; automatic retry held')
        self.container = str(container)


def _check_response(response, step):
    if response.status_code < 400:
        return
    try:
        body = response.json()
    except ValueError:
        body = {}
    debug = body.get('debug_info') or {}
    error = body.get('error') or {}
    retryable = debug.get('retriable', error.get('is_transient', response.status_code >= 500 or response.status_code == 429))
    detail = str(debug.get('message') or error.get('message') or 'request rejected')
    detail = re.sub(r'https?://\S+', '[URL omitted]', detail)
    raise _BeforePublish(f'{step} failed ({response.status_code}): {debug.get("type") or error.get("type") or "APIError"}: {detail[:180]}',
                         retryable=bool(retryable))


def _post_reel_once(video, text: str, root, timeout_s: int, lighter: bool = False) -> str:
    token = fb._token()
    if not token:
        raise RuntimeError("SHOTSNIP_META_TOKEN is not set")
    ver = _ver(root)
    ig_id = account_id(token, root)
    auth = {"Authorization": "Bearer " + token}
    data = _instagram_bytes(Path(video), lighter=lighter)
    try:
        with hosted_video(data) as source_url:
            container = _upload(ver, ig_id, token, auth, None, text, timeout_s, source_url=source_url)
    except _BeforePublish:
        raise
    except requests.RequestException:
        raise _BeforePublish('Instagram upload interrupted before publishing; safe to retry') from None
    except RuntimeError:
        raise _BeforePublish('Instagram temporary delivery failed before publishing; check GitHub sign-in and delivery access', retryable=False) from None

    # 4. publish
    try:
        pub = requests.post(f"{GRAPH}/{ver}/{ig_id}/media_publish", headers=auth,
                            data={"creation_id": container}, timeout=60)
        fb._raise(pub, "IG media_publish")
        return str(pub.json()["id"])
    except Exception:
        raise _PublishUncertain(container) from None


# Above this bitrate or total size the picture is re-encoded for Instagram. Our 1080x1920 render at CRF 20 has
# no bitrate cap, so grainy clips came out at ~60 MB (1 Dec) and ~53-59s clips came out at 26-32 MB even after
# the old 6 Mbps cap (5 Dec: Instagram rejected them with HTTP 400 ProcessingFailedError while shorter clips
# went through). Size-based VBV caps keep heavy clips under ~18 MB and retries under ~12 MB.
HEAVY_MBPS = 6.0
HEAVY_BYTES = 25_000_000
TARGET_BYTES = 18_000_000
RETRY_TARGET_BYTES = 12_000_000
AUDIO_KBPS = 128
_BASE_VIDEO = ["-c:v", "libx264", "-preset", "medium", "-profile:v", "high", "-level", "4.1",
               "-pix_fmt", "yuv420p", "-r", "30", "-g", "60"]


def _video_seconds(video: Path) -> float | None:
    try:
        from commentary import media_seconds
        seconds = media_seconds(video)
    except Exception:  # noqa: BLE001
        return None
    return float(seconds) if seconds and seconds > 0 else None


def _video_mbps(video: Path) -> float | None:
    """Average total bitrate of the file in Mbit/s, or None when the length can't be read."""
    seconds = _video_seconds(video)
    if not seconds:
        return None
    return video.stat().st_size * 8 / seconds / 1_000_000


def _light_video_args(seconds: float | None, lighter: bool = False) -> list[str]:
    """x264 flags capped so the finished mp4 fits comfortably inside Instagram's upload ceiling."""
    target = RETRY_TARGET_BYTES if lighter else TARGET_BYTES
    crf = "26" if lighter else "23"
    ceiling = 2500 if lighter else 4500
    if seconds:
        budget_kbps = int(target * 8 / seconds / 1000 * 0.92) - AUDIO_KBPS
        max_kbps = max(600, min(ceiling, budget_kbps))
    else:
        max_kbps = 1500 if lighter else 2200
    args = list(_BASE_VIDEO)
    if lighter:
        args += ["-vf", "scale='min(720,iw)':-2"]
    args += ["-crf", crf, "-maxrate", f"{max_kbps}k", "-bufsize", f"{max_kbps * 2}k"]
    return args


def _instagram_bytes(video: Path, lighter: bool = False) -> bytes:
    """The clip as Instagram takes it: audio at 48 kHz (Instagram's maximum), and the picture re-encoded
    with a size-aware bitrate cap when the file is heavy or an earlier upload was refused. Otherwise the picture is
    copied untouched. Falls back to the original file if ffmpeg is not available or fails.
    """
    import subprocess
    import tempfile
    seconds = _video_seconds(video)
    size = video.stat().st_size if video.is_file() else 0
    mbps = (size * 8 / seconds / 1_000_000) if seconds else None
    heavy = lighter or size > HEAVY_BYTES or (mbps is not None and mbps > HEAVY_MBPS)
    picture = _light_video_args(seconds, lighter=lighter) if heavy else ["-c:v", "copy"]
    try:
        from live_clipper import ffmpeg
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "instagram.mp4"
            r = subprocess.run([ffmpeg(), "-y", "-v", "error", "-i", str(video), "-map", "0:v:0", "-map", "0:a:0?",
                                *picture, "-c:a", "aac", "-b:a", f"{AUDIO_KBPS}k", "-ac", "2", "-ar", "48000",
                                "-movflags", "+faststart", str(out)], capture_output=True, timeout=600)
            if r.returncode == 0 and out.is_file() and out.stat().st_size > 0:
                return out.read_bytes()
    except Exception:  # noqa: BLE001 — the original file is still worth trying
        pass
    return video.read_bytes()


def _upload(ver, ig_id, token, auth, data, text, timeout_s, source_url=None) -> str:
    """Steps 1 to 3: container, byte upload, wait for processing. Returns the container id."""
    # 1. container with resumable upload, so Meta takes the bytes from us instead of a URL
    fields = {"media_type": "REELS", "caption": text, "share_to_feed": "true"}
    fields.update({'video_url': source_url} if source_url else {'upload_type': 'resumable'})
    r = requests.post(f"{GRAPH}/{ver}/{ig_id}/media", headers=auth, data=fields, timeout=60)
    _check_response(r, "IG reel container")
    body = r.json()
    container = body["id"]
    upload_url = body.get("uri") or f"https://rupload.facebook.com/ig-api-upload/{ver}/{container}"

    # 2. upload the local bytes
    if not source_url:
        up = requests.post(upload_url, headers={"Authorization": f"OAuth {token}", "offset": "0",
                                                "file_size": str(len(data))},
                           data=data, timeout=max(300, timeout_s))
        _check_response(up, "IG reel upload")

    # 3. Meta transcodes asynchronously; publishing before FINISHED fails
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        s = requests.get(f"{GRAPH}/{ver}/{container}", params={"fields": "status_code,status"},
                         headers=auth, timeout=30)
        _check_response(s, "IG reel status")
        code = s.json().get("status_code")
        if code == "FINISHED":
            break
        if code in ("ERROR", "EXPIRED"):
            raise _BeforePublish('IG reel processing failed: '+str(s.json().get('status') or code)[:180], retryable=False)
        time.sleep(5)
    else:
        raise RuntimeError("IG reel did not finish processing in time")
    return container


def crosspost(record: dict, video, title: str, description: str = "", root=None) -> None:
    """Best-effort Shotsnip Instagram Reel. Writes record['instagram']; never raises, never posts twice."""
    if (record.get("instagram") or {}).get("status") in ("published", "uncertain"):
        return
    try:
        if not enabled(root):
            return
        media_id = post_reel(video, caption(title, description), root=root)
        record["instagram"] = {"status": "published", "media_id": media_id, "at": fb._now(),
                               'transport': 'temporary_draft_url', 'upload_revision': UPLOAD_REVISION}
    except _PublishUncertain as exc:
        record['instagram'] = {'status': 'uncertain', 'container_id': exc.container, 'error': str(exc),
                               'at': fb._now(), 'retryable': False, 'transport': 'temporary_draft_url',
                               'upload_revision': UPLOAD_REVISION}
    except Exception as exc:  # noqa: BLE001 — must not break the YouTube publish
        record["instagram"] = {"status": "error", "error": str(exc)[:250], "at": fb._now(),
                               'retryable': isinstance(exc, _BeforePublish) and exc.retryable,
                               'safe_before_publish': isinstance(exc, _BeforePublish),
                               'transport': 'temporary_draft_url', 'upload_revision': UPLOAD_REVISION}


RETRY_HOURS = 24
RETRY_LIMIT = 3


def retry_missed(state: dict, save, root=None) -> dict | None:
    """Post one recent clip that reached YouTube and Facebook but failed on Instagram.

    Called once per scheduler tick under the worker lock. At most one clip per tick, at most
    RETRY_LIMIT tries per clip, only clips from the last RETRY_HOURS. Never raises.
    """
    try:
        if not enabled(root):
            return None
        from datetime import datetime, timedelta, timezone
        cutoff = datetime.now(timezone.utc) - timedelta(hours=RETRY_HOURS)
        for record in reversed(state.get("uploads", [])):
            ig = record.get("instagram") or {}
            if (record.get("status") not in ("uploaded", "facebook_published") or ig.get("status") != "error"
                    or (record.get("facebook") or {}).get("status") != "published"):
                continue
            # One recovery with a changed transport for the old, known pre-publish
            # rupload failure, even if its identical-byte retries were exhausted.
            recovery = (ig.get('upload_revision', 0) < UPLOAD_REVISION
                        and 'IG reel upload failed' in ig.get('error', '')
                        and 'ProcessingFailedError' in ig.get('error', ''))
            if not recovery and (ig.get('retryable') is False or ig.get('tries', 1) >= RETRY_LIMIT
                                 or (ig.get('upload_revision', 0) < UPLOAD_REVISION
                                     and 'IG media_publish' in ig.get('error', ''))):
                continue
            try:
                if datetime.fromisoformat(record.get("finished_at", "")) < cutoff:
                    continue
            except ValueError:
                continue
            video = Path(record.get("file", ""))
            if not video.is_file():
                continue
            title, text = _texts(record, video)
            tries = ig.get("tries", 1) + 1
            crosspost(record, video, title, text, root)
            record["instagram"]["tries"] = tries
            save(state)
            return {"retried": record.get("title"), "instagram": record["instagram"]["status"]}
    except Exception as exc:  # noqa: BLE001 — a retry must never stop the scheduler
        return {"retry_error": str(exc)[:200]}
    return None


def _texts(record: dict, video: Path) -> tuple[str, str]:
    """Title and description as they went to Facebook."""
    import json
    meta_path = video.parent / "metadata.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.is_file() else {}
    if meta.get("twist"):
        from animal_shorts import current_description
        return record.get("title", ""), current_description(meta)
    return record.get("title") or meta.get("title", ""), meta.get("description", "")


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
