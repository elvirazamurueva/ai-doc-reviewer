# Тесты этапа 5: веб-интерфейс и статические файлы.
# Проверяются: главная страница, статические ресурсы, безопасность браузерного кода
# и сквозной пользовательский сценарий через существующий API (с моками GenAPI).

import json
from pathlib import Path

from app.services import reviews as reviews_service
from tests.ai_mocks import MOCKS

STATIC_DIR = Path(__file__).resolve().parent.parent / "app" / "static"
APP_JS_PATH = STATIC_DIR / "js" / "app.js"
INDEX_HTML_PATH = STATIC_DIR / "index.html"
README_PATH = Path(__file__).resolve().parent.parent / "README.md"
SPECS_PATH = Path(__file__).resolve().parent.parent / "tests_data" / "specs.jsonl"


def load_specs() -> list[dict]:
    with open(SPECS_PATH, encoding="utf-8") as file:
        return [json.loads(line) for line in file if line.strip()]


SPECS = load_specs()


# ---------------------------------------------------------------------------
# Главная страница и статические ресурсы
# ---------------------------------------------------------------------------


def test_root_page_contains_all_sections(client):
    """Главная страница содержит три раздела и подключение ресурсов."""
    response = client.get("/")
    assert response.status_code == 200
    html = response.text

    assert 'lang="ru"' in html
    assert "ИИ-рецензент документов и технических заданий" in html
    # Три раздела веб-панели: «Документы», «Рецензии», «Просмотр рецензии»
    for section_id in ("section-documents", "section-reviews", "section-analysis"):
        assert f'id="{section_id}"' in html
    for label in ("Документы", "Рецензии", "Просмотр рецензии"):
        assert label in html
    assert "/static/css/styles.css" in html
    assert "/static/js/app.js" in html


def test_sections_organization(client):
    """Порядок разделов и их содержимое соответствуют ТЗ.

    «Документы» — создание и список документов, запуск рецензии;
    «Рецензии» — список результатов с отметкой «Требует проверки»;
    «Просмотр рецензии» — подробный результат и экспорт.
    """
    response = client.get("/")
    html = response.text

    # Порядок разделов в навигации
    nav_order = [
        part for part in html.split("<nav")[1].split("</nav>")[0].split('data-section="')
    ][1:]
    nav_sections = [part.split('"')[0] for part in nav_order]
    assert nav_sections == ["documents", "reviews", "analysis"]

    # «Документы»: форма создания, список, счётчик символов
    documents_block = html.split('id="section-documents"')[1].split("</section>")[0]
    assert "document-form" in documents_block
    assert "documents-list" in documents_block
    assert "char-counter" in documents_block

    # «Рецензии»: фильтры, отметка «Требует проверки», список рецензий
    reviews_block = html.split('id="section-reviews"')[1].split("</section>")[0]
    assert "reviews-list" in reviews_block
    assert "filter-needs-review" in reviews_block
    assert "Требует проверки" in reviews_block

    # «Просмотр рецензии»: контейнер подробного результата
    analysis_block = html.split('id="section-analysis"')[1].split("</section>")[0]
    assert "analysis-container" in analysis_block


def test_review_detail_contains_all_fields_and_export():
    """Раздел «Просмотр рецензии» содержит все поля результата и экспорт JSON/CSV."""
    code = APP_JS_PATH.read_text(encoding="utf-8")
    # Все семь полей результата анализа отображаются
    for field in (
        "summary",
        "risks",
        "missing_requirements",
        "questions_to_client",
        "acceptance_criteria",
        "confidence",
        "needs_review",
    ):
        assert field in code
    # Экспорт JSON и CSV доступен в просмотре рецензии
    assert "/export?format=json" in code
    assert "/export?format=csv" in code
    assert "Скачать JSON" in code
    assert "Скачать CSV" in code


def test_static_css_served(client):
    """Файл стилей отдаётся."""
    response = client.get("/static/css/styles.css")
    assert response.status_code == 200
    assert "text/css" in response.headers["content-type"]
    assert "@media" in response.text  # адаптивность


def test_static_js_served(client):
    """Файл скрипта отдаётся."""
    response = client.get("/static/js/app.js")
    assert response.status_code == 200
    assert "javascript" in response.headers["content-type"]


# ---------------------------------------------------------------------------
# Безопасность браузерного кода
# ---------------------------------------------------------------------------


def test_browser_code_contains_no_secrets():
    """В браузерном коде нет ключей, токенов и обращений к GenAPI."""
    code = APP_JS_PATH.read_text(encoding="utf-8")
    lowered = code.lower()
    # Подстрока "sk-" встречается в слове "risk-", поэтому проверяем
    # только реальные префиксы ключей и служебные заголовки.
    for forbidden in ("genapi", "api.deepseek", "bearer ", "authorization",
                      "sk-proj", "sk-ant", "sk-or", "api_key", "apikey"):
        assert forbidden not in lowered, f"В браузерном коде найдено: {forbidden}"


def test_browser_code_does_not_use_innerhtml():
    """Пользовательский текст не вставляется через innerHTML.

    Упоминание в комментарии допустимо; проверяется отсутствие
    фактического обращения к свойству/методу.
    """
    code = APP_JS_PATH.read_text(encoding="utf-8")
    lowered = code.lower()
    assert ".innerhtml" not in lowered
    assert "outerhtml" not in lowered
    assert "document.write" not in lowered
    assert "eval(" not in lowered


def test_html_contains_no_inline_scripts_or_secrets():
    """В HTML нет встроенных скриптов с логикой и секретов."""
    html = INDEX_HTML_PATH.read_text(encoding="utf-8")
    # Единственный разрешённый тег script — подключение внешнего app.js.
    without_external = html.replace('<script src="/static/js/app.js" defer></script>', "")
    assert "<script" not in without_external.lower()
    lowered = html.lower()
    for forbidden in ("genapi", "bearer ", "sk-proj", "sk-ant", "api.deepseek", "api_key"):
        assert forbidden not in lowered


