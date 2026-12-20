# Роутер отладочной ИИ-операции.
# Реализовано (docs/API_SPEC.md):
#   POST /ai/review — отдельная ИИ-операция для тестирования и отладки.
# Результат возвращается с корректным статусом; каждый запуск фиксируется
# в audit_runs; API-ключи и секреты в аудит не записываются.

import time

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.review import AIReviewDebugResponse, AIReviewRequest
from app.services import reviews as reviews_service
from app.services.reviews import _elapsed_ms, _save_audit

router = APIRouter(prefix="/ai", tags=["ai"])


@router.post("/review", response_model=AIReviewDebugResponse, status_code=200)
def ai_review(
    payload: AIReviewRequest, db: Session = Depends(get_db)
) -> AIReviewDebugResponse | JSONResponse:
    """Анализирует текст через GenAPI без сохранения документа.

    Результат строго по JSON Schema ИИ плюс служебные метаданные
    (reason_codes, status, error). При ошибке ИИ или невалидном JSON
    возвращается безопасный результат и HTTP 502 (для отладки).
    """
    started = time.perf_counter()
    audit_input = {"text_length": len(payload.text)}

    outcome = reviews_service.analyze_text(payload.text)

    audit_status = {
        "completed": "success",
        "needs_review": "needs_review",
        "error": "error",
    }[outcome.status]
    _save_audit(
        db,
        action="ai_review",
        input_data=audit_input,
        output_data={
            "status": outcome.status,
            "needs_review": outcome.result.needs_review,
            "reason_codes": outcome.reason_codes,
        },
        status=audit_status,
        error=outcome.error,
        duration_ms=_elapsed_ms(started),
    )
    db.commit()

    if outcome.status == "error":
        # Для отладки ошибка ИИ возвращается явно: 502 с безопасным результатом в теле
        return JSONResponse(
            status_code=502,
            content={
                "detail": "Ошибка обращения к ИИ. Результат не получен.",
                "code": outcome.error or "AI_API_ERROR",
                "review_json": outcome.result.model_dump(),
                "needs_review": outcome.result.needs_review,
                "status": outcome.status,
                "reason_codes": outcome.reason_codes,
                "error": outcome.error,
            },
        )

    return AIReviewDebugResponse(
        review_json=outcome.result,
        needs_review=outcome.result.needs_review,
        status=outcome.status,
        reason_codes=outcome.reason_codes,
        error=outcome.error,
    )
