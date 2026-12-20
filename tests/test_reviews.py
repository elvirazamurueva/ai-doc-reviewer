# Тесты рецензирования: POST /documents/{id}/review, сохранение рецензий,
# аудит, обработка ошибок GenAPI и отсутствие секретов в журнале.
# Реальные обращения к GenAPI не выполняются: call_genapi подменяется в тестах.

import json
from pathlib import Path

import httpx
import pytest

from app.ai.client import GenAPIError, GenAPIClient, GenAPITimeoutError, default_settings
from app.config import Settings
from app.models import AuditRun, Review
from app.services import reviews as reviews_service
from tests.ai_mocks import CONTRADICTORY, EXPECTED_KINDS, MOCKS, NORMAL, VAGUE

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


def create_document(client, spec: dict) -> int:
    response = client.post("/documents", json={"title": spec["title"], "text": spec["text"]})
    assert response.status_code == 201
    return response.json()["id"]


# ---------------------------------------------------------------------------
# Сценарии по всем десяти тестовым ТЗ
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("spec,kind", list(zip(SPECS, EXPECTED_KINDS)))
def test_review_scenarios(client, db_session, monkeypatch, spec, kind):
    """Все 10 тестовых ТЗ: успешные, неопределённые и противоречивые сценарии."""
    document_id = create_document(client, spec)
    mock_call_genapi(monkeypatch, json.dumps(MOCKS[spec["title"]], ensure_ascii=False))

    response = client.post(f"/documents/{document_id}/review")
    assert response.status_code == 201
    data = response.json()

    assert set(data["review_json"]) == AI_RESULT_FIELDS
    assert data["document_id"] == document_id

    review = db_session.get(Review, data["id"])
    assert review is not None
    assert review.document_id == document_id
    # review_json содержит строго схему ИИ
    assert set(json.loads(review.review_json)) == AI_RESULT_FIELDS

    if kind == NORMAL:
        assert data["needs_review"] is False
        assert data["status"] == "completed"
        assert data["reason_codes"] == []
        assert data["error"] is None
        assert len(data["review_json"]["risks"]) >= 3
        assert len(data["review_json"]["acceptance_criteria"]) >= 5
        assert review.status == "completed"
    elif kind == VAGUE:
        assert data["needs_review"] is True
        assert data["status"] == "needs_review"
        assert "TOO_VAGUE_INPUT" in data["reason_codes"]
        assert len(data["review_json"]["questions_to_client"]) >= 3
        assert review.status == "needs_review"
        assert json.loads(review.reason_codes) == data["reason_codes"]
    elif kind == CONTRADICTORY:
        assert data["needs_review"] is True
        assert data["status"] == "needs_review"
        assert "CONTRADICTORY_INPUT" in data["reason_codes"]
        assert any(risk["severity"] == "high" for risk in data["review_json"]["risks"])
        assert len(data["review_json"]["questions_to_client"]) >= 3
        assert review.status == "needs_review"


def test_review_saves_reason_codes_separately(client, db_session, monkeypatch):
    """reason_codes хранятся отдельной колонкой, а не внутри review_json."""
    spec = SPECS[8]
    document_id = create_document(client, spec)
    mock_call_genapi(monkeypatch, json.dumps(MOCKS[spec["title"]], ensure_ascii=False))

    response = client.post(f"/documents/{document_id}/review")
    data = response.json()
    review = db_session.get(Review, data["id"])

    assert "reason_codes" not in json.loads(review.review_json)
    assert json.loads(review.reason_codes) == data["reason_codes"]


def test_review_writes_audit_record(client, db_session, monkeypatch):
    """Успешный анализ фиксируется в audit_runs со статусом success."""
    spec = SPECS[0]
    document_id = create_document(client, spec)
    mock_call_genapi(monkeypatch, json.dumps(MOCKS[spec["title"]], ensure_ascii=False))

    response = client.post(f"/documents/{document_id}/review")
    assert response.status_code == 201

    audits = (
        db_session.query(AuditRun)
        .filter(AuditRun.action == "review_document")
        .all()
    )
    assert len(audits) == 1
    assert audits[0].status == "success"
    assert audits[0].error is None
    output = json.loads(audits[0].output)
    assert output["status"] == "completed"
    assert output["needs_review"] is False


# ---------------------------------------------------------------------------
# Технические ошибки и невалидный JSON
# ---------------------------------------------------------------------------


