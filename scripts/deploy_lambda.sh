#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# Load optional .env file if present (without overriding explicitly exported shell vars)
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
LAYER_NAME="${LAYER_NAME:-${FUNCTION_NAME}-ffmpeg}"
ROLE_NAME="${ROLE_NAME:-${FUNCTION_NAME}-role}"
LWA_LAYER_VERSION="${LWA_LAYER_VERSION:-30}"
MEMORY_SIZE="${MEMORY_SIZE:-3008}"
TIMEOUT="${TIMEOUT:-300}"
MAX_FILE_SIZE_MB="${MAX_FILE_SIZE_MB:-180}"
ALLOWED_DOMAINS="${ALLOWED_DOMAINS:-tiktok.com,tiktokv.com,facebook.com,fb.watch,fb.com}"
COOKIES_B64="${COOKIES_B64:-}"
PROXY_URL="${PROXY_URL:-}"
REBUILD_FFMPEG=false

for arg in "$@"; do
  case "${arg}" in
    --rebuild-ffmpeg) REBUILD_FFMPEG=true ;;
    *)
      echo "Unknown option: ${arg}" >&2
      echo "Usage: $0 [--rebuild-ffmpeg]" >&2
      exit 1
      ;;
  esac
done

if ! command -v aws >/dev/null 2>&1; then
  echo "ERROR: AWS CLI ('aws') chưa được cài đặt. Hãy cài AWS CLI v2 và chạy 'aws configure' trước." >&2
  exit 1
fi

echo "==> Checking AWS credentials (region: ${AWS_REGION})..."
ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
echo "    AWS Account: ${ACCOUNT_ID}"

# 1. Ensure IAM execution role (Always Free)
ROLE_ARN="arn:aws:iam::${ACCOUNT_ID}:role/${ROLE_NAME}"
if ! aws iam get-role --role-name "${ROLE_NAME}" >/dev/null 2>&1; then
  echo "==> Creating IAM Role: ${ROLE_NAME}"
  TRUST_POLICY='{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"lambda.amazonaws.com"},"Action":"sts:AssumeRole"}]}'
  aws iam create-role \
    --role-name "${ROLE_NAME}" \
    --assume-role-policy-document "${TRUST_POLICY}" >/dev/null
  aws iam attach-role-policy \
    --role-name "${ROLE_NAME}" \
    --policy-arn "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
  echo "    Waiting 10s for IAM role propagation..."
  sleep 10
else
  echo "==> Reusing IAM Role: ${ROLE_NAME}"
fi

# 2. Ensure CloudWatch Log Group with 7-day retention (keeps logs well inside 5 GB Always Free)
LOG_GROUP="/aws/lambda/${FUNCTION_NAME}"
aws logs create-log-group --log-group-name "${LOG_GROUP}" --region "${AWS_REGION}" 2>/dev/null || true
aws logs put-retention-policy \
  --log-group-name "${LOG_GROUP}" \
  --retention-in-days 7 \
  --region "${AWS_REGION}"
echo "==> CloudWatch Log Group configured (7-day retention): ${LOG_GROUP}"

# 3. Ensure ffmpeg ARM64 Lambda Layer (Always Free code storage, zero S3/ECR)
FFMPEG_LAYER_ARN=$(aws lambda list-layer-versions \
  --layer-name "${LAYER_NAME}" \
  --region "${AWS_REGION}" \
  --query 'LayerVersions[0].LayerVersionArn' \
  --output text 2>/dev/null || echo "None")

if [ "${FFMPEG_LAYER_ARN}" = "None" ] || [ -z "${FFMPEG_LAYER_ARN}" ] || [ "${REBUILD_FFMPEG}" = true ]; then
  "${ROOT_DIR}/scripts/build_ffmpeg_layer.sh"
  echo "==> Publishing ffmpeg Lambda Layer: ${LAYER_NAME}"
  FFMPEG_LAYER_ARN=$(aws lambda publish-layer-version \
    --layer-name "${LAYER_NAME}" \
    --description "Static ARM64 ffmpeg binary for yt-dlp video/audio merging" \
    --zip-file "fileb://${ROOT_DIR}/dist/ffmpeg-layer.zip" \
    --compatible-runtimes python3.12 \
    --compatible-architectures arm64 \
    --region "${AWS_REGION}" \
    --query LayerVersionArn \
    --output text)
fi
echo "==> ffmpeg Layer ARN: ${FFMPEG_LAYER_ARN}"

LWA_LAYER_ARN="arn:aws:lambda:${AWS_REGION}:753240598075:layer:LambdaAdapterLayerArm64:${LWA_LAYER_VERSION}"
echo "==> AWS Lambda Web Adapter Layer ARN: ${LWA_LAYER_ARN}"

# 4. Build Python function zip (direct upload, zero S3/ECR)
"${ROOT_DIR}/scripts/build_lambda_zip.sh"

