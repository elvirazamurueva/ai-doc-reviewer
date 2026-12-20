# Тест покрытия журнала аудита: покрытый сценарий создаёт не менее 10 реальных
# записей audit_runs (создание документов, рецензии по 10 тестовым ТЗ, ИИ-анализ,
# экспорт JSON/CSV, ошибки INVALID_JSON и AI_API_ERROR) и проверяет фиксацию
# причин ручной проверки и технических ошибок. Реальные запросы к GenAPI не
# выполняются: ответы модели подменяются моками.

import json

from app.models import AuditRun
from app.services import reviews as reviews_service
from app.ai.client import GenAPIError
from tests.ai_mocks import EXPECTED_KINDS, MOCKS, NORMAL, VAGUE, CONTRADICTORY
from tests.test_reviews import SPECS, create_document, mock_call_genapi


def _audit_rows(db_session):
    return db_session.query(AuditRun).order_by(AuditRun.id).all()


def test_audit_scenario_produces_at_least_ten_real_entries(client, db_session, monkeypatch):
    """Покрытый сценарий создаёт ≥10 реальных записей audit_runs."""
    # 1. Создание документа (create_document)
    create_document(client, SPECS[0])

    # 2-11. Рецензии по всем 10 тестовым ТЗ (review_document)
    assert len(SPECS) == 10
    for index, spec in enumerate(SPECS):
        document_id = create_document(client, spec)
        mock_call_genapi(monkeypatch, json.dumps(MOCKS[spec["title"]], ensure_ascii=False))
        response = client.post(f"/documents/{document_id}/review")
        assert response.status_code == 201
        data = response.json()
        kind = EXPECTED_KINDS[index]
        if kind == NORMAL:
            assert data["status"] == "completed"
        else:
            assert data["needs_review"] is True

    # 12. Отдельный ИИ-анализ (ai_review)
    spec = SPECS[0]
    mock_call_genapi(monkeypatch, json.dumps(MOCKS[spec["title"]], ensure_ascii=False))
    response = client.post("/ai/review", json={"text": spec["text"]})
    assert response.status_code == 200

    # 13. Экспорт JSON и CSV (export_review)
    export_document_id = create_document(client, SPECS[0])
    mock_call_genapi(monkeypatch, json.dumps(MOCKS[spec["title"]], ensure_ascii=False))
    review_id = client.post(f"/documents/{export_document_id}/review").json()["id"]
    assert client.get(f"/reviews/{review_id}/export?format=json").status_code == 200
    assert client.get(f"/reviews/{review_id}/export?format=csv").status_code == 200

    audits = _audit_rows(db_session)
    assert len(audits) >= 10
    actions = {row.action for row in audits}
    assert {"create_document", "review_document", "ai_review", "export_review"} <= actions


def test_audit_records_manual_review_reasons(client, db_session, monkeypatch):
    """Причины ручной проверки фиксируются в output аудита."""
    # Неопределённое ТЗ → TOO_VAGUE_INPUT
    spec = SPECS[6]  # «ТЗ на сайт компании»
    assert EXPECTED_KINDS[6] == VAGUE
    document_id = create_document(client, spec)
    mock_call_genapi(monkeypatch, json.dumps(MOCKS[spec["title"]], ensure_ascii=False))
    response = client.post(f"/documents/{document_id}/review")
    assert response.status_code == 201
    reason_codes = response.json()["reason_codes"]
    assert "TOO_VAGUE_INPUT" in reason_codes

    audit = (
        db_session.query(AuditRun)
        .filter(AuditRun.action == "review_document")
        .order_by(AuditRun.id.desc())
        .first()
    )
    assert audit.status == "needs_review"
    assert "TOO_VAGUE_INPUT" in audit.output

    # Противоречивое ТЗ → CONTRADICTORY_INPUT
    spec = SPECS[8]
    assert EXPECTED_KINDS[8] == CONTRADICTORY
    document_id = create_document(client, spec)
    mock_call_genapi(monkeypatch, json.dumps(MOCKS[spec["title"]], ensure_ascii=False))
    response = client.post(f"/documents/{document_id}/review")
    assert response.status_code == 201
    assert "CONTRADICTORY_INPUT" in response.json()["reason_codes"]

    audit = (
        db_session.query(AuditRun)
        .filter(AuditRun.action == "review_document")
        .order_by(AuditRun.id.desc())
        .first()
    )
    assert audit.status == "needs_review"
    assert "CONTRADICTORY_INPUT" in audit.output


def test_audit_records_errors(client, db_session, monkeypatch):
    """Технические ошибки фиксируются в audit_runs со статусом error.

    INVALID_JSON — некорректный JSON модели; AI_API_ERROR — ошибка GenAPI.
    """
    # INVALID_JSON
    spec = SPECS[0]
    document_id = create_document(client, spec)
    mock_call_genapi(monkeypatch, "сломанный JSON модели")
    response = client.post(f"/documents/{document_id}/review")
    assert response.status_code == 201
    assert response.json()["error"] == "INVALID_JSON"

    # AI_API_ERROR
    document_id = create_document(client, SPECS[1])

    def fake_call(text: str) -> str:
        raise GenAPIError("GenAPI вернул HTTP-ошибку со статусом 500")

    monkeypatch.setattr(reviews_service, "call_genapi", fake_call)
    response = client.post(f"/documents/{document_id}/review")
    assert response.status_code == 201
    assert response.json()["error"] == "AI_API_ERROR"

    errors = (
        db_session.query(AuditRun)
        .filter(AuditRun.action == "review_document", AuditRun.status == "error")
        .all()
    )
    recorded = {row.error for row in errors}
    assert {"INVALID_JSON", "AI_API_ERROR"} <= recorded
    for row in errors:
        assert row.duration_ms is not None
