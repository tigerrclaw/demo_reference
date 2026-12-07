#!/bin/sh
set -eu
mkdir -p /app/outbox
uvicorn app.main:app --host 127.0.0.1 --port 8000 &
exec nginx -g 'daemon off;'
