# Роутер рецензий.
# Реализовано (docs/API_SPEC.md):
#   GET /reviews               — список рецензий (needs_review, document_id, limit, offset);
#   GET /reviews/{id}          — отдельная рецензия;
#   GET /reviews/{id}/export   — экспорт рецензии (format=json|csv) с записью в аудит.

import time
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Review
from app.schemas.review import ReviewListItem, ReviewResponse, review_to_list_item, review_to_response
from app.services import export as export_service
from app.services.reviews import _elapsed_ms, _save_audit

router = APIRouter(prefix="/reviews", tags=["reviews"])


@router.get("", response_model=list[ReviewListItem])
def list_reviews(
    needs_review: bool | None = Query(default=None),
    document_id: int | None = Query(default=None, ge=1),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> list[ReviewListItem]:
    """Возвращает список рецензий с фильтрами и пагинацией."""
    query = db.query(Review)
    if needs_review is not None:
        query = query.filter(Review.needs_review == needs_review)
    if document_id is not None:
        query = query.filter(Review.document_id == document_id)
    reviews = query.order_by(Review.id.desc()).offset(offset).limit(limit).all()
    return [review_to_list_item(review) for review in reviews]


@router.get("/{review_id}", response_model=ReviewResponse)
def get_review(review_id: int, db: Session = Depends(get_db)) -> ReviewResponse:
    """Возвращает отдельную рецензию; 404, если не найдена."""
    review = db.get(Review, review_id)
    if review is None:
        raise HTTPException(status_code=404, detail="Рецензия не найдена")
    return review_to_response(review)


@router.get("/{review_id}/export")
def export_review(
    review_id: int,
    format: Literal["json", "csv"] = Query(default="json"),
    db: Session = Depends(get_db),
) -> Response:
    """Экспортирует рецензию в JSON или CSV и фиксирует экспорт в audit_runs.

    404 — рецензия не найдена, 422 — неподдерживаемый формат.
    """
    started = time.perf_counter()
    review = export_service.get_review_for_export(db, review_id)
    if review is None:
        _save_audit(
            db,
            action="export_review",
            input_data={"review_id": review_id, "format": format},
            output_data={"status": "error"},
            status="error",
            error="NOT_FOUND",
            duration_ms=_elapsed_ms(started),
        )
        db.commit()
        raise HTTPException(status_code=404, detail="Рецензия не найдена")

    if format == "json":
        content = export_service.export_review_json(review)
        media_type = "application/json; charset=utf-8"
        filename = f"review_{review.id}.json"
    else:
        content = export_service.export_review_csv(review)
        # BOM (utf-8-sig) обеспечивает корректное отображение русских символов в Excel
        content = "\ufeff" + content
        media_type = "text/csv; charset=utf-8"
        filename = f"review_{review.id}.csv"

    _save_audit(
        db,
        action="export_review",
        input_data={"review_id": review.id, "format": format},
        output_data={
            "review_id": review.id,
            "format": format,
            "filename": filename,
            "size_bytes": len(content.encode("utf-8")),
        },
        status="success",
        error=None,
        duration_ms=_elapsed_ms(started),
    )
    db.commit()

    return Response(
        content=content.encode("utf-8"),
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
