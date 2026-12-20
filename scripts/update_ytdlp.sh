#!/usr/bin/env bash
set -euo pipefail

# Cập nhật nhanh yt-dlp + source code lên AWS Lambda mà không cần rebuild ffmpeg layer (~10-15 giây).
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if [ -f "${ROOT_DIR}/.env" ]; then
  while IFS= read -r line || [ -n "${line}" ]; do
    [[ "${line}" =~ ^[[:space:]]*# ]] && continue
    [[ "${line}" != *=* ]] && continue
    key="${line%%=*}"
    val="${line#*=}"
    key="${key// /}"
    if [ -n "${key}" ] && [ -z "${!key+x}" ]; then
      export "${key}=${val}"
    fi
  done < "${ROOT_DIR}/.env"
fi

AWS_REGION="${AWS_REGION:-ap-southeast-1}"
FUNCTION_NAME="${FUNCTION_NAME:-ios-video-downloader}"

"${ROOT_DIR}/scripts/build_lambda_zip.sh"

echo "==> Updating Lambda code for ${FUNCTION_NAME} (${AWS_REGION})..."
aws lambda update-function-code \
  --function-name "${FUNCTION_NAME}" \
  --zip-file "fileb://${ROOT_DIR}/dist/function.zip" \
  --region "${AWS_REGION}" >/dev/null

aws lambda wait function-updated-v2 \
  --function-name "${FUNCTION_NAME}" \
  --region "${AWS_REGION}"

FUNCTION_URL=$(aws lambda get-function-url-config \
  --function-name "${FUNCTION_NAME}" \
  --region "${AWS_REGION}" \
  --query FunctionUrl \
  --output text)

echo "==> Updated! Health check:"
curl -fsSL "${FUNCTION_URL%/}/health"
echo ""
