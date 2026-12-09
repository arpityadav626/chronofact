FROM python:3.11-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-hin && rm -rf /var/lib/apt/lists/* \
 && useradd -m -u 10001 chronofact
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY --chown=chronofact:chronofact . .
RUN mkdir -p /app/data && chown -R chronofact:chronofact /app/data
USER chronofact
ENV CHRONOFACT_DATA_DIR=/app/data \
    CHRONOFACT_ENV=production \
    PYTHONUNBUFFERED=1
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=20s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/api/health')"
# One worker on purpose: login throttling and rate limits are in-memory. Put a TLS proxy (Caddy/nginx/platform) in front.
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
