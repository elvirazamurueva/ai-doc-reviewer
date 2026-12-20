# Тесты этапа 2: работа с документами (POST /documents, GET /documents, GET /documents/{id}).

from app.config import settings
from app.models import AuditRun, Document


def test_create_document_success(client, db_session):
    """Успешное создание документа: 201, сохранение текста и запись в аудит."""
    text = "Система должна обеспечивать регистрацию пользователей по email."
    response = client.post("/documents", json={"title": "  ТЗ на портал  ", "text": f"  {text}  "})
    assert response.status_code == 201
    data = response.json()
    assert data["id"] > 0
    assert data["title"] == "ТЗ на портал"
    assert data["text"] == text
    assert data["created_at"]

    # Документ сохранён в БД
    doc = db_session.get(Document, data["id"])
    assert doc is not None
    assert doc.text == text

    # Операция зафиксирована в audit_runs
    audit = db_session.query(AuditRun).filter(AuditRun.action == "create_document").all()
    assert len(audit) == 1
    assert audit[0].status == "success"
    assert audit[0].error is None


def test_list_documents(client):
    """Получение списка документов: возвращаются все созданные, без полного текста."""
    for i in range(1, 4):
        client.post("/documents", json={"title": f"Документ {i}", "text": f"Текст документа {i}"})

    response = client.get("/documents")
    assert response.status_code == 200
    data = response.json()
    assert len(data) == 3
    # Новые сначала
    assert [item["title"] for item in data] == ["Документ 3", "Документ 2", "Документ 1"]
    assert "text" not in data[0]
    assert "id" in data[0] and "created_at" in data[0]


def test_get_document_by_id(client):
    """Получение документа по ID вместе с полным исходным текстом."""
    long_text = "Требование. " * 500
    created = client.post("/documents", json={"title": "Большое ТЗ", "text": long_text}).json()

    response = client.get(f"/documents/{created['id']}")
    assert response.status_code == 200
    data = response.json()
    assert data["id"] == created["id"]
    assert data["title"] == "Большое ТЗ"
    assert data["text"] == long_text.strip()
    assert len(data["text"]) == len(long_text.strip())


def test_get_nonexistent_document_returns_404(client):
    """Запрос несуществующего документа возвращает 404 в едином формате ошибки."""
    response = client.get("/documents/999999")
    assert response.status_code == 404
    data = response.json()
    assert data["code"] == "NOT_FOUND"
    assert data["detail"] == "Документ не найден"


def test_create_document_empty_title(client):
    """Пустое название отклоняется с кодом 422."""
    response = client.post("/documents", json={"title": "   ", "text": "Текст задания"})
    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_create_document_empty_text(client):
    """Пустой текст отклоняется с кодом 422."""
    response = client.post("/documents", json={"title": "Название", "text": "   "})
    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_create_document_text_too_long(client):
    """Превышение допустимой длины текста отклоняется с кодом 422."""
    too_long = "а" * (settings.max_text_length + 1)
    response = client.post("/documents", json={"title": "Название", "text": too_long})
    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_create_document_title_too_long(client):
    """Превышение допустимой длины названия отклоняется с кодом 422."""
    too_long_title = "а" * (settings.max_title_length + 1)
    response = client.post("/documents", json={"title": too_long_title, "text": "Текст задания"})
    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"
