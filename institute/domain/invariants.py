"""Валидатор инвариантов института И1–И8 (FR-20, S-13). Публичный API.

Чистый домен: модуль не импортирует Django и ORM — проверки принимают
снимки конфигурации и операций (dataclass-ы) и возвращают структурированные
нарушения ``Violation`` (код, инвариант, сообщение, поле). Нарушение — стоп
и эскалация человеку: сервисные хуки вызывают ``ensure_valid(...)`` и бросают
``InvariantViolation`` до записи в БД. Валидатор ничего не «исправляет».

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

from institute.domain.citation import (
    CITATION_PROBLEMS,
    citation_problems,
    ocr_is_noisy,
)
from institute.domain.findings import (
    CANDIDATE_CONFIRMED,
    CANDIDATE_STATUSES,
    CONCLUSIVE_STATUSES,
    FindingDraft,
    reconcile_candidate,
)
from institute.domain.invariant_config import (
    GRANT_STATUSES,
    POSITION_STATUSES,
    SKILL_STATUSES,
    SKILL_STEP_KINDS,
    TOOL_MODES,
    GrantConfig,
    PositionConfig,
    SkillConfig,
    SkillStepConfig,
    TaskSubmission,
    VerificationConfig,
    _text,
    validate_configuration,
    validate_grant,
    validate_position,
    validate_skill,
    validate_task_submission,
    validate_verification,
)
from institute.domain.violations import (
    InvariantViolation,
    Violation,
    ensure_valid,
)

__all__ = [
    'GRANT_STATUSES',
    'POSITION_STATUSES',
    'SKILL_STATUSES',
    'SKILL_STEP_KINDS',
    'TOOL_MODES',
    'AgentAction',
    'GrantConfig',
    'INVARIANT_TITLES',
    'InvariantViolation',
    'OutboundArtifact',
    'PositionConfig',
    'SkillConfig',
    'SkillStepConfig',
    'TaskSubmission',
    'ToolCall',
    'VerificationConfig',
    'Violation',
    'ensure_agent_action_allowed',
    'ensure_valid',
    'tool_requires_human_validation',
    'validate_agent_action',
    'validate_configuration',
    'validate_finding',
    'validate_grant',
    'validate_outbound',
    'validate_position',
    'validate_skill',
    'validate_task_submission',
    'validate_tool_call',
    'validate_verification',
]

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
            'outbound_kind_invalid', 'I5',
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


def _verifier_identity_violations(draft: FindingDraft) -> list[Violation]:
    """И2/И4: независимый верификатор — должность и модель, отдельные от сборщика."""
    violations: list[Violation] = []
    verifier_position = _text(draft.verifier_position)
    verifier_model = _text(draft.verifier_model)
    if not verifier_position:
        violations.append(Violation(
            'verifier_position_missing', 'I4',
            'Не зафиксирована должность верификатора (И4).',
            'verifier_position',
        ))
    if not verifier_model:
        violations.append(Violation(
            'verifier_model_missing', 'I4',
            'Не зафиксирована модель верификатора (И4).',
            'verifier_model',
        ))
    if (
        verifier_position
        and verifier_model
        and verifier_position == _text(draft.collector_position)
        and verifier_model == _text(draft.collector_model)
    ):
        violations.append(Violation(
            'verifier_not_independent', 'I2',
            'Должность и модель верификатора совпадают со сборщиком — '
            'независимая проверка не обеспечена (И2).',
            'verifier',
        ))
    return violations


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
        # Черновик с обоими сигналами «подтверждено» претендует на вывод:
        # без должности/модели верификатора он отклоняется, а не сохраняется
        # молча (независимость не доказана). Прочие abstention-исходы
        # («не подтверждено» без верификатора, недостаточно данных) не
        # ломаются требованиями к верификатору.
        if (
            _text(draft.collector_status) == CANDIDATE_CONFIRMED
            and _text(draft.verifier_status) == CANDIDATE_CONFIRMED
        ):
            violations.extend(_verifier_identity_violations(draft))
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
    violations.extend(_verifier_identity_violations(draft))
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