def test_invalid_json_from_model_creates_safe_review(client, db_session, monkeypatch):
    """Некорректный JSON: безопасная рецензия, статус error, аудит error."""
    spec = SPECS[0]
    document_id = create_document(client, spec)
    mock_call_genapi(monkeypatch, "Это не JSON, а произвольный текст модели")

    response = client.post(f"/documents/{document_id}/review")
    assert response.status_code == 201
    data = response.json()
    assert data["needs_review"] is True
    assert data["status"] == "error"
    assert data["error"] == "INVALID_JSON"
    assert data["reason_codes"] == ["INVALID_JSON"]
    assert set(data["review_json"]) == AI_RESULT_FIELDS
    assert data["review_json"]["needs_review"] is True
    assert data["review_json"]["confidence"] == "low"

    audit = (
        db_session.query(AuditRun)
        .filter(AuditRun.action == "review_document")
        .one()
    )
    assert audit.status == "error"
    assert audit.error == "INVALID_JSON"


def test_invalid_json_safe_result_has_at_least_three_questions(client, db_session, monkeypatch):
    """Некорректный JSON: безопасный результат содержит не менее трёх вопросов.

    Требование ТЗ: при INVALID_JSON формируются вопросы для ручного уточнения
    (не менее трёх), приложение не падает, ошибка фиксируется в аудите.
    """
    spec = SPECS[0]
    document_id = create_document(client, spec)
    mock_call_genapi(monkeypatch, "это вообще не JSON, а обрывок текста модели")

    response = client.post(f"/documents/{document_id}/review")
    assert response.status_code == 201
    data = response.json()
    assert data["status"] == "error"
    assert data["error"] == "INVALID_JSON"
    assert data["needs_review"] is True
    assert len(data["review_json"]["questions_to_client"]) >= 3
    assert data["review_json"]["needs_review"] is True

    audit = (
        db_session.query(AuditRun)
        .filter(AuditRun.action == "review_document")
        .one()
    )
    assert audit.status == "error"
    assert audit.error == "INVALID_JSON"


def test_invalid_json_schema_mismatch_is_handled(client, monkeypatch):
    """JSON корректный, но не соответствует схеме: INVALID_JSON без падения."""
    spec = SPECS[0]
    document_id = create_document(client, spec)
    # Валидный JSON, но лишнее поле и неверный тип confidence
    mock_call_genapi(
        monkeypatch,
        json.dumps({"summary": "Описание", "confidence": "очень высокая", "extra": 1}),
    )

    response = client.post(f"/documents/{document_id}/review")
    assert response.status_code == 201
    data = response.json()
    assert data["status"] == "error"
    assert data["error"] == "INVALID_JSON"
    assert data["needs_review"] is True
    assert len(data["review_json"]["questions_to_client"]) >= 3


def test_ai_api_error_creates_safe_review_and_audit_error(client, db_session, monkeypatch):
    """Ошибка GenAPI: безопасная рецензия, статус error, аудит error, без маскировки."""
    spec = SPECS[0]
    document_id = create_document(client, spec)

    def fake_call(text: str) -> str:
        raise GenAPIError("GenAPI вернул HTTP-ошибку со статусом 500")

    monkeypatch.setattr(reviews_service, "call_genapi", fake_call)

    response = client.post(f"/documents/{document_id}/review")
    assert response.status_code == 201
    data = response.json()
    assert data["needs_review"] is True
    assert data["status"] == "error"
    assert data["error"] == "AI_API_ERROR"
    assert data["reason_codes"] == ["AI_API_ERROR"]
    assert data["review_json"]["needs_review"] is True
    assert data["review_json"]["confidence"] == "low"
    assert len(data["review_json"]["questions_to_client"]) >= 3

    audit = (
        db_session.query(AuditRun)
        .filter(AuditRun.action == "review_document")
        .one()
    )
    assert audit.status == "error"
    assert audit.error == "AI_API_ERROR"


def test_timeout_from_model_creates_safe_review(client, db_session, monkeypatch):
    """Таймаут обрабатывается как техническая ошибка ИИ."""
    spec = SPECS[0]
    document_id = create_document(client, spec)

    def fake_call(text: str) -> str:
        raise GenAPITimeoutError("Превышен таймаут обращения к GenAPI")

    monkeypatch.setattr(reviews_service, "call_genapi", fake_call)

    response = client.post(f"/documents/{document_id}/review")
    assert response.status_code == 201
    data = response.json()
    assert data["status"] == "error"
    assert data["error"] == "AI_API_ERROR"
    assert data["reason_codes"] == ["AI_API_ERROR"]


