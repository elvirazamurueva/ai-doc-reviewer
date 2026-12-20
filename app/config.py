# Конфигурация приложения.
# Настройки читаются из переменных окружения и файла .env.
# Секреты (API-ключ GenAPI) хранятся только в .env и не попадают в журнал аудита.

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# Корень проекта и каталог базы данных
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)


class Settings(BaseSettings):
    """Настройки приложения с загрузкой из .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ИИ-операции (GenAPI, OpenAI-совместимый API)
    genapi_api_key: str = ""
    genapi_base_url: str = "https://proxy.gen-api.ru/v1"
    model: str = "deepseek-v4-flash"
    ai_timeout_seconds: int = 60

    # База данных
    database_url: str = f"sqlite:///{(DATA_DIR / 'app.db').as_posix()}"

    # Ограничения входных данных
    max_text_length: int = 30000
    max_title_length: int = 200


settings = Settings()
