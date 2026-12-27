FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=4010 \
    HOST=0.0.0.0 \
    DATABASE_PATH=/data/rfp_assistant.db

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN addgroup --system appgroup && adduser --system --ingroup appgroup appuser \
 && mkdir -p /data /app/data/uploads /app/logs \
 && chown -R appuser:appgroup /data /app

USER appuser

EXPOSE 4010

HEALTHCHECK --interval=15s --timeout=3s --retries=5 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:4010/api/health').status==200 else 1)"

CMD ["python", "run.py"]
