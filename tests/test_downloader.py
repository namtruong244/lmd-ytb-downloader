from __future__ import annotations

import base64
import gzip
import os
import time
from pathlib import Path
from unittest.mock import patch

import pytest
from yt_dlp.utils import DownloadError as YtdlpDownloadError

from app.config import Settings
from app.downloader import (
    IOS_FORMAT_SELECTOR,
    IOS_FORMAT_SORT,
    VideoDownloadError,
    build_ydl_opts,
    cleanup_stale_workdirs,
    download_video,
    ensure_ios_compatible_mp4,
    inspect_media_codecs,
    make_safe_mp4_filename,
    prepare_cookies_file,
)


def _make_settings(tmp_path: Path, **overrides: object) -> Settings:
    base = dict(
        api_key="test-secret",
        allow_unauthenticated=False,
        max_file_size_mb=10,
        allowed_domains=("tiktok.com", "facebook.com", "fb.watch"),
        cookies_b64="",
        cookies_file="",
        proxy_url="",
        work_dir=str(tmp_path),
        socket_timeout_seconds=15,
        stale_tmp_max_age_seconds=60,
    )
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


def test_prepare_cookies_from_plain_and_gzipped_base64(tmp_path: Path) -> None:
    sample = b"# Netscape HTTP Cookie File\n.facebook.com\tTRUE\t/\tTRUE\t0\tc_user\t12345\n"

    # Plain base64
    plain_b64 = base64.b64encode(sample).decode("ascii")
    s1 = _make_settings(tmp_path, cookies_b64=plain_b64)
    p1 = prepare_cookies_file(s1, tmp_path / "run1" if (tmp_path / "run1").mkdir() is None else tmp_path)
    assert p1 is not None
    assert p1.read_bytes() == sample

    # Gzipped base64
    gz_b64 = base64.b64encode(gzip.compress(sample)).decode("ascii")
    s2 = _make_settings(tmp_path, cookies_b64=gz_b64)
    run2 = tmp_path / "run2"
    run2.mkdir()
    p2 = prepare_cookies_file(s2, run2)
    assert p2 is not None
    assert p2.read_bytes() == sample


def test_prepare_cookies_invalid_base64_raises(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path, cookies_b64="!!!not-base64!!!")
    with pytest.raises(VideoDownloadError) as exc_info:
        prepare_cookies_file(settings, tmp_path)
    assert exc_info.value.code == "INVALID_COOKIES"


def test_cleanup_stale_workdirs_removes_only_old_dl_dirs(tmp_path: Path) -> None:
    old_dl = tmp_path / "dl-old"
    fresh_dl = tmp_path / "dl-fresh"
    other_dir = tmp_path / "keep-me"
    for d in (old_dl, fresh_dl, other_dir):
        d.mkdir()

    old_ts = time.time() - 3600
    os.utime(old_dl, (old_ts, old_ts))
    os.utime(other_dir, (old_ts, old_ts))

    removed = cleanup_stale_workdirs(str(tmp_path), max_age_seconds=600)
    assert removed == 1
    assert not old_dl.exists()
    assert fresh_dl.exists()
    assert other_dir.exists()


def test_build_ydl_opts_sets_ios_format_and_ffmpeg(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path, proxy_url="http://127.0.0.1:8888")
    opts = build_ydl_opts(
        tmpdir=tmp_path,
        settings=settings,
        cookies_path=tmp_path / "cookies.txt",
        ffmpeg_location="/opt/bin",
    )
    assert opts["format"] == IOS_FORMAT_SELECTOR
    assert opts["format_sort"] == IOS_FORMAT_SORT
    assert opts["merge_output_format"] == "mp4"
    assert opts["ffmpeg_location"] == "/opt/bin"
    assert opts["proxy"] == "http://127.0.0.1:8888"
    assert opts["cookiefile"] == str(tmp_path / "cookies.txt")
    assert opts["cachedir"] is False


def test_make_safe_mp4_filename() -> None:
    assert make_safe_mp4_filename("tiktok", "734567890", "Tiêu đề tiếng Việt") == "tiktok_734567890.mp4"
    assert make_safe_mp4_filename("facebook", None, "Hello World! 2026") == "facebook_Hello_World_2026.mp4"


