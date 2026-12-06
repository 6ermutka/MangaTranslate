#!/bin/bash
# Тесты МангаТранслейт: быстрые автотесты + проверка конфигурации.

set -e
cd "$(dirname "$0")"
source .venv/bin/activate

echo "=== Автотесты ==="
python -m pytest -q

echo ""
echo "=== Конфигурация ==="
python3 -c "
from app.config import settings
has_key = 'установлен' if settings.codex_api_key else 'НЕ УСТАНОВЛЕН'
print(f'codex_api_key: {has_key}')
print(f'codex_model: {settings.codex_model}')
print(f'detector_threshold: {settings.detector_threshold}')
print(f'data_dir: {settings.data_dir}')
print(f'models_dir: {settings.models_dir}')
if not settings.codex_api_key:
    print('\nДобавь CODEX_API_KEY в backend/.env для перевода')
else:
    print('\nКонфигурация готова')
"

echo ""
echo "=== Тесты завершены ==="
echo "Для запуска сервера:"
echo "  cd backend && ./run.sh"
echo "Затем открой http://localhost:8000"
