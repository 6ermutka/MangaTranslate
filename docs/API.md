# API

Базовый URL: `http://localhost:8000`. Все ответы — JSON, если не сказано иное.
Ошибки — `{"detail": "..."}` с кодом `4xx/5xx`.

## Здоровье

### `GET /api/health`

```json
{"ok": true, "llm_configured": true, "model": "gpt-6.1-sol"}
```

## Проекты (лаборатория)

### `GET /api/projects`

Список проектов: `id`, `title`, `created_at`, `pages`, `translated`,
`running`, `cover`.

### `POST /api/projects`

`multipart/form-data`: `files[]` (PNG/JPG/WEBP, можно несколько),
`title`, `source_lang` (`en`), `target_lang` (`ru`).

Возвращает `Project`. Файлы сортируются натурально (`2` раньше `10`).

```bash
curl -F files=@01.png -F files=@02.png -F title="Глава 1" \
  http://localhost:8000/api/projects
```

### `GET /api/projects/{pid}` · `DELETE /api/projects/{pid}`

Чтение и удаление проекта. Удаление сначала останавливает пайплайн.

### `PATCH /api/projects/{pid}`

```json
{"title": "...", "characters": [{"name": "Кагуя", "gender": "female", "notes": ""}], "glossary": {"先輩": "сэмпай"}}
```

### `POST /api/projects/{pid}/run`

```json
{"pages": [0, 1], "force": false}
```

`pages: null` — все страницы. `409`, если перевод уже идёт.

### `POST /api/projects/{pid}/stop`

Останавливает текущий прогон.

### `GET /api/projects/{pid}/events` — SSE

Поток `text/event-stream`. События:

| Тип | Поле | Когда |
|---|---|---|
| `project` | `project` | проект создан/изменён |
| `page` | `page` | страница сменила стадию |
| `log` | `level`, `text`, `ts` | строка лога обработки |
| `error` | `message` | ошибка уровня проекта |

Каждые 15 секунд тишины приходит комментарий `: ping`.

```bash
./scripts/sse-watch.sh <project_id>
```

### `GET /api/projects/{pid}/pages/{index}/{variant}`

`variant`: `original`, `detected`, `annotated`, `clean`, `translated`.
`detected/annotated` — JPEG с рамками; остальные — файлы с диска с фолбэком
на более раннюю стадию.

### `PATCH /api/projects/{pid}/pages/{index}/regions/{rid}`

```json
{"translation": "...", "source": "...", "speaker": "Кагуя", "gender": "female", "kind": "speech"}
```

## Тайтлы

### `GET /api/titles`

`id`, `name`, `author`, `description`, `chapters`, `cover`, `created_at`.

### `POST /api/titles`

`multipart/form-data`: `name`, `author`, `description`, `cover` (файл).

### `GET /api/titles/{tid}` · `PATCH /api/titles/{tid}` · `DELETE /api/titles/{tid}`

`PATCH` принимает `name`, `author`, `description`. `DELETE` удаляет тайтл со
всеми главами.

### `GET /api/titles/{tid}/cover`

Обложка или `404`.

### `POST /api/titles/{tid}/chapters`

```json
{"name": "Глава 1", "project_id": "ccf86411a73b"}
```

Привязывает готовый проект лаборатории как главу.

### `DELETE /api/titles/{tid}/chapters/{cid}`

Останавливает перевод (если идёт) и удаляет главу.

## MangaDex

### `POST /api/titles/import`

```json
{"url": "https://mangadex.org/title/9a1b2c3d-..."}
```

Принимает ссылку на тайтл, главу или голый UUID. Подтягивает название, автора,
описание (Markdown чистится), обложку. `400` — ссылка не распознана.

### `GET /api/titles/{tid}/md-chapters`

Главы с MangaDex + локальный прогресс:

```json
[
  {
    "id": "…", "number": "1", "title": "", "language": "en",
    "pages": 18, "volume": "1", "publish_at": "2024-…",
    "external": false, "external_url": "",
    "local_id": "a1b2c3d4", "status": "translated",
    "translated_pages": 18, "total_pages": 18, "error": null
  }
]
```

Если на выбранном языке хостящихся глав нет, возвращаются внешние
(`external: true` — у них есть только `external_url`) или главы другого языка.

### `POST /api/titles/{tid}/md-chapters/{mcid}/translate`

```json
{"name": "Глава 1", "number": "1", "language": "en", "force": false}
```

Запускает фоновый перевод, возвращает `{"ok": true, "chapter_id": "..."}`.
`409`, если глава уже переводится. `force` переводит страницы заново.

### `POST /api/titles/{tid}/chapters/{cid}/stop`

Останавливает перевод главы.

### `GET /api/titles/{tid}/chapters/{cid}/progress`

```json
{"chapter_id": "…", "status": "translating", "done": 7, "total": 18, "error": null, "running": true}
```

### `GET /api/titles/{tid}/chapters/{cid}/pages/{index}/{variant}`

`variant`: `original`, `detected`, `annotated`, `clean`, `translated`.
Страница скачивается, сверяется по sha256 и рендерится на лету.
`409` — исходник на MangaDex изменился (`PageChanged`).

### PDF

| Метод | Путь | Ответ |
|---|---|---|
| `POST` | `/api/titles/{tid}/chapters/{cid}/pdf` | `{"job_id": "..."}`; `409`, если не все страницы переведены |
| `GET` | `/api/titles/{tid}/chapters/{cid}/pdf/{job_id}` | `{"status": "building\|ready\|error", "done", "total", "error", "filename"}` |
| `GET` | `/api/titles/{tid}/chapters/{cid}/pdf/{job_id}/file` | `application/pdf` |

Готовый файл удаляется через 5 минут.

```bash
JOB=$(curl -s -X POST localhost:8000/api/titles/$T/chapters/$C/pdf | jq -r .job_id)
curl -OJ localhost:8000/api/titles/$T/chapters/$C/pdf/$JOB/file
```

## Коды ошибок

| Код | Причина |
|---|---|
| `400` | Некорректный ввод или ссылка MangaDex |
| `404` | Нет тайтла / главы / проекта / страницы |
| `409` | Перевод уже идёт, глава не готова к PDF, страница изменилась |
| `502` | Ошибка MangaDex |
