#!/usr/bin/env bash
set -euo pipefail

# Mã hóa file cookies.txt (chuẩn Netscape) thành chuỗi gzip+base64 cho biến môi trường COOKIES_B64 trên Lambda.
if [ $# -lt 1 ] || [ ! -f "$1" ]; then
  echo "Cách dùng: $0 /duong/dan/toi/cookies.txt" >&2
  exit 1
fi

ENCODED=$(gzip -c "$1" | base64 | tr -d '\n')
LEN=${#ENCODED}

echo "Độ dài COOKIES_B64: ${LEN} ký tự (giới hạn tổng biến môi trường Lambda là 4096 ký tự)" >&2
if [ "${LEN}" -gt 3500 ]; then
  echo "CẢNH BÁO: Chuỗi cookies hơi dài! Nên lọc chỉ giữ các dòng của facebook.com / tiktok.com trong cookies.txt." >&2
fi

echo "${ENCODED}"
