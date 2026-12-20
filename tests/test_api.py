from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from starlette.testclient import TestClient

from app.config import Settings
from app.downloader import DownloadedVideo, VideoDownloadError
from app.main import create_app


def _make_client(tmp_path: Path, api_key: str = "super-secret-key") -> TestClient:
    settings = Settings(
        api_key=api_key,
        allow_unauthenticated=False,
        max_file_size_mb=180,
        allowed_domains=("tiktok.com", "tiktokv.com", "facebook.com", "fb.watch", "fb.com"),
        cookies_b64="",
        cookies_file="",
        proxy_url="",
        work_dir=str(tmp_path),
        socket_timeout_seconds=15,
        stale_tmp_max_age_seconds=900,
    )
    return TestClient(create_app(settings))


def test_health_endpoint(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert "yt_dlp_version" in body
    assert isinstance(body["ffmpeg_available"], bool)


def test_download_rejects_missing_or_wrong_api_key(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    r1 = client.post("/download", json={"url": "https://vt.tiktok.com/abc/"})
    assert r1.status_code == 401
    assert r1.json()["code"] == "UNAUTHORIZED"
    assert 'filename="error.json"' in r1.headers["content-disposition"]

    r2 = client.post(
        "/download",
        headers={"X-API-Key": "wrong-key"},
        json={"url": "https://vt.tiktok.com/abc/"},
    )
    assert r2.status_code == 401


def test_download_rejects_disallowed_domain(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    resp = client.post(
        "/download",
        headers={"X-API-Key": "super-secret-key"},
        json={"url": "https://example.com/video.mp4"},
    )
    assert resp.status_code == 400
    assert resp.json()["code"] == "UNSUPPORTED_DOMAIN"
    assert 'filename="error.json"' in resp.headers["content-disposition"]


def test_download_streams_mp4_and_cleans_up_tempdir(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    dl_dir = tmp_path / "dl-stream-test"
    dl_dir.mkdir()
    mp4_bytes = b"\x00\x00\x00\x18ftypmp42" + b"video-data-" * 10000
    mp4_file = dl_dir / "video.mp4"
    mp4_file.write_bytes(mp4_bytes)

    fake_result = DownloadedVideo(
        file_path=mp4_file,
        tmpdir=dl_dir,
        filename="tiktok_987654.mp4",
        title="Video mẫu tiếng Việt",
        platform="tiktok",
        size_bytes=len(mp4_bytes),
        duration_seconds=15.0,
    )

    with patch("app.main.download_video", return_value=fake_result) as mock_dl:
        resp = client.post(
            "/download",
            headers={"X-API-Key": "super-secret-key"},
            json={"url": "Hay quá nè https://vt.tiktok.com/ZSY999/ #viral"},
        )

    assert resp.status_code == 200
    assert resp.headers["content-type"] == "video/mp4"
    assert resp.headers["content-disposition"] == 'attachment; filename="tiktok_987654.mp4"'
    assert resp.headers["content-length"] == str(len(mp4_bytes))
    assert resp.headers["x-video-platform"] == "tiktok"
    assert resp.content == mp4_bytes
    mock_dl.assert_called_once()
    assert mock_dl.call_args.args[0] == "https://vt.tiktok.com/ZSY999/"
    # Temp directory must be removed after response stream finishes
    assert not dl_dir.exists()


def test_download_accepts_plain_text_and_bearer_auth(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    with patch(
        "app.main.download_video",
        side_effect=VideoDownloadError("Không tìm thấy video", code="VIDEO_NOT_FOUND", status_code=404),
    ):
        resp = client.post(
            "/api/download",
            headers={"Authorization": "Bearer super-secret-key", "Content-Type": "text/plain"},
            content="https://fb.watch/abc123/",
        )

    assert resp.status_code == 404
    assert resp.json()["code"] == "VIDEO_NOT_FOUND"
    assert 'filename="error.json"' in resp.headers["content-disposition"]
