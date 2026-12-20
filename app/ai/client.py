# Клиент GenAPI (OpenAI-совместимый API) для обращения к языковой модели.
# Настройки берутся из конфигурации: GENAPI_API_KEY, GENAPI_BASE_URL, MODEL,
# AI_TIMEOUT_SECONDS. API-ключ не записывается в логи, аудит и сообщения об ошибках.

import httpx

from app.ai.prompts import SYSTEM_PROMPT, build_user_prompt
from app.config import settings as default_settings


class GenAPIError(Exception):
    """Базовая ошибка обращения к GenAPI (код причины AI_API_ERROR)."""

    code = "AI_API_ERROR"


class GenAPITimeoutError(GenAPIError):
    """Превышен таймаут обращения к GenAPI."""


class GenAPIHTTPError(GenAPIError):
    """GenAPI вернул HTTP-ошибку."""

    def __init__(self, status_code: int) -> None:
        self.status_code = status_code
        super().__init__(f"GenAPI вернул HTTP-ошибку со статусом {status_code}")


class GenAPIResponseError(GenAPIError):
    """GenAPI вернул некорректный по структуре ответ."""


class GenAPIClient:
    """Клиент OpenAI-совместимого API GenAPI.

    Запрос: POST {GENAPI_BASE_URL}/chat/completions с заголовком
    Authorization: Bearer {GENAPI_API_KEY} и моделью MODEL.
    Повторы ограничены: max_retries дополнительных попыток только для
    таймаутов, сетевых ошибок и ответов 429/5xx.
    """

    def __init__(self, settings_obj=None, transport=None, max_retries: int = 1) -> None:
        self.settings = settings_obj or default_settings
        self.transport = transport
        self.max_retries = max(0, max_retries)

    def generate_review(self, text: str) -> str:
        """Отправляет текст ТЗ модели и возвращает сырое содержимое ответа (content)."""
        if not self.settings.genapi_api_key:
            raise GenAPIError("Не задан API-ключ GenAPI (GENAPI_API_KEY)")

        url = self.settings.genapi_base_url.rstrip("/") + "/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.settings.genapi_api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.settings.model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": build_user_prompt(text)},
            ],
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
            "stream": False,
        }

        attempts = self.max_retries + 1
        last_error: GenAPIError | None = None

        for attempt in range(attempts):
            try:
                with httpx.Client(
                    timeout=self.settings.ai_timeout_seconds,
                    transport=self.transport,
                ) as client:
                    response = client.post(url, headers=headers, json=payload)
            except httpx.TimeoutException:
                last_error = GenAPITimeoutError("Превышен таймаут обращения к GenAPI")
                if attempt + 1 < attempts:
                    continue
                raise last_error
            except httpx.HTTPError:
                last_error = GenAPIError("Сетевая ошибка при обращении к GenAPI")
                if attempt + 1 < attempts:
                    continue
                raise last_error

            if response.status_code == 429 or response.status_code >= 500:
                last_error = GenAPIHTTPError(response.status_code)
                if attempt + 1 < attempts:
                    continue
                raise last_error

            if response.status_code >= 400:
                # Клиентские ошибки (401, 403, 404, 422 и т. п.) не повторяем
                raise GenAPIHTTPError(response.status_code)

            return self._extract_content(response)

        raise last_error or GenAPIError("Не удалось выполнить запрос к GenAPI")

    @staticmethod
    def _extract_content(response: httpx.Response) -> str:
        """Извлекает choices[0].message.content из OpenAI-совместимого ответа."""
        try:
            data = response.json()
        except ValueError:
            raise GenAPIResponseError("GenAPI вернул некорректный JSON-ответ")

        if not isinstance(data, dict):
            raise GenAPIResponseError("GenAPI вернул ответ неожиданного формата")

        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise GenAPIResponseError("В ответе GenAPI отсутствует список choices")

        first = choices[0]
        message = first.get("message") if isinstance(first, dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str) or not content.strip():
            raise GenAPIResponseError("В ответе GenAPI отсутствует содержимое сообщения")

        return content
