#!/bin/bash
cd "$(dirname "$0")"
source .venv/bin/activate
exec uvicorn app.main:app --host "${HOST:-127.0.0.1}" --port "${PORT:-8000}" --reload
