# Модуль контроля качества рецензий.
# Правила применяются к исходному тексту ТЗ и к ответу модели.
# Противоречия определяются по контексту (пары взаимосвязанных утверждений),
# а не по отдельным ключевым словам. Короткий текст сам по себе не считается
# плохим ТЗ: оценивается содержательность.

import re
from dataclasses import dataclass

from app.schemas.review import AIReviewResult, Risk

# Коды причин ручной проверки (docs/ARCHITECTURE.md)
REASON_LOW_CONFIDENCE = "LOW_CONFIDENCE"
REASON_TOO_VAGUE_INPUT = "TOO_VAGUE_INPUT"
REASON_CONTRADICTORY_INPUT = "CONTRADICTORY_INPUT"
REASON_INVALID_JSON = "INVALID_JSON"
REASON_AI_API_ERROR = "AI_API_ERROR"

# Минимальные требования к результату для «нормальных» документов
MIN_RISKS_FOR_SUCCESS = 3
MIN_ACCEPTANCE_CRITERIA_FOR_SUCCESS = 5
MIN_MEASURABLE_CRITERIA_FOR_SUCCESS = 3
MIN_QUESTIONS_FOR_MANUAL_REVIEW = 3

# ---------------------------------------------------------------------------
# Эвристики неопределённого входа
# ---------------------------------------------------------------------------

VAGUE_PATTERNS = [
    r"красив\w*", r"удобн\w*", r"современн\w*", r"стильн\w*", r"качественн\w*",
    r"как у конкурент\w*", r"вс[её] необходим\w*", r"обсудим позже",
    r"обсудим на встрече", r"подробности обсудим", r"быстро и над[её]жно",
    r"лучше\b", r"и т\.?\s?п\.", r"и так далее", r"проч\w*\s+требован\w*",
    r"при необходимости", r"по желанию", r"что-нибудь", r"что-то\b",
]
VAGUE_RE = re.compile("|".join(VAGUE_PATTERNS), re.IGNORECASE)

REQUIREMENT_MARKERS = [
    r"должен", r"должна", r"должно", r"должны", r"требует", r"требован\w*",
    r"не более", r"не менее", r"не позднее", r"не раньше", r"обязател\w*",
    r"формат", r"роли", r"интеграц\w*", r"ограничен\w*", r"статус\w*",
    r"алгоритм", r"сценари\w*", r"экспорт", r"отчёт\w*", r"раздел\w*",
]
REQUIREMENT_RE = re.compile("|".join(REQUIREMENT_MARKERS), re.IGNORECASE)

DIGIT_RE = re.compile(r"\d")

# Короткий текст с признаками «рыбы» (мало содержательных требований)
SHORT_TEXT_LIMIT = 200

VAGUE_QUESTIONS = [
    "Какие измеримые требования предъявляются к результату? Перечислите их с числовыми показателями.",
    "Какие функциональные требования, роли пользователей и разделы должны быть включены в техническое задание?",
    "Какие ограничения по срокам, форматам и объёму работ являются обязательными для исполнения?",
    "Какие критерии приёмки подтвердят, что работа выполнена и принята заказчиком?",
]

FALLBACK_QUESTIONS = [
    "Уточните, какие требования считаются обязательными, а какие — желательными.",
    "Уточните, какие разделы технического задания требуют первоочередной ручной проверки.",
    "Подтвердите, какие ограничения и допущения необходимо учесть при выполнении работ.",
]


@dataclass
class VagueIssue:
    """Проблема неопределённости исходного текста."""

    description: str
    question: str


def detect_vague_input(text: str) -> list[VagueIssue]:
    """Выявляет неопределённые и сырые формулировки, нехватку измеримых требований.

    Короткий текст сам по себе не приводит к решению: анализируется содержимое.
    """
    issues: list[VagueIssue] = []
    vague_hits = len(VAGUE_RE.findall(text))
    digit_hits = len(DIGIT_RE.findall(text))
    requirement_hits = len(REQUIREMENT_RE.findall(text))

    # Явные размытые формулировки при отсутствии измеримых требований
    if vague_hits >= 2 and digit_hits == 0 and requirement_hits < 3:
        issues.append(
            VagueIssue(
                description=(
                    "Документ содержит размытые формулировки без измеримых требований "
                    f"(признаков неопределённости: {vague_hits})."
                ),
                question=VAGUE_QUESTIONS[0],
            )
        )
    elif vague_hits >= 2 and requirement_hits < 3:
        issues.append(
            VagueIssue(
                description="В документе мало конкретных требований: преобладают общие формулировки.",
                question=VAGUE_QUESTIONS[1],
            )
        )

    # Короткий текст без требований и без измеримых показателей
    if len(text) < SHORT_TEXT_LIMIT and digit_hits == 0 and requirement_hits < 2:
        issues.append(
            VagueIssue(
                description="Текст слишком короткий и не содержит достаточных требований для анализа.",
                question=VAGUE_QUESTIONS[2],
            )
        )

    return issues