# Preserve existing API_KEY / COOKIES_B64 / PROXY_URL on redeploy if not provided via env/.env
FUNCTION_EXISTS=false
if aws lambda get-function --function-name "${FUNCTION_NAME}" --region "${AWS_REGION}" >/dev/null 2>&1; then
  FUNCTION_EXISTS=true
  if [ -z "${API_KEY:-}" ] || [ "${API_KEY:-}" = "change-me-to-a-long-random-secret" ]; then
    EXISTING_KEY=$(aws lambda get-function-configuration \
      --function-name "${FUNCTION_NAME}" \
      --region "${AWS_REGION}" \
      --query 'Environment.Variables.API_KEY' \
      --output text 2>/dev/null || echo "None")
    if [ "${EXISTING_KEY}" != "None" ] && [ -n "${EXISTING_KEY}" ]; then
      API_KEY="${EXISTING_KEY}"
    fi
  fi
  if [ -z "${COOKIES_B64}" ]; then
    EXISTING_COOKIES=$(aws lambda get-function-configuration \
      --function-name "${FUNCTION_NAME}" \
      --region "${AWS_REGION}" \
      --query 'Environment.Variables.COOKIES_B64' \
      --output text 2>/dev/null || echo "None")
    if [ "${EXISTING_COOKIES}" != "None" ] && [ -n "${EXISTING_COOKIES}" ]; then
      COOKIES_B64="${EXISTING_COOKIES}"
    fi
  fi
  if [ -z "${PROXY_URL}" ]; then
    EXISTING_PROXY=$(aws lambda get-function-configuration \
      --function-name "${FUNCTION_NAME}" \
      --region "${AWS_REGION}" \
      --query 'Environment.Variables.PROXY_URL' \
      --output text 2>/dev/null || echo "None")
    if [ "${EXISTING_PROXY}" != "None" ] && [ -n "${EXISTING_PROXY}" ]; then
      PROXY_URL="${EXISTING_PROXY}"
    fi
  fi
fi

if [ -z "${API_KEY:-}" ] || [ "${API_KEY:-}" = "change-me-to-a-long-random-secret" ]; then
  API_KEY=$(python3 -c 'import secrets; print(secrets.token_hex(24))')
  echo "==> Generated new random API_KEY"
fi

ENV_JSON=$(
  API_KEY="${API_KEY}" \
  MAX_FILE_SIZE_MB="${MAX_FILE_SIZE_MB}" \
  ALLOWED_DOMAINS="${ALLOWED_DOMAINS}" \
  COOKIES_B64="${COOKIES_B64}" \
  PROXY_URL="${PROXY_URL}" \
  python3 -c '
import json, os
env = {
    "AWS_LAMBDA_EXEC_WRAPPER": "/opt/bootstrap",
    "AWS_LWA_INVOKE_MODE": "response_stream",
    "AWS_LWA_PORT": "8080",
    "AWS_LWA_READINESS_CHECK_PATH": "/health",
    "PORT": "8080",
    "API_KEY": os.environ["API_KEY"],
    "MAX_FILE_SIZE_MB": os.environ["MAX_FILE_SIZE_MB"],
    "ALLOWED_DOMAINS": os.environ["ALLOWED_DOMAINS"],
}
if os.environ.get("COOKIES_B64"):
    env["COOKIES_B64"] = os.environ["COOKIES_B64"]
if os.environ.get("PROXY_URL"):
    env["PROXY_URL"] = os.environ["PROXY_URL"]
print(json.dumps({"Variables": env}))
'
)

# 5. Create or update Lambda Function (512 MB /tmp = Always Free!)
if [ "${FUNCTION_EXISTS}" = false ]; then
  echo "==> Creating Lambda function: ${FUNCTION_NAME}"
  aws lambda create-function \
    --function-name "${FUNCTION_NAME}" \
    --runtime python3.12 \
    --architectures arm64 \
    --role "${ROLE_ARN}" \
    --handler run.sh \
    --zip-file "fileb://${ROOT_DIR}/dist/function.zip" \
    --memory-size "${MEMORY_SIZE}" \
    --ephemeral-storage '{"Size":512}' \
    --timeout "${TIMEOUT}" \
    --layers "${LWA_LAYER_ARN}" "${FFMPEG_LAYER_ARN}" \
    --environment "${ENV_JSON}" \
    --region "${AWS_REGION}" >/dev/null
  aws lambda wait function-active-v2 --function-name "${FUNCTION_NAME}" --region "${AWS_REGION}"
