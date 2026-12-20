#!/usr/bin/env bash
set -euo pipefail

# Xóa toàn bộ tài nguyên AWS do deploy_lambda.sh tạo ra.
AWS_REGION="${AWS_REGION:-ap-southeast-1}"
FUNCTION_NAME="${FUNCTION_NAME:-ios-video-downloader}"
LAYER_NAME="${LAYER_NAME:-${FUNCTION_NAME}-ffmpeg}"
ROLE_NAME="${ROLE_NAME:-${FUNCTION_NAME}-role}"

echo "==> Deleting Lambda Function URL & Function: ${FUNCTION_NAME} (${AWS_REGION})"
aws lambda delete-function-url-config --function-name "${FUNCTION_NAME}" --region "${AWS_REGION}" 2>/dev/null || true
aws lambda delete-function --function-name "${FUNCTION_NAME}" --region "${AWS_REGION}" 2>/dev/null || true

echo "==> Deleting ffmpeg Layer versions: ${LAYER_NAME}"
VERSIONS=$(aws lambda list-layer-versions \
  --layer-name "${LAYER_NAME}" \
  --region "${AWS_REGION}" \
  --query 'LayerVersions[].Version' \
  --output text 2>/dev/null || echo "")
for v in ${VERSIONS}; do
  aws lambda delete-layer-version --layer-name "${LAYER_NAME}" --version-number "${v}" --region "${AWS_REGION}" 2>/dev/null || true
done

echo "==> Deleting CloudWatch Log Group: /aws/lambda/${FUNCTION_NAME}"
aws logs delete-log-group --log-group-name "/aws/lambda/${FUNCTION_NAME}" --region "${AWS_REGION}" 2>/dev/null || true

echo "==> Deleting IAM Role: ${ROLE_NAME}"
aws iam detach-role-policy \
  --role-name "${ROLE_NAME}" \
  --policy-arn "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole" 2>/dev/null || true
aws iam delete-role --role-name "${ROLE_NAME}" 2>/dev/null || true

echo "==> Done! All AWS resources removed."
