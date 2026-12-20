# ORM-модели (SQLAlchemy) для таблиц documents, reviews, audit_runs.
# Соответствие docs/DATA_MODEL.md.
# Служебные поля reviews.reason_codes и reviews.status не входят
# в JSON Schema ответа ИИ (docs/AI_REVIEW_SCHEMA.json).

from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utcnow() -> datetime:
    """Текущее время в UTC (все даты в БД хранятся в UTC)."""
    return datetime.now(timezone.utc)


class Document(Base):
    """Техническое задание (исходный документ)."""

    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow
    )

    reviews: Mapped[list["Review"]] = relationship(
        back_populates="document", cascade="all, delete-orphan"
    )


class Review(Base):
    """Результат рецензирования документа.

    review_json содержит строго поля схемы ИИ (summary, risks,
    missing_requirements, questions_to_client, acceptance_criteria,
    confidence, needs_review). Служебные reason_codes и status хранятся
    отдельными колонками и в JSON ответа модели не входят.
    """

    __tablename__ = "reviews"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False,
        index=True,
    )
    review_json: Mapped[str] = mapped_column(Text, nullable=False)
    needs_review: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, index=True
    )
    # Служебные поля (не часть JSON Schema ответа ИИ)
    reason_codes: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="completed", index=True
    )  # completed | needs_review | error
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow
    )

    document: Mapped["Document"] = relationship(back_populates="reviews")


class AuditRun(Base):
    """Журнал ключевых операций, включая неудачные.

    Секреты и API-ключи в input, output, error не записываются.
    """

    __tablename__ = "audit_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    action: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    input: Mapped[str | None] = mapped_column(Text, nullable=True)
    output: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="success", index=True
    )  # success | needs_review | error
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow, index=True
    )
