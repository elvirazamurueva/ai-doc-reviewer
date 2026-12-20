# Docker-образ приложения «ИИ-рецензент документов и технических заданий».
# Секреты (.env) в образ НЕ копируются: переменные окружения передаются
# во время запуска контейнера (см. docker-compose.yml, env_file: .env).

FROM python:3.14-slim

# Отключение байткода и буферизации вывода, чистая установка pip
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# 1. Зависимости (отдельный слой — кэшируется при неизменном requirements.txt)
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# 2. Код приложения
COPY app ./app

# 3. Каталог для SQLite-базы (сохраняется через volume ./data:/app/data)
#    и непривилегированный пользователь для запуска приложения
RUN useradd --create-home --uid 1000 appuser \
    && mkdir -p /app/data \
    && chown -R appuser:appuser /app

USER appuser

EXPOSE 8000

# Проверка доступности /health (curl в slim-образе отсутствует — используется Python)
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request, sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=5).getcode() == 200 else 1)"

# Запуск FastAPI через Uvicorn на всех интерфейсах контейнера
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
