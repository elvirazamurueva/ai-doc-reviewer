# Тесты экспорта рецензий: GET /reviews/{id}/export (JSON и CSV),
# ошибки 404/422 и запись экспорта в audit_runs.
# Реальные обращения к GenAPI не выполняются: call_genapi подменяется.

import csv
import io
import json
from pathlib import Path

from app.config import settings as default_settings
from app.models import AuditRun
from app.services import reviews as reviews_service
from tests.ai_mocks import MOCKS

SPECS_PATH = Path(__file__).resolve().parent.parent / "tests_data" / "specs.jsonl"


def load_specs() -> list[dict]:
    with open(SPECS_PATH, encoding="utf-8") as file:
        return [json.loads(line) for line in file if line.strip()]


SPECS = load_specs()


def create_review(client, monkeypatch, spec_index: int = 0) -> dict:
    """Создаёт документ и рецензию с подменённым ответом GenAPI."""
    spec = SPECS[spec_index]

    def fake_call(text: str) -> str:
        return json.dumps(MOCKS[spec["title"]], ensure_ascii=False)

    monkeypatch.setattr(reviews_service, "call_genapi", fake_call)
    document = client.post(
        "/documents", json={"title": spec["title"], "text": spec["text"]}
    ).json()
    response = client.post(f"/documents/{document['id']}/review")
    assert response.status_code == 201
    return response.json()


def test_export_json(client, db_session, monkeypatch):
    """Экспорт JSON: 200, вложение, название документа и результат анализа."""
    review = create_review(client, monkeypatch, 0)

    response = client.get(f"/reviews/{review['id']}/export?format=json")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert "attachment" in response.headers["content-disposition"]
    assert f"review_{review['id']}.json" in response.headers["content-disposition"]

    data = response.json()
    assert data["review_id"] == review["id"]
    assert data["document_id"] == review["document_id"]
    assert data["document_title"] == SPECS[0]["title"]
    assert data["status"] == "completed"
    assert data["needs_review"] is False
    assert data["reason_codes"] == []
    assert data["review_json"] == review["review_json"]
    assert set(data["review_json"]) == {
        "summary",
        "risks",
        "missing_requirements",
        "questions_to_client",
        "acceptance_criteria",
        "confidence",
        "needs_review",
    }


def test_export_csv(client, db_session, monkeypatch):
    """Экспорт CSV: 200, корректные русские символы, название документа и результат."""
    review = create_review(client, monkeypatch, 0)

    response = client.get(f"/reviews/{review['id']}/export?format=csv")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    assert f"review_{review['id']}.csv" in response.headers["content-disposition"]

    raw = response.content
    # BOM для корректного отображения русских символов в Excel
    assert raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")

    rows = list(csv.reader(io.StringIO(text), delimiter=";"))
    assert len(rows) == 2
    header, row = rows
    assert header[:8] == [
        "review_id",
        "document_id",
        "document_title",
        "needs_review",
        "status",
        "error",
        "reason_codes",
        "created_at",
    ]
    record = dict(zip(header, row))
    assert record["review_id"] == str(review["id"])
    assert record["document_title"] == SPECS[0]["title"]
    assert record["status"] == "completed"
    assert record["needs_review"] == "нет"
    assert record["summary"] == review["review_json"]["summary"]
    assert "[medium]" in record["risks"]
    assert ";" in record["acceptance_criteria"]


def test_export_nonexistent_review_returns_404(client, db_session):
    """Экспорт несуществующей рецензии возвращает 404 и фиксируется в аудите."""
    response = client.get("/reviews/999999/export?format=json")
    assert response.status_code == 404
    data = response.json()
    assert data["code"] == "NOT_FOUND"
    assert data["detail"] == "Рецензия не найдена"

    audit = db_session.query(AuditRun).filter(AuditRun.action == "export_review").one()
    assert audit.status == "error"
    assert audit.error == "NOT_FOUND"


