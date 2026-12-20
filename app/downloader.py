from __future__ import annotations

import base64
import binascii
import gzip
import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yt_dlp
from yt_dlp.utils import DownloadError as YtdlpDownloadError

from app.config import Settings
from app.url_utils import detect_platform

logger = logging.getLogger("video-downloader")

# Always select the highest resolution & bitrate stream available (4K/2K/1080p, 60fps).
# Prefer H.264 / HEVC only as a tie-breaker at the same resolution; if the best quality stream
# is AV1/VP9 (common on Facebook 1080p/2K Reels) or hev1 (TikTok), `ensure_ios_compatible_mp4`
# converts/retags it via ffmpeg so iOS Photos saves full resolution cleanly.
IOS_FORMAT_SELECTOR = "bestvideo+bestaudio/best"
IOS_FORMAT_SORT = [
    "res",
    "fps",
    "vcodec:h264,h265,av01,vp9",
    "vbr",
    "acodec:aac,mp4a",
    "abr",
    "ext:mp4:m4a",
]

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_VIDEO_STREAM_RE = re.compile(r"Stream\s+#\d+:\d+.*?:\s*Video:\s*([a-zA-Z0-9_]+)(.*)")
_AUDIO_STREAM_RE = re.compile(r"Stream\s+#\d+:\d+.*?:\s*Audio:\s*([a-zA-Z0-9_]+)")


class VideoDownloadError(Exception):
    """Structured error raised during video extraction or download."""

    def __init__(self, message: str, *, code: str = "DOWNLOAD_FAILED", status_code: int = 422) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


class _SizeLimitExceeded(Exception):
    """Internal exception raised by yt-dlp progress hook when file exceeds limit."""


@dataclass(frozen=True)
class DownloadedVideo:
    file_path: Path
    tmpdir: Path
    filename: str
    title: str
    platform: str
    size_bytes: int
    duration_seconds: float | None = None
    video_codec: str = "unknown"
    resolution: str = ""


def cleanup_stale_workdirs(work_dir: str, max_age_seconds: int) -> int:
    """Remove orphaned dl-* temp directories left behind by timed-out Lambda runs."""
    removed = 0
    base = Path(work_dir)
    if not base.is_dir():
        return 0
    cutoff = time.time() - max_age_seconds
    for entry in base.iterdir():
        if not entry.name.startswith("dl-") or not entry.is_dir():
            continue
        try:
            if entry.stat().st_mtime < cutoff:
                shutil.rmtree(entry, ignore_errors=True)
                removed += 1
        except OSError:
            continue
    return removed


def resolve_ffmpeg_location() -> str | None:
    """Locate ffmpeg in AWS Lambda layer (/opt/bin) or system PATH."""
    layer_bin = Path("/opt/bin/ffmpeg")
    if layer_bin.is_file():
        return str(layer_bin.parent)
    found = shutil.which("ffmpeg")
    if found:
        return str(Path(found).parent)
    return None


def prepare_cookies_file(settings: Settings, tmpdir: Path) -> Path | None:
    """Materialize an isolated cookies.txt inside tmpdir if configured."""
    target = tmpdir / "cookies.txt"

    if settings.cookies_b64:
        try:
            raw = base64.b64decode(settings.cookies_b64, validate=False)
            if raw.startswith(b"\x1f\x8b"):
                raw = gzip.decompress(raw)
        except (binascii.Error, OSError, EOFError) as exc:
            raise VideoDownloadError(
                "Biến môi trường COOKIES_B64 không hợp lệ (không giải mã được base64/gzip).",
                code="INVALID_COOKIES",
                status_code=500,
            ) from exc

        target.write_bytes(raw)
        os.chmod(target, 0o600)
        return target

    if settings.cookies_file:
        source = Path(settings.cookies_file)
        if source.is_file():
            shutil.copyfile(source, target)
            os.chmod(target, 0o600)
            return target

    return None


def make_safe_mp4_filename(platform: str, video_id: str | None, title: str | None) -> str:
    """Build an ASCII-safe .mp4 filename so iOS Shortcuts reliably sees File Extension = mp4."""
    parts = [platform or "video"]
    if video_id:
        clean_id = _SAFE_FILENAME_RE.sub("", str(video_id))[:32]
        if clean_id:
            parts.append(clean_id)
    elif title:
        clean_title = _SAFE_FILENAME_RE.sub("_", title).strip("._-")[:40]
        if clean_title:
            parts.append(clean_title)
    else:
        parts.append(str(int(time.time())))

    stem = "_".join(parts)[:64]
    return f"{stem}.mp4"


