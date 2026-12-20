# Pydantic-схемы эндпоинтов документов (docs/API_SPEC.md, разделы 1, 2, 2.1).
# Ограничения длины берутся из настроек MAX_TEXT_LENGTH и MAX_TITLE_LENGTH.

from datetime import datetime

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from app.config import settings


class DocumentCreate(BaseModel):
    """Входные данные POST /documents."""

    model_config = ConfigDict(extra="forbid")

    title: str
    text: str

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        """Название обязательно и не длиннее MAX_TITLE_LENGTH после strip()."""
        value = value.strip()
        if not value:
            raise ValueError("Название документа не должно быть пустым")
        if len(value) > settings.max_title_length:
            raise ValueError(
                f"Название документа не должно превышать {settings.max_title_length} символов"
            )
        return value

    @field_validator("text")
    @classmethod
    def validate_text(cls, value: str) -> str:
        """Текст обязателен и не длиннее MAX_TEXT_LENGTH после strip()."""
        value = value.strip()
        if not value:
            raise ValueError("Текст документа не должен быть пустым")
        if len(value) > settings.max_text_length:
            raise ValueError(
                f"Текст документа не должен превышать {settings.max_text_length} символов"
            )
        return value

    @model_validator(mode="after")
    def validate_both_present(self) -> "DocumentCreate":
        """Оба поля обязательны: пустая строка не приравнивается к отсутствию."""
        if not self.title or not self.text:
            raise ValueError("Название и текст документа обязательны")
        return self


class DocumentListItem(BaseModel):
    """Элемент списка документов GET /documents (без полного текста)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    created_at: datetime


class DocumentFull(DocumentListItem):
    """Документ с полным исходным текстом GET /documents/{id} и ответ POST /documents."""

    text: str


class ErrorResponse(BaseModel):
    """Единый формат ошибок API: { "detail": ..., "code": ... }."""

    detail: str
    code: str
