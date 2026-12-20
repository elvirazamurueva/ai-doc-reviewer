# Базовые тесты этапа 1: проверка запуска FastAPI и подключения к SQLite.

from fastapi.testclient import TestClient

from app.main import app


def test_health_ok():
    """Приложение запускается и БД доступна."""
    with TestClient(app) as client:
        response = client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["database"] == "ok"


def test_root_returns_web_panel():
    """Стартовая страница веб-панели отдаётся."""
    with TestClient(app) as client:
        response = client.get("/")
    assert response.status_code == 200
    assert "ИИ-рецензент" in response.text
