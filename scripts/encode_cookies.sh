#!/usr/bin/env bash
set -euo pipefail

# Mã hóa file cookies.txt (chuẩn Netscape) thành chuỗi gzip+base64 cho GitHub Secret COOKIES_B64.
# Tự động chỉ giữ cookies của Facebook & TikTok (và lọc cookies thiết yếu nếu file vượt giới hạn 4KB của Lambda).
if [ $# -lt 1 ]; then
  echo "Cách dùng: $0 cookies_tiktok.txt [cookies_facebook.txt ...]" >&2
  exit 1
fi

python3 - "$@" <<'PY'
import base64
import gzip
import sys

ALLOWED_DOMAINS = ("tiktok.com", "tiktokv.com", "facebook.com", "fb.com")
ESSENTIAL_COOKIES = {
    # TikTok auth & session cookies
    "sessionid", "sessionid_ss", "sid_tt", "uid_tt", "uid_tt_ss",
    "tt_csrf_token", "ttwid", "msToken", "passport_csrf_token", "s_v_web_id",
    "sid_guard", "odin_tt", "cmpl_token", "store-idc", "store-country-code",
    # Facebook auth cookies
    "c_user", "xs", "datr", "sb", "fr", "presence", "wd", "dpr",
}

def domain_ok(domain: str) -> bool:
    d = domain.lower().lstrip(".")
    return any(d == a or d.endswith("." + a) for a in ALLOWED_DOMAINS)

all_lines = []
essential_lines = []
seen = set()

for path in sys.argv[1:]:
    with open(path, encoding="utf-8", errors="ignore") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) < 7:
                continue
            domain, name = parts[0], parts[5]
            if not domain_ok(domain):
                continue
            key = (domain, parts[2], name)
            if key in seen:
                continue
            seen.add(key)
            all_lines.append(line)
            if name in ESSENTIAL_COOKIES:
                essential_lines.append(line)

if not all_lines:
    print("LỖI: Không tìm thấy cookie nào của facebook.com hoặc tiktok.com trong file đầu vào!", file=sys.stderr)
    sys.exit(1)

def encode_lines(lines: list[str]) -> str:
    payload = "# Netscape HTTP Cookie File\n" + "\n".join(lines) + "\n"
    return base64.b64encode(gzip.compress(payload.encode("utf-8"), compresslevel=9)).decode("ascii")

encoded = encode_lines(all_lines)
used_mode = f"đầy đủ ({len(all_lines)} cookies FB/TikTok)"

if len(encoded) > 3200 and essential_lines:
    encoded = encode_lines(essential_lines)
    used_mode = f"rút gọn thiết yếu ({len(essential_lines)}/{len(all_lines)} cookies)"

print(f"Đã nén ở chế độ {used_mode} -> độ dài COOKIES_B64: {len(encoded)} ký tự (giới hạn Lambda: ~3500 ký tự).", file=sys.stderr)
if len(encoded) > 3500:
    print("CẢNH BÁO: Chuỗi vẫn vượt 3500 ký tự, có thể vượt tổng giới hạn 4096 bytes biến môi trường Lambda!", file=sys.stderr)

print(encoded)
PY
