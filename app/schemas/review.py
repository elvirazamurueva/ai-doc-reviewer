# Строгие Pydantic-схемы результата ИИ-рецензирования.
# Полностью соответствуют docs/AI_REVIEW_SCHEMA.json: ровно семь полей,
# дополнительные поля запрещены. Служебные поля reason_codes, status, error
# в JSON результата ИИ не входят и хранятся отдельно в БД.

import json
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.config import settings as app_settings

# Непустые строки в массивах
NonEmptyStr = Annotated[str, Field(min_length=1)]


class Risk(BaseModel):
    """Риск, выявленный в документе."""

    model_config = ConfigDict(extra="forbid", strict=True)

    severity: Literal["low", "medium", "high"]
    description: NonEmptyStr


class AIReviewResult(BaseModel):
    """Результат анализа ИИ строго по JSON Schema (docs/AI_REVIEW_SCHEMA.json)."""

    model_config = ConfigDict(extra="forbid", strict=True)

    summary: NonEmptyStr
    risks: list[Risk]
    missing_requirements: list[NonEmptyStr]
    questions_to_client: list[NonEmptyStr]
    acceptance_criteria: list[NonEmptyStr]
    confidence: Literal["high", "medium", "low"]
    needs_review: bool


class AIReviewRequest(BaseModel):
    """Входные данные POST /ai/review (отладочная ИИ-операция без сохранения документа)."""

    model_config = ConfigDict(extra="forbid")

    text: str

    @field_validator("text")
    @classmethod
    def validate_text(cls, value: str) -> str:
        """Текст обязателен и не длиннее MAX_TEXT_LENGTH после strip()."""
        value = value.strip()
        if not value:
            raise ValueError("Текст документа не должен быть пустым")
        if len(value) > app_settings.max_text_length:
            raise ValueError(
                f"Текст документа не должен превышать {app_settings.max_text_length} символов"
            )
        return value


class AIReviewDebugResponse(BaseModel):
    """Ответ POST /ai/review: результат ИИ строго по схеме плюс служебные метаданные.

    Поля reason_codes и status — служебные, в JSON Schema ответа ИИ не входят.
    """

    review_json: AIReviewResult
    needs_review: bool
    status: str
    reason_codes: list[str]
    error: str | None = None


class ReviewResponse(BaseModel):
    """Полная рецензия (ответ POST /documents/{id}/review и GET /reviews/{id}).

    review_json — результат ИИ строго по схеме. Служебные reason_codes,
    status и error возвращаются отдельными полями метаданных рецензии.
    Поле review_id дублирует id и явно указывает идентификатор созданной
    рецензии (требование ТЗ: маршрут запуска рецензии возвращает review_id).
    """

    id: int
    review_id: int
    document_id: int
    review_json: AIReviewResult
    needs_review: bool
    status: str
    error: str | None
    reason_codes: list[str]
    created_at: datetime


class ReviewListItem(BaseModel):
    """Элемент списка рецензий GET /reviews (без полного review_json)."""

    id: int
    document_id: int
    needs_review: bool
    status: str
    error: str | None
    reason_codes: list[str]
    created_at: datetime


def review_to_response(review) -> ReviewResponse:
    """Преобразует ORM-запись Review в ответ API."""
    return ReviewResponse(
        id=review.id,
        review_id=review.id,
        document_id=review.document_id,
        review_json=AIReviewResult.model_validate_json(review.review_json),
        needs_review=review.needs_review,
        status=review.status,
        error=review.error,
        reason_codes=json.loads(review.reason_codes or "[]"),
        created_at=review.created_at,
    )


def review_to_list_item(review) -> ReviewListItem:
    """Преобразует ORM-запись Review в элемент списка рецензий."""
    return ReviewListItem(
        id=review.id,
        document_id=review.document_id,
        needs_review=review.needs_review,
        status=review.status,
        error=review.error,
        reason_codes=json.loads(review.reason_codes or "[]"),
        created_at=review.created_at,
    )
