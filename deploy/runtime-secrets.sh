#!/bin/sh
set -eu
# Compose mounts only the secrets granted to this service. Keep their contents
# out of image layers, command-line arguments and Compose configuration output.
if [ -f /run/secrets/worker_token ]; then
    UV_WORKER_TOKEN=$(cat /run/secrets/worker_token)
    : "${UV_WORKER_TOKEN:?empty worker_token secret}"
    export UV_WORKER_TOKEN
fi
if [ -f /run/secrets/rtsp_url ]; then
    ULYTAU_RTSP_URL=$(cat /run/secrets/rtsp_url)
    : "${ULYTAU_RTSP_URL:?empty rtsp_url secret}"
    export ULYTAU_RTSP_URL
fi
exec "$@"