def _map_ytdlp_error(exc: Exception) -> VideoDownloadError:
    raw = str(exc)
    lower = raw.lower()

    if any(tok in lower for tok in ("login", "cookie", "sign in", "registered users", "private", "age-restricted", "comfortable for some audiences")):
        return VideoDownloadError(
            "Video yêu cầu đăng nhập (giới hạn độ tuổi 18+ hoặc riêng tư). Hãy cấu hình Secret COOKIES_B64 cho TikTok/Facebook rồi deploy lại.",
            code="AUTH_REQUIRED",
            status_code=422,
        )

    if any(tok in lower for tok in ("403", "429", "too many requests", "captcha", "blocked", "rate limit")):
        return VideoDownloadError(
            "Facebook/TikTok đang tạm chặn yêu cầu từ server (403/429). Hãy thử lại sau, cập nhật yt-dlp hoặc thêm COOKIES_B64.",
            code="UPSTREAM_BLOCKED",
            status_code=502,
        )

    if any(tok in lower for tok in ("timed out", "timeout", "connection reset", "name or service not known", "temporary failure")):
        return VideoDownloadError(
            "Kết nối tới Facebook/TikTok bị gián đoạn hoặc timeout. Vui lòng thử lại.",
            code="UPSTREAM_TIMEOUT",
            status_code=504,
        )

    if any(tok in lower for tok in ("max-filesize", "larger than", "file is larger")):
        return VideoDownloadError(
            "Video vượt quá giới hạn dung lượng cho phép của AWS Lambda.",
            code="FILE_TOO_LARGE",
            status_code=413,
        )

    if any(tok in lower for tok in ("not exist", "unavailable", "removed", "404", "no video formats", "unsupported url", "cannot parse")):
        return VideoDownloadError(
            "Không tìm thấy video tại đường dẫn này (link sai, bài viết không có video hoặc đã bị xóa).",
            code="VIDEO_NOT_FOUND",
            status_code=404,
        )

    short_detail = raw.strip().splitlines()[-1][:200] if raw.strip() else "Lỗi không xác định"
    return VideoDownloadError(
        f"Không thể tải video: {short_detail}",
        code="DOWNLOAD_FAILED",
        status_code=422,
    )