# ---------------------------------------------------------------------------
# Эвристики противоречий (контекстные)
# ---------------------------------------------------------------------------

SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")
DURATION_RE = re.compile(
    r"(\d+)\s*(дн[а-яё]*|недел[а-яё]*|месяц[а-яё]*|год[а-яё]*|лет)", re.IGNORECASE
)
DEADLINE_CONTEXT_RE = re.compile(
    r"(срок|заверш|длит|ввод[а-яё]* в эксплуатац|запланир|реализац|этап|сдач|готовност)",
    re.IGNORECASE,
)
TOTAL_CONTEXT_RE = re.compile(
    r"(проект|реализац|ввод[а-яё]* в эксплуатац|полн|итог|сдач)", re.IGNORECASE
)
STAGE_CONTEXT_RE = re.compile(r"этап", re.IGNORECASE)

LOAD_RE = re.compile(
    r"(\d[\d\s\u00a0]*)\s*(?:одновременн\w*|одновременно\s+пользовател)", re.IGNORECASE
)

DB_TECHS = [
    ("PostgreSQL", re.compile(r"PostgreSQL", re.IGNORECASE)),
    ("MySQL", re.compile(r"MySQL", re.IGNORECASE)),
    ("MongoDB", re.compile(r"MongoDB", re.IGNORECASE)),
    ("Oracle", re.compile(r"Oracle", re.IGNORECASE)),
    ("MS SQL", re.compile(r"MS SQL|MSSQL|Microsoft SQL", re.IGNORECASE)),
    ("SQLite", re.compile(r"SQLite", re.IGNORECASE)),
]
EXCLUSIVE_RE = re.compile(
    r"(только|не допускается|не допускают|запрещ|исключительно|единственн)", re.IGNORECASE
)
STORAGE_RE = re.compile(r"(храни|хранени|СУБД|баз[аыу]? данных|\bБД\b)", re.IGNORECASE)

FRAMEWORKS = [
    ("React", re.compile(r"\bReact\b", re.IGNORECASE)),
    ("Django", re.compile(r"\bDjango\b", re.IGNORECASE)),
    ("Vue", re.compile(r"\bVue(?:\.js)?\b", re.IGNORECASE)),
    ("Angular", re.compile(r"\bAngular\b", re.IGNORECASE)),
    ("FastAPI", re.compile(r"\bFastAPI\b", re.IGNORECASE)),
    ("Spring", re.compile(r"\bSpring\b", re.IGNORECASE)),
    ("Laravel", re.compile(r"\bLaravel\b", re.IGNORECASE)),
    ("Svelte", re.compile(r"\bSvelte\b", re.IGNORECASE)),
]
FRAMEWORK_BAN_RE = re.compile(
    r"(без использования|без применения|не использовать|не допускается использование|"
    r"запрещ\w* использование|не должны использоваться)",
    re.IGNORECASE,
)
FRAMEWORK_CONTEXT_RE = re.compile(
    r"(фреймворк|библиотек|фронтенд|frontend|интерфейс)", re.IGNORECASE
)

# Разные значения одного параметра считаются противоречием, если различаются
# более чем в два раза (иначе это может быть план этапов)
CONTRADICTION_DURATION_RATIO = 2.0


@dataclass
class ContradictionIssue:
    """Обнаруженное противоречие требований."""

    kind: str
    description: str
    question: str


def _split_sentences(text: str) -> list[str]:
    return [part.strip() for part in SENTENCE_SPLIT_RE.split(text) if part.strip()]


def _normalize_duration(number: int, unit: str) -> int:
    """Приводит срок к дням."""
    unit = unit.lower()
    if unit.startswith("дн"):
        return number
    if unit.startswith("недел"):
        return number * 7
    if unit.startswith("месяц"):
        return number * 30
    return number * 365


