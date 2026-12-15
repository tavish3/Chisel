#!/usr/bin/env bash
set -euo pipefail

python - <<'PY'
import os
import sys
import time
import psycopg

conninfo = os.environ.get("CHECKPOINTER_DB_URL")
if not conninfo:
    sys.exit(0)

for attempt in range(30):
    try:
        with psycopg.connect(conninfo, connect_timeout=2):
            print("Postgres is ready.")
            sys.exit(0)
    except Exception as exc:
        print(f"Waiting for postgres ({attempt + 1}/30): {exc}")
        time.sleep(1)

print("Timed out waiting for postgres.", file=sys.stderr)
sys.exit(1)
PY

alembic upgrade head
python -m app.db.seed_demo
exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
