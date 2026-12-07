#!/bin/bash
# Тесты МангаТранслейт: быстрые автотесты + проверка конфигурации.

set -e
cd "$(dirname "$0")"
source .venv/bin/activate

echo "=== Линтер и типы ==="
ruff check .
mypy app

echo ""
echo "=== Автотесты ==="
python -m pytest -q

echo ""
echo "=== Конфигурация ==="
python3 -c "
from app.config import settings
has_key = 'установлен' if settings.llm_api_key else 'НЕ УСТАНОВЛЕН'
print(f'llm_api: {settings.llm_api}')
print(f'llm_api_key: {has_key}')
print(f'llm_model: {settings.llm_model}')
print(f'detector_threshold: {settings.detector_threshold}')
print(f'data_dir: {settings.data_dir}')
print(f'models_dir: {settings.models_dir}')
if not settings.llm_api_key:
    print('\nДобавь LLM_API_KEY в backend/.env для перевода')
else:
    print('\nКонфигурация готова')
"

echo ""
echo "=== Тесты завершены ==="
echo "Для запуска сервера:"
echo "  cd backend && ./run.sh"
echo "Затем открой http://localhost:8000"
