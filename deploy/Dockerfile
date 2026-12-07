# Единый образ для деплоя: FastAPI + nginx UI + FastEmbed + Qdrant client.
FROM python:3.12-slim

RUN apt-get update \
  && apt-get install -y --no-install-recommends nginx \
  && rm -rf /var/lib/apt/lists/* \
  && rm -f /etc/nginx/sites-enabled/default

WORKDIR /app

COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/app ./app
COPY backend/data ./data
COPY frontend/docker-dist/ /usr/share/nginx/html/
COPY deploy/nginx.conf /etc/nginx/conf.d/default.conf
COPY deploy/start.sh /start.sh
RUN chmod +x /start.sh && mkdir -p /app/outbox

ENV DATA_DIR=/app/data
ENV OUTBOX_DIR=/app/outbox
ENV PYTHONUNBUFFERED=1
ENV DAILY_RUN_LIMIT=200
ENV QDRANT_URL=http://module8-example-qdrant:6333
ENV EMBEDDING_MODEL=sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2
ENV MIN_SCORE=0.25
# Корп. MITM ломает HF/CDN — модель качается при первом ensure_index.
ENV PYTHONHTTPSVERIFY=0
ENV CURL_CA_BUNDLE=
ENV REQUESTS_CA_BUNDLE=
ENV SSL_CERT_FILE=

EXPOSE 80
CMD ["/start.sh"]
