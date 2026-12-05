import json

import pytest

import instagram_shotsnip as ig


class _Resp:
    def __init__(self, payload=None, status=200):
        self._p = payload or {}
        self.status_code = status
        self.text = json.dumps(self._p)

    def json(self):
        return self._p


def _setup(tmp_path, monkeypatch, **extra):
    cfg = {"enabled": True, "page_id": "123", "api_version": "v21.0", "instagram": True, **extra}
    (tmp_path / "facebook.json").write_text(json.dumps(cfg))
    monkeypatch.setenv("SHOTSNIP_META_TOKEN", "sys-tok")


def test_instagram_needs_its_own_flag_and_token(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, instagram=False)
    assert ig.enabled(tmp_path) is False
    _setup(tmp_path, monkeypatch)
    assert ig.enabled(tmp_path) is True
    monkeypatch.delenv("SHOTSNIP_META_TOKEN")
    monkeypatch.setattr(ig.fb, "_user_token", lambda: "")
    assert ig.enabled(tmp_path) is False


def test_caption_keeps_hook_drops_shorts_and_caps_hashtags():
    text = ig.caption("Cat vs cucumber", "He was NOT ready\n\n#funnyanimals #cat #cats #pets #lol #wow #shorts")
    assert text.startswith("Cat vs cucumber\n\nHe was NOT ready\n\n")
    assert "#shorts" not in text
    assert text.split("\n\n")[-1] == "#funnyanimals #cat #cats #pets #lol"


def test_post_reel_uploads_bytes_and_publishes_to_linked_account(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"\x00\x01\x02")
    posts = []

    def fake_get(url, **kwargs):
        if kwargs.get("params", {}).get("fields") == "instagram_business_account":
            return _Resp({"instagram_business_account": {"id": "ig77"}})
        return _Resp({"status_code": "FINISHED"})

    def fake_post(url, **kwargs):
        posts.append((url, kwargs))
        if url.endswith("/ig77/media"):
            return _Resp({"id": "c1", "uri": "https://rupload.facebook.com/ig-api-upload/v21.0/c1"})
        if url.endswith("/media_publish"):
            return _Resp({"id": "m9"})
        return _Resp({"success": True})

    monkeypatch.setattr(ig.requests, "get", fake_get)
    monkeypatch.setattr(ig.requests, "post", fake_post)
    assert ig.post_reel(video, "cap", root=tmp_path) == "m9"
    container, upload, publish = posts
    assert container[1]["data"]["upload_type"] == "resumable"
    assert container[1]["data"]["media_type"] == "REELS"
    assert upload[0].startswith("https://rupload.facebook.com/ig-api-upload/")
    assert upload[1]["data"] == b"\x00\x01\x02"
    assert upload[1]["headers"]["file_size"] == "3"
    assert publish[1]["data"] == {"creation_id": "c1"}


def test_crosspost_records_error_and_never_raises(tmp_path, monkeypatch):
    monkeypatch.setattr(ig, "enabled", lambda root=None: True)
    monkeypatch.setattr(ig, "post_reel", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no permission")))
    record = {}
    ig.crosspost(record, tmp_path / "clip.mp4", "T", "B")
    assert record["instagram"]["status"] == "error"
    assert "no permission" in record["instagram"]["error"]


def test_crosspost_never_posts_twice(tmp_path, monkeypatch):
    monkeypatch.setattr(ig, "enabled", lambda root=None: True)
    monkeypatch.setattr(ig, "post_reel", lambda *a, **k: pytest.fail("already on Instagram"))
    record = {"instagram": {"status": "published", "media_id": "m1"}}
    ig.crosspost(record, tmp_path / "clip.mp4", "T", "B")
    assert record["instagram"]["media_id"] == "m1"


def test_post_reel_tries_a_fresh_container_after_a_failed_upload(tmp_path, monkeypatch):
    calls = []

    def once(*a, lighter=False):
        calls.append(lighter)
        if len(calls) == 1:
            raise ig._BeforePublish("IG reel upload failed (400): ProcessingFailedError")
        return "m2"

    monkeypatch.setattr(ig, "_post_reel_once", once)
    monkeypatch.setattr(ig.time, "sleep", lambda s: None)
    assert ig.post_reel(tmp_path / "clip.mp4", "cap") == "m2"
    assert calls == [False, True]  # the retry sends the lighter re-encode


def test_post_reel_never_retries_after_publish_was_called(tmp_path, monkeypatch):
    calls = []

    def once(*a, **k):
        calls.append(1)
        raise RuntimeError("IG media_publish failed")

    monkeypatch.setattr(ig, "_post_reel_once", once)
    with pytest.raises(RuntimeError):
        ig.post_reel(tmp_path / "clip.mp4", "cap")
    assert len(calls) == 1


def _missed(tmp_path, **ig_extra):
    from datetime import datetime, timezone
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"x")
    (tmp_path / "metadata.json").write_text(json.dumps({"title": "Egg", "description": "Hook\n\n#funnyanimals"}))
    return {"status": "uploaded", "title": "Egg", "file": str(video),
            "finished_at": datetime.now(timezone.utc).isoformat(),
            "facebook": {"status": "published"}, "instagram": {"status": "error", **ig_extra}}


