# Точка входа FastAPI-приложения.
# Этап 1: основа приложения, подключение к SQLite и проверка работоспособности.
# Реализация эндпоинтов из docs/API_SPEC.md — на следующих этапах.

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app.config import settings
from app.database import SessionLocal, init_db
from app.errors import register_error_handlers
from app.routers import ai, documents, reviews

STATIC_DIR = Path(__file__).resolve().parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    """При старте создаёт таблицы SQLite; при остановке — корректное завершение."""
    init_db()
    yield


app = FastAPI(
    title="ИИ-рецензент документов и технических заданий",
    description=(
        "Веб-сервис для анализа технических заданий с помощью языковой модели "
        "и формирования структурированных отчётов о качестве документов."
    ),
    version="0.1.0",
    lifespan=lifespan,
)

# Единый формат ошибок API
register_error_handlers(app)

# Роутеры подключаются заранее; их эндпоинты будут наполняться на следующих этапах
app.include_router(documents.router)
app.include_router(reviews.router)
app.include_router(ai.router)

# Статическая веб-панель (раздел 1 этапа: минимальная заглушка)
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/", include_in_schema=False)
def root() -> FileResponse:
    """Отдаёт стартовую страницу веб-панели."""
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health", tags=["system"])
def health() -> dict:
    """Проверка работоспособности: приложение запущено и БД доступна."""
    db_status = "ok"
    try:
        with SessionLocal() as session:
            session.execute(text("SELECT 1"))
    except Exception:  # pragma: no cover - диагностическая ветка
        db_status = "error"

    return {
        "status": "ok" if db_status == "ok" else "degraded",
        "database": db_status,
        "max_text_length": settings.max_text_length,
    }
