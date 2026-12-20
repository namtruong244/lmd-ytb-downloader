#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CACHE_DIR="${ROOT_DIR}/.cache"
BUILD_DIR="${ROOT_DIR}/build/ffmpeg-layer"
DIST_DIR="${ROOT_DIR}/dist"
OUT_ZIP="${DIST_DIR}/ffmpeg-layer.zip"
FFMPEG_URL="${FFMPEG_URL:-https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-arm64-static.tar.xz}"
ARCHIVE_PATH="${CACHE_DIR}/ffmpeg-release-arm64-static.tar.xz"
MAX_ZIP_BYTES=52428800  # 50 MiB AWS Lambda direct layer upload limit

mkdir -p "${CACHE_DIR}" "${DIST_DIR}"

if [ ! -f "${ARCHIVE_PATH}" ]; then
  echo "==> Downloading static ARM64 ffmpeg..."
  curl -fsSL "${FFMPEG_URL}" -o "${ARCHIVE_PATH}.tmp"
  mv "${ARCHIVE_PATH}.tmp" "${ARCHIVE_PATH}"
else
  echo "==> Using cached ffmpeg archive: ${ARCHIVE_PATH}"
fi

rm -rf "${BUILD_DIR}"
mkdir -p "${BUILD_DIR}/bin"

EXTRACT_DIR="${BUILD_DIR}/_extract"
mkdir -p "${EXTRACT_DIR}"
tar -xJf "${ARCHIVE_PATH}" -C "${EXTRACT_DIR}"

FFMPEG_BIN=$(find "${EXTRACT_DIR}" -maxdepth 2 -type f -name "ffmpeg" | head -n 1)
if [ -z "${FFMPEG_BIN}" ]; then
  echo "ERROR: Could not find ffmpeg binary in downloaded archive." >&2
  exit 1
fi

cp "${FFMPEG_BIN}" "${BUILD_DIR}/bin/ffmpeg"
chmod +x "${BUILD_DIR}/bin/ffmpeg"
rm -rf "${EXTRACT_DIR}"

rm -f "${OUT_ZIP}"
(cd "${BUILD_DIR}" && zip -9qr "${OUT_ZIP}" bin)

ZIP_BYTES=$(wc -c < "${OUT_ZIP}" | tr -d ' ')
ZIP_MB=$(awk "BEGIN {printf \"%.2f\", ${ZIP_BYTES}/1048576}")
UNPACKED_SIZE=$(du -sh "${BUILD_DIR}/bin" | awk '{print $1}')

echo "==> Built ${OUT_ZIP} (${ZIP_MB} MiB zipped, ${UNPACKED_SIZE} unzipped)"

if [ "${ZIP_BYTES}" -ge "${MAX_ZIP_BYTES}" ]; then
  echo "ERROR: ${OUT_ZIP} exceeds AWS Lambda 50 MiB direct upload limit!" >&2
  exit 1
fi
