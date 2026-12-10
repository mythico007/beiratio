FROM node:22-bookworm-slim AS node
FROM python:3.12-slim-bookworm

COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
WORKDIR /app/backend
COPY logo_transparent.png /app/logo_transparent.png
RUN apt-get update && apt-get install -y --no-install-recommends fonts-dejavu-core libpq5 \
    && rm -rf /var/lib/apt/lists/*
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY doc/berichtsvorlage_webapp/package*.json /app/doc/berichtsvorlage_webapp/
RUN node /usr/local/lib/node_modules/npm/bin/npm-cli.js ci --prefix /app/doc/berichtsvorlage_webapp \
    && node /app/doc/berichtsvorlage_webapp/node_modules/playwright/cli.js install --with-deps chromium \
    && chmod -R a+rX /ms-playwright \
    && rm -rf /var/lib/apt/lists/*
COPY doc/berichtsvorlage_webapp/ /app/doc/berichtsvorlage_webapp/
COPY backend/app ./app

RUN useradd --create-home appuser \
    && mkdir -p /data/uploads \
    && chown appuser:appuser /data/uploads
USER appuser
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers"]
