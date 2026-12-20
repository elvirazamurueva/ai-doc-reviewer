# Сервис экспорта рецензий в JSON и CSV.
# Экспорт включает исходное название документа и результат анализа.
# Секреты и API-ключи в экспорт не попадают.

import csv
import html
import io
import json
import re

from sqlalchemy.orm import Session

from app.models import Review

# Теги вида <b>, </p>, <script> — в экспорт не попадают.
_HTML_TAG_RE = re.compile(r"</?[a-zA-Z][^>]*>")


def get_review_for_export(db: Session, review_id: int) -> Review | None:
    """Возвращает рецензию для экспорта или None, если не найдена."""
    return db.get(Review, review_id)


def _clean_text(value: object) -> str:
    """Готовит произвольный текст для ячейки CSV.

    Декодирует HTML-сущности (включая повторно экранированные, например
    ``&amp;#x20;``), удаляет HTML-теги и нормализует переводы строк.
    Смысл и оформление длинных русскоязычных текстов сохраняются.
    """
    if value is None:
        return ""
    text = str(value)
    # html.unescape идемпотентен только для однократно экранированного текста:
    # "&amp;#x20;" после первого прохода даёт "&#x20;", поэтому повторяем.
    for _ in range(3):
        unescaped = html.unescape(text)
        if unescaped == text:
            break
        text = unescaped
    text = _HTML_TAG_RE.sub("", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return text.strip()


def _one_line(text: str) -> str:
    """Склеивает многострочный текст в одну строку, убирая лишние пробелы."""
    return " ".join(text.split())


def _format_list(items: object) -> str:
    """Превращает список в читаемый текст: «1. элемент; 2. элемент»."""
    parts: list[str] = []
    for item in items or []:
        text = _one_line(_clean_text(item))
        if text:
            parts.append(text)
    return "; ".join(f"{index}. {text}" for index, text in enumerate(parts, start=1))


def _format_risks(risks: object) -> str:
    """Риски в читаемом виде: «1. [high] описание; 2. [medium] описание»."""
    parts: list[str] = []
    for risk in risks or []:
        if not isinstance(risk, dict):
            continue
        description = _one_line(_clean_text(risk.get("description")))
        severity = _one_line(_clean_text(risk.get("severity")))
        if description:
            parts.append(f"[{severity}] {description}" if severity else description)
    return "; ".join(f"{index}. {text}" for index, text in enumerate(parts, start=1))


def export_review_json(review: Review) -> str:
    """Формирует JSON-экспорт рецензии с исходным названием документа."""
    payload = {
        "review_id": review.id,
        "document_id": review.document_id,
        "document_title": review.document.title if review.document else None,
        "needs_review": review.needs_review,
        "status": review.status,
        "error": review.error,
        "reason_codes": json.loads(review.reason_codes or "[]"),
        "created_at": review.created_at.isoformat() if review.created_at else None,
        "review_json": json.loads(review.review_json),
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


def export_review_csv(review: Review) -> str:
    """Формирует CSV-экспорт одной рецензии.

    Формат: разделитель «;», кодировка UTF-8 (BOM добавляется роутером),
    каждая рецензия занимает ровно одну строку данных. Все ячейки
    экранируются csv-модулем (кавычки, «;», запятые и переносы строк),
    поэтому открытие в Excel и csv.reader не сдвигает столбцы.
    """
    result = json.loads(review.review_json)
    document_title = _one_line(_clean_text(review.document.title))

    reason_codes = [
        _one_line(_clean_text(code)) for code in json.loads(review.reason_codes or "[]")
    ]

    header = [
        "review_id",
        "document_id",
        "document_title",
        "needs_review",
        "status",
        "error",
        "reason_codes",
        "created_at",
        "summary",
        "risks",
        "missing_requirements",
        "questions_to_client",
        "acceptance_criteria",
    ]
    row = [
        review.id,
        review.document_id,
        document_title,
        "да" if review.needs_review else "нет",
        _one_line(_clean_text(review.status)),
        _one_line(_clean_text(review.error)),
        "; ".join(reason_codes),
        review.created_at.isoformat() if review.created_at else "",
        _one_line(_clean_text(result.get("summary"))),
        _format_risks(result.get("risks")),
        _format_list(result.get("missing_requirements")),
        _format_list(result.get("questions_to_client")),
        _format_list(result.get("acceptance_criteria")),
    ]

    buffer = io.StringIO(newline="")
    writer = csv.writer(
        buffer,
        delimiter=";",
        quotechar='"',
        quoting=csv.QUOTE_ALL,
        lineterminator="\r\n",
    )
    writer.writerow(header)
    writer.writerow(row)
    return buffer.getvalue()