def test_download_video_success_and_file_too_large_cleanup(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path, max_file_size_mb=1)

    class _FakeYDL:
        def __init__(self, opts: dict) -> None:
            self.opts = opts

        def __enter__(self) -> "_FakeYDL":
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def extract_info(self, url: str, download: bool = True) -> dict:
            out_dir = Path(self.opts["outtmpl"]).parent
            out_file = out_dir / "video.mp4"
            out_file.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"a" * 1024)
            return {
                "id": "123456",
                "title": "Demo TikTok",
                "duration": 12.5,
                "requested_downloads": [{"filepath": str(out_file)}],
            }

    with patch("app.downloader.yt_dlp.YoutubeDL", _FakeYDL):
        result = download_video("https://vt.tiktok.com/abc/", settings)

    try:
        assert result.filename == "tiktok_123456.mp4"
        assert result.platform == "tiktok"
        assert result.file_path.is_file()
        assert result.size_bytes == 1036
    finally:
        # Clean up manually as caller would
        import shutil

        shutil.rmtree(result.tmpdir, ignore_errors=True)


def test_download_video_cleans_tmpdir_on_oversized_file(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path, max_file_size_mb=1)

    class _TooBigYDL:
        def __init__(self, opts: dict) -> None:
            self.opts = opts

        def __enter__(self) -> "_TooBigYDL":
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def extract_info(self, url: str, download: bool = True) -> dict:
            out_dir = Path(self.opts["outtmpl"]).parent
            out_file = out_dir / "video.mp4"
            out_file.write_bytes(b"x" * (2 * 1024 * 1024))
            return {"id": "big1", "requested_downloads": [{"filepath": str(out_file)}]}

    with patch("app.downloader.yt_dlp.YoutubeDL", _TooBigYDL):
        with pytest.raises(VideoDownloadError) as exc_info:
            download_video("https://fb.watch/big/", settings)

    assert exc_info.value.code == "FILE_TOO_LARGE"
    assert exc_info.value.status_code == 413
    assert list(tmp_path.glob("dl-*")) == []


def test_download_video_maps_login_error_and_cleans_up(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)

    class _AuthFailYDL:
        def __init__(self, opts: dict) -> None:
            self.opts = opts

        def __enter__(self) -> "_AuthFailYDL":
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def extract_info(self, url: str, download: bool = True) -> dict:
            raise YtdlpDownloadError("ERROR: [facebook] This video requires login / cookies")

    with patch("app.downloader.yt_dlp.YoutubeDL", _AuthFailYDL):
        with pytest.raises(VideoDownloadError) as exc_info:
            download_video("https://www.facebook.com/watch/?v=123", settings)

    assert exc_info.value.code == "AUTH_REQUIRED"
    assert exc_info.value.status_code == 422
    assert list(tmp_path.glob("dl-*")) == []


def test_ensure_ios_compatible_mp4_passthrough_for_h264_aac(tmp_path: Path) -> None:
    fake_ffmpeg = tmp_path / "ffmpeg"
    fake_ffmpeg.write_text("#!/bin/sh\n")
    mp4 = tmp_path / "video.mp4"
    mp4.write_bytes(b"h264-bytes")

    probe_stderr = (
        "  Stream #0:0[0x1]: Video: h264 (High) (avc1 / 0x31637661), yuv420p\n"
        "  Stream #0:1[0x2]: Audio: aac (LC) (mp4a / 0x6134706D), 48000 Hz\n"
    )

    class _Proc:
        returncode = 1
        stderr = probe_stderr

    with patch("app.downloader.subprocess.run", return_value=_Proc()) as mock_run:
        out_path, codec = ensure_ios_compatible_mp4(mp4, str(tmp_path))

    assert out_path == mp4
    assert codec == "h264"
    assert mock_run.call_count == 1  # probe only, zero re-encode