def test_readme_contains_test_documents_table():
    """README содержит таблицу по всем 10 тестовым ТЗ из tests_data/specs.jsonl."""
    readme = README_PATH.read_text(encoding="utf-8")
    # Заголовки таблицы присутствуют
    assert "Тестовые документы" in readme
    assert "tests_data/specs.jsonl" in readme
    assert "Ожидаемый `needs_review`" in readme

    # В таблице перечислены все 10 тестовых ТЗ
    for title in (
        "ТЗ на разработку портала самообслуживания клиентов ЖКХ",
        "ТЗ на мобильное приложение доставки еды",
        "ТЗ на интеграцию CRM с 1С:Бухгалтерия",
        "ТЗ на миграцию базы данных с Oracle на PostgreSQL",
        "ТЗ на систему отчётности отдела продаж",
        "ТЗ на автоматизацию согласования внутренних заявок",
        "ТЗ на сайт компании",
        "ТЗ на автоматизацию бизнес-процессов",
        "ТЗ на корпоративный портал (противоречивые сроки и нагрузка)",
        "ТЗ на систему обработки заявок (противоречивые технологии)",
    ):
        assert title in readme

    # Ожидаемые коды причин ручной проверки упомянуты
    assert "TOO_VAGUE_INPUT" in readme
    assert "CONTRADICTORY_INPUT" in readme
    assert "INVALID_JSON" in readme


def test_browser_code_uses_only_documented_endpoints():
    """Скрипт обращается только к реализованным эндпоинтам API."""
    code = APP_JS_PATH.read_text(encoding="utf-8")
    for endpoint in ("/documents", "/reviews", "/health"):
        assert endpoint in code
    assert "/export?format=json" in code
    assert "/export?format=csv" in code


# ---------------------------------------------------------------------------
# Защита от повторного запуска анализа
# ---------------------------------------------------------------------------


def test_double_run_guard_present():
    """В коде есть защита от повторного запуска анализа (busyDocuments)."""
    code = APP_JS_PATH.read_text(encoding="utf-8")
    assert "busyDocuments" in code
    assert "state.busyDocuments.has(documentId)" in code


# ---------------------------------------------------------------------------
# Сквозной пользовательский сценарий через API (с моками GenAPI)
# ---------------------------------------------------------------------------


def test_user_scenario_end_to_end(client, monkeypatch):
    """Сценарий: создание → просмотр → анализ → результат → история → фильтр → экспорт.

    Реальные обращения к GenAPI не выполняются: call_genapi подменяется.
    """
    spec = SPECS[0]

    def fake_call(text: str) -> str:
        return json.dumps(MOCKS[spec["title"]], ensure_ascii=False)

    monkeypatch.setattr(reviews_service, "call_genapi", fake_call)

    # Создание документа
    created = client.post("/documents", json={"title": spec["title"], "text": spec["text"]})
    assert created.status_code == 201
    document_id = created.json()["id"]

    # Список документов и просмотр полного текста
    documents = client.get("/documents").json()
    assert any(item["id"] == document_id for item in documents)
    full = client.get(f"/documents/{document_id}")
    assert full.status_code == 200
    assert full.json()["text"] == spec["text"]

    # Запуск анализа и отображение результата
    review = client.post(f"/documents/{document_id}/review")
    assert review.status_code == 201
    review_data = review.json()
    assert review_data["status"] == "completed"
    assert review_data["needs_review"] is False
    assert len(review_data["review_json"]["risks"]) >= 3
    assert len(review_data["review_json"]["acceptance_criteria"]) >= 5

    # История рецензий и фильтр по документу
    history = client.get("/reviews").json()
    assert any(item["id"] == review_data["id"] for item in history)
    filtered = client.get(f"/reviews?document_id={document_id}&needs_review=false").json()
    assert [item["id"] for item in filtered] == [review_data["id"]]
    filtered_review = client.get("/reviews?needs_review=true").json()
    assert review_data["id"] not in [item["id"] for item in filtered_review]

    # Подробный результат
    detail = client.get(f"/reviews/{review_data['id']}")
    assert detail.status_code == 200
    assert detail.json()["review_json"] == review_data["review_json"]

    # Экспорт JSON и CSV
    json_export = client.get(f"/reviews/{review_data['id']}/export?format=json")
    assert json_export.status_code == 200
    assert json_export.json()["document_title"] == spec["title"]

    csv_export = client.get(f"/reviews/{review_data['id']}/export?format=csv")
    assert csv_export.status_code == 200
    assert csv_export.content.startswith(b"\xef\xbb\xbf")
    assert spec["title"].encode("utf-8") in csv_export.content


def test_user_scenario_shows_analysis_error(client, monkeypatch):
    """Сценарий ошибки: анализ завершается ошибкой, результат не выглядит успешным."""
    from app.ai.client import GenAPIError

    spec = SPECS[0]

    def fake_call(text: str) -> str:
        raise GenAPIError("GenAPI вернул HTTP-ошибку со статусом 500")

    monkeypatch.setattr(reviews_service, "call_genapi", fake_call)

    document_id = client.post(
        "/documents", json={"title": spec["title"], "text": spec["text"]}
    ).json()["id"]
    review = client.post(f"/documents/{document_id}/review")
    assert review.status_code == 201
    data = review.json()
    assert data["status"] == "error"
    assert data["needs_review"] is True
    assert data["error"] == "AI_API_ERROR"
    assert data["reason_codes"] == ["AI_API_ERROR"]