else
  echo "==> Updating Lambda function code: ${FUNCTION_NAME}"
  aws lambda update-function-code \
    --function-name "${FUNCTION_NAME}" \
    --zip-file "fileb://${ROOT_DIR}/dist/function.zip" \
    --region "${AWS_REGION}" >/dev/null
  aws lambda wait function-updated-v2 --function-name "${FUNCTION_NAME}" --region "${AWS_REGION}"

  echo "==> Updating Lambda function configuration: ${FUNCTION_NAME}"
  aws lambda update-function-configuration \
    --function-name "${FUNCTION_NAME}" \
    --runtime python3.12 \
    --handler run.sh \
    --memory-size "${MEMORY_SIZE}" \
    --ephemeral-storage '{"Size":512}' \
    --timeout "${TIMEOUT}" \
    --layers "${LWA_LAYER_ARN}" "${FFMPEG_LAYER_ARN}" \
    --environment "${ENV_JSON}" \
    --region "${AWS_REGION}" >/dev/null
  aws lambda wait function-updated-v2 --function-name "${FUNCTION_NAME}" --region "${AWS_REGION}"
fi

# 6. Create or update Lambda Function URL with RESPONSE_STREAM (up to 200 MB streaming)
FUNCTION_URL=$(aws lambda get-function-url-config \
  --function-name "${FUNCTION_NAME}" \
  --region "${AWS_REGION}" \
  --query FunctionUrl \
  --output text 2>/dev/null || echo "")

if [ -z "${FUNCTION_URL}" ]; then
  echo "==> Creating Lambda Function URL (InvokeMode: RESPONSE_STREAM)..."
  FUNCTION_URL=$(aws lambda create-function-url-config \
    --function-name "${FUNCTION_NAME}" \
    --auth-type NONE \
    --invoke-mode RESPONSE_STREAM \
    --region "${AWS_REGION}" \
    --query FunctionUrl \
    --output text)
else
  echo "==> Ensuring Lambda Function URL uses RESPONSE_STREAM..."
  aws lambda update-function-url-config \
    --function-name "${FUNCTION_NAME}" \
    --auth-type NONE \
    --invoke-mode RESPONSE_STREAM \
    --region "${AWS_REGION}" >/dev/null
fi

# Grant public invocation permissions required by AWS Lambda Function URLs (including 2025/2026 policy update)
aws lambda add-permission \
  --function-name "${FUNCTION_NAME}" \
  --statement-id FunctionURLAllowPublicAccess \
  --action lambda:InvokeFunctionUrl \
  --principal "*" \
  --function-url-auth-type NONE \
  --region "${AWS_REGION}" >/dev/null 2>&1 || true

aws lambda add-permission \
  --function-name "${FUNCTION_NAME}" \
  --statement-id FunctionURLAllowInvokeAction \
  --action lambda:InvokeFunction \
  --principal "*" \
  --invoked-via-function-url \
  --region "${AWS_REGION}" >/dev/null 2>&1 || true

CLEAN_URL="${FUNCTION_URL%/}"
echo ""
echo "==> Running health check: ${CLEAN_URL}/health"
if curl -fsSL "${CLEAN_URL}/health"; then
  echo ""
else
  echo "WARNING: Health check failed (có thể cold start lần đầu hơi lâu, thử curl lại sau vài giây)." >&2
fi

if [ "${GITHUB_ACTIONS:-false}" = "true" ]; then
  echo ""
  echo "========================================================================"
  echo " DEPLOY THÀNH CÔNG (AWS Lambda Always Free - 0 USD/tháng)"
  echo "========================================================================"
  echo " Function URL              : ${CLEAN_URL}"
  echo " Endpoint cho iOS Shortcut : ${CLEAN_URL}/download"
  echo " Header X-API-Key          : (dùng giá trị trong GitHub Secret APP_API_KEY)"
  echo " Region                    : ${AWS_REGION}"
  echo "========================================================================"
  if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
    {
      echo "## Deploy AWS Lambda thành công (0 USD/tháng)"
      echo ""
      echo "- **Function URL (dán vào GitHub Secret \`LAMBDA_FUNCTION_URL\`)**: \`${CLEAN_URL}\`"
      echo "- **Endpoint cho iOS Shortcut**: \`${CLEAN_URL}/download\`"
      echo "- **Header \`X-API-Key\`**: dùng giá trị bạn đã đặt trong Secret \`APP_API_KEY\`"
      echo "- **Region**: \`${AWS_REGION}\`"
    } >> "${GITHUB_STEP_SUMMARY}"
  fi
else
  echo ""
  echo "========================================================================"
  echo " DEPLOY THÀNH CÔNG (AWS Lambda Always Free - 0 USD/tháng)"
  echo "========================================================================"
  echo " Endpoint cho iOS Shortcut : ${CLEAN_URL}/download"
  echo " Header X-API-Key          : ${API_KEY}"
  echo " Region                    : ${AWS_REGION}"
  echo "------------------------------------------------------------------------"
  echo " Test nhanh bằng curl:"
  echo "   curl -f -X POST \"${CLEAN_URL}/download\" \\"
  echo "     -H \"X-API-Key: ${API_KEY}\" \\"
  echo "     -H \"Content-Type: application/json\" \\"
  echo "     -d '{\"url\":\"https://vt.tiktok.com/...\"}' \\"
  echo "     -o test.mp4"
  echo "========================================================================"
fi
