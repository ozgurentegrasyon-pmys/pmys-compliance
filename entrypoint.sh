#!/bin/sh
set -eu

cd "$(dirname "$0")"
python manage.py migrate --noinput
python manage.py collectstatic --noinput
exec "$@"
