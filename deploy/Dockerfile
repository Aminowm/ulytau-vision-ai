# ULYTAU VISION — API + собранный web в одном образе (Linux, CPU).
# Сборка из корня репозитория:  docker build -f deploy/Dockerfile -t ulytau-vision-api .

FROM node:22.23.5-bookworm-slim AS web
WORKDIR /src/web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npx tsc -b && npx vite build

FROM python:3.11.11-slim-bookworm AS api
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    UV_DATA_DIR=/data UV_SERVE_WEB_DIST=true TZ=Asia/Almaty
RUN groupadd --gid 10001 ulytau && useradd --uid 10001 --gid ulytau --no-create-home --shell /usr/sbin/nologin ulytau
WORKDIR /app/api
COPY api/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY api/ ./
COPY --from=web /src/web/dist /app/web/dist
# Каталог данных — том; кадры и БД в образ не попадают
RUN mkdir -p /data && chown ulytau:ulytau /data && chmod 0700 /data
COPY --chmod=0555 deploy/runtime-secrets.sh /usr/local/bin/runtime-secrets
ENTRYPOINT ["/usr/local/bin/runtime-secrets"]
USER ulytau
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz',timeout=2).status==200 else 1)"
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
