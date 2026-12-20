from __future__ import annotations

import pytest

from app.config import DEFAULT_ALLOWED_DOMAINS
from app.url_utils import InvalidURLError, detect_platform, extract_and_validate_url


@pytest.mark.parametrize(
    ("raw_input", "expected_url", "expected_platform"),
    [
        (
            "https://vt.tiktok.com/ZSY123abc/",
            "https://vt.tiktok.com/ZSY123abc/",
            "tiktok",
        ),
        (
            "Xem video hài lắm 😂 https://www.tiktok.com/@user/video/7345678901234567890! #fyp",
            "https://www.tiktok.com/@user/video/7345678901234567890",
            "tiktok",
        ),
        (
            "https://fb.watch/abcXYZ123/",
            "https://fb.watch/abcXYZ123/",
            "facebook",
        ),
        (
            "Link FB reel nè (https://www.facebook.com/share/r/123456789/).",
            "https://www.facebook.com/share/r/123456789/",
            "facebook",
        ),
        (
            "https://m.facebook.com/watch/?v=999888777",
            "https://m.facebook.com/watch/?v=999888777",
            "facebook",
        ),
    ],
)
def test_extract_and_validate_valid_urls(raw_input: str, expected_url: str, expected_platform: str) -> None:
    result = extract_and_validate_url(raw_input, DEFAULT_ALLOWED_DOMAINS)
    assert result == expected_url
    assert detect_platform(result) == expected_platform


@pytest.mark.parametrize(
    ("raw_input", "expected_code"),
    [
        ("", "EMPTY_URL"),
        ("   ", "EMPTY_URL"),
        ("no url here at all", "INVALID_URL"),
        ("https://youtube.com/watch?v=dQw4w9WgXcQ", "UNSUPPORTED_DOMAIN"),
        ("https://notfacebook.com/watch/?v=1", "UNSUPPORTED_DOMAIN"),
        ("https://tiktok.com.evil.example/video/1", "UNSUPPORTED_DOMAIN"),
        ("http://169.254.169.254/latest/meta-data/", "DISALLOWED_HOST"),
        ("http://127.0.0.1:8080/health", "DISALLOWED_HOST"),
        ("http://localhost:8080/health", "DISALLOWED_HOST"),
    ],
)
def test_extract_and_validate_rejects_invalid_or_disallowed(raw_input: str, expected_code: str) -> None:
    with pytest.raises(InvalidURLError) as exc_info:
        extract_and_validate_url(raw_input, DEFAULT_ALLOWED_DOMAINS)
    assert exc_info.value.code == expected_code


def test_wildcard_still_blocks_ssrf_hosts() -> None:
    assert extract_and_validate_url("https://example.com/v.mp4", ("*",)) == "https://example.com/v.mp4"
    with pytest.raises(InvalidURLError) as exc_info:
        extract_and_validate_url("http://169.254.169.254/latest/meta-data/", ("*",))
    assert exc_info.value.code == "DISALLOWED_HOST"