def build_ydl_opts(
    *,
    tmpdir: Path,
    settings: Settings,
    cookies_path: Path | None,
    ffmpeg_location: str | None,
) -> dict[str, Any]:
    max_bytes = settings.max_file_size_bytes

    def _progress_hook(status: dict[str, Any]) -> None:
        if status.get("status") != "downloading":
            return
        downloaded = status.get("downloaded_bytes") or 0
        total = status.get("total_bytes") or status.get("total_bytes_estimate") or 0
        if downloaded > max_bytes or total > max_bytes:
            raise _SizeLimitExceeded(f"Video vượt quá giới hạn {settings.max_file_size_mb} MB.")

    opts: dict[str, Any] = {
        "format": IOS_FORMAT_SELECTOR,
        "format_sort": list(IOS_FORMAT_SORT),
        "merge_output_format": "mp4",
        "outtmpl": str(tmpdir / "video.%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "cachedir": False,
        "restrictfilenames": True,
        "socket_timeout": settings.socket_timeout_seconds,
        "retries": 2,
        "fragment_retries": 2,
        "concurrent_fragment_downloads": 4,
        "max_filesize": max_bytes,
        "progress_hooks": [_progress_hook],
    }

    if ffmpeg_location:
        opts["ffmpeg_location"] = ffmpeg_location
        opts["postprocessors"] = [
            {
                "key": "FFmpegVideoRemuxer",
                "preferedformat": "mp4",
            }
        ]
        opts["postprocessor_args"] = {
            "merger": ["-movflags", "+faststart"],
            "videoremuxer": ["-movflags", "+faststart"],
        }

    if cookies_path:
        opts["cookiefile"] = str(cookies_path)

    if settings.proxy_url:
        opts["proxy"] = settings.proxy_url

    return opts


def _find_downloaded_media(tmpdir: Path, info: dict[str, Any] | None) -> Path | None:
    if isinstance(info, dict):
        requested = info.get("requested_downloads")
        if isinstance(requested, list):
            for item in requested:
                fp = item.get("filepath") if isinstance(item, dict) else None
                if fp and Path(fp).is_file():
                    return Path(fp)

    # Prefer final merged .mp4, fallback to largest non-cookie, non-partial media file
    mp4_files = sorted(
        (p for p in tmpdir.iterdir() if p.is_file() and p.suffix.lower() == ".mp4"),
        key=lambda p: p.stat().st_size,
        reverse=True,
    )
    if mp4_files:
        return mp4_files[0]

    candidates = [
        p
        for p in tmpdir.iterdir()
        if p.is_file()
        and p.name != "cookies.txt"
        and not p.name.endswith((".part", ".ytdl", ".temp"))
    ]
    if candidates:
        return max(candidates, key=lambda p: p.stat().st_size)
    return None


def resolve_ffmpeg_executable(ffmpeg_location: str | None) -> str | None:
    if not ffmpeg_location:
        return None
    candidate = Path(ffmpeg_location)
    if candidate.is_file():
        return str(candidate)
    exe = candidate / "ffmpeg"
    return str(exe) if exe.is_file() else None


def inspect_media_codecs(file_path: Path, ffmpeg_exe: str) -> tuple[str, str, str]:
    """Return (video_codec, video_details, audio_codec) probed via `ffmpeg -i`."""
    try:
        proc = subprocess.run(
            [ffmpeg_exe, "-hide_banner", "-i", str(file_path)],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ("unknown", "", "")

    stderr = proc.stderr or ""
    vcodec, vdetails, acodec = "unknown", "", ""
    vm = _VIDEO_STREAM_RE.search(stderr)
    if vm:
        vcodec = vm.group(1).lower()
        vdetails = vm.group(2).lower()
    am = _AUDIO_STREAM_RE.search(stderr)
    if am:
        acodec = am.group(1).lower()
    return (vcodec, vdetails, acodec)


def ensure_ios_compatible_mp4(
    file_path: Path,
    ffmpeg_location: str | None,
    *,
    duration_seconds: float | None = None,
) -> tuple[Path, str]:
    """Guarantee the output MP4 uses a codec iOS Photos can import (H.264 or hvc1 HEVC + AAC).

    - H.264 + AAC (or no audio): untouched (zero overhead).
    - HEVC tagged `hev1` (common on TikTok): fast lossless retag to `hvc1` (~0.2s).
    - AV1 / VP9 / VP8 (common on Facebook DASH): fast multi-core H.264 yuv420p + AAC transcode
      tuned to beat iOS Shortcuts' 60-second request timeout.
    """
    ffmpeg_exe = resolve_ffmpeg_executable(ffmpeg_location)
    if not ffmpeg_exe:
        return file_path, "unknown"

    vcodec, vdetails, acodec = inspect_media_codecs(file_path, ffmpeg_exe)
    audio_needs_transcode = bool(acodec) and acodec not in {"aac"}
    needs_hevc_retag = vcodec == "hevc" and "hvc1" not in vdetails
    needs_video_transcode = vcodec not in {"h264", "hevc", "unknown"}

    if not needs_video_transcode and not needs_hevc_retag and not audio_needs_transcode:
        return file_path, vcodec

    out_path = file_path.with_name("video_ios.mp4")
    cmd = [ffmpeg_exe, "-y", "-hide_banner", "-loglevel", "error", "-threads", "0", "-i", str(file_path)]

    if needs_video_transcode:
        # Use `ultrafast` for long AV1/VP9 videos (>= 3 min) to stay safely under iOS Shortcuts' 60s timeout;
        # use `superfast` CRF 19 for shorter clips for near-lossless sharpness at ~2x speed of `veryfast`.
        if duration_seconds is not None and duration_seconds >= 180:
            preset, crf = "ultrafast", "20"
        else:
            preset, crf = "superfast", "19"
        logger.info(
            "Transcoding %s -> h264 (preset=%s, crf=%s, duration=%ss) for iOS Photos compatibility",
            vcodec,
            preset,
            crf,
            int(duration_seconds) if duration_seconds else "?",
        )
        cmd.extend(
            [
                "-c:v", "libx264",
                "-preset", preset,
                "-crf", crf,
                "-pix_fmt", "yuv420p",
                "-threads", "0",
            ]
        )
        target_codec = "h264"
    elif needs_hevc_retag:
        logger.info("Retagging hevc (%s) -> hvc1 for iOS Photos compatibility", vdetails.strip()[:40])
        cmd.extend(["-c:v", "copy", "-tag:v", "hvc1"])
        target_codec = "hevc(hvc1)"
    else:
        cmd.extend(["-c:v", "copy"])
        target_codec = vcodec

    if audio_needs_transcode:
        cmd.extend(["-c:a", "aac", "-b:a", "192k"])
    elif acodec:
        cmd.extend(["-c:a", "copy"])

    cmd.extend(["-movflags", "+faststart", str(out_path)])

    t0 = time.monotonic()
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=240, check=False)
    except subprocess.TimeoutExpired as exc:
        raise VideoDownloadError(
            "Video cần chuyển mã sang H.264 cho iPhone nhưng quá thời gian xử lý.",
            code="TRANSCODE_TIMEOUT",
            status_code=504,
        ) from exc

    if proc.returncode == 0 and out_path.is_file() and out_path.stat().st_size > 0:
        logger.info("ffmpeg iOS compatibility finished in %.2fs -> %s", time.monotonic() - t0, target_codec)
        try:
            file_path.unlink(missing_ok=True)
        except OSError:
            pass
        return out_path, target_codec

    logger.warning("ffmpeg iOS compatibility step failed (rc=%s): %s", proc.returncode, (proc.stderr or "")[:200])
    out_path.unlink(missing_ok=True)
    return file_path, vcodec


def download_video(url: str, settings: Settings) -> DownloadedVideo:
    """Download a Facebook/TikTok video into an isolated temp directory and return its metadata.

    The caller is responsible for removing `result.tmpdir` once streaming completes.
    """
    cleanup_stale_workdirs(settings.work_dir, settings.stale_tmp_max_age_seconds)
    os.makedirs(settings.work_dir, exist_ok=True)
    tmpdir = Path(tempfile.mkdtemp(prefix="dl-", dir=settings.work_dir))

    try:
        cookies_path = prepare_cookies_file(settings, tmpdir)
        ffmpeg_location = resolve_ffmpeg_location()
        ydl_opts = build_ydl_opts(
            tmpdir=tmpdir,
            settings=settings,
            cookies_path=cookies_path,
            ffmpeg_location=ffmpeg_location,
        )

        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)

        # Handle playlist/carousel wrapper (e.g., Facebook post with video entry)
        if isinstance(info, dict) and "entries" in info:
            entries = [e for e in (info.get("entries") or []) if e]
            info = entries[0] if entries else info

        file_path = _find_downloaded_media(tmpdir, info)
        if not file_path or not file_path.is_file():
            raise VideoDownloadError(
                "Tải xong nhưng không tìm thấy file video đầu ra (có thể video vượt quá giới hạn dung lượng hoặc không hỗ trợ).",
                code="OUTPUT_MISSING",
                status_code=422,
            )

        raw_duration = info.get("duration") if isinstance(info, dict) else None
        duration_val = float(raw_duration) if isinstance(raw_duration, (int, float)) else None

        file_path, video_codec = ensure_ios_compatible_mp4(
            file_path,
            ffmpeg_location,
            duration_seconds=duration_val,
        )

        size_bytes = file_path.stat().st_size
        if size_bytes == 0:
            raise VideoDownloadError("File video tải về bị rỗng (0 byte).", code="EMPTY_FILE", status_code=422)

        if size_bytes > settings.max_file_size_bytes:
            raise VideoDownloadError(
                f"Video có dung lượng {size_bytes / (1024 * 1024):.1f} MB, vượt giới hạn {settings.max_file_size_mb} MB của AWS Lambda.",
                code="FILE_TOO_LARGE",
                status_code=413,
            )

        platform = detect_platform(url)
        video_id = info.get("id") if isinstance(info, dict) else None
        title = (info.get("title") or "").strip() if isinstance(info, dict) else ""
        resolution = str(info.get("resolution") or "").strip() if isinstance(info, dict) else ""
        if not resolution and isinstance(info, dict) and info.get("width") and info.get("height"):
            resolution = f"{info['width']}x{info['height']}"

        return DownloadedVideo(
            file_path=file_path,
            tmpdir=tmpdir,
            filename=make_safe_mp4_filename(platform, video_id, title),
            title=title[:180],
            platform=platform,
            size_bytes=size_bytes,
            duration_seconds=duration_val,
            video_codec=video_codec,
            resolution=resolution,
        )
    except _SizeLimitExceeded as exc:
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise VideoDownloadError(str(exc), code="FILE_TOO_LARGE", status_code=413) from exc
    except VideoDownloadError:
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise
    except YtdlpDownloadError as exc:
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise _map_ytdlp_error(exc) from exc
    except Exception as exc:
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise VideoDownloadError(
            f"Lỗi hệ thống khi xử lý video: {type(exc).__name__}",
            code="INTERNAL_ERROR",
            status_code=500,
        ) from exc
