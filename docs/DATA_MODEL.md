# Модель данных (SQLite)

СУБД — SQLite. Доступ через SQLAlchemy. Файл БД: `data/app.db` (путь задаётся `DATABASE_URL`).
Все даты формируются в Python в UTC (`app.models.utcnow()`), однако колонки объявлены как `DateTime` без `timezone=True`: SQLite не хранит смещение, и API может возвращать `created_at` без тайм-зоны (naive, например `2026-01-15T10:00:00`).

## Связи

```
documents (1) ────< reviews (N)
   id ◀────────────── document_id  (ON DELETE CASCADE)
```

`audit_runs` — независимый журнал операций, связь с другими таблицами не обязательна (ссылки на документ/рецензию при необходимости указываются в `input`/`output`).

---

## 1. Таблица `documents`

| Поле | Тип | Ограничения | Описание |
|---|---|---|---|
| `id` | INTEGER | PRIMARY KEY, AUTOINCREMENT | Идентификатор документа |
| `title` | TEXT | NOT NULL, длина 1–200 | Заголовок |
| `text` | TEXT | NOT NULL, длина 1–30 000 | Исходный текст ТЗ |
| `created_at` | DATETIME | NOT NULL, значение по умолчанию задаётся в Python (`utcnow`) | Дата создания (UTC; без тайм-зоны, см. примечание в начале документа) |

**Индексы:** первичный ключ `id`.

---

## 2. Таблица `reviews`

| Поле | Тип | Ограничения | Описание |
|---|---|---|---|
| `id` | INTEGER | PRIMARY KEY, AUTOINCREMENT | Идентификатор рецензии |
| `document_id` | INTEGER | NOT NULL, FOREIGN KEY → `documents.id` ON DELETE CASCADE | Документ, к которому относится рецензия |
| `review_json` | TEXT (JSON) | NOT NULL | Результат ИИ строго по схеме `docs/AI_REVIEW_SCHEMA.json` (без служебных полей) |
| `needs_review` | BOOLEAN | NOT NULL, DEFAULT 0 | Признак необходимости ручной проверки |
| `reason_codes` | TEXT (JSON-массив) | NOT NULL, DEFAULT `[]` | Служебное поле: коды причин ручной проверки (`LOW_CONFIDENCE`, `TOO_VAGUE_INPUT`, `CONTRADICTORY_INPUT`, `INVALID_JSON`, `AI_API_ERROR`). Не входит в JSON ответа ИИ |
| `status` | TEXT | NOT NULL, DEFAULT `completed` | Служебное поле: статус обработки рецензии. Допустимые значения: `completed`, `needs_review`, `error` |
| `error` | TEXT | NULL | Код/описание технической ошибки (без секретов) |
| `created_at` | DATETIME | NOT NULL, значение по умолчанию задаётся в Python (`utcnow`) | Дата создания (UTC; без тайм-зоны, см. примечание в начале документа) |

**Индексы:**
- `ix_reviews_document_id` по `document_id`;
- `ix_reviews_needs_review` по `needs_review`;
- `ix_reviews_status` по `status`.

**Примечание:** `reason_codes` и `status` — служебная информация, которая хранится отдельно от `review_json` и **не входит** в JSON ответа ИИ (схема `docs/AI_REVIEW_SCHEMA.json`). `review_json` содержит строго поля схемы ИИ. Причины ручной проверки также дублируются в `audit_runs.output`, чтобы JSON ответа модели оставался строго по схеме.

---

## 3. Таблица `audit_runs`

| Поле | Тип | Ограничения | Описание |
|---|---|---|---|
| `id` | INTEGER | PRIMARY KEY, AUTOINCREMENT | Идентификатор записи аудита |
| `action` | TEXT | NOT NULL | Действие: `create_document`, `review_document`, `ai_review`, `export_review` |
| `input` | TEXT (JSON) | NULL | Входные данные операции (идентификаторы, метаданные; без секретов) |
| `output` | TEXT (JSON) | NULL | Результат/сводка, причины ручной проверки |
| `status` | TEXT | NOT NULL | `success` / `needs_review` / `error` |
| `error` | TEXT | NULL | Текст/код ошибки (без секретов) |
| `duration_ms` | INTEGER | NULL | Длительность операции, мс |
| `created_at` | DATETIME | NOT NULL, значение по умолчанию задаётся в Python (`utcnow`) | Дата записи (UTC; без тайм-зоны) |

**Индексы:**
- `ix_audit_runs_created_at` по `created_at`;
- `ix_audit_runs_action` по `action`;
- `ix_audit_runs_status` по `status`.

**Правила журналирования:**
- фиксируются все ключевые запуски, включая неудачные операции, ошибки API и ошибки обработки JSON;
- при ошибке ИИ API запись получает `status = 'error'`, `error = 'AI_API_ERROR'`;
- при ошибке JSON — `status = 'error'`, `error = 'INVALID_JSON'`;
- секреты и API-ключи в `input`, `output`, `error` **не** записываются.

**Действия (`action`) и статусы (`status`) в текущей реализации:**

| Действие | Когда пишется | `status` | `error` |
|---|---|---|---|
| `create_document` | Создание документа (`POST /documents`) | `success` | `null` |
| `review_document` | Запуск рецензии (`POST /documents/{id}/review`) | `success` / `needs_review` / `error` | `AI_API_ERROR` / `INVALID_JSON` при технической ошибке |
| `ai_review` | Отладочная ИИ-операция (`POST /ai/review`) | `success` / `needs_review` / `error` | `AI_API_ERROR` / `INVALID_JSON` при технической ошибке |
| `export_review` | Экспорт рецензии (`GET /reviews/{id}/export`) | `success` / `error` | `NOT_FOUND`, если рецензия не найдена |

Действие `list_documents` (чтение списка документов) в журнал не записывается. Отдельного раздела аудита в веб-интерфейсе нет — журнал хранится только в таблице `audit_runs` и просматривается через БД/SQL.

**Состав полей:**
- `input` — только идентификаторы и метаданные: для документа `{"document_id", "text_length"}`, для ИИ-операции `{"text_length"}`, для экспорта `{"review_id", "format"}`. Текст документа и API-ключ не записываются.
- `output` — сводка результата: `{"review_id", "status", "needs_review", "reason_codes"}` для рецензий, `{"review_id", "format", "filename", "size_bytes"}` для экспорта.

**Связь с `reviews`:** статус записи аудита соответствует статусу рецензии — `completed` → `success`, `needs_review` → `needs_review`, `error` → `error`. Коды причин ручной проверки хранятся в `reviews.reason_codes` (JSON-массив) и дублируются в `audit_runs.output`; в `review_json` они не попадают.

---

## Пример просмотра журнала аудита

```sql
SELECT id, action, status, error, duration_ms, created_at
FROM audit_runs
ORDER BY created_at DESC
LIMIT 50;
```