def _detect_duration_contradictions(sentences: list[str]) -> list[ContradictionIssue]:
    """Сроки реализации: разные значения общего срока проекта."""
    total_claims: list[tuple[int, str, str]] = []
    stage_claims: list[tuple[int, str, str]] = []

    for sentence in sentences:
        if not DEADLINE_CONTEXT_RE.search(sentence):
            continue
        is_total = bool(TOTAL_CONTEXT_RE.search(sentence))
        is_stage = bool(STAGE_CONTEXT_RE.search(sentence))
        for match in DURATION_RE.finditer(sentence):
            days = _normalize_duration(int(match.group(1)), match.group(2))
            fragment = f"{match.group(1)} {match.group(2)}"
            if is_total:
                total_claims.append((days, fragment, sentence))
            elif is_stage:
                stage_claims.append((days, fragment, sentence))

    issues: list[ContradictionIssue] = []
    distinct_days = sorted({days for days, _, _ in total_claims})
    if len(distinct_days) > 1 and distinct_days[-1] >= distinct_days[0] * CONTRADICTION_DURATION_RATIO:
        fragments = sorted({fragment for _, fragment, _ in total_claims})
        issues.append(
            ContradictionIssue(
                kind="duration",
                description=(
                    "Противоречие в сроках реализации: в документе указаны разные сроки "
                    f"({', '.join(fragments)})."
                ),
                question=(
                    "Какой срок реализации проекта является окончательным и какие сроки "
                    "предполагаются для отдельных этапов?"
                ),
            )
        )

    # Длительность этапа не может превышать общий срок проекта
    if stage_claims and total_claims:
        min_total = min(days for days, _, _ in total_claims)
        max_stage = max(days for days, _, _ in stage_claims)
        if max_stage > min_total:
            issues.append(
                ContradictionIssue(
                    kind="stage_duration",
                    description=(
                        "Противоречие в планировании: длительность этапа превышает общий срок проекта."
                    ),
                    question=(
                        "Как соотносятся длительность этапов и общий срок проекта? "
                        "Уточните план-график работ."
                    ),
                )
            )

    return issues


def _detect_load_contradictions(text: str) -> list[ContradictionIssue]:
    """Расчётная нагрузка: разные значения одновременных пользователей."""
    values = {int(re.sub(r"\D", "", m.group(1))) for m in LOAD_RE.finditer(text)}
    values = {v for v in values if v > 0}
    if len(values) > 1:
        return [
            ContradictionIssue(
                kind="load",
                description=(
                    "Противоречие в требованиях к нагрузке: указаны разные значения "
                    f"одновременных пользователей ({', '.join(str(v) for v in sorted(values))})."
                ),
                question=(
                    "Какая расчётная одновременная нагрузка на систему является целевой "
                    "и какие требования предъявляются к инфраструктуре?"
                ),
            )
        ]
    return []


def _detect_storage_contradictions(sentences: list[str]) -> list[ContradictionIssue]:
    """Хранилище: исключительное требование к СУБД и требование хранить данные в другой СУБД."""
    exclusive_techs: set[str] = set()
    storage_techs: set[str] = set()

    for sentence in sentences:
        found = {name for name, pattern in DB_TECHS if pattern.search(sentence)}
        if not found:
            continue
        if STORAGE_RE.search(sentence):
            storage_techs |= found
        if EXCLUSIVE_RE.search(sentence) and STORAGE_RE.search(sentence):
            exclusive_techs |= found

    conflicts = storage_techs - exclusive_techs
    if exclusive_techs and conflicts:
        return [
            ContradictionIssue(
                kind="storage",
                description=(
                    "Противоречие в требованиях к хранению данных: требуется только "
                    f"«{', '.join(sorted(exclusive_techs))}», но данные предписано хранить "
                    f"в «{', '.join(sorted(conflicts))}»."
                ),
                question=(
                    "Какая СУБД должна использоваться для хранения данных и вложений, "
                    "с учётом ограничения «только одна СУБД»?"
                ),
            )
        ]
    return []


def _detect_framework_contradictions(sentences: list[str]) -> list[ContradictionIssue]:
    """Запрет сторонних фреймворков/библиотек при требовании конкретных технологий."""
    banned = False
    mentioned: set[str] = set()

    for sentence in sentences:
        found = {name for name, pattern in FRAMEWORKS if pattern.search(sentence)}
        if FRAMEWORK_BAN_RE.search(sentence) and FRAMEWORK_CONTEXT_RE.search(sentence):
            banned = True
        if found:
            mentioned |= found

    if banned and mentioned:
        return [
            ContradictionIssue(
                kind="framework",
                description=(
                    "Противоречие в ограничениях разработки: запрещено использование сторонних "
                    f"фреймворков и библиотек, но указаны «{', '.join(sorted(mentioned))}»."
                ),
                question=(
                    "Допускается ли использование указанных фреймворков и библиотек, "
                    "или требование о запрете сторонних технологий является обязательным?"
                ),
            )
        ]
    return []


