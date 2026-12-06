#!/bin/bash
# Подключиться к SSE-потоку проекта и печатать события в консоль.
# Использование: ./scripts/sse-watch.sh <project_id>
set -euo pipefail

PROJECT_ID="${1:?Укажи id проекта: ./scripts/sse-watch.sh ccf86411a73b}"
BASE_URL="${BASE_URL:-http://localhost:8000}"

echo "События проекта $PROJECT_ID ($BASE_URL) — Ctrl+C для выхода"
curl -N -s "$BASE_URL/api/projects/$PROJECT_ID/events" | while read -r line; do
  if [[ "$line" == data:* ]]; then
    echo "$line" | sed 's/^data: //' | python3 -m json.tool
    echo "---"
  fi
done