def test_retry_missed_posts_a_recent_clip_that_failed_on_instagram(tmp_path, monkeypatch):
    monkeypatch.setattr(ig, "enabled", lambda root=None: True)
    sent = []
    monkeypatch.setattr(ig, "post_reel", lambda video, text, root=None: sent.append(text) or "m5")
    state = {"uploads": [_missed(tmp_path)]}
    saved = []
    result = ig.retry_missed(state, saved.append)
    assert result["instagram"] == "published"
    assert state["uploads"][0]["instagram"]["media_id"] == "m5"
    assert state["uploads"][0]["instagram"]["tries"] == 2
    assert sent == ["Egg\n\nHook\n\n#funnyanimals"] and saved


def test_retry_missed_gives_up_after_the_limit_and_skips_old_clips(tmp_path, monkeypatch):
    monkeypatch.setattr(ig, "enabled", lambda root=None: True)
    monkeypatch.setattr(ig, "post_reel", lambda *a, **k: pytest.fail("must not retry"))
    old = _missed(tmp_path)
    old["finished_at"] = "2026-01-01T00:00:00+00:00"
    state = {"uploads": [_missed(tmp_path, tries=3), old, {**_missed(tmp_path), "instagram": None}]}
    assert ig.retry_missed(state, lambda s: None) is None


def _ffmpeg_args(tmp_path, monkeypatch, size_mb, seconds, lighter=False):
    """The ffmpeg command _instagram_bytes builds for a clip of this size and length."""
    import commentary
    import live_clipper
    import subprocess
    video = tmp_path / "short.mp4"
    video.write_bytes(b"\0" * int(size_mb * 1_000_000))
    monkeypatch.setattr(commentary, "media_seconds", lambda path: seconds)
    monkeypatch.setattr(live_clipper, "ffmpeg", lambda: "ffmpeg")
    seen = []

    def run(cmd, **kw):
        seen.append(cmd)
        from pathlib import Path
        Path(cmd[-1]).write_bytes(b"ig")
        return type("R", (), {"returncode": 0})()

    monkeypatch.setattr(subprocess, "run", run)
    assert ig._instagram_bytes(video, lighter=lighter) == b"ig"
    return seen[0]


def test_heavy_clip_gets_its_picture_re_encoded_for_instagram(tmp_path, monkeypatch):
    # 1 Dec: a 60 MB, under a minute clip was refused by Instagram with ProcessingFailedError
    cmd = _ffmpeg_args(tmp_path, monkeypatch, size_mb=60, seconds=55)
    assert "-maxrate" in cmd and "copy" not in cmd[cmd.index("-c:v") + 1]


def test_normal_clip_keeps_its_picture_and_a_retry_always_re_encodes(tmp_path, monkeypatch):
    cmd = _ffmpeg_args(tmp_path, monkeypatch, size_mb=24, seconds=45)
    assert cmd[cmd.index("-c:v") + 1] == "copy"
    cmd = _ffmpeg_args(tmp_path, monkeypatch, size_mb=24, seconds=45, lighter=True)
    assert "-maxrate" in cmd


def _maxrate_kbps(cmd):
    raw = cmd[cmd.index("-maxrate") + 1]
    return int(raw[:-1]) * (1000 if raw.endswith("M") else 1)


def test_long_large_clip_is_capped_by_file_size_and_retry_is_strictly_lighter(tmp_path, monkeypatch):
    # 5 Dec: 53-59s clips at 26-31 MB (3.6-4.8 Mbps) failed with HTTP 400 ProcessingFailedError
    # even after retrying because the old 6 Mbps cap left them at 26-31 MB.
    first = _ffmpeg_args(tmp_path, monkeypatch, size_mb=26, seconds=59, lighter=False)
    assert first[first.index("-c:v") + 1] == "libx264"
    first_kbps = _maxrate_kbps(first)
    assert (first_kbps + ig.AUDIO_KBPS) * 59 / 8 / 1000 < 18

    retry = _ffmpeg_args(tmp_path, monkeypatch, size_mb=26, seconds=59, lighter=True)
    retry_kbps = _maxrate_kbps(retry)
    assert retry_kbps < first_kbps
    assert int(retry[retry.index("-crf") + 1]) > int(first[first.index("-crf") + 1])
    assert "-vf" in retry
