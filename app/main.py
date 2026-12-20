from __future__ import annotations

import hmac
from importlib.metadata import PackageNotFoundError, version as pkg_version
import json
import logging
import shutil
from collections.abc import Iterator
from urllib.parse import quote

import anyio
import yt_dlp
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from app.config import Settings
from app.downloader import DownloadedVideo, VideoDownloadError, download_video, resolve_ffmpeg_location
from app.url_utils import InvalidURLError, extract_and_validate_url

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("video-downloader")

STREAM_CHUNK_BYTES = 64 * 1024  # 64 KiB progressive chunks for AWS Lambda Response Streaming


def _error_response(message: str, *, code: str, status_code: int) -> JSONResponse:
    """Return a JSON error with Content-Disposition filename=error.json for iOS Shortcuts branching."""
    return JSONResponse(
        {"ok": False, "error": message, "code": code},
        status_code=status_code,
        headers={"Content-Disposition": 'inline; filename="error.json"'},
    )


def _check_api_key(request: Request, settings: Settings) -> JSONResponse | None:
    if settings.allow_unauthenticated and not settings.api_key:
        return None

    if not settings.api_key:
        return _error_response(
            "Server chưa cấu hình biến môi trường API_KEY.",
            code="SERVER_MISCONFIGURED",
            status_code=500,
        )

    provided = request.headers.get("x-api-key", "").strip()
    if not provided:
        auth_header = request.headers.get("authorization", "").strip()
        if auth_header.lower().startswith("bearer "):
            provided = auth_header[7:].strip()

    if not provided or not hmac.compare_digest(provided, settings.api_key):
        return _error_response(
            "Sai hoặc thiếu X-API-Key. Hãy kiểm tra lại khóa bí mật trong iOS Shortcut.",
            code="UNAUTHORIZED",
            status_code=401,
        )

    return None


async def _extract_raw_input(request: Request) -> str:
    query_url = request.query_params.get("url", "").strip()
    if query_url:
        return query_url

    content_type = request.headers.get("content-type", "").lower()
    raw_body = await request.body()
    if not raw_body:
        return ""

    if "application/json" in content_type:
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise InvalidURLError("Body JSON không hợp lệ.", code="INVALID_JSON") from exc
        if isinstance(payload, dict):
            value = payload.get("url") or payload.get("text") or ""
            return str(value)
        if isinstance(payload, str):
            return payload
        return ""

    if "application/x-www-form-urlencoded" in content_type or "multipart/form-data" in content_type:
        form = await request.form()
        return str(form.get("url") or form.get("text") or "")

    # Fallback: accept plain text (e.g. raw TikTok share sheet caption) or JSON without header
    text = raw_body.decode("utf-8", errors="replace").strip()
    if text.startswith("{"):
        try:
            payload = json.loads(text)
            if isinstance(payload, dict):
                return str(payload.get("url") or payload.get("text") or "")
        except json.JSONDecodeError:
            pass
    return text


def _stream_file_and_cleanup(video: DownloadedVideo) -> Iterator[bytes]:
    try:
        with video.file_path.open("rb") as fh:
            while True:
                chunk = fh.read(STREAM_CHUNK_BYTES)
                if not chunk:
                    break
                yield chunk
    finally:
        shutil.rmtree(video.tmpdir, ignore_errors=True)


async def health(_request: Request) -> JSONResponse:
    try:
        yt_dlp_dist_version = pkg_version("yt-dlp")
    except PackageNotFoundError:
        yt_dlp_dist_version = yt_dlp.version.__version__

    return JSONResponse(
        {
            "status": "ok",
            "yt_dlp_version": yt_dlp.version.__version__,
            "yt_dlp_pkg_version": yt_dlp_dist_version,
            "ffmpeg_available": resolve_ffmpeg_location() is not None,
        }
    )


async def download_endpoint(request: Request) -> Response:
    settings: Settings = request.app.state.settings

    auth_err = _check_api_key(request, settings)
    if auth_err is not None:
        return auth_err

    try:
        raw_input = await _extract_raw_input(request)
        target_url = extract_and_validate_url(raw_input, settings.allowed_domains)
    except InvalidURLError as exc:
        return _error_response(str(exc), code=exc.code, status_code=400)

    logger.info("Downloading video from %s", target_url.split("?")[0])

    try:
        video = await anyio.to_thread.run_sync(download_video, target_url, settings)
    except VideoDownloadError as exc:
        logger.warning("Download failed (%s): %s", exc.code, exc)
        return _error_response(str(exc), code=exc.code, status_code=exc.status_code)

    logger.info(
        "Streaming %s (%s, res=%s, codec=%s, %.2f MB)",
        video.filename,
        video.platform,
        video.resolution or "unknown",
        video.video_codec,
        video.size_bytes / (1024 * 1024),
    )

    headers = {
        "Content-Disposition": f'attachment; filename="{video.filename}"',
        "Content-Length": str(video.size_bytes),
        "Cache-Control": "no-store",
        "X-Video-Platform": video.platform,
        "X-Video-Codec": video.video_codec,
        "X-Video-Filename": video.filename,
    }
    if video.resolution:
        headers["X-Video-Resolution"] = video.resolution
    if video.title:
        headers["X-Video-Title"] = quote(video.title, safe="")

    return StreamingResponse(
        _stream_file_and_cleanup(video),
        status_code=200,
        media_type="video/mp4",
        headers=headers,
    )


def create_app(settings: Settings | None = None) -> Starlette:
    routes = [
        Route("/", health, methods=["GET"]),
        Route("/health", health, methods=["GET"]),
        Route("/download", download_endpoint, methods=["POST", "GET"]),
        Route("/download.mp4", download_endpoint, methods=["POST", "GET"]),
        Route("/api/download", download_endpoint, methods=["POST", "GET"]),
    ]
    application = Starlette(debug=False, routes=routes)
    application.state.settings = settings or Settings.from_env()
    return application


app = create_app()
