# Единый формат ошибок API: { "detail": "текст", "code": "КОД" }.
# Преобразует стандартные HTTPException и ошибки валидации FastAPI.

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException


def register_error_handlers(app: FastAPI) -> None:
    """Регистрирует обработчики, приводящие все ошибки к единому формату."""

    @app.exception_handler(RequestValidationError)
    async def validation_handler(request: Request, exc: RequestValidationError):
        """Ошибки валидации входных данных -> 422 с кодом VALIDATION_ERROR."""
        return JSONResponse(
            status_code=422,
            content={"detail": "Ошибка валидации входных данных", "code": "VALIDATION_ERROR"},
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_handler(request: Request, exc: StarletteHTTPException):
        """HTTP-ошибки: detail сохраняется, code подбирается по статусу."""
        code = {404: "NOT_FOUND", 422: "VALIDATION_ERROR"}.get(
            exc.status_code, "HTTP_ERROR"
        )
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": str(exc.detail), "code": code},
        )
