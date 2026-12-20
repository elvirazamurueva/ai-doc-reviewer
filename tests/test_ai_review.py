# Тесты отладочной ИИ-операции POST /ai/review.
# Реальные обращения к GenAPI не выполняются: call_genapi подменяется.

import json
from pathlib import Path

import pytest

from app.ai.client import GenAPIError, GenAPITimeoutError
from app.config import settings
from app.models import AuditRun, Document
from app.services import reviews as reviews_service
from tests.ai_mocks import MOCKS

SPECS_PATH = Path(__file__).resolve().parent.parent / "tests_data" / "specs.jsonl"
AI_RESULT_FIELDS = {
    "summary",
    "risks",
    "missing_requirements",
    "questions_to_client",
    "acceptance_criteria",
    "confidence",
    "needs_review",
}


def load_specs() -> list[dict]:
    with open(SPECS_PATH, encoding="utf-8") as file:
        return [json.loads(line) for line in file if line.strip()]


SPECS = load_specs()


def mock_call_genapi(monkeypatch, content: str):
    """Подменяет вызов GenAPI на заранее подготовленный ответ."""

    def fake_call(text: str) -> str:
        return content

    monkeypatch.setattr(reviews_service, "call_genapi", fake_call)


def test_ai_review_success(client, db_session, monkeypatch):
    """Успешный анализ текста: 200, строгая схема, статус completed, запись в аудит."""
    spec = SPECS[0]
    mock_call_genapi(monkeypatch, json.dumps(MOCKS[spec["title"]], ensure_ascii=False))

    response = client.post("/ai/review", json={"text": spec["text"]})
    assert response.status_code == 200
    data = response.json()

    assert set(data["review_json"]) == AI_RESULT_FIELDS
    assert data["status"] == "completed"
    assert data["needs_review"] is False
    assert data["reason_codes"] == []
    assert data["error"] is None
    assert len(data["review_json"]["risks"]) >= 3
    assert len(data["review_json"]["acceptance_criteria"]) >= 5

    # Документ не сохраняется
    assert db_session.query(Document).count() == 0

    # Запуск зафиксирован в audit_runs
    audits = db_session.query(AuditRun).filter(AuditRun.action == "ai_review").all()
    assert len(audits) == 1
    assert audits[0].status == "success"
    assert audits[0].error is None
    assert audits[0].duration_ms is not None


def test_ai_review_vague_text_needs_review(client, db_session, monkeypatch):
    """Неопределённый текст: 200, needs_review=true, статус needs_review, вопросы заказчику."""
    spec = SPECS[6]
    mock_call_genapi(monkeypatch, json.dumps(MOCKS[spec["title"]], ensure_ascii=False))

    response = client.post("/ai/review", json={"text": spec["text"]})
    assert response.status_code == 200
    data = response.json()
    assert data["needs_review"] is True
    assert data["status"] == "needs_review"
    assert "TOO_VAGUE_INPUT" in data["reason_codes"]
    assert len(data["review_json"]["questions_to_client"]) >= 3
    assert data["review_json"]["needs_review"] is True

    audit = db_session.query(AuditRun).filter(AuditRun.action == "ai_review").one()
    assert audit.status == "needs_review"
    assert audit.error is None


def test_ai_review_contradictory_text(client, monkeypatch):
    """Противоречивый текст: статус needs_review, высокий риск, CONTRADICTORY_INPUT."""
    spec = SPECS[9]
    mock_call_genapi(monkeypatch, json.dumps(MOCKS[spec["title"]], ensure_ascii=False))

    response = client.post("/ai/review", json={"text": spec["text"]})
    assert response.status_code == 200
    data = response.json()
    assert data["needs_review"] is True
    assert data["status"] == "needs_review"
    assert "CONTRADICTORY_INPUT" in data["reason_codes"]
    assert any(risk["severity"] == "high" for risk in data["review_json"]["risks"])


def test_ai_review_api_error_returns_502_safe_result(client, db_session, monkeypatch):
    """Ошибка GenAPI: 502, безопасный результат, аудит error, без маскировки."""
    spec = SPECS[0]

    def fake_call(text: str) -> str:
        raise GenAPIError("GenAPI вернул HTTP-ошибку со статусом 500")

    monkeypatch.setattr(reviews_service, "call_genapi", fake_call)

    response = client.post("/ai/review", json={"text": spec["text"]})
    assert response.status_code == 502
    data = response.json()
    assert data["code"] == "AI_API_ERROR"
    assert data["status"] == "error"
    assert data["needs_review"] is True
    assert data["reason_codes"] == ["AI_API_ERROR"]
    assert set(data["review_json"]) == AI_RESULT_FIELDS
    assert data["review_json"]["needs_review"] is True
    assert data["review_json"]["confidence"] == "low"

    audit = db_session.query(AuditRun).filter(AuditRun.action == "ai_review").one()
    assert audit.status == "error"
    assert audit.error == "AI_API_ERROR"


def test_ai_review_timeout_returns_502(client, db_session, monkeypatch):
    """Таймаут GenAPI: 502 с кодом AI_API_ERROR и запись в аудит."""
    spec = SPECS[0]

    def fake_call(text: str) -> str:
        raise GenAPITimeoutError("Превышен таймаут обращения к GenAPI")

    monkeypatch.setattr(reviews_service, "call_genapi", fake_call)

    response = client.post("/ai/review", json={"text": spec["text"]})
    assert response.status_code == 502
    data = response.json()
    assert data["code"] == "AI_API_ERROR"
    audit = db_session.query(AuditRun).filter(AuditRun.action == "ai_review").one()
    assert audit.status == "error"
    assert audit.error == "AI_API_ERROR"


def test_ai_review_invalid_json_returns_502(client, db_session, monkeypatch):
    """Невалидный JSON от модели: 502 с кодом INVALID_JSON, аудит error."""
    mock_call_genapi(monkeypatch, "модель вернула не JSON")

    response = client.post("/ai/review", json={"text": "Система должна принимать заявки."})
    assert response.status_code == 502
    data = response.json()
    assert data["code"] == "INVALID_JSON"
    assert data["status"] == "error"
    assert data["needs_review"] is True
    assert data["reason_codes"] == ["INVALID_JSON"]
    assert set(data["review_json"]) == AI_RESULT_FIELDS

    audit = db_session.query(AuditRun).filter(AuditRun.action == "ai_review").one()
    assert audit.status == "error"
    assert audit.error == "INVALID_JSON"


@pytest.mark.parametrize(
    "payload",
    [
        {"text": "   "},
        {"text": "а" * (settings.max_text_length + 1)},
        {},
    ],
)
def test_ai_review_validation_errors(client, payload):
    """Пустой текст, превышение длины и отсутствие поля возвращают 422."""
    response = client.post("/ai/review", json=payload)
    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_ai_review_audit_does_not_contain_secret(client, db_session, monkeypatch):
    """API-ключ не попадает в audit_runs при операции /ai/review."""
    secret = "sk-test-secret-do-not-log-456"
    monkeypatch.setattr(settings, "genapi_api_key", secret)
    spec = SPECS[0]
    mock_call_genapi(monkeypatch, json.dumps(MOCKS[spec["title"]], ensure_ascii=False))

    response = client.post("/ai/review", json={"text": spec["text"]})
    assert response.status_code == 200

    for audit in db_session.query(AuditRun).all():
        for field in (audit.input, audit.output, audit.error):
            if field:
                assert secret not in field
    assert secret not in response.text
