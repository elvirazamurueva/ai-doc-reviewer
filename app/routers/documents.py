# Роутер документов.
# Реализовано (docs/API_SPEC.md):
#   POST /documents             — создание и сохранение документа (201);
#   GET  /documents             — список документов (limit, offset);
#   GET  /documents/{id}        — документ с полным исходным текстом (200/404);
#   POST /documents/{id}/review — запуск ИИ-анализа и сохранение рецензии (201/404).

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.documents import DocumentCreate, DocumentFull, DocumentListItem
from app.schemas.review import ReviewResponse, review_to_response
from app.services import documents as documents_service
from app.services import reviews as reviews_service

router = APIRouter(prefix="/documents", tags=["documents"])


@router.post("", response_model=DocumentFull, status_code=201)
def create_document(payload: DocumentCreate, db: Session = Depends(get_db)) -> DocumentFull:
    """Создаёт документ и фиксирует операцию в audit_runs."""
    document = documents_service.create_document(db, title=payload.title, text=payload.text)
    return DocumentFull.model_validate(document)


@router.get("", response_model=list[DocumentListItem])
def list_documents(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> list[DocumentListItem]:
    """Возвращает список документов с пагинацией (без полного текста)."""
    documents = documents_service.list_documents(db, limit=limit, offset=offset)
    return [DocumentListItem.model_validate(doc) for doc in documents]


@router.get("/{document_id}", response_model=DocumentFull)
def get_document(document_id: int, db: Session = Depends(get_db)) -> DocumentFull:
    """Возвращает документ с полным исходным текстом; 404, если не найден."""
    document = documents_service.get_document(db, document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Документ не найден")
    return DocumentFull.model_validate(document)


@router.post("/{document_id}/review", response_model=ReviewResponse, status_code=201)
def review_document(document_id: int, db: Session = Depends(get_db)) -> ReviewResponse:
    """Запускает ИИ-анализ документа и сохраняет рецензию.

    При технической ошибке ИИ возвращается безопасная рецензия
    (status=error, needs_review=true, reason_codes=[AI_API_ERROR]).
    """
    review = reviews_service.review_document(db, document_id)
    if review is None:
        raise HTTPException(status_code=404, detail="Документ не найден")
    return review_to_response(review)

