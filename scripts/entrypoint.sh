#!/bin/sh
# Apply database migrations, then start the API. Stops if migrations fail.
set -e
alembic upgrade head
python scripts/seed_demo.py
exec uvicorn app.main:app --host 0.0.0.0 --port 8000
