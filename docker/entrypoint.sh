#!/bin/sh
# Starts one Eshraka system (Test or Live, set by ESHRAKA_ENV).
set -e
python manage.py migrate --noinput
python manage.py setup_eshraka          # safe to run every start: only adds what is missing
python manage.py collectstatic --noinput -v0
exec gunicorn eshraka.wsgi:application --bind 0.0.0.0:8000 --workers 3 --timeout 60
