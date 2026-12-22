"""Валидатор инвариантов института И1–И8 (FR-20, S-13). Чистый домен.

Модуль не импортирует Django и ORM: проверки принимают снимки конфигурации
и операций (dataclass-ы ниже) и возвращают структурированные нарушения
``Violation`` (код, инвариант, сообщение, поле). Нарушение — стоп и
эскалация человеку: сервисные хуки вызывают ``ensure_valid(...)`` и бросают
``InvariantViolation`` до записи в БД. Валидатор ничего не «исправляет» и
не подменяет конфигурацию.

Хуки (см. ``institute.domain.services``):
- ``validate_grant`` — перед выдачей/аттестацией скилла (И6, И4);
- ``validate_task_submission`` — перед постановкой задачи (И1, И4, И6–И8);
- ``validate_finding`` — перед сохранением находки (И1–И4);
- ``validate_tool_call`` — перед вызовом инструмента/LLM (И7);
- ``validate_outbound`` — перед выпуском чего-либо за пределы института (И5);
- ``validate_agent_action`` — для любого агентского действия (И1).

Инварианты:
- И1: агент не меняет статусы Issue/Document/вердикты; change_status
  должности всегда ``none``; неизвестное агентское действие запрещено.
- И2: верификатор — отдельная инструкция/шаг и чистый контекст без
  черновика сборщика.
- И3: вывод о соответствии требует дословной цитаты, реквизитов НТД
  (документ, пункт, редакция), места (страница/раздел) и целого хэша.
- И4: зафиксированы версия скилла, шаг/промпт-версия и модель.
- И5: исходящий артефакт подписан человеком (имя + роль).
- И6: выдача — только на утверждённую аттестованную версию скилла и
  своим eval_ref; одна активная выдача на «должность × код скилла»; задача
  исполняется только по действующей выдаче.
- И7: инструменты выданы должности явно; по умолчанию доступа нет;
  CAD/BIM-инструменты в боевом режиме требуют человека-валидатора.
- И8: у должности заданы лимиты стоимости/времени/параллелизма; оценка
  задачи и фактическое потребление не превышают лимит.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from institute.domain.citation import (
    CITATION_PROBLEMS,
    Citation,
    citation_problems,
    ocr_is_noisy,
)
from institute.domain.findings import (
    CANDIDATE_STATUSES,
    CONCLUSIVE_STATUSES,
    FindingDraft,
    reconcile_candidate,
)

#: Человекочитаемые названия инвариантов (для сообщений/отчётов).
INVARIANT_TITLES: dict[str, str] = {
    'I1': 'Агент не изменяет статусы проектных данных',
    'I2': 'Независимая проверка в чистом контексте по отдельной инструкции',
    'I3': 'Вывод невозможен без цитаты и реквизитов НТД',
    'I4': 'Зафиксированы версии скилла, шага и модель',
    'I5': 'Всё, что покидает институт, подписывает человек',
    'I6': 'Одна инструкция — много должностей; версия + аттестация',
    'I7': 'Инструменты выданы явно; по умолчанию deny/dry-run',
    'I8': 'Лимиты стоимости, времени и параллелизма; превышение — стоп',
}

POSITION_STATUSES = ('active', 'trainee', 'archived')
SKILL_STATUSES = ('draft', 'approved', 'retired')
SKILL_STEP_KINDS = ('deterministic', 'llm')
GRANT_STATUSES = ('pending', 'active', 'revoked', 'archived')
TOOL_MODES = ('dry_run', 'live')


@dataclass(frozen=True)
class Violation:
    """Структурированное нарушение инварианта."""

    code: str
    invariant: str
    message: str
    field: str = ''

    def as_dict(self) -> dict:
        return {
            'code': self.code,
            'invariant': self.invariant,
            'message': self.message,
            'field': self.field,
        }


class InvariantViolation(Exception):
    """Стоп-исключение валидатора: операция/конфигурация нарушает инвариант."""

    def __init__(self, violations):
        self.violations = tuple(violations)
        super().__init__(
            '; '.join(
                f'[{v.invariant}] {v.code}: {v.message}' for v in self.violations
            ),
        )

    @property
    def codes(self) -> tuple[str, ...]:
        return tuple(v.code for v in self.violations)

    def as_list(self) -> list[dict]:
        return [v.as_dict() for v in self.violations]


def ensure_valid(violations) -> None:
    """Бросает ``InvariantViolation``, если передан список непуст."""
    violations = list(violations)
    if violations:
        raise InvariantViolation(violations)


def _text(value) -> str:
    return (value or '').strip()


def _as_decimal(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None


# --------------------------------------------------------------------------
# Снимки конфигурации реестров
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class PositionConfig:
    """Снимок карточки должности (Position)."""

    code: str
    status: str = 'active'
    primary_model: str = ''
    fallback_model: str = ''
    change_status: str = 'none'
    propose_artifacts: tuple[str, ...] = ()
    tools: tuple[str, ...] = ()
    task_cost_limit: Decimal | None = None
    task_time_limit_seconds: int | None = None
    parallel_tasks: int | None = None


@dataclass(frozen=True)
class SkillStepConfig:
    """Снимок шага скилла (версия шага — ``prompt_ref`` для модельного шага)."""

    step_id: str
    kind: str = 'llm'
    action: str = ''
    prompt_ref: str = ''
    tools: tuple[str, ...] = ()
    requires_citations: bool = False


@dataclass(frozen=True)
class SkillConfig:
    """Снимок конкретной версии скилла (Skill + SkillStep)."""

    code: str
    version: int
    status: str = 'draft'
    owner: str = ''
    eval_ref: str = ''
    steps: tuple[SkillStepConfig, ...] = ()


@dataclass(frozen=True)
class GrantConfig:
    """Снимок выдачи скилла должности (SkillGrant)."""

    position_code: str
    skill_code: str
    skill_version: int
    status: str = 'pending'
    granted_by: str = ''
    attested_at: object | None = None
    attested_by: str = ''
    attestation_ref: str = ''
    eval_ref: str = ''


# --------------------------------------------------------------------------
# Снимки операций
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class VerificationConfig:
    """Параметры независимой проверки (И2)."""

    collector_skill: str = ''
    collector_step: str = ''
    verifier_skill: str = ''
    verifier_step: str = ''
    verifier_instruction_ref: str = ''
    context_inherits_collector_draft: bool = False


@dataclass(frozen=True)
class AgentAction:
    """Агентское действие: по умолчанию разрешены только безопасные имена."""

    name: str
    changes_issue_status: bool = False
    changes_document: bool = False
    creates_document_version: bool = False
    changes_verdict: bool = False


@dataclass(frozen=True)
class ToolCall:
    """Вызов инструмента (И7): режим по умолчанию — dry-run."""

    tool: str
    mode: str = 'dry_run'
    human_validator: str = ''


@dataclass(frozen=True)
class TaskSubmission:
    """Постановка задачи сверки (И1, И4, И6–И8)."""

    position: PositionConfig
    skill: SkillConfig
    grant: GrantConfig | None = None
    model: str = ''
    tools: tuple[str, ...] = ()
    estimated_cost: Decimal | int | float | str = Decimal('0')
    estimated_duration_seconds: int = 0
    running_tasks: int = 0


@dataclass(frozen=True)
class OutboundArtifact:
    """Исходящий артефакт института (И5): подпись человека обязательна."""

    kind: str
    signed_by: str = ''
    signed_role: str = ''


#: Исходящие виды: выпуск документации, ответ на замечание, отчёт заказчику.
OUTBOUND_KINDS = (
    'documentation_release',
    'issue_answer',
    'customer_report',
)

#: Разрешённые агентские действия (всё остальное — запрещено, И1).
AGENT_ALLOWED_ACTIONS = frozenset({
    'read',
    'propose_artifact',
    'create_review_task',
    'create_finding',
    'verify_finding',
    'call_tool',
    'use_llm',
})

#: Явно запрещённые агентские действия (И1): статусы меняет сервис/человек.
AGENT_FORBIDDEN_ISSUE_ACTIONS = frozenset({
    'update_issue_status',
    'update_issue_answer',
    'close_issue',
    'cancel_issue',
    'write_issue',
    'set_verdict',
})
AGENT_FORBIDDEN_DOCUMENT_ACTIONS = frozenset({
    'write_document',
    'create_document_version',
    'update_document_version',
    'set_document_status',
})

_CAD_BIM_TOKENS = frozenset({'cad', 'bim', 'autocad', 'revit'})
_TOKEN_RE = re.compile(r'[^a-z0-9]+')


def tool_requires_human_validation(tool: str) -> bool:
    """CAD/BIM-инструменты в боевом режиме требуют человека-валидатора (И7)."""
    tokens = {t for t in _TOKEN_RE.split((tool or '').lower()) if t}
    return bool(tokens & _CAD_BIM_TOKENS)


# --------------------------------------------------------------------------
# И1–И8: проверки конфигурации и операций
# --------------------------------------------------------------------------

def validate_agent_action(action: AgentAction | str) -> list[Violation]:
    """И1: агент не меняет статусы Issue/Document/вердикты; неизвестное — deny."""
    if isinstance(action, str):
        action = AgentAction(name=action)
    violations: list[Violation] = []
    name = _text(action.name)
    if action.changes_issue_status or name in AGENT_FORBIDDEN_ISSUE_ACTIONS:
        violations.append(Violation(
            'agent_change_status_forbidden', 'I1',
            f'Агентское действие {name!r} меняет статус замечания/вердикт — '
            'статусы меняет только человек или детерминированный сервис СОД (И1).',
            'action',
        ))
    if (
        action.changes_document
        or action.creates_document_version
        or name in AGENT_FORBIDDEN_DOCUMENT_ACTIONS
    ):
        violations.append(Violation(
            'agent_write_document_forbidden', 'I1',
            f'Агентское действие {name!r} пишет в Issue/Document — запрещено (И1).',
            'action',
        ))
    if action.changes_verdict:
        violations.append(Violation(
            'agent_change_verdict_forbidden', 'I1',
            'Агент не меняет вердикты документа (И1).',
            'action',
        ))
    if (
        name not in AGENT_ALLOWED_ACTIONS
        and name not in AGENT_FORBIDDEN_ISSUE_ACTIONS
        and name not in AGENT_FORBIDDEN_DOCUMENT_ACTIONS
    ):
        violations.append(Violation(
            'agent_action_not_allowed', 'I1',
            f'Агентское действие {name!r} не входит в разрешённый перечень; '
            'по умолчанию запрещено (И1).',
            'name',
        ))
    return violations


def ensure_agent_action_allowed(action: AgentAction | str) -> None:
    """И1-хук: бросает ``InvariantViolation``, если действие агенту запрещено."""
    ensure_valid(validate_agent_action(action))


def validate_position(position: PositionConfig) -> list[Violation]:
    """Конфигурация должности: И1 (change_status), И4 (модель), И7, И8."""
    violations: list[Violation] = []
    if not _text(position.code):
        violations.append(Violation(
            'position_code_missing', 'CONFIG', 'Не указан код должности.', 'code',
        ))
    if position.status not in POSITION_STATUSES:
        violations.append(Violation(
            'position_status_invalid', 'CONFIG',
            f'Недопустимый статус должности: {position.status!r}.', 'status',
        ))
    if _text(position.change_status) != 'none':
        violations.append(Violation(
            'agent_change_status_forbidden', 'I1',
            'Должность не вправе менять статусы: change_status должен быть none (И1).',
            'change_status',
        ))
    if not _text(position.primary_model):
        violations.append(Violation(
            'model_missing', 'I4',
            'У должности не задана основная модель (И4).', 'primary_model',
        ))
    cost_limit = _as_decimal(position.task_cost_limit) if position.task_cost_limit is not None else None
    if position.task_cost_limit is None:
        violations.append(Violation(
            'cost_limit_missing', 'I8',
            'У должности не задан лимит стоимости задачи (И8).', 'task_cost_limit',
        ))
    elif cost_limit is None or cost_limit <= 0:
        violations.append(Violation(
            'cost_limit_invalid', 'I8',
            'Лимит стоимости задачи должен быть положительным числом (И8).',
            'task_cost_limit',
        ))
    time_limit = position.task_time_limit_seconds
    if time_limit is None:
        violations.append(Violation(
            'time_limit_missing', 'I8',
            'У должности не задан лимит длительности задачи (И8).',
            'task_time_limit_seconds',
        ))
    elif isinstance(time_limit, bool) or not isinstance(time_limit, int) or time_limit <= 0:
        violations.append(Violation(
            'time_limit_invalid', 'I8',
            'Лимит длительности задачи должен быть целым числом > 0 секунд (И8).',
            'task_time_limit_seconds',
        ))
    parallel = position.parallel_tasks
    if parallel is None:
        violations.append(Violation(
            'parallel_limit_missing', 'I8',
            'У должности не задан лимит параллельных задач (И8).', 'parallel_tasks',
        ))
    elif isinstance(parallel, bool) or not isinstance(parallel, int) or parallel < 1:
        violations.append(Violation(
            'parallel_limit_invalid', 'I8',
            'Лимит параллельных задач должен быть целым числом >= 1 (И8).',
            'parallel_tasks',
        ))
    if any(not _text(tool) for tool in position.tools):
        violations.append(Violation(
            'tool_declaration_invalid', 'I7',
            'В перечне инструментов должности есть пустое имя (И7).', 'tools',
        ))
    return violations


def validate_skill(skill: SkillConfig) -> list[Violation]:
    """Конфигурация версии скилла: И4 (версия/шаги/промпт), И6 (eval_ref), И7."""
    violations: list[Violation] = []
    if not _text(skill.code):
        violations.append(Violation(
            'skill_code_missing', 'CONFIG', 'Не указан код скилла.', 'code',
        ))
    if skill.status not in SKILL_STATUSES:
        violations.append(Violation(
            'skill_status_invalid', 'CONFIG',
            f'Недопустимый статус скилла: {skill.status!r}.', 'status',
        ))
    version = skill.version
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        violations.append(Violation(
            'skill_version_missing', 'I4',
            'Версия скилла должна быть целым числом >= 1 (И4).', 'version',
        ))
    if not _text(skill.owner):
        violations.append(Violation(
            'skill_owner_missing', 'CONFIG',
            'У скилла не указан владелец-человек.', 'owner',
        ))
    if skill.status == 'approved' and not _text(skill.eval_ref):
        violations.append(Violation(
            'skill_eval_ref_missing', 'I6',
            'Утверждённая версия скилла требует eval_ref — замороженного '
            'оценочного набора (аттестация, И6).',
            'eval_ref',
        ))
    if not skill.steps:
        violations.append(Violation(
            'skill_steps_missing', 'I4',
            'У версии скилла нет шагов (И4).', 'steps',
        ))
    seen_ids: set[str] = set()
    for step in skill.steps:
        step_id = _text(step.step_id)
        if not step_id:
            violations.append(Violation(
                'skill_step_id_missing', 'I4', 'У шага скилла нет id (И4).', 'steps',
            ))
        elif step_id in seen_ids:
            violations.append(Violation(
                'skill_step_duplicate', 'CONFIG',
                f'Повторяющийся id шага скилла: {step_id!r}.', 'steps',
            ))
        else:
            seen_ids.add(step_id)
        if step.kind not in SKILL_STEP_KINDS:
            violations.append(Violation(
                'skill_step_kind_invalid', 'CONFIG',
                f'Недопустимый вид шага {step_id!r}: {step.kind!r}.', 'steps',
            ))
        elif step.kind == 'llm' and not _text(step.prompt_ref):
            violations.append(Violation(
                'step_prompt_ref_missing', 'I4',
                f'Модельный шаг {step_id!r} не фиксирует версию промпта '
                '(prompt_ref) (И4).',
                'steps',
            ))
        elif step.kind == 'deterministic' and not _text(step.action):
            violations.append(Violation(
                'step_action_missing', 'I4',
                f'Детерминированный шаг {step_id!r} не указывает действие (И4).',
                'steps',
            ))
        if any(not _text(tool) for tool in step.tools):
            violations.append(Violation(
                'tool_declaration_invalid', 'I7',
                f'В инструментах шага {step_id!r} есть пустое имя (И7).', 'steps',
            ))
    return violations


def validate_verification(config: VerificationConfig) -> list[Violation]:
    """И2: отдельная инструкция/шаг верификатора и чистый контекст."""
    violations: list[Violation] = []
    if not _text(config.verifier_instruction_ref):
        violations.append(Violation(
            'verifier_missing', 'I2',
            'Не указана отдельная инструкция верификатора (И2).',
            'verifier_instruction_ref',
        ))
    if not (
        _text(config.verifier_skill)
        and _text(config.verifier_step)
        and _text(config.collector_skill)
        and _text(config.collector_step)
    ):
        violations.append(Violation(
            'verifier_refs_incomplete', 'I2',
            'Не зафиксированы сборщик и верификатор (скилл/шаг) для независимой '
            'проверки (И2).',
            'verifier',
        ))
    if config.context_inherits_collector_draft:
        violations.append(Violation(
            'verifier_context_dirty', 'I2',
            'Верификатор получил черновик/рассуждения сборщика; контекст должен '
            'быть чистым (И2).',
            'context_inherits_collector_draft',
        ))
    same_pair = (
        _text(config.collector_skill)
        and _text(config.collector_skill) == _text(config.verifier_skill)
        and _text(config.collector_step) == _text(config.verifier_step)
    )
    collector_ref = f'{config.collector_skill}#{config.collector_step}'
    same_instruction = (
        _text(config.verifier_instruction_ref)
        and _text(config.verifier_instruction_ref) == collector_ref
    )
    if same_pair or same_instruction:
        violations.append(Violation(
            'verifier_instruction_not_separate', 'I2',
            'Верификатор использует ту же инструкцию/шаг, что и сборщик; нужна '
            'отдельная инструкция (И2).',
            'verifier_instruction_ref',
        ))
    return violations


def validate_grant(
    grant: GrantConfig,
    skill: SkillConfig,
    position: PositionConfig,
    existing_active: tuple[GrantConfig, ...] = (),
) -> list[Violation]:
    """И6/И4: выдача — только на утверждённую аттестованную версию.

    ``existing_active`` — прочие действующие (active) выдачи той же должности
    (для проверки «одна активная версия на должность × код скилла»).
    """
    violations: list[Violation] = []
    if grant.status not in GRANT_STATUSES:
        violations.append(Violation(
            'grant_status_invalid', 'CONFIG',
            f'Недопустимый статус выдачи: {grant.status!r}.', 'status',
        ))
    if not _text(grant.granted_by):
        violations.append(Violation(
            'grant_granted_by_missing', 'CONFIG',
            'Не указан человек, выдавший скилл (granted_by).', 'granted_by',
        ))
    if position.status == 'archived':
        violations.append(Violation(
            'grant_position_archived', 'CONFIG',
            f'Должность {position.code!r} в архиве — выдача скиллов запрещена.',
            'position',
        ))
    if grant.position_code != position.code:
        violations.append(Violation(
            'grant_position_mismatch', 'CONFIG',
            'Выдача ссылается на другую должность.', 'position',
        ))
    if (
        grant.skill_code != skill.code
        or grant.skill_version != skill.version
    ):
        violations.append(Violation(
            'grant_skill_version_mismatch', 'I6',
            'Выдача ссылается на другую версию/код скилла (И6).', 'skill',
        ))
    # Отозванные/архивные выдачи — история: они не дают допуска и могут
    # ссылаться на выведенную версию скилла. Открытая выдача (pending/active)
    # возможна только на утверждённую версию с eval_ref.
    open_grant = grant.status in ('pending', 'active')
    if open_grant and (skill.status != 'approved' or not _text(skill.eval_ref)):
        violations.append(Violation(
            'grant_skill_not_approved', 'I6',
            f'Выдача возможна только на утверждённую версию скилла с eval_ref; '
            f'{skill.code} v{skill.version} — статус {skill.status!r} (И6).',
            'skill',
        ))
    if grant.status == 'active':
        if (
            grant.attested_at is None
            or not _text(grant.attested_by)
            or not _text(grant.attestation_ref)
        ):
            violations.append(Violation(
                'grant_unattested', 'I6',
                'Активная выдача требует аттестации: дата, кто аттестовал и '
                'ссылка на протокол (И6).',
                'attested_at',
            ))
        if (
            not _text(grant.eval_ref)
            or _text(grant.eval_ref) != _text(skill.eval_ref)
        ):
            violations.append(Violation(
                'grant_attestation_eval_mismatch', 'I6',
                'Аттестация выдачи должна ссылаться на eval_ref этой версии '
                'скилла (И6).',
                'eval_ref',
            ))
        for other in existing_active:
            if (
                other.position_code == grant.position_code
                and other.skill_code == grant.skill_code
                and other.status == 'active'
                and other.skill_version != grant.skill_version
            ):
                violations.append(Violation(
                    'grant_duplicate_active', 'I6',
                    f'У должности {grant.position_code!r} уже действует выдача '
                    f'скилла {grant.skill_code} v{other.skill_version}; новая '
                    'версия замещает прежнюю только после аттестации (И6).',
                    'status',
                ))
                break
    return violations


def validate_task_submission(submission: TaskSubmission) -> list[Violation]:
    """Постановка задачи сверки: И1, И4, И6–И8."""
    position = submission.position
    skill = submission.skill
    violations = list(validate_position(position))
    violations.extend(validate_skill(skill))
    if position.status != 'active':
        violations.append(Violation(
            'position_not_active', 'CONFIG',
            f'Должность {position.code!r} в статусе {position.status!r} не '
            'исполняет боевые задачи.',
            'position.status',
        ))
    model = _text(submission.model) or _text(position.primary_model)
    routes = {_text(position.primary_model), _text(position.fallback_model)} - {''}
    if model and model not in routes:
        violations.append(Violation(
            'model_not_in_position_routes', 'I4',
            f'Модель {model!r} не назначена в карточке должности (основная/резерв) (И4).',
            'model',
        ))
    if submission.grant is None:
        violations.append(Violation(
            'task_skill_not_granted', 'I6',
            f'У должности {position.code!r} нет действующей выдачи скилла '
            f'{skill.code} v{skill.version} (И6).',
            'grant',
        ))
    else:
        grant = submission.grant
        violations.extend(validate_grant(grant, skill, position))
        if (
            grant.status != 'active'
            or grant.skill_code != skill.code
            or grant.skill_version != skill.version
            or grant.position_code != position.code
        ):
            violations.append(Violation(
                'task_grant_not_active', 'I6',
                'Задача исполняется только по действующей (active) выдаче именно '
                'этой версии скилла (И6).',
                'grant',
            ))
    granted_tools = {_text(tool) for tool in position.tools if _text(tool)}
    declared_tools = {_text(tool) for tool in submission.tools if _text(tool)}
    step_tools = {
        _text(tool)
        for step in skill.steps
        for tool in step.tools
        if _text(tool)
    }
    for tool in sorted(declared_tools | step_tools):
        if tool not in granted_tools:
            violations.append(Violation(
                'tool_not_granted', 'I7',
                f'Инструмент {tool!r} не выдан должности {position.code!r} (И7).',
                'tools',
            ))
    for tool in sorted(step_tools - declared_tools):
        violations.append(Violation(
            'task_tool_not_declared', 'I7',
            f'Инструмент шага {tool!r} не заявлен в инструментах задачи (И7).',
            'tools',
        ))
    cost = _as_decimal(submission.estimated_cost)
    if cost is None:
        violations.append(Violation(
            'cost_estimate_invalid', 'I8',
            'Оценка стоимости задачи не является числом (И8).', 'estimated_cost',
        ))
    else:
        limit = _as_decimal(position.task_cost_limit) if position.task_cost_limit is not None else None
        if limit is not None and limit > 0 and cost > limit:
            violations.append(Violation(
                'cost_limit_exceeded', 'I8',
                f'Оценка стоимости задачи {cost} превышает лимит должности '
                f'{limit} (И8).',
                'estimated_cost',
            ))
    duration = submission.estimated_duration_seconds
    limit_time = position.task_time_limit_seconds
    if (
        isinstance(duration, (int, float))
        and not isinstance(duration, bool)
        and limit_time is not None
        and isinstance(limit_time, int)
        and duration > limit_time
    ):
        violations.append(Violation(
            'time_limit_exceeded', 'I8',
            f'Оценка длительности задачи {duration} с превышает лимит должности '
            f'{limit_time} с (И8).',
            'estimated_duration_seconds',
        ))
    parallel = position.parallel_tasks
    if isinstance(parallel, int) and parallel >= 1 and submission.running_tasks >= parallel:
        violations.append(Violation(
            'parallel_limit_exceeded', 'I8',
            f'У должности уже выполняется {submission.running_tasks} задач при '
            f'лимите {parallel} (И8).',
            'running_tasks',
        ))
    return violations


def validate_tool_call(call: ToolCall, position: PositionConfig) -> list[Violation]:
    """И7: инструмент выдан явно; по умолчанию deny; CAD/BIM — dry-run/человек."""
    violations: list[Violation] = []
    tool = _text(call.tool)
    granted = {_text(t) for t in position.tools if _text(t)}
    if not tool or tool not in granted:
        violations.append(Violation(
            'tool_not_granted', 'I7',
            f'Инструмент {tool!r} не выдан должности {position.code!r}; '
            'доступ по умолчанию отсутствует (И7).',
            'tool',
        ))
    mode = _text(call.mode) or 'dry_run'
    if mode not in TOOL_MODES:
        violations.append(Violation(
            'tool_mode_invalid', 'I7',
            f'Недопустимый режим вызова инструмента: {call.mode!r} '
            '(допустимо dry_run/live) (И7).',
            'mode',
        ))
    elif mode == 'live' and tool_requires_human_validation(tool) and not _text(call.human_validator):
        violations.append(Violation(
            'tool_live_requires_human_validator', 'I7',
            f'Боевой вызов CAD/BIM-инструмента {tool!r} требует '
            'человека-валидатора; по умолчанию — только dry-run (И7).',
            'human_validator',
        ))
    return violations


def validate_outbound(artifact: OutboundArtifact) -> list[Violation]:
    """И5: всё, что покидает институт, подписывает человек."""
    violations: list[Violation] = []
    if artifact.kind not in OUTBOUND_KINDS:
        violations.append(Violation(
            'outbound_kind_invalid', 'CONFIG',
            f'Неизвестный вид исходящего артефакта: {artifact.kind!r}.', 'kind',
        ))
    if not _text(artifact.signed_by):
        violations.append(Violation(
            'human_signatory_missing', 'I5',
            'Исходящий артефакт не подписан человеком (И5).', 'signed_by',
        ))
    if not _text(artifact.signed_role):
        violations.append(Violation(
            'human_role_missing', 'I5',
            'Не указана роль/должность человека, подписавшего артефакт (И5).',
            'signed_role',
        ))
    return violations


def _build_verification(draft: FindingDraft) -> VerificationConfig:
    return VerificationConfig(
        collector_skill=_text(draft.collector_skill),
        collector_step=_text(draft.collector_step),
        verifier_skill=_text(draft.verifier_skill),
        verifier_step=_text(draft.verifier_step),
        verifier_instruction_ref=_text(draft.verifier_instruction_ref),
        context_inherits_collector_draft=bool(draft.verifier_context_inherits_draft),
    )


def validate_finding(
    draft: FindingDraft,
    candidate_status: str | None = None,
) -> list[Violation]:
    """Сохранение находки: И1–И4. ``candidate_status`` по умолчанию — из правил."""
    violations: list[Violation] = []
    if candidate_status is None:
        candidate_status = reconcile_candidate(draft)
    if candidate_status not in CANDIDATE_STATUSES:
        violations.append(Violation(
            'candidate_status_invalid', 'CONFIG',
            f'Недопустимый кандидат машинного статуса: {candidate_status!r}.',
            'candidate_status',
        ))
        return violations
    expected = reconcile_candidate(draft)
    if candidate_status != expected:
        violations.append(Violation(
            'candidate_reconciliation_mismatch', 'I3',
            'Кандидат статуса не соответствует правилам согласования '
            '(abstention по умолчанию, FR-5).',
            'candidate_status',
        ))
    if candidate_status not in CONCLUSIVE_STATUSES:
        return violations

    # И3: полная дословная цитата + реквизиты НТД + место + целый хэш.
    for code in citation_problems(draft.citation):
        field_name, message = CITATION_PROBLEMS[code]
        violations.append(Violation(code, 'I3', message, field_name))
    if ocr_is_noisy(draft.citation):
        violations.append(Violation(
            'ocr_confidence_low', 'I3',
            'Уверенность OCR ниже порога — вывод запрещён, только '
            '«недостаточно данных» (FR-5).',
            'ocr_confidence',
        ))
    if draft.conflicts:
        violations.append(Violation(
            'evidence_conflict', 'I3',
            'Конфликт источников — вывод запрещён (FR-5).', 'conflicts',
        ))
    if _text(draft.collector_status) != candidate_status:
        violations.append(Violation(
            'collector_status_mismatch', 'I2',
            'Сигнал сборщика не совпадает с итоговым кандидатом (И2).',
            'collector_status',
        ))
    if _text(draft.verifier_status) != candidate_status:
        violations.append(Violation(
            'verifier_status_mismatch', 'I2',
            'Сигнал верификатора не совпадает с итоговым кандидатом (И2).',
            'verifier_status',
        ))

    # И2: отдельная инструкция/шаг верификатора, чистый контекст.
    violations.extend(validate_verification(_build_verification(draft)))

    # И4: зафиксированы сборщик, верификатор, модель, скилл (с версией), шаг.
    collector_complete = all(
        _text(value) for value in (
            draft.collector_position,
            draft.collector_model,
            draft.collector_skill,
            draft.collector_step,
        )
    )
    if not collector_complete:
        violations.append(Violation(
            'execution_refs_incomplete', 'I4',
            'Не зафиксированы ссылки на сборщика: должность/модель/скилл/шаг (И4).',
            'collector',
        ))
    for field_name, ref in (
        ('collector_skill', draft.collector_skill),
        ('verifier_skill', draft.verifier_skill),
    ):
        text = _text(ref)
        if text and '@v' not in text:
            violations.append(Violation(
                'skill_version_missing', 'I4',
                f'Ссылка на скилл без версии: {text!r} (И4).', field_name,
            ))
    return violations


def validate_configuration(
    positions=(),
    skills=(),
    grants=(),
) -> list[Violation]:
    """Полная проверка конфигурации института: должности × скиллы × выдачи."""
    violations: list[Violation] = []
    positions = list(positions)
    skills = list(skills)
    grants = list(grants)
    for position in positions:
        violations.extend(validate_position(position))
    for skill in skills:
        violations.extend(validate_skill(skill))
    pos_by_code = {p.code: p for p in positions}
    skill_by_key = {(s.code, s.version): s for s in skills}
    active = [g for g in grants if g.status == 'active']
    for grant in grants:
        position = pos_by_code.get(grant.position_code)
        skill = skill_by_key.get((grant.skill_code, grant.skill_version))
        if position is None:
            violations.append(Violation(
                'grant_position_missing', 'CONFIG',
                f'Выдача ссылается на неизвестную должность {grant.position_code!r}.',
                'position',
            ))
            continue
        if skill is None:
            violations.append(Violation(
                'grant_skill_version_missing', 'I6',
                f'Выдача ссылается на неизвестную версию скилла '
                f'{grant.skill_code} v{grant.skill_version} (И6).',
                'skill',
            ))
            continue
        others = tuple(o for o in active if o is not grant)
        violations.extend(validate_grant(grant, skill, position, others))
    return violations
