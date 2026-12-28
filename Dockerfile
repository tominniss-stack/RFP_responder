# Single-container full-stack production image (API + built React SPA on one port).
# Ideal for Render, Railway, Fly.io, DigitalOcean App Platform, Coolify, Dokploy, and Kubernetes.
# For the two-container local mock demo, use `docker compose up --build` instead.

FROM node:24-slim@sha256:57701ab7c5e907b8a28c043c4ae5dad66156fc2016bc05602f07d688cf2c0202 AS frontend-build
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76 AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080 \
    HOST=0.0.0.0 \
    APP_ENV=production \
    SERVE_FRONTEND=1 \
    STATIC_DIR=/app/static \
    DATA_DIR=/data \
    DATABASE_PATH=/data/rfp_assistant.db \
    UPLOAD_DIR=/data/uploads \
    LOG_DIR=/data/logs \
    CHROMA_PERSIST_DIR=/data/chromadb

WORKDIR /app

COPY backend/requirements.txt ./requirements.txt
# pip is only needed for this step, and is one more thing to keep patched
RUN pip install --no-cache-dir -r requirements.txt \
 && pip uninstall -y --root-user-action=ignore pip \
 && rm -rf /usr/local/lib/python3.*/ensurepip

COPY backend/app ./app
COPY backend/run.py ./run.py
COPY scripts/backup.py ./scripts/backup.py
COPY --from=frontend-build /build/frontend/dist ./static

# The app can write to its data, but not to its own code
RUN addgroup --system appgroup && adduser --system --ingroup appgroup appuser \
 && mkdir -p /data/uploads /data/logs /data/chromadb \
 && chown -R appuser:appgroup /data \
 && chmod -R a+rX,go-w /app

USER appuser

VOLUME ["/data"]
EXPOSE 8080

HEALTHCHECK --interval=15s --timeout=3s --retries=5 \
  CMD python -c "import os,urllib.request,sys; p=os.environ.get('PORT','8080'); sys.exit(0 if urllib.request.urlopen(f'http://127.0.0.1:{p}/api/health').status==200 else 1)"

CMD ["python", "run.py"]
