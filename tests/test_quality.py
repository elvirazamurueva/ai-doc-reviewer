# Тесты модуля контроля качества и строгой схемы результата ИИ.

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.quality.checks import (
    REASON_CONTRADICTORY_INPUT,
    REASON_LOW_CONFIDENCE,
    REASON_TOO_VAGUE_INPUT,
    count_measurable_criteria,
    detect_contradictions,
    detect_vague_input,
    run_quality_checks,
)
from app.schemas.review import AIReviewResult

SPECS_PATH = Path(__file__).resolve().parent.parent / "tests_data" / "specs.jsonl"
SCHEMA_PATH = Path(__file__).resolve().parent.parent / "docs" / "AI_REVIEW_SCHEMA.json"


def load_specs() -> list[dict]:
    with open(SPECS_PATH, encoding="utf-8") as file:
        return [json.loads(line) for line in file if line.strip()]


SPECS = load_specs()
NORMAL_SPECS = SPECS[:6]
VAGUE_SPECS = SPECS[6:8]
CONTRADICTORY_SPECS = SPECS[8:10]


def valid_result(**overrides) -> AIReviewResult:
    """Корректный результат ИИ для тестов."""
    base = dict(
        summary="Краткое содержание документа.",
        risks=[
            {"severity": "medium", "description": "Риск 1: не описана интеграция."},
            {"severity": "medium", "description": "Риск 2: не определена нагрузка."},
            {"severity": "low", "description": "Риск 3: нет требований к резервному копированию."},
        ],
        missing_requirements=["Требования к нагрузке"],
        questions_to_client=["Какая нагрузка ожидается?"],
        acceptance_criteria=[
            "Пользователь регистрируется и получает доступ.",
            "Система возвращает статус заказа.",
            "Отчёт выгружается в формате XLSX.",
            "Количество записей совпадает с эталоном.",
            "Время ответа не более 2 секунд.",
        ],
        confidence="high",
        needs_review=False,
    )
    base.update(overrides)
    return AIReviewResult(**base)


# ---------------------------------------------------------------------------
# Схема результата ИИ
# ---------------------------------------------------------------------------


def test_schema_matches_ai_review_schema_json():
    """Pydantic-схема содержит ровно семь полей из docs/AI_REVIEW_SCHEMA.json."""
    with open(SCHEMA_PATH, encoding="utf-8") as file:
        schema = json.load(file)
    properties = AIReviewResult.model_json_schema()["properties"]
    assert set(properties) == set(schema["properties"])
    assert len(properties) == 7


def test_result_rejects_extra_fields():
    """Дополнительные поля в ответе ИИ запрещены."""
    payload = {
        "summary": "Текст",
        "risks": [],
        "missing_requirements": [],
        "questions_to_client": [],
        "acceptance_criteria": [],
        "confidence": "high",
        "needs_review": False,
        "reason_codes": ["AI_API_ERROR"],  # служебное поле — не допускается
    }
    with pytest.raises(ValidationError):
        AIReviewResult.model_validate(payload)


def test_result_rejects_invalid_severity_and_confidence():
    """Недопустимые severity и confidence отклоняются."""
    with pytest.raises(ValidationError):
        AIReviewResult.model_validate(
            {
                "summary": "Текст",
                "risks": [{"severity": "critical", "description": "Риск"}],
                "missing_requirements": [],
                "questions_to_client": [],
                "acceptance_criteria": [],
                "confidence": "high",
                "needs_review": False,
            }
        )
    with pytest.raises(ValidationError):
        AIReviewResult.model_validate(
            {
                "summary": "Текст",
                "risks": [],
                "missing_requirements": [],
                "questions_to_client": [],
                "acceptance_criteria": [],
                "confidence": "very-high",
                "needs_review": False,
            }
        )


# ---------------------------------------------------------------------------
# Эвристики на тестовых документах
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("spec", NORMAL_SPECS)
def test_normal_specs_have_no_vague_or_contradictions(spec):
    """Нормальные ТЗ не дают ложных срабатываний правил."""
    assert detect_vague_input(spec["text"]) == []
    assert detect_contradictions(spec["text"]) == []


