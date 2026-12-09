#!/bin/sh
set -eu

if [ -z "${DATABASE_URL:-}" ]; then
  echo "FATAL: DATABASE_URL is required"
  exit 1
fi

echo "Waiting for database..."
python - <<'PY'
import asyncio
from src.database import check_database_connection, engine

async def wait():
    for attempt in range(1, 31):
        try:
            await check_database_connection()
            print("Database is ready.")
            return
        except Exception:
            if attempt == 30:
                raise
            await asyncio.sleep(2)

async def main():
    try:
        await wait()
    finally:
        await engine.dispose()

asyncio.run(main())
PY

echo "Applying database migrations..."
alembic upgrade head

echo "Running admin seed..."
python -m scripts.seed_admin

if [ "$#" -gt 0 ]; then
  case "$1" in
    uvicorn)
      echo "Starting FastAPI..."
      ;;
  esac
  exec "$@"
fi
