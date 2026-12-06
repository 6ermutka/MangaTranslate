# MangaTranslate

**Локальный сервис перевода манги: детекция баблов → распознавание → перевод → вписывание текста.**  
Импортируй тайтл по ссылке MangaDex, переведи главу целиком, читай её прямо в браузере или скачивай в PDF.

![Python](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.165-009688?logo=fastapi&logoColor=white)
![ONNX Runtime](https://img.shields.io/badge/ONNX%20Runtime-RT--DETR-005CED)
![License](https://img.shields.io/badge/license-MIT-green)

<table>
  <tr>
    <th width="50%">До</th>
    <th width="50%">После</th>
  </tr>
  <tr>
    <td><img src="docs/assets/before.jpg" alt="Оригинальная страница манги на английском"></td>
    <td><img src="docs/assets/after.png" alt="Та же страница с русским переводом"></td>
  </tr>
</table>

---

## Содержание

- [Что умеет](#что-умеет)
- [Как это работает](#как-это-работает)
- [Быстрый старт](#быстрый-старт)
- [Как пользоваться](#как-пользоваться)
- [Настройки](#настройки)
- [Структура репозитория](#структура-репозитория)
- [API](#api)
- [Тесты](#тесты)
- [Ограничения](#ограничения)
- [Лицензия и шрифты](#лицензия-и-шрифты)

---

## Что умеет

| | |
|---|---|
| **Лаборатория** | Загружаешь страницы — видишь все 5 стадий обработки в реальном времени (SSE), правишь перевод и спикера вручную, смотришь результат до/после. |
| **Тайтлы** | Библиотека тайтлов с обложками и главами. Импорт по ссылке MangaDex подтягивает название, автора, описание и обложку. |
| **Перевод глав** | Страницы одной главы переводятся параллельно, прогресс идёт в консоль сервера и в интерфейс; перевод можно остановить и удалить. |
| **Читалка** | Просмотр готовой главы в браузере с зумом 100–600 %, панорамированием и навигацией с клавиатуры. |
| **PDF** | Готовая глава собирается в PDF по кнопке. Файл живёт во временной папке 5 минут и удаляется сам. |
| **Экономия диска** | Для глав не хранятся картинки: только JSON с регионами и sha256 исходной страницы. Страница перескачивается и рендерится на лету. |

## Как это работает

В проекте два режима обработки, и они намеренно разные.

### Лаборатория — постадийный пайплайн

Каждая стадия видна в интерфейсе и сохраняется на диск; страницу можно править между шагами.

```mermaid
flowchart LR
    A[Страница] --> B[Детекция<br/>RT-DETR v2 ONNX]
    B --> C[Распознавание<br/>vision-LLM: текст, спикер, пол]
    C --> D[Очистка<br/>OpenCV закрашивает баблы]
    D --> E[Перевод<br/>LLM по тексту]
    E --> F[Вписывание<br/>Pillow: шрифт, переносы, цвет]
    F --> G[Готовая страница]
```

1. **Детекция** — `ogkalu/comic-text-and-bubble-detector` (RT-DETR v2) находит баблы, текст в баблах и свободный текст.
2. **Распознавание** — vision-вызов читает реплики и попутно определяет спикера, пол и тип (речь, мысль, звук, надпись).
3. **Очистка** — OpenCV закрашивает исходный текст внутри бабла.
4. **Перевод** — текстовый вызов без повторной отправки картинки.
5. **Вписывание** — Pillow подбирает размер шрифта, переносы и цвет (светлый текст на тёмных баблах).

### Тайтлы — одна страница, один вызов LLM

В режиме глав важна скорость, поэтому распознавание и перевод объединены в один запрос: модель возвращает и исходный текст, и перевод, и спикера. Детекция при этом остаётся локальной.

```mermaid
sequenceDiagram
    participant U as Браузер
    participant S as FastAPI
    participant M as MangaDex
    participant D as Детектор
    participant L as LLM

    U->>S: POST /md-chapters/{id}/translate
    S->>M: feed + /at-home/server
    loop по 3 страницы параллельно
        S->>M: скачать страницу
        S->>D: найти баблы и текст
        S->>L: один vision-запрос: OCR + перевод
        S->>S: сохранить регионы в JSON
    end
    U->>S: GET progress (поллинг)
    U->>S: GET pages/{i}/translated — рендер на лету
    U->>S: POST pdf — сборка во временный файл на 5 минут
```

### Устройство

```mermaid
flowchart TB
    subgraph Browser["Браузер"]
        SPA["SPA без сборки<br/>index.html · app.js · style.css"]
    end

    subgraph Server["FastAPI (локально)"]
        API["REST + SSE"]
        JOBS["Фоновые задачи<br/>главы · PDF"]
        RENDER["Рендер страниц<br/>очистка + вписывание"]
    end

    DET["Детектор RT-DETR<br/>ONNX Runtime"]
    LLM["LLM<br/>OpenAI-совместимый API"]
    MD["MangaDex API"]
    DISK[("data/<br/>projects · titles")]

    SPA --> API
    API --> JOBS
    API --> RENDER
    JOBS --> DET
    JOBS --> LLM
    JOBS --> MD
    RENDER --> DET
    API --> DISK
    JOBS --> DISK
```

## Быстрый старт

**Требования:** Python 3.11+, macOS / Linux (Windows — через WSL) и ключ OpenAI-совместимого провайдера (по умолчанию [codex.sale](https://codex.sale)).

```bash
git clone https://github.com/6ermutka/MangaTranslate.git
cd MangaTranslate/backend

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env      # и впиши CODEX_API_KEY
./run.sh
```

Открой **http://localhost:8000**.

При первом запуске детектор (~160 МБ) скачается с Hugging Face в `backend/models/`. Дальше приложение работает без интернета, кроме вызовов LLM и MangaDex.

### `.env`

```ini
CODEX_API_KEY=sk-...
CODEX_BASE_URL=https://codex.sale/v1
CODEX_MODEL=gpt-6.1-sol
```

Любую настройку можно задать переменной окружения — имя поля в верхнем регистре
(`CODEX_CONCURRENCY=6`), `.env` при этом не обязателен.

## Как пользоваться

### Лаборатория

1. Перетащи страницы манги в первый слот (PNG / JPG / WEBP).
2. Нажми **Обработать** — стадии заполняются по мере готовности.
3. Кликни по баблу, чтобы поправить перевод или спикера.
4. Сравнивай вкладки «Оригинал / Детекция / Очистка / Перевод».

### Тайтлы и MangaDex

1. **Импорт** → вставь ссылку вида `https://mangadex.org/title/<uuid>`.
2. В карточке тайтла появится список глав MangaDex для языка `MANGADEX_LANG` (по умолчанию `en`).
3. **Перевести** — глава обрабатывается в фоне; прогресс `N/M` обновляется сам.
4. **Читать** — читалка с зумом (`+` / `−` / `0`, колесо с Ctrl).
5. **Скачать PDF** — доступно, когда переведены все страницы.

Если у тайтла на MangaDex есть только внешние главы (например, Manga Plus),
они показываются с плашкой «внешняя ссылка» и кнопкой **Открыть**: перевести их
нельзя, потому что страницы живут не на MangaDex.

### Свой тайтл без MangaDex

Можно создать тайтл вручную, обработать страницы в лаборатории и привязать
готовый проект как главу — она откроется в читалке и соберётся в PDF.

## Настройки

Все параметры — поля `app/config.py`; переопределяются переменными окружения
или `backend/.env`.

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `CODEX_API_KEY` | — | Ключ LLM-провайдера (обязателен для перевода) |
| `CODEX_BASE_URL` | `https://codex.sale/v1` | Base URL OpenAI-совместимого API |
| `CODEX_MODEL` | `gpt-6.1-sol` | Модель |
| `CODEX_TIMEOUT` | `180` | Таймаут одного запроса, с |
| `CODEX_RETRIES` | `3` | Повторы при 429/5xx |
| `CODEX_CONCURRENCY` | `4` | Максимум одновременных LLM-запросов на процесс |
| `CHAPTER_WORKERS` | `3` | Сколько страниц главы обрабатывать параллельно |
| `DETECTOR_THRESHOLD` | `0.4` | Порог уверенности детектора |
| `DETECTOR_REVISION` | — | Пин коммита модели на Hugging Face |
| `DETECTOR_USE_COREML` | `false` | CoreML на Apple Silicon (по умолчанию CPU) |
| `LLM_IMAGE_SIDE` | `1600` | Максимальная сторона картинки для LLM |
| `LLM_IMAGE_QUALITY` | `80` | JPEG-качество картинки для LLM |
| `LLM_TRANSLATE_WITH_IMAGE` | `false` | Отправлять картинку и в перевод (лаборатория) |
| `FONT_PATH` | — | Свой TTF для вписывания; пусто — автоподбор |
| `MANGADEX_LANG` | `en` | Язык глав MangaDex |
| `MANGADEX_USER_AGENT` | `MangaTranslate/1.0 (local tool)` | User-Agent для API |
| `DATA_DIR` | `backend/data` | Проекты и тайтлы |
| `MODELS_DIR` | `backend/models` | Скачанный детектор |

## Структура репозитория

```
MangaTranslate/
├── backend/
│   ├── app/
│   │   ├── main.py        # FastAPI: роуты, SSE, раздача SPA
│   │   ├── config.py      # настройки (.env → Settings)
│   │   ├── models.py      # Project / Page / Region / Title / Chapter
│   │   ├── pipeline.py    # постадийный пайплайн лаборатории
│   │   ├── chapters.py    # главы: перевод, рендер, PDF
│   │   ├── library.py     # тайтлы на диске (атомарные записи)
│   │   ├── mangadex.py    # клиент MangaDex
│   │   ├── detector.py    # RT-DETR ONNX
│   │   ├── translator.py  # промпты, схемы JSON, LLM-вызовы
│   │   ├── llm.py         # клиент LLM, ретраи, семафор параллельности
│   │   ├── cleaner.py     # закрашивание текста
│   │   ├── typesetter.py  # вписывание перевода (Pillow)
│   │   └── store.py       # проекты на диске, шина SSE-событий
│   ├── frontend/dist/     # SPA: index.html, app.js, style.css, tokens.css
│   ├── assets/fonts/      # Bangers, Anime Ace (см. README рядом)
│   ├── tests/test_core.py # офлайновые тесты
│   ├── requirements.txt   # рантайм-зависимости
│   ├── requirements-dev.txt
│   ├── run.sh             # uvicorn --reload на :8000
│   ├── test.sh            # тесты + проверка конфигурации
│   └── .env.example
├── docs/
│   ├── ARCHITECTURE.md    # подробности внутреннего устройства
│   ├── API.md             # все эндпоинты с примерами
│   └── assets/            # before.jpg, after.png
├── scripts/sse-watch.sh   # просмотр SSE-событий проекта в консоли
└── .github/workflows/     # CI: pytest на push/PR
```

Данные не версионируются: `backend/data/` и `backend/models/*.onnx` в `.gitignore`.

## API

Полный список с примерами — в [docs/API.md](docs/API.md). Кратко:

| Метод | Путь | Назначение |
|---|---|---|
| `GET` | `/api/health` | Статус и модель LLM |
| `POST` | `/api/projects` | Загрузить страницы (multipart) |
| `POST` | `/api/projects/{id}/run` | Запустить пайплайн |
| `POST` | `/api/projects/{id}/stop` | Остановить пайплайн |
| `GET` | `/api/projects/{id}/events` | SSE-события страниц |
| `GET` | `/api/projects/{id}/pages/{i}/{variant}` | `original`, `detected`, `annotated`, `clean`, `translated` |
| `PATCH` | `/api/projects/{id}/pages/{i}/regions/{rid}` | Правка перевода/спикера |
| `POST` | `/api/titles/import` | Импорт тайтла с MangaDex |
| `GET` | `/api/titles/{tid}/md-chapters` | Главы MangaDex + локальный прогресс |
| `POST` | `/api/titles/{tid}/md-chapters/{mcid}/translate` | Перевести главу |
| `POST` | `/api/titles/{tid}/chapters/{cid}/stop` | Остановить перевод |
| `GET` | `/api/titles/{tid}/chapters/{cid}/pages/{i}/{variant}` | Страница главы (рендер на лету) |
| `POST` | `/api/titles/{tid}/chapters/{cid}/pdf` | Собрать PDF |
| `DELETE` | `/api/titles/{tid}` | Удалить тайтл со всеми главами |

## Тесты

```bash
cd backend
pip install -r requirements-dev.txt
./test.sh
```

61 тест, все офлайновые: не нужны ни модель детектора, ни ключ LLM, ни сеть.
Покрыты пайплайн, параллельный перевод глав, гонки записи, рендер, PDF,
обработка 429, типы и раскладка текста.

CI (GitHub Actions) прогоняет те же тесты на Python 3.11 и 3.12.

## Ограничения

- Перевод и распознавание — LLM; качество зависит от модели и промптов.
- MangaDex отдаёт только те главы, что на нём хостятся; внешние (Manga Plus) доступны лишь ссылкой.
- Хеш исходной страницы проверяется при чтении: если MangaDex отдал другую картинку, страница вернёт `409` — главу нужно перевести заново.
- Приложение не авторизует запросы и слушает `0.0.0.0` — для локальной сети, не для публичного хостинга.

## Лицензия и шрифты

Код — [MIT](LICENSE). Шрифты в `backend/assets/fonts/` — сторонние, со своими
лицензиями; подробности в [backend/assets/fonts/README.md](backend/assets/fonts/README.md).
