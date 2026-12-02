#!/bin/sh
set -eu

python upgrade_schema.py
exec gunicorn --bind "0.0.0.0:${PORT:-8000}" \
  --workers "${WEB_CONCURRENCY:-2}" \
  --access-logfile - --error-logfile - \
  run:app