def test_export_invalid_format_returns_422(client, monkeypatch):
    """Неподдерживаемый формат экспорта возвращает 422."""
    review = create_review(client, monkeypatch, 0)
    response = client.get(f"/reviews/{review['id']}/export?format=xml")
    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_export_writes_audit_record(client, db_session, monkeypatch):
    """Успешный экспорт фиксируется в audit_runs со статусом success."""
    review = create_review(client, monkeypatch, 0)

    client.get(f"/reviews/{review['id']}/export?format=csv")
    client.get(f"/reviews/{review['id']}/export?format=json")

    audits = (
        db_session.query(AuditRun)
        .filter(AuditRun.action == "export_review")
        .order_by(AuditRun.id)
        .all()
    )
    assert len(audits) == 2
    assert [audit.status for audit in audits] == ["success", "success"]
    assert audits[0].error is None
    first_input = json.loads(audits[0].input)
    assert first_input == {"review_id": review["id"], "format": "csv"}
    first_output = json.loads(audits[0].output)
    assert first_output["format"] == "csv"
    assert first_output["filename"] == f"review_{review['id']}.csv"
    assert first_output["size_bytes"] > 0


def test_export_does_not_contain_secret(client, monkeypatch, db_session):
    """Секреты не попадают в экспорт и аудит экспорта."""
    secret = "sk-test-secret-export-789"
    monkeypatch.setattr(default_settings, "genapi_api_key", secret)
    review = create_review(client, monkeypatch, 0)

    for fmt in ("json", "csv"):
        response = client.get(f"/reviews/{review['id']}/export?format={fmt}")
        assert response.status_code == 200
        assert secret not in response.text

    for audit in db_session.query(AuditRun).filter(AuditRun.action == "export_review").all():
        for field in (audit.input, audit.output, audit.error):
            if field:
                assert secret not in field


# ---------------------------------------------------------------------------
# Проверки формата CSV (исправление разбивки текста на лишние столбцы)
# ---------------------------------------------------------------------------

LONG_RUSSIAN_TEXT = (
    "Требования к системе включают поддержку одновременной работы не менее ста пользователей, "
    "наличие журнала аудита действий, резервного копирования и восстановления, а также "
    "соответствие требованиям безопасности персональных данных в соответствии с законодательством. "
    "Дополнительно предусматривается интеграция с внешними системами по защищённым каналам связи "
    "и разграничение прав доступа в зависимости от роли пользователя в системе."
)

# Текст с «опасными» символами: кавычки, точка с запятой, запятая,
# перенос строки, HTML-теги и HTML-сущности.
TRICKY_TEXT = (
    'Длинный русский текст; с "кавычками", запятыми и переносом\nстроки, '
    "содержит <b>тег</b> и сущность &#x20; между словами."
)

TRICKY_RESULT = {
    "summary": TRICKY_TEXT,
    "risks": [
        {
            "severity": "high",
            "description": 'Опасный "риск"; с точкой с запятой и <i>тегом</i>.',
        },
        {"severity": "low", "description": "Обычный риск без спецсимволов."},
    ],
    "missing_requirements": [
        'Первый "цитата" с ; точкой с запятой',
        "Второй, с запятой",
    ],
    "questions_to_client": ['Уточнить "сроки" и бюджет.'],
    "acceptance_criteria": [
        "Критерий; с точкой с запятой.",
        'Критерий "с кавычками", и запятой.',
        LONG_RUSSIAN_TEXT,
    ],
    "confidence": "high",
    "needs_review": False,
}


def create_review_with_result(client, monkeypatch, result: dict) -> dict:
    """Создаёт документ и рецензию с произвольным (подставным) результатом ИИ."""
    monkeypatch.setattr(
        reviews_service, "call_genapi", lambda text: json.dumps(result, ensure_ascii=False)
    )
    document = client.post(
        "/documents",
        json={"title": 'Тест "экрана"; запятая, кавычки', "text": LONG_RUSSIAN_TEXT},
    ).json()
    response = client.post(f"/documents/{document['id']}/review")
    assert response.status_code == 201
    return response.json()


def read_csv(response) -> tuple[list[str], list[list[str]]]:
    """Читает CSV-ответ стандартным модулем csv (разделитель ;, BOM учитывается)."""
    raw = response.content
    assert raw.startswith(b"\xef\xbb\xbf"), "В CSV-экспорте отсутствует BOM (UTF-8)"
    text = raw.decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(text), delimiter=";"))
    return rows[0], rows[1:]


def test_export_csv_has_bom_and_single_data_row(client, monkeypatch):
    """CSV начинается с BOM и содержит ровно одну строку данных на рецензию."""
    review = create_review(client, monkeypatch, 0)
    response = client.get(f"/reviews/{review['id']}/export?format=csv")
    assert response.status_code == 200
    assert response.content.startswith(b"\xef\xbb\xbf")

    header, rows = read_csv(response)
    assert len(header) == 13
    assert len(rows) == 1


