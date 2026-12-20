#!/usr/bin/env bash
set -euo pipefail

# AWS Lambda Web Adapter runs this script from /var/task.
# Bundled Python packages live inside /var/task/deps so we never depend on host shebang paths.
export PYTHONPATH="/var/task:/var/task/deps:${PYTHONPATH:-}"
export PATH="/opt/bin:${PATH}"

exec python3 -m uvicorn app.main:app \
  --host 0.0.0.0 \
  --port "${PORT:-8080}" \
  --no-access-log \
  --timeout-keep-alive 30