def test_ensure_ios_compatible_mp4_retags_hev1_to_hvc1(tmp_path: Path) -> None:
    fake_ffmpeg = tmp_path / "ffmpeg"
    fake_ffmpeg.write_text("#!/bin/sh\n")
    mp4 = tmp_path / "video.mp4"
    mp4.write_bytes(b"hev1-bytes")

    calls: list[list[str]] = []

    def _fake_run(cmd: list[str], **_kwargs: object) -> object:
        calls.append(cmd)

        class _Proc:
            returncode = 0
            stderr = ""

        if len(calls) == 1:
            _Proc.returncode = 1
            _Proc.stderr = (
                "  Stream #0:0: Video: hevc (Main) (hev1 / 0x31766568), yuv420p\n"
                "  Stream #0:1: Audio: aac (LC), 44100 Hz\n"
            )
            return _Proc()
        Path(cmd[-1]).write_bytes(b"hvc1-retagged")
        return _Proc()

    with patch("app.downloader.subprocess.run", side_effect=_fake_run):
        out_path, codec = ensure_ios_compatible_mp4(mp4, str(tmp_path))

    assert codec == "hevc(hvc1)"
    assert out_path.name == "video_ios.mp4"
    assert out_path.read_bytes() == b"hvc1-retagged"
    assert "-tag:v" in calls[1] and "hvc1" in calls[1]
    assert "-c:v" in calls[1] and "copy" in calls[1]


def test_ensure_ios_compatible_mp4_transcodes_av1_to_h264(tmp_path: Path) -> None:
    fake_ffmpeg = tmp_path / "ffmpeg"
    fake_ffmpeg.write_text("#!/bin/sh\n")
    mp4 = tmp_path / "video.mp4"
    mp4.write_bytes(b"av1-bytes")

    calls: list[list[str]] = []

    def _fake_run(cmd: list[str], **_kwargs: object) -> object:
        calls.append(cmd)

        class _Proc:
            returncode = 0
            stderr = ""

        if len(calls) == 1:
            _Proc.returncode = 1
            _Proc.stderr = (
                "  Stream #0:0: Video: av1 (Main) (av01 / 0x31307661), yuv420p\n"
                "  Stream #0:1: Audio: aac (HE-AAC), 48000 Hz\n"
            )
            return _Proc()
        Path(cmd[-1]).write_bytes(b"h264-transcoded")
        return _Proc()

    with patch("app.downloader.subprocess.run", side_effect=_fake_run):
        out_path, codec = ensure_ios_compatible_mp4(mp4, str(tmp_path), duration_seconds=30.0)

    assert codec == "h264"
    assert out_path.read_bytes() == b"h264-transcoded"
    assert "libx264" in calls[1]
    assert "-preset" in calls[1] and "superfast" in calls[1]
    assert "-crf" in calls[1] and "19" in calls[1]
    assert "yuv420p" in calls[1]

    # Medium/long video (>= 60s) automatically switches to `ultrafast` CRF 19 to stay under iOS 60s timeout
    mp4_long = tmp_path / "video_long.mp4"
    mp4_long.write_bytes(b"av1-long")
    calls.clear()
    with patch("app.downloader.subprocess.run", side_effect=_fake_run):
        out_long, codec_long = ensure_ios_compatible_mp4(mp4_long, str(tmp_path), duration_seconds=90.0)

    assert codec_long == "h264"
    assert out_long.read_bytes() == b"h264-transcoded"
    assert "-preset" in calls[1] and "ultrafast" in calls[1]
    assert "-crf" in calls[1] and "19" in calls[1]


def test_inspect_media_codecs_parses_ffmpeg_output(tmp_path: Path) -> None:
    class _Proc:
        returncode = 1
        stderr = (
            "Input #0, mov,mp4:\n"
            "  Stream #0:0[0x1](und): Video: av1 (Main) (av01 / 0x31307661)\n"
            "  Stream #0:1[0x2](und): Audio: opus (Opus / 0x7375704F)\n"
        )

    with patch("app.downloader.subprocess.run", return_value=_Proc()):
        vcodec, vdetails, acodec = inspect_media_codecs(tmp_path / "a.mp4", "/opt/bin/ffmpeg")

    assert vcodec == "av1"
    assert "av01" in vdetails
    assert acodec == "opus"
