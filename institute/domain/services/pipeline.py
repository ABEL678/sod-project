"""Связка S-15/S-16 → S-12/S-14: сборка, независимая проверка, Finding.

``collect_finding(task)`` — единственная точка записи:
- идемпотентность: если по задаче уже есть Finding, повторный запуск
  возвращает его без новых LLM-вызовов и без дублей (стратегия «одна задача →
  одна находка», проверка ``Finding.objects.filter(task=task)``); идемпотентность
  относится к сохранённым кандидатам, а не к инфраструктурным сбоям;
- сборщик (``collector.collect_evidence``) → при отказе/абстенции по существу
  Finding с кандидатом ``insufficient_data`` и машинной причиной, верификатор
  не вызывается (положительный вывод уже невозможен);
- инфраструктурный сбой (``llm_error``, ``retrieval_failed``,
  ``llm_limit_stopped`` — у сборщика или верификатора) Finding НЕ создаёт:
  временный сбой → ``FindingInfrastructureError`` (повторяемая ошибка для S-14:
  ``queued`` до ``max_attempts``, затем ``failed`` + ``manual_review_required``
  + ``attempts_exhausted``), срабатывание лимита S-02 → ``ManualReviewRequired``
  сразу (``failed`` + ``manual_review``), LLM не повторяется. Журнал LLMCallLog
  хранит причину (``stopped``/``error``);
- при выводе сборщика ищется независимый верификатор (``resolve_verifier``):
  нет утверждённой выдачи/должности/скилла → ``insufficient_data`` +
  ``verifier_unavailable`` + ручная проверка; расхождение/абстенция
  верификатора → ``insufficient_data`` + причина ``verifier_*`` + ручная
  проверка; согласие → кандидат сборщика;
- Finding создаётся только через ``review.save_finding`` (валидатор S-12/S-13,
  И1–И4/И6): Issue/Document/DocumentVersion не меняются.

``review_executor(task)`` — реальный исполнитель для ``INSTITUTE_REVIEW_EXECUTOR``:
вызывает ``collect_finding`` и при необходимости ручной проверки поднимает
``ManualReviewRequired`` (S-14 переведёт задачу в ``failed`` +
``manual_review_required`` + ``failure_reason='manual_review'``, без повторов).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from institute.domain.findings import CANDIDATE_INSUFFICIENT, FindingDraft
from institute.domain.llm_routing import RouteDenied
from institute.domain.models import Finding, Position, Skill
from institute.domain.services.collector import (
    CollectorRefusedError,
    CollectorResult,
    collect_evidence,
    store_collector_result_cache,
)
from institute.domain.services.dispatcher import (
    ManualReviewRequired,
    NonRetryableReviewError,
    ReviewExecutionError,
)
from institute.domain.services.review import save_finding
from institute.domain.services.verifier import (
    VerifierResult,
    resolve_verifier,
    verify_evidence,
)

logger = logging.getLogger(__name__)

#: Причины, требующие явной передачи человеку (ручная проверка).
#: Инфраструктурные коды (``llm_error``/``retrieval_failed``/``llm_limit_stopped``)
#: в новых Finding не пишутся, но старые записи с ними не должны закрывать
#: задачу тихим ``done`` — требуют ручной проверки.
MANUAL_REVIEW_EXACT = (
    'task_budget_exceeded',
    'task_time_exceeded',
    'llm_limit_stopped',
    'llm_error',
    'retrieval_failed',
)

#: Инфраструктурные причины: временный сбой — повтор по S-14 (Finding не создаётся).
INFRA_RETRYABLE = ('llm_error', 'retrieval_failed')
#: Срабатывание лимита S-02: немедленная ручная доработка, LLM не повторяется.
INFRA_MANUAL_REVIEW = ('llm_limit_stopped',)


class FindingInfrastructureError(ReviewExecutionError):
    """Временный инфраструктурный сбой сбора/проверки: Finding не создан.

    S-14 трактует как повторяемую ошибку: задача возвращается в ``queued``,
    пока ``attempts < max_attempts``; при исчерпании — ``failed`` +
    ``manual_review_required=True`` + ``failure_reason='attempts_exhausted'``.
    """

    def __init__(self, reason: str, *, stage: str = 'collector'):
        self.reason = reason
        self.stage = stage
        super().__init__(
            f'Инфраструктурный сбой ({stage}): {reason}; Finding не создан, '
            'требуется повтор после восстановления.'
        )


def _raise_infrastructure_failure(reason: str, *, stage: str) -> None:
    """Инфраструктурный сбой не сохраняет Finding и не закрывает задачу как done."""
    code = (reason or '').strip()
    if code in INFRA_MANUAL_REVIEW:
        raise ManualReviewRequired(
            f'Сработал лимит S-02 ({stage}: {code}) — требуется ручная доработка; '
            'Finding не создан, LLM не повторяется.'
        )
    # Временные инфраструктурные коды (INFRA_RETRYABLE) и неизвестный сбой —
    # повторяемая ошибка S-14 (Finding не создан).
    retryable = code if code in INFRA_RETRYABLE else (code or 'infrastructure_error')
    raise FindingInfrastructureError(retryable, stage=stage)


def requires_manual_review(reason: str) -> bool:
    """Флаг ручной проверки по машинному коду причины абстенции."""
    text = (reason or '').strip()
    return text.startswith('verifier_') or text in MANUAL_REVIEW_EXACT


@dataclass(frozen=True)
class ReviewOutcome:
    """Итог обработки задачи: сохранённая находка и флаг ручной проверки."""

    finding: Finding
    manual_review_required: bool = False
    abstention_reason: str = ''
    message: str = ''


def _build_draft(
    collector_result: CollectorResult,
    verifier_result: VerifierResult | None,
    reason: str,
) -> FindingDraft:
    conflicts = tuple(collector_result.conflicts or ())
    if (
        not conflicts
        and verifier_result is not None
        and verifier_result.status == CANDIDATE_INSUFFICIENT
    ):
        conflicts = tuple(verifier_result.conflicts or ())
    return FindingDraft(
        collector_status=collector_result.status,
        verifier_status=verifier_result.status if verifier_result is not None else '',
        citation=collector_result.citation,
        conflicts=conflicts,
        collector_position=collector_result.position_code,
        collector_model=collector_result.model,
        collector_skill=collector_result.skill_ref,
        collector_step=collector_result.step_id,
        verifier_position=(
            verifier_result.position_code if verifier_result is not None else ''
        ),
        verifier_model=verifier_result.model if verifier_result is not None else '',
        verifier_skill=verifier_result.skill_ref if verifier_result is not None else '',
        verifier_step=verifier_result.step_id if verifier_result is not None else '',
        verifier_instruction_ref=(
            verifier_result.instruction_ref if verifier_result is not None else ''
        ),
        verifier_context_inherits_draft=False,
        collector_correlation_id=collector_result.correlation_id,
        verifier_correlation_id=(
            verifier_result.correlation_id if verifier_result is not None else ''
        ),
        abstention_reason=(reason or '')[:255],
    )


def _outcome_for_existing(finding: Finding) -> ReviewOutcome:
    reason = finding.abstention_reason or ''
    manual = requires_manual_review(reason)
    message = ''
    if manual:
        message = f'Повторный запуск: находка #{finding.pk} уже требует ручной проверки ({reason}).'
    return ReviewOutcome(
        finding=finding,
        manual_review_required=manual,
        abstention_reason=reason,
        message=message,
    )


def collect_finding(
    task,
    *,
    collector_provider=None,
    verifier_provider=None,
    retriever=None,
    parser=None,
    embedding_service=None,
    project_backend=None,
    vector_backend=None,
    top_k: int | None = None,
    now=None,
) -> ReviewOutcome:
    """Собрать и сохранить Finding по задаче (collector → verifier → save).

    Идемпотентно по задаче: существующий Finding возвращается как есть, без
    повторных вызовов LLM и без дублей.
    """
    existing = Finding.objects.filter(task_id=task.pk).order_by('pk').first()
    if existing is not None:
        logger.info('S-15/S-16: задача #%s уже имеет находку #%s — повтор не создаёт дубль.',
                    task.pk, existing.pk)
        return _outcome_for_existing(existing)

    try:
        collector_result = collect_evidence(
            task,
            llm_provider=collector_provider,
            retriever=retriever,
            parser=parser,
            embedding_service=embedding_service,
            project_backend=project_backend,
            vector_backend=vector_backend,
            top_k=top_k,
            now=now,
            # S-32: сборщик пишется в кэш только после успеха всей сверки
            # (сборщик + верификатор согласны, ручная проверка не нужна).
            cache_write=False,
        )
    except RouteDenied as exc:
        # S-33: маршрут LLM по классу данных не разрешён — провайдер не
        # вызывался, Finding не создаётся, задача сразу на ручную проверку.
        raise ManualReviewRequired(
            f'S-33: маршрут LLM отклонён ({exc.code}): {exc.message}'
        ) from exc

    if collector_result.infra_failure:
        _raise_infrastructure_failure(collector_result.infra_failure, stage='collector')

    if collector_result.status == CANDIDATE_INSUFFICIENT:
        reason = collector_result.abstention_reason or 'insufficient_data'
        draft = _build_draft(collector_result, None, reason)
        finding = save_finding(task=task, draft=draft)
        return ReviewOutcome(
            finding=finding,
            manual_review_required=requires_manual_review(reason),
            abstention_reason=reason,
            message=f'Сборщик воздержался: {reason}' if reason else '',
        )

    collector_position = Position.objects.filter(pk=task.position_id).first()
    collector_skill = Skill.objects.filter(pk=task.skill_id).first()
    config = resolve_verifier(
        collector_position=collector_position,
        collector_model=collector_result.model,
        collector_skill=collector_skill,
        collector_step_id=collector_result.step_id,
    )
    if config is None:
        reason = 'verifier_unavailable'
        draft = _build_draft(collector_result, None, reason)
        finding = save_finding(task=task, draft=draft)
        return ReviewOutcome(
            finding=finding,
            manual_review_required=True,
            abstention_reason=reason,
            message=('Независимый верификатор недоступен (нет утверждённой выдачи/'
                     'должности/скилла с отдельной инструкцией) — требуется '
                     'проверка человеком.'),
        )

    try:
        verifier_result = verify_evidence(
            task,
            collector_result.fragments,
            collector_result.parsed_text,
            config=config,
            llm_provider=verifier_provider,
            now=now,
        )
    except RouteDenied as exc:
        # S-33: маршрут верификатора не разрешён — провайдер не вызывался,
        # ручная проверка (не тихий вердикт и не повтор оплаченного вызова).
        raise ManualReviewRequired(
            f'S-33: маршрут LLM верификатора отклонён ({exc.code}): {exc.message}'
        ) from exc
    if verifier_result.infra_failure:
        _raise_infrastructure_failure(verifier_result.infra_failure, stage='verifier')
    if (
        verifier_result.status != collector_result.status
        or verifier_result.status == CANDIDATE_INSUFFICIENT
    ):
        if verifier_result.status == CANDIDATE_INSUFFICIENT:
            reason = 'verifier_' + (verifier_result.abstention_reason or 'abstained')
        else:
            reason = 'verifier_mismatch'
        draft = _build_draft(collector_result, verifier_result, reason)
        finding = save_finding(task=task, draft=draft)
        return ReviewOutcome(
            finding=finding,
            manual_review_required=True,
            abstention_reason=reason,
            message=(f'Расхождение сборщика ({collector_result.status}) и '
                     f'верификатора ({verifier_result.status}): {reason}; '
                     'требуется проверка человеком.'),
        )

    draft = _build_draft(collector_result, verifier_result, '')
    finding = save_finding(task=task, draft=draft)
    # S-32: кэшируем успешный результат сборщика (тот же ключ, что проверялся
    # на чтение); неуспешные/ручные/абстенции не кэшируются.
    store_collector_result_cache(collector_result, task, now=now)
    return ReviewOutcome(
        finding=finding,
        manual_review_required=False,
        abstention_reason='',
        message='',
    )


def review_executor(
    task,
    *,
    collector_provider=None,
    verifier_provider=None,
    retriever=None,
    parser=None,
    embedding_service=None,
    project_backend=None,
    vector_backend=None,
    top_k: int | None = None,
    now=None,
) -> ReviewOutcome:
    """Исполнитель шага для ``INSTITUTE_REVIEW_EXECUTOR`` (S-14/S-15/S-16).

    DI-параметры (провайдеры/ретривер/парсер) — для тестов и точек расширения;
    при вызове диспетчером передаётся только ``task``.
    """
    try:
        outcome = collect_finding(
            task,
            collector_provider=collector_provider,
            verifier_provider=verifier_provider,
            retriever=retriever,
            parser=parser,
            embedding_service=embedding_service,
            project_backend=project_backend,
            vector_backend=vector_backend,
            top_k=top_k,
            now=now,
        )
    except CollectorRefusedError as exc:
        # Отказ по реестру — без повторов: задача сразу на проверку человеку.
        raise NonRetryableReviewError(
            f'Сбор доказательств отклонён: {exc.code}'
        ) from exc
    if outcome.manual_review_required:
        raise ManualReviewRequired(
            outcome.message
            or f'Требуется проверка человеком: {outcome.abstention_reason}'
        )
    return outcome


__all__ = [
    'INFRA_MANUAL_REVIEW',
    'INFRA_RETRYABLE',
    'MANUAL_REVIEW_EXACT',
    'FindingInfrastructureError',
    'ReviewOutcome',
    'collect_finding',
    'requires_manual_review',
    'review_executor',
]