def test_export_csv_correct_column_count(client, monkeypatch):
    """Количество столбцов одинаково в заголовке и в строке данных."""
    review = create_review_with_result(client, monkeypatch, TRICKY_RESULT)
    response = client.get(f"/reviews/{review['id']}/export?format=csv")

    header, rows = read_csv(response)
    assert header == [
        "review_id",
        "document_id",
        "document_title",
        "needs_review",
        "status",
        "error",
        "reason_codes",
        "created_at",
        "summary",
        "risks",
        "missing_requirements",
        "questions_to_client",
        "acceptance_criteria",
    ]
    for row in rows:
        assert len(row) == len(header)


def test_export_csv_preserves_long_russian_text(client, monkeypatch):
    """Длинные русскоязычные тексты сохраняются целиком, без разбивки на столбцы."""
    review = create_review_with_result(client, monkeypatch, TRICKY_RESULT)
    response = client.get(f"/reviews/{review['id']}/export?format=csv")

    header, rows = read_csv(response)
    record = dict(zip(header, rows[0]))
    # Длинный критерий приёмки сохранён полностью, несмотря на ; , и кавычки внутри.
    assert LONG_RUSSIAN_TEXT in record["acceptance_criteria"]
    # Название документа с кавычками и разделителями не «рассыпалось» на столбцы.
    assert record["document_title"] == 'Тест "экрана"; запятая, кавычки'


def test_export_csv_readable_by_csv_module(client, monkeypatch):
    """Файл читается стандартным модулем csv с разделителем ; без ошибок."""
    review = create_review(client, monkeypatch, 0)
    response = client.get(f"/reviews/{review['id']}/export?format=csv")

    text = response.content.decode("utf-8-sig")
    rows = list(csv.DictReader(io.StringIO(text), delimiter=";"))
    assert len(rows) == 1
    record = rows[0]
    assert record["review_id"] == str(review["id"])
    assert record["status"] == "completed"
    assert record["summary"] == review["review_json"]["summary"]


def test_export_csv_no_extra_rows_from_delimiters_in_text(client, monkeypatch):
    """Разделители и переносы строк внутри текста не создают лишних строк и столбцов."""
    review = create_review_with_result(client, monkeypatch, TRICKY_RESULT)
    response = client.get(f"/reviews/{review['id']}/export?format=csv")

    header, rows = read_csv(response)
    assert len(rows) == 1
    assert all(len(row) == len(header) for row in rows)
    # Файл содержит ровно две логические строки (заголовок + данные).
    assert len(response.content.decode("utf-8-sig").strip().splitlines()) == 2


def test_export_csv_lists_are_numbered_and_quotes_preserved(client, monkeypatch):
    """Списки выводятся нумерованным текстом, кавычки и ; внутри элементов сохранены."""
    review = create_review_with_result(client, monkeypatch, TRICKY_RESULT)
    response = client.get(f"/reviews/{review['id']}/export?format=csv")

    header, rows = read_csv(response)
    record = dict(zip(header, rows[0]))

    assert record["missing_requirements"] == (
        '1. Первый "цитата" с ; точкой с запятой; 2. Второй, с запятой'
    )
    assert record["questions_to_client"].startswith('1. Уточнить "сроки" и бюджет.')
    assert record["acceptance_criteria"].startswith("1. Критерий; с точкой с запятой.")
    assert '2. Критерий "с кавычками", и запятой.' in record["acceptance_criteria"]
    assert record["risks"] == (
        '1. [high] Опасный "риск"; с точкой с запятой и тегом.; '
        "2. [low] Обычный риск без спецсимволов."
    )


def test_export_csv_contains_no_html_entities_or_tags(client, monkeypatch):
    """В CSV нет HTML-сущностей (включая повторно экранированные) и HTML-тегов."""
    review = create_review_with_result(client, monkeypatch, TRICKY_RESULT)
    response = client.get(f"/reviews/{review['id']}/export?format=csv")

    text = response.content.decode("utf-8-sig")
    for forbidden in ("&#x20;", "&#", "&nbsp;", "&amp;", "<b>", "</b>", "<i>", "</i>"):
        assert forbidden not in text
    header, rows = read_csv(response)
    record = dict(zip(header, rows[0]))
    # Смысл текста сохранён: «тег» раскодирован, сущности заменены пробелами.
    assert "тег" in record["summary"]
    assert record["summary"] == (
        'Длинный русский текст; с "кавычками", запятыми и переносом строки, '
        "содержит тег и сущность между словами."
    )