def test_review_response_contains_review_id_and_status(client, db_session, monkeypatch):
    """Ответ POST /documents/{id}/review содержит review_id и статус выполнения.

    Требование ТЗ: маршрут возвращает review_id и статус. Поле review_id
    дублирует id и присутствует наряду со служебными полями.
    """
    spec = SPECS[0]
    document_id = create_document(client, spec)
    mock_call_genapi(monkeypatch, json.dumps(MOCKS[spec["title"]], ensure_ascii=False))

    response = client.post(f"/documents/{document_id}/review")
    assert response.status_code == 201
    data = response.json()
    assert "review_id" in data
    assert data["review_id"] == data["id"]
    assert data["status"] in ("completed", "needs_review", "error")
    assert data["document_id"] == document_id
    assert data["review_json"]["summary"]


def test_review_response_review_id_on_error(client, db_session, monkeypatch):
    """review_id и статус возвращаются и при технической ошибке ИИ."""
    spec = SPECS[0]
    document_id = create_document(client, spec)

    def fake_call(text: str) -> str:
        raise GenAPIError("GenAPI вернул HTTP-ошибку со статусом 500")

    monkeypatch.setattr(reviews_service, "call_genapi", fake_call)

    response = client.post(f"/documents/{document_id}/review")
    assert response.status_code == 201
    data = response.json()
    assert data["review_id"] == data["id"]
    assert data["status"] == "error"
    assert data["error"] == "AI_API_ERROR"


def test_review_nonexistent_document_returns_404(client):
    """Анализ несуществующего документа возвращает 404."""
    response = client.post("/documents/999999/review")
    assert response.status_code == 404
    assert response.json()["code"] == "NOT_FOUND"


def test_review_invalid_document_id_returns_422(client):
    """Некорректный идентификатор документа возвращает 422."""
    response = client.post("/documents/abc/review")
    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"


# ---------------------------------------------------------------------------
# Секреты и журнал аудита
# ---------------------------------------------------------------------------


def test_audit_does_not_contain_api_key(client, db_session, monkeypatch):
    """API-ключ не попадает в audit_runs ни при успехе, ни при ошибке."""
    secret = "sk-test-secret-do-not-log-123"
    # Подменяем ключ в настройках, используемых клиентом по умолчанию
    monkeypatch.setattr(default_settings, "genapi_api_key", secret)

    def fake_call(text: str) -> str:
        # Реальный клиент с мок-транспортом: запрос не уходит наружу
        client_obj = GenAPIClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(
                    200,
                    json={
                        "choices": [
                            {
                                "message": {
                                    "content": json.dumps(
                                        MOCKS[SPECS[0]["title"]], ensure_ascii=False
                                    )
                                }
                            }
                        ]
                    },
                )
            )
        )
        return client_obj.generate_review(text)

    monkeypatch.setattr(reviews_service, "call_genapi", fake_call)

    document_id = create_document(client, SPECS[0])
    response = client.post(f"/documents/{document_id}/review")
    assert response.status_code == 201

    for audit in db_session.query(AuditRun).all():
        for field in (audit.input, audit.output, audit.error):
            if field:
                assert secret not in field
    review = db_session.get(Review, response.json()["id"])
    assert secret not in review.review_json
    assert secret not in (review.error or "")


def test_audit_contains_error_for_failed_review(client, db_session, monkeypatch):
    """Неудачный запуск фиксируется в аудите со статусом error."""
    spec = SPECS[0]
    document_id = create_document(client, spec)
    mock_call_genapi(monkeypatch, "{сломанный json")

    response = client.post(f"/documents/{document_id}/review")
    assert response.status_code == 201

    audits = (
        db_session.query(AuditRun)
        .filter(AuditRun.action == "review_document")
        .all()
    )
    assert len(audits) == 1
    assert audits[0].status == "error"
    assert audits[0].error == "INVALID_JSON"
    assert audits[0].duration_ms is not None


# ---------------------------------------------------------------------------
# Чтение рецензий
# ---------------------------------------------------------------------------


def test_get_reviews_list_and_detail(client, monkeypatch):
    """GET /reviews и GET /reviews/{id} возвращают сохранённые рецензии."""
    spec = SPECS[0]
    document_id = create_document(client, spec)
    mock_call_genapi(monkeypatch, json.dumps(MOCKS[spec["title"]], ensure_ascii=False))
    created = client.post(f"/documents/{document_id}/review").json()

    list_response = client.get("/reviews")
    assert list_response.status_code == 200
    items = list_response.json()
    assert len(items) == 1
    assert items[0]["id"] == created["id"]
    assert items[0]["status"] == "completed"

    detail_response = client.get(f"/reviews/{created['id']}")
    assert detail_response.status_code == 200
    detail = detail_response.json()
    assert detail["review_json"] == created["review_json"]

    missing = client.get("/reviews/999999")
    assert missing.status_code == 404


def test_review_document_returns_none_for_missing_document(db_session):
    """Сервис возвращает None для несуществующего документа."""
    assert reviews_service.review_document(db_session, 999999) is None
