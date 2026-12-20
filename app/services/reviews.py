# Сервис рецензирования: вызов ИИ, контроль качества, сохранение рецензий
# и журналирование операций в audit_runs.
# Техническая ошибка GenAPI не маскируется под успешную рецензию.

import json
import time
from dataclasses import dataclass

from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.ai.client import GenAPIError, GenAPIClient
from app.models import AuditRun, Document, Review
from app.quality.checks import (
    REASON_AI_API_ERROR,
    REASON_INVALID_JSON,
    QualityOutcome,
    run_quality_checks,
)
from app.schemas.review import AIReviewResult


class InvalidAIJSONError(Exception):
    """Ответ модели не удалось разобрать или проверить по схеме."""


def call_genapi(text: str) -> str:
    """Точка вызова GenAPI (отдельная функция для подмены в тестах)."""
    return GenAPIClient().generate_review(text)


# ---------------------------------------------------------------------------
# Разбор и валидация ответа модели
# ---------------------------------------------------------------------------


def _strip_code_fences(content: str) -> str:
    """Убирает обрамление ```json ... ``` при наличии."""
    text = content.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].lstrip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


def parse_ai_review(content: str) -> AIReviewResult:
    """Разбирает JSON ответа модели и валидирует его строгой Pydantic-схемой."""
    try:
        payload = json.loads(_strip_code_fences(content))
    except (json.JSONDecodeError, ValueError) as exc:
        raise InvalidAIJSONError(f"Ответ модели не является корректным JSON: {exc}")

    if not isinstance(payload, dict):
        raise InvalidAIJSONError("Ответ модели не является JSON-объектом")

    try:
        return AIReviewResult.model_validate(payload)
    except ValidationError as exc:
        raise InvalidAIJSONError(f"Ответ модели не соответствует схеме ИИ: {exc}")


# ---------------------------------------------------------------------------
# Безопасные результаты при технических ошибках
# ---------------------------------------------------------------------------

SAFE_QUESTIONS = {
    REASON_AI_API_ERROR: [
        "Повторите анализ позже или проверьте документ вручную.",
        "Уточните, какие разделы технического задания требуют первоочередной ручной проверки.",
        "Подтвердите, какие требования считаются обязательными для исполнения.",
    ],
    REASON_INVALID_JSON: [
        "Повторите анализ документа: ответ модели не удалось разобрать автоматически.",
        "Уточните, какие разделы технического задания требуют первоочередной ручной проверки.",
        "Подтвердите, какие требования считаются обязательными для исполнения.",
    ],
}

SAFE_SUMMARIES = {
    REASON_AI_API_ERROR: "Анализ не выполнен из-за технической ошибки. Требуется ручная проверка.",
    REASON_INVALID_JSON: "Ответ модели не удалось разобрать как корректный JSON. Требуется ручная проверка.",
}


def build_safe_result(reason_code: str) -> AIReviewResult:
    """Формирует безопасный результат, соответствующий схеме ИИ."""
    return AIReviewResult(
        summary=SAFE_SUMMARIES[reason_code],
        risks=[],
        missing_requirements=[],
        questions_to_client=list(SAFE_QUESTIONS[reason_code]),
        acceptance_criteria=[],
        confidence="low",
        needs_review=True,
    )


# ---------------------------------------------------------------------------
# Сохранение рецензии и запись аудита
# ---------------------------------------------------------------------------


def _save_review(
    db: Session,
    document_id: int,
    result: AIReviewResult,
    reason_codes: list[str],
    status: str,
    error: str | None,
) -> Review:
    """Сохраняет рецензию: review_json — строго схема ИИ, служебные поля отдельно."""
    review = Review(
        document_id=document_id,
        review_json=result.model_dump_json(),
        needs_review=result.needs_review,
        reason_codes=json.dumps(reason_codes, ensure_ascii=False),
        status=status,
        error=error,
    )
    db.add(review)
    db.flush()
    return review


def _save_audit(
    db: Session,
    *,
    action: str,
    input_data: dict,
    output_data: dict,
    status: str,
    error: str | None,
    duration_ms: int,
) -> None:
    """Фиксирует операцию в audit_runs. Секреты и API-ключи не записываются."""
    db.add(
        AuditRun(
            action=action,
            input=json.dumps(input_data, ensure_ascii=False),
            output=json.dumps(output_data, ensure_ascii=False),
            status=status,
            error=error,
            duration_ms=duration_ms,
        )
    )


def analyze_text(text: str) -> AnalysisOutcome:
    """Общий пайплайн анализа текста: вызов ИИ, разбор, контроль качества.

    Используется и для рецензирования документа, и для отладочной операции
    POST /ai/review. Не сохраняет данные — только возвращает результат.
    """
    try:
        raw_content = call_genapi(text)
    except GenAPIError:
        # Техническая ошибка ИИ не маскируется под успешную рецензию
        return AnalysisOutcome(
            result=build_safe_result(REASON_AI_API_ERROR),
            reason_codes=[REASON_AI_API_ERROR],
            status="error",
            error=REASON_AI_API_ERROR,
        )

    try:
        parsed = parse_ai_review(raw_content)
    except InvalidAIJSONError:
        # Невалидный JSON или несоответствие схеме
        return AnalysisOutcome(
            result=build_safe_result(REASON_INVALID_JSON),
            reason_codes=[REASON_INVALID_JSON],
            status="error",
            error=REASON_INVALID_JSON,
        )

    # Контроль качества: правила применяются к ответу модели и к тексту
    outcome: QualityOutcome = run_quality_checks(parsed, text)
    return AnalysisOutcome(
        result=outcome.result,
        reason_codes=outcome.reason_codes,
        status=outcome.status,
        error=None,
    )


@dataclass(frozen=True)
class AnalysisOutcome:
    """Итог анализа текста до сохранения."""

    result: AIReviewResult
    reason_codes: list[str]
    status: str  # completed | needs_review | error
    error: str | None


# ---------------------------------------------------------------------------
# Основной сценарий
# ---------------------------------------------------------------------------


def review_document(db: Session, document_id: int) -> Review | None:
    """Анализирует документ и сохраняет рецензию.

    Возвращает None, если документ не найден.
    """
    document = db.get(Document, document_id)
    if document is None:
        return None

    started = time.perf_counter()
    audit_input = {"document_id": document.id, "text_length": len(document.text)}

    try:
        outcome = analyze_text(document.text)
        review = _save_review(
            db, document.id, outcome.result, outcome.reason_codes, outcome.status, outcome.error
        )
        audit_status = {"completed": "success", "needs_review": "needs_review", "error": "error"}[
            outcome.status
        ]
        _save_audit(
            db,
            action="review_document",
            input_data=audit_input,
            output_data={
                "review_id": review.id,
                "status": outcome.status,
                "needs_review": review.needs_review,
                "reason_codes": outcome.reason_codes,
            },
            status=audit_status,
            error=outcome.error,
            duration_ms=_elapsed_ms(started),
        )
        db.commit()
        db.refresh(review)
        return review

    except Exception:
        db.rollback()
        raise


def _elapsed_ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)
