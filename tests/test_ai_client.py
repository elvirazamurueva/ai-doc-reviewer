# Тесты клиента GenAPI. Используются httpx.MockTransport — реальных запросов нет.

import json

import httpx
import pytest

from app.ai.client import (
    GenAPIError,
    GenAPIClient,
    GenAPIHTTPError,
    GenAPIResponseError,
    GenAPITimeoutError,
)
from app.config import Settings


def make_settings(**overrides) -> Settings:
    """Настройки с подставными значениями (без реальных ключей)."""
    base = dict(
        genapi_api_key="test-key",
        genapi_base_url="https://example.test/v1",
        model="deepseek-v4-flash",
        ai_timeout_seconds=5,
    )
    base.update(overrides)
    return Settings(**base)


def make_client(handler, **settings_overrides) -> tuple[GenAPIClient, dict]:
    """Клиент с мок-транспортным обработчиком и счётчиком запросов."""
    calls = {"count": 0}

    def counting_handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        return handler(request)

    client = GenAPIClient(
        settings_obj=make_settings(**settings_overrides),
        transport=httpx.MockTransport(counting_handler),
        max_retries=1,
    )
    return client, calls


def success_handler(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        200,
        json={"choices": [{"message": {"content": "{\"summary\": \"ok\"}"}}]},
    )


def test_generate_review_success_sends_openai_compatible_request():
    """Запрос уходит на /chat/completions с Bearer-ключом и моделью из настроек."""

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://example.test/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer test-key"
        body = json.loads(request.content)
        assert body["model"] == "deepseek-v4-flash"
        assert body["messages"][0]["role"] == "system"
        assert "Текст технического задания" in body["messages"][1]["content"]
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "content-from-genapi"}}]}
        )

    client, calls = make_client(handler)
    result = client.generate_review("Текст технического задания")
    assert result == "content-from-genapi"
    assert calls["count"] == 1


def test_generate_review_without_api_key_raises_and_does_not_request():
    """Без ключа запрос не отправляется, ошибка — AI_API_ERROR."""
    client, calls = make_client(success_handler, genapi_api_key="")
    with pytest.raises(GenAPIError):
        client.generate_review("Текст")
    assert calls["count"] == 0


def test_generate_review_timeout_raises_after_limited_retries():
    """Таймаут повторяется ограниченное число раз и не маскируется под успех."""

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout", request=request)

    client, calls = make_client(handler)
    with pytest.raises(GenAPITimeoutError):
        client.generate_review("Текст")
    assert calls["count"] == 2  # 1 попытка + 1 повтор


def test_generate_review_http_500_retries_then_raises():
    """Ответ 500 повторяется ограниченно и завершается ошибкой."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "server"})

    client, calls = make_client(handler)
    with pytest.raises(GenAPIHTTPError) as exc_info:
        client.generate_review("Текст")
    assert exc_info.value.status_code == 500
    assert calls["count"] == 2


def test_generate_review_http_401_does_not_retry():
    """Клиентская ошибка (401) не повторяется."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "unauthorized"})

    client, calls = make_client(handler)
    with pytest.raises(GenAPIHTTPError) as exc_info:
        client.generate_review("Текст")
    assert exc_info.value.status_code == 401
    assert calls["count"] == 1


def test_generate_review_invalid_response_structure_raises():
    """Ответ без choices считается ошибкой API, а не пустым результатом."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": []})

    client, calls = make_client(handler)
    with pytest.raises(GenAPIResponseError):
        client.generate_review("Текст")
    assert calls["count"] == 1


def test_generate_review_error_message_does_not_contain_api_key():
    """Сообщение об ошибке не содержит API-ключ."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "unauthorized"})

    client, _ = make_client(handler)
    with pytest.raises(GenAPIError) as exc_info:
        client.generate_review("Текст")
    assert "test-key" not in str(exc_info.value)