def detect_contradictions(text: str) -> list[ContradictionIssue]:
    """Выявляет внутренние противоречия требований с учётом контекста."""
    sentences = _split_sentences(text)
    issues: list[ContradictionIssue] = []
    issues.extend(_detect_duration_contradictions(sentences))
    issues.extend(_detect_load_contradictions(text))
    issues.extend(_detect_storage_contradictions(sentences))
    issues.extend(_detect_framework_contradictions(sentences))
    return issues


# ---------------------------------------------------------------------------
# Проверка содержательности результата модели
# ---------------------------------------------------------------------------

MEASURABLE_RE = re.compile(
    r"(\d|не более|не менее|не позднее|совпада|равн|отобража|возвраща|содержит|"
    r"доступн|закрыва|созда|изменя|блокиру|подтвержда|проверя|формат|в течение|"
    r"статус|видит|получает|переда\w*|согласует|отклоняет|уведомл|регистрир|"
    r"оформля|управля|выгружа|строится|запускает|выполня|фиксиру|помеча|повторя|"
    r"перенос|сверк|откат|открыва|показыва|хранит|принимает)",
    re.IGNORECASE,
)


def count_measurable_criteria(criteria: list[str]) -> int:
    """Считает проверяемые (измеримые) критерии приёмки."""
    return sum(1 for criterion in criteria if MEASURABLE_RE.search(criterion))


@dataclass
class QualityOutcome:
    """Итог применения правил контроля качества."""

    result: AIReviewResult
    reason_codes: list[str]
    needs_review: bool
    status: str  # completed | needs_review


def run_quality_checks(result: AIReviewResult, text: str) -> QualityOutcome:
    """Применяет правила контроля качества к результату модели.

    Возвращает обновлённый результат, коды причин и статус рецензии.
    """
    reasons: list[str] = []
    questions = list(result.questions_to_client)
    risks = list(result.risks)

    def add_reason(code: str) -> None:
        if code not in reasons:
            reasons.append(code)

    vague_issues = detect_vague_input(text)
    contradiction_issues = detect_contradictions(text)

    # 1. Неопределённый вход
    if vague_issues:
        add_reason(REASON_TOO_VAGUE_INPUT)
        for issue in vague_issues:
            questions.append(issue.question)

    # 2. Противоречия: как минимум один риск высокой критичности
    if contradiction_issues:
        add_reason(REASON_CONTRADICTORY_INPUT)
        for issue in contradiction_issues:
            questions.append(issue.question)
        if not any(risk.severity == "high" for risk in risks):
            for issue in contradiction_issues:
                risks.append(Risk(severity="high", description=issue.description))

    # 3. Низкая уверенность модели
    if result.confidence == "low":
        add_reason(REASON_LOW_CONFIDENCE)

    # 4. Модель сама запросила ручную проверку
    if result.needs_review and not reasons:
        add_reason(REASON_LOW_CONFIDENCE)

    # 5. Содержательность результата: Pydantic-валидность недостаточна
    if not reasons:
        insufficient = (
            len(risks) < MIN_RISKS_FOR_SUCCESS
            or len(result.acceptance_criteria) < MIN_ACCEPTANCE_CRITERIA_FOR_SUCCESS
            or count_measurable_criteria(result.acceptance_criteria)
            < MIN_MEASURABLE_CRITERIA_FOR_SUCCESS
        )
        if insufficient:
            add_reason(REASON_LOW_CONFIDENCE)

    needs_review = bool(reasons) or result.needs_review

    if needs_review:
        questions = _ensure_min_questions(questions, result)

    updated = result.model_copy(
        update={
            "risks": risks,
            "questions_to_client": questions,
            "needs_review": needs_review,
        }
    )

    return QualityOutcome(
        result=updated,
        reason_codes=reasons,
        needs_review=needs_review,
        status="needs_review" if needs_review else "completed",
    )


def _ensure_min_questions(
    questions: list[str], result: AIReviewResult
) -> list[str]:
    """Гарантирует не менее MIN_QUESTIONS_FOR_MANUAL_REVIEW содержательных вопросов."""
    cleaned = [question.strip() for question in questions if question.strip()]
    # Дедупликация с сохранением порядка
    cleaned = list(dict.fromkeys(cleaned))

    # Вопросы из недостающих требований
    for requirement in result.missing_requirements:
        if len(cleaned) >= MIN_QUESTIONS_FOR_MANUAL_REVIEW:
            break
        cleaned.append(f"Уточните требование: {requirement}")

    for fallback in FALLBACK_QUESTIONS:
        if len(cleaned) >= MIN_QUESTIONS_FOR_MANUAL_REVIEW:
            break
        cleaned.append(fallback)

    return cleaned
