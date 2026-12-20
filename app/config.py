from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_ALLOWED_DOMAINS = (
    "tiktok.com",
    "tiktokv.com",
    "facebook.com",
    "fb.watch",
    "fb.com",
)


def _parse_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_domains(raw: str | None) -> tuple[str, ...]:
    if not raw or not raw.strip():
        return DEFAULT_ALLOWED_DOMAINS
    items = [part.strip().lower().lstrip(".") for part in raw.split(",") if part.strip()]
    if "*" in items:
        return ("*",)
    return tuple(items) or DEFAULT_ALLOWED_DOMAINS


def _parse_positive_int(raw: str | None, default: int, *, maximum: int | None = None) -> int:
    if not raw or not raw.strip():
        return default
    try:
        value = int(raw.strip())
    except ValueError:
        return default
    if value <= 0:
        return default
    if maximum is not None:
        return min(value, maximum)
    return value


@dataclass(frozen=True)
class Settings:
    api_key: str
    allow_unauthenticated: bool
    max_file_size_mb: int
    allowed_domains: tuple[str, ...]
    cookies_b64: str
    cookies_file: str
    proxy_url: str
    work_dir: str
    socket_timeout_seconds: int
    stale_tmp_max_age_seconds: int

    @property
    def max_file_size_bytes(self) -> int:
        return self.max_file_size_mb * 1024 * 1024

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            api_key=os.environ.get("API_KEY", "").strip(),
            allow_unauthenticated=_parse_bool(os.environ.get("ALLOW_UNAUTHENTICATED"), False),
            # Cap at 195 MB because AWS Lambda Response Streaming hard limit is 200 MB
            max_file_size_mb=_parse_positive_int(
                os.environ.get("MAX_FILE_SIZE_MB"), 180, maximum=195
            ),
            allowed_domains=_parse_domains(os.environ.get("ALLOWED_DOMAINS")),
            cookies_b64=os.environ.get("COOKIES_B64", "").strip(),
            cookies_file=os.environ.get("COOKIES_FILE", "").strip(),
            proxy_url=os.environ.get("PROXY_URL", "").strip(),
            work_dir=os.environ.get("WORK_DIR", "/tmp").strip() or "/tmp",
            socket_timeout_seconds=_parse_positive_int(
                os.environ.get("SOCKET_TIMEOUT_SECONDS"), 30, maximum=120
            ),
            stale_tmp_max_age_seconds=_parse_positive_int(
                os.environ.get("STALE_TMP_MAX_AGE_SECONDS"), 900, maximum=86400
            ),
        )
