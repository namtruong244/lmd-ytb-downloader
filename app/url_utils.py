from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlparse

# Matches http(s) URLs embedded inside TikTok/Facebook share captions.
_URL_RE = re.compile(r"https?://[^\s<>\"'`]+", re.IGNORECASE)
_TRAILING_PUNCT = ".,!?;:)]}>'\""


class InvalidURLError(ValueError):
    """Raised when input text does not contain a valid, permitted video URL."""

    def __init__(self, message: str, code: str = "INVALID_URL") -> None:
        super().__init__(message)
        self.code = code


def extract_first_url(raw_text: str) -> str:
    """Extract the first HTTP(S) URL from raw input or share-sheet caption text."""
    if not raw_text or not raw_text.strip():
        raise InvalidURLError("Không tìm thấy đường dẫn video trong yêu cầu.", code="EMPTY_URL")

    match = _URL_RE.search(raw_text.strip())
    if not match:
        raise InvalidURLError(
            "Không tìm thấy link hợp lệ (cần bắt đầu bằng http:// hoặc https://).",
            code="INVALID_URL",
        )

    url = match.group(0)
    # Strip trailing punctuation often appended by messaging apps or captions,
    # while keeping balanced parentheses if they belong to the URL.
    while url and url[-1] in _TRAILING_PUNCT:
        if url[-1] == ")" and url.count("(") >= url.count(")"):
            break
        url = url[:-1]

    return url


def _is_ip_literal(hostname: str) -> bool:
    try:
        ipaddress.ip_address(hostname)
        return True
    except ValueError:
        return False


def _host_matches_allowed(hostname: str, allowed_domains: tuple[str, ...]) -> bool:
    if "*" in allowed_domains:
        return True
    for domain in allowed_domains:
        if hostname == domain or hostname.endswith(f".{domain}"):
            return True
    return False


def detect_platform(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    if host == "tiktok.com" or host.endswith(".tiktok.com") or host == "tiktokv.com" or host.endswith(".tiktokv.com"):
        return "tiktok"
    if (
        host == "facebook.com"
        or host.endswith(".facebook.com")
        or host == "fb.watch"
        or host.endswith(".fb.watch")
        or host == "fb.com"
        or host.endswith(".fb.com")
    ):
        return "facebook"
    return "other"


def extract_and_validate_url(raw_text: str, allowed_domains: tuple[str, ...]) -> str:
    """Extract a URL from raw input and enforce scheme, anti-SSRF, and domain allowlist."""
    url = extract_first_url(raw_text)
    parsed = urlparse(url)

    if parsed.scheme.lower() not in {"http", "https"}:
        raise InvalidURLError("Chỉ hỗ trợ giao thức http hoặc https.", code="INVALID_SCHEME")

    hostname = (parsed.hostname or "").lower().rstrip(".")
    if not hostname:
        raise InvalidURLError("Đường dẫn không có tên miền hợp lệ.", code="INVALID_URL")

    # Block raw IP literals and localhost/internal names to prevent SSRF even if ALLOWED_DOMAINS=*
    if _is_ip_literal(hostname) or hostname == "localhost" or hostname.endswith(".local") or hostname.endswith(".internal"):
        raise InvalidURLError("Tên miền này không được phép tải.", code="DISALLOWED_HOST")

    if not _host_matches_allowed(hostname, allowed_domains):
        raise InvalidURLError(
            f"Chỉ hỗ trợ tải video từ Facebook và TikTok (domain không hỗ trợ: {hostname}).",
            code="UNSUPPORTED_DOMAIN",
        )

    return url
