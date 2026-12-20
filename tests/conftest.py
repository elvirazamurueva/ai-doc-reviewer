# Общие фикстуры тестов.
# Все тесты работают на отдельной тестовой базе данных в data/test_app.db,
# рабочая база data/app.db не изменяется, обращения к GenAPI нет.

import os
from pathlib import Path

import pytest

# Подменяем подключение к БД ДО импорта приложения,
# чтобы engine создавался на тестовой базе.
TEST_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "test_app.db"
os.environ["DATABASE_URL"] = f"sqlite:///{TEST_DB_PATH.as_posix()}"

from fastapi.testclient import TestClient  # noqa: E402

from app.database import SessionLocal, engine, init_db  # noqa: E402
from app.main import app  # noqa: E402


def _remove_test_db() -> None:
    """Закрывает соединения и удаляет файл тестовой БД (актуально для Windows)."""
    engine.dispose()
    if TEST_DB_PATH.exists():
        TEST_DB_PATH.unlink()


@pytest.fixture(autouse=True)
def clean_test_db():
    """Пересоздаёт тестовую БД перед каждым тестом."""
    _remove_test_db()
    init_db()
    yield
    _remove_test_db()


@pytest.fixture
def client() -> TestClient:
    """Клиент FastAPI для тестов."""
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def db_session():
    """Прямая сессия БД для проверок содержимого таблиц."""
    with SessionLocal() as session:
        yield session
