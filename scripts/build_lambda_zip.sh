#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BUILD_DIR="${ROOT_DIR}/build/function"
DIST_DIR="${ROOT_DIR}/dist"
OUT_ZIP="${DIST_DIR}/function.zip"
MAX_ZIP_BYTES=52428800  # 50 MiB AWS Lambda direct zip upload limit
YTDLP_CHANNEL="${YTDLP_CHANNEL:-stable}"  # stable | nightly

echo "==> Building ARM64 Python 3.12 Lambda package (yt-dlp channel: ${YTDLP_CHANNEL})..."
rm -rf "${BUILD_DIR}"
mkdir -p "${BUILD_DIR}/deps" "${DIST_DIR}"

if command -v uv >/dev/null 2>&1; then
  UV_EXTRA_ARGS=()
  if [ "${YTDLP_CHANNEL}" = "nightly" ]; then
    if uv pip install --help 2>&1 | grep -q -- "--prerelease-package"; then
      UV_EXTRA_ARGS=(--prerelease-package yt-dlp=allow)
    else
      UV_EXTRA_ARGS=(--prerelease allow)
    fi
  fi
  echo "==> Installing dependencies via uv (target: aarch64-unknown-linux-gnu, Python 3.12)..."
  uv pip install \
    --python-platform aarch64-unknown-linux-gnu \
    --python-version 3.12 \
    --only-binary :all: \
    --upgrade \
    "${UV_EXTRA_ARGS[@]}" \
    --target "${BUILD_DIR}/deps" \
    -r "${ROOT_DIR}/requirements.txt"
else
  PIP_EXTRA_ARGS=()
  if [ "${YTDLP_CHANNEL}" = "nightly" ]; then
    PIP_EXTRA_ARGS=(--pre)
  fi
  echo "==> Installing dependencies via pip3 (target: manylinux2014_aarch64, Python 3.12)..."
  pip3 install \
    --platform manylinux2014_aarch64 \
    --implementation cp \
    --python-version 3.12 \
    --only-binary=:all: \
    --upgrade \
    "${PIP_EXTRA_ARGS[@]}" \
    --target "${BUILD_DIR}/deps" \
    -r "${ROOT_DIR}/requirements.txt"
fi

# Trim caches and test folders to keep deployment zip compact and cold start fast
find "${BUILD_DIR}/deps" -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
find "${BUILD_DIR}/deps" -type d -name "tests" -exec rm -rf {} + 2>/dev/null || true
find "${BUILD_DIR}/deps" -type f -name "*.pyc" -delete 2>/dev/null || true

cp -R "${ROOT_DIR}/app" "${BUILD_DIR}/app"
find "${BUILD_DIR}/app" -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
cp "${ROOT_DIR}/run.sh" "${BUILD_DIR}/run.sh"
chmod +x "${BUILD_DIR}/run.sh"

rm -f "${OUT_ZIP}"
(cd "${BUILD_DIR}" && zip -9qr "${OUT_ZIP}" .)

ZIP_BYTES=$(wc -c < "${OUT_ZIP}" | tr -d ' ')
ZIP_MB=$(awk "BEGIN {printf \"%.2f\", ${ZIP_BYTES}/1048576}")
UNPACKED_SIZE=$(du -sh "${BUILD_DIR}" | awk '{print $1}')

echo "==> Built ${OUT_ZIP} (${ZIP_MB} MiB zipped, ${UNPACKED_SIZE} unzipped)"

if [ "${ZIP_BYTES}" -ge "${MAX_ZIP_BYTES}" ]; then
  echo "ERROR: ${OUT_ZIP} exceeds AWS Lambda 50 MiB direct upload limit!" >&2
  exit 1
fi
