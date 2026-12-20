# Optional Dockerfile for running the exact same backend locally or on a VPS.
# For $0/month AWS Lambda, use scripts/deploy_lambda.sh (ZIP + Layers, zero ECR/S3 cost).
FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ ./app/

ENV PORT=8080 \
    WORK_DIR=/tmp \
    PYTHONUNBUFFERED=1

EXPOSE 8080

CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]
