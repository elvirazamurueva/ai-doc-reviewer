# Слой хранения: подключение к базе данных SQLite.
# Engine, фабрика сессий, базовый класс моделей и зависимость FastAPI get_db.

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import settings

engine = create_engine(
    settings.database_url,
    # Для SQLite требуется отдельное разрешение на работу в потоках FastAPI
    connect_args={"check_same_thread": False},
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    """Базовый класс для всех ORM-моделей."""


def get_db():
    """Зависимость FastAPI: выдаёт сессию БД и гарантирует её закрытие."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    """Создаёт все таблицы, описанные в ORM-моделях."""
    # Импорт внутри функции, чтобы модели были зарегистрированы в metadata
    from app import models  # noqa: F401

    Base.metadata.create_all(bind=engine)
