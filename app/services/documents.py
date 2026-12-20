# Сервис документов: создание и чтение документов, запись операций в audit_runs.
# Аудит фиксирует только идентификаторы и метаданные — без секретов и API-ключей.

import json
import time

from sqlalchemy.orm import Session

from app.models import AuditRun, Document


def create_document(db: Session, title: str, text: str) -> Document:
    """Сохраняет документ и фиксирует операцию в журнале аудита.

    Исходный текст сохраняется без изменений (без обрезания и нормализации
    внутри — нормализация выполняется на уровне схемы входа).
    """
    started = time.perf_counter()
    document = Document(title=title, text=text)
    db.add(document)
    db.flush()  # получаем id без коммита

    duration_ms = int((time.perf_counter() - started) * 1000)
    db.add(
        AuditRun(
            action="create_document",
            input=json.dumps({"title": title, "text_length": len(text)}, ensure_ascii=False),
            output=json.dumps({"document_id": document.id}, ensure_ascii=False),
            status="success",
            duration_ms=duration_ms,
        )
    )
    db.commit()
    db.refresh(document)
    return document


def list_documents(db: Session, limit: int, offset: int) -> list[Document]:
    """Возвращает список документов с пагинацией, новые сначала."""
    return (
        db.query(Document)
        .order_by(Document.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )


def get_document(db: Session, document_id: int) -> Document | None:
    """Возвращает документ по идентификатору или None, если не найден."""
    return db.get(Document, document_id)