@pytest.mark.parametrize("spec", VAGUE_SPECS)
def test_vague_specs_detected(spec):
    """Неопределённые ТЗ распознаются."""
    assert detect_vague_input(spec["text"])


@pytest.mark.parametrize("spec", CONTRADICTORY_SPECS)
def test_contradictory_specs_detected(spec):
    """Противоречивые ТЗ распознаются."""
    assert detect_contradictions(spec["text"])


def test_short_concrete_text_is_not_flagged():
    """Короткий, но конкретный текст не считается неопределённым."""
    text = "Система должна принимать заявки. Срок обработки — не более 2 часов. Отчёт в формате CSV."
    assert detect_vague_input(text) == []
    assert detect_contradictions(text) == []


# ---------------------------------------------------------------------------
# Правила контроля качества
# ---------------------------------------------------------------------------


def test_normal_result_passes_quality_control():
    """Качественный результат проходит без кодов причин."""
    outcome = run_quality_checks(valid_result(), NORMAL_SPECS[0]["text"])
    assert outcome.needs_review is False
    assert outcome.status == "completed"
    assert outcome.reason_codes == []


def test_contradiction_adds_high_risk_and_questions():
    """Противоречия: высокий риск, код CONTRADICTORY_INPUT, не менее 3 вопросов."""
    spec = CONTRADICTORY_SPECS[0]
    result = valid_result(needs_review=False)
    outcome = run_quality_checks(result, spec["text"])
    assert outcome.needs_review is True
    assert REASON_CONTRADICTORY_INPUT in outcome.reason_codes
    assert any(risk.severity == "high" for risk in outcome.result.risks)
    assert len(outcome.result.questions_to_client) >= 3


def test_vague_input_triggers_manual_review():
    """Неопределённый вход: TOO_VAGUE_INPUT и не менее 3 вопросов."""
    spec = VAGUE_SPECS[0]
    result = valid_result(needs_review=False)
    outcome = run_quality_checks(result, spec["text"])
    assert outcome.needs_review is True
    assert REASON_TOO_VAGUE_INPUT in outcome.reason_codes
    assert len(outcome.result.questions_to_client) >= 3


def test_low_confidence_triggers_manual_review():
    """confidence=low: код LOW_CONFIDENCE."""
    outcome = run_quality_checks(valid_result(confidence="low"), NORMAL_SPECS[0]["text"])
    assert outcome.needs_review is True
    assert REASON_LOW_CONFIDENCE in outcome.reason_codes


def test_model_needs_review_without_reasons_gets_low_confidence_code():
    """Модель запросила ручную проверку без кодов — присваивается LOW_CONFIDENCE."""
    outcome = run_quality_checks(valid_result(needs_review=True), NORMAL_SPECS[0]["text"])
    assert outcome.needs_review is True
    assert REASON_LOW_CONFIDENCE in outcome.reason_codes


def test_insufficient_content_is_not_a_successful_review():
    """Мало рисков или критериев — результат не выдаётся за успешную рецензию."""
    weak = valid_result(
        risks=[{"severity": "low", "description": "Единственный риск."}],
        acceptance_criteria=["Работает хорошо."],
    )
    outcome = run_quality_checks(weak, NORMAL_SPECS[0]["text"])
    assert outcome.needs_review is True
    assert REASON_LOW_CONFIDENCE in outcome.reason_codes


def test_non_measurable_criteria_counted_correctly():
    """Неизмеримый критерий не считается проверяемым."""
    assert count_measurable_criteria(["Работает хорошо.", "Всё удобно."]) == 0
    assert count_measurable_criteria(["Время ответа не более 2 секунд."]) == 1


def test_questions_deduplicated_and_at_least_three():
    """Вопросы не дублируются и их не менее трёх."""
    spec = CONTRADICTORY_SPECS[1]
    result = valid_result(
        needs_review=False,
        questions_to_client=["Уточните требования."],
    )
    outcome = run_quality_checks(result, spec["text"])
    questions = outcome.result.questions_to_client
    assert len(questions) == len(set(questions))
    assert len(questions) >= 3
