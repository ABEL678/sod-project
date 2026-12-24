"""Атрибуция вызовов LLM к задачам/прогонам и агрегация стоимости (S-44, FR-24).

Модель агрегации
================

Источник стоимости — только журнал ``LLMCallLog`` (S-01/S-02): поля
``cost_est`` и ``cost_status``. Ручной пересчёт не требуется.

Каждая строка ``LLMCallLog`` учитывается **ровно один раз** на задачу по
детерминированному приоритету привязки:

1. прямая ссылка ``SkillRunStep.llm_call`` → шаг → прогон → задача;
2. ``LLMCallLog.correlation_id`` == ``SkillRun.correlation_id`` прогона
   (вызовы прогона, ещё не привязанные к шагу, например после падения
   воркера) → прогон → задача;
3. ``LLMCallLog.correlation_id`` == ``Finding.collector_correlation_id`` или
   ``verifier_correlation_id`` находки задачи (S-15/S-16) → задача без
   прогона.

Повторы шагов и несколько шагов с одним ``correlation_id`` стоимость не
дублируют: вызовы дедуплицируются по первичному ключу ``LLMCallLog``; один
и тот же вызов, видимый и через шаг, и через корреляцию, попадает в
агрегат один раз. Разные строки журнала (реальные повторные вызовы) —
это разные факты расхода, они суммируются.

Стоимость:
- ``cost_status == 'priced'`` и ``cost_est`` задан → ``cost_known``;
- ``cost_status == 'unknown'`` (или priced без суммы) → счётчик
  ``unknown_calls``; сумма НЕ подменяется нулём, ``cost_unknown=True``;
- ``cost_status == 'not_applicable'`` (вызов не выполнялся) → отдельный
  счётчик ``not_applicable_calls``; в ``cost_known`` не входит.

Итог всегда разделён: ``cost_known`` (известная сумма), ``unknown_calls``
(сколько вызовов с неизвестной ценой), ``not_applicable_calls``. Токены и
латентность считаются по всем вызовам (это фактические метрики вызова).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from django.db.models import Q

from institute.domain.coordinator_models import SkillRun, SkillRunStep
from institute.domain.models import Finding

from .common import format_usd

ZERO = Decimal('0')


@dataclass(frozen=True)
class CostSummary:
    """Свод стоимости/токенов/латентности по набору вызовов LLM."""

    calls: int = 0
    known_calls: int = 0
    unknown_calls: int = 0
    not_applicable_calls: int = 0
    cost_known: Decimal = ZERO
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms_total: int = 0
    latency_samples: int = 0
    latency_ms_max: int = 0
    error_calls: int = 0
    stopped_calls: int = 0

    @property
    def tokens_total(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    @property
    def latency_ms_avg(self):
        if not self.latency_samples:
            return None
        return round(self.latency_ms_total / self.latency_samples)

    @property
    def cost_unknown(self) -> bool:
        """Есть вызов с неизвестной ценой — сумма неполная."""
        return self.unknown_calls > 0

    @property
    def cost_complete(self) -> bool:
        """Все вызовы тарифицированы по таблице цен."""
        return self.calls > 0 and self.known_calls == self.calls

    @property
    def cost_known_display(self) -> str:
        return format_usd(self.cost_known)

    @property
    def cost_per_call(self):
        if not self.known_calls:
            return None
        return self.cost_known / self.known_calls


EMPTY_SUMMARY = CostSummary()


def combine(*summaries: CostSummary) -> CostSummary:
    """Сложить сводки (стоимость/токены/счётчики); неизвестность сохраняется."""
    calls = known = unknown = not_applicable = 0
    cost = ZERO
    prompt = completion = lat_total = lat_samples = lat_max = 0
    errors = stopped = 0
    for item in summaries:
        if item is None:
            continue
        calls += item.calls
        known += item.known_calls
        unknown += item.unknown_calls
        not_applicable += item.not_applicable_calls
        cost += item.cost_known or ZERO
        prompt += item.prompt_tokens
        completion += item.completion_tokens
        lat_total += item.latency_ms_total
        lat_samples += item.latency_samples
        lat_max = max(lat_max, item.latency_ms_max)
        errors += item.error_calls
        stopped += item.stopped_calls
    return CostSummary(
        calls=calls,
        known_calls=known,
        unknown_calls=unknown,
        not_applicable_calls=not_applicable,
        cost_known=cost,
        prompt_tokens=prompt,
        completion_tokens=completion,
        latency_ms_total=lat_total,
        latency_samples=lat_samples,
        latency_ms_max=lat_max,
        error_calls=errors,
        stopped_calls=stopped,
    )


def summarize_logs(logs) -> CostSummary:
    """Свести список ``LLMCallLog`` в ``CostSummary`` (без подмены unknown нулём)."""
    calls = known = unknown = not_applicable = 0
    cost = ZERO
    prompt = completion = lat_total = lat_samples = lat_max = 0
    errors = stopped = 0
    for log in logs:
        calls += 1
        cost_status = (log.cost_status or 'unknown')
        cost_est = log.cost_est
        if cost_status == 'priced' and cost_est is not None:
            known += 1
            cost += cost_est
        elif cost_status == 'not_applicable':
            not_applicable += 1
        else:
            unknown += 1
        prompt += int(log.prompt_tokens or 0)
        completion += int(log.completion_tokens or 0)
        latency = log.latency_ms
        if latency is not None:
            lat_total += int(latency)
            lat_samples += 1
            lat_max = max(lat_max, int(latency))
        if log.status == 'error':
            errors += 1
        elif log.status == 'stopped':
            stopped += 1
    return CostSummary(
        calls=calls,
        known_calls=known,
        unknown_calls=unknown,
        not_applicable_calls=not_applicable,
        cost_known=cost,
        prompt_tokens=prompt,
        completion_tokens=completion,
        latency_ms_total=lat_total,
        latency_samples=lat_samples,
        latency_ms_max=lat_max,
        error_calls=errors,
        stopped_calls=stopped,
    )


@dataclass(frozen=True)
class Attribution:
    """Результат атрибуции вызовов LLM к задачам и прогонам (дедуп по pk)."""

    by_task: dict = field(default_factory=dict)
    by_run: dict = field(default_factory=dict)
    run_task: dict = field(default_factory=dict)
    _summary_cache: dict = field(default_factory=dict, compare=False, repr=False)

    def task_logs(self, task_id: int) -> tuple:
        return self.by_task.get(task_id, ())

    def run_logs(self, run_id: int) -> tuple:
        return self.by_run.get(run_id, ())

    def task_summary(self, task_id: int) -> CostSummary:
        key = ('task', task_id)
        if key not in self._summary_cache:
            self._summary_cache[key] = summarize_logs(self.task_logs(task_id))
        return self._summary_cache[key]

    def run_summary(self, run_id: int) -> CostSummary:
        key = ('run', run_id)
        if key not in self._summary_cache:
            self._summary_cache[key] = summarize_logs(self.run_logs(run_id))
        return self._summary_cache[key]

    def all_logs(self) -> tuple:
        """Все атрибутированные вызовы (по одному разу на задачу)."""
        seen: set = set()
        result = []
        for logs in self.by_task.values():
            for log in logs:
                if log.pk in seen:
                    continue
                seen.add(log.pk)
                result.append(log)
        return tuple(result)


def attribute_calls(task_ids) -> Attribution:
    """Привязать ``LLMCallLog`` к задачам/прогонам (каждый вызов — один раз).

    Возвращает ``Attribution`` с кортежами записей журнала в порядке
    ``(created_at, pk)``. Запросы — три явных выборки (прогоны, шаги,
    находки) плюс одна выборка журнала; N+1 нет.
    """
    from ai_checks.domain.models import LLMCallLog

    task_ids = sorted({int(pk) for pk in task_ids if pk is not None})
    if not task_ids:
        return Attribution()

    runs = list(
        SkillRun.objects.filter(task_id__in=task_ids)
        .order_by('task_id', 'pk')
        .values('pk', 'task_id', 'correlation_id')
    )
    run_by_pk = {row['pk']: row for row in runs}
    run_by_corr = {}
    for row in runs:
        corr = (row['correlation_id'] or '').strip()
        if corr:
            run_by_corr[corr] = row

    linked = {}
    run_ids = list(run_by_pk)
    if run_ids:
        step_rows = (
            SkillRunStep.objects.filter(
                run_id__in=run_ids, llm_call_id__isnull=False,
            )
            .order_by('run_id', 'order', 'step_id')
            .values_list('llm_call_id', 'run_id')
        )
        for log_id, run_id in step_rows:
            linked.setdefault(log_id, run_id)

    finding_corr = {}
    finding_rows = (
        Finding.objects.filter(task_id__in=task_ids)
        .order_by('task_id', 'pk')
        .values_list('task_id', 'collector_correlation_id', 'verifier_correlation_id')
    )
    for task_id, collector_corr, verifier_corr in finding_rows:
        for corr in (collector_corr, verifier_corr):
            corr = (corr or '').strip()
            if corr and corr not in run_by_corr:
                finding_corr.setdefault(corr, task_id)

    corr_ids = set(run_by_corr) | set(finding_corr)
    query = Q(pk__in=list(linked)) if linked else Q()
    if corr_ids:
        query = query | Q(correlation_id__in=sorted(corr_ids))
    if not linked and not corr_ids:
        return Attribution(run_task={pk: row['task_id'] for pk, row in run_by_pk.items()})

    logs = list(LLMCallLog.objects.filter(query).order_by('created_at', 'pk'))

    by_task: dict = {}
    by_run: dict = {}
    for log in logs:
        task_id = run_id = None
        if log.pk in linked:
            run_id = linked[log.pk]
            row = run_by_pk.get(run_id)
            task_id = row['task_id'] if row is not None else None
        elif (log.correlation_id or '').strip() in run_by_corr:
            row = run_by_corr[(log.correlation_id or '').strip()]
            task_id = row['task_id']
            run_id = row['pk']
        elif (log.correlation_id or '').strip() in finding_corr:
            task_id = finding_corr[(log.correlation_id or '').strip()]
        if task_id is None:
            continue
        by_task.setdefault(task_id, []).append(log)
        if run_id is not None:
            by_run.setdefault(run_id, []).append(log)

    return Attribution(
        by_task={task_id: tuple(items) for task_id, items in by_task.items()},
        by_run={run_id: tuple(items) for run_id, items in by_run.items()},
        run_task={pk: row['task_id'] for pk, row in run_by_pk.items()},
    )


def restrict_attribution(attribution: Attribution, logs) -> Attribution:
    """Сузить атрибуцию до заданного набора вызовов (дедуп по pk).

    Используется после ``filter_logs``: разрезы прогонов/задач и панели
    звеньев/бригад считают стоимость, токены и латентность только по тем
    ``LLMCallLog``, которые прошли те же фильтры, что и call-разрез.
    """
    allowed = {log.pk for log in logs}
    by_task = {}
    for task_id, items in attribution.by_task.items():
        kept = tuple(log for log in items if log.pk in allowed)
        if kept:
            by_task[task_id] = kept
    by_run = {}
    for run_id, items in attribution.by_run.items():
        kept = tuple(log for log in items if log.pk in allowed)
        if kept:
            by_run[run_id] = kept
    return Attribution(by_task=by_task, by_run=by_run, run_task=dict(attribution.run_task))


def task_cost_map(task_ids, attribution: Attribution | None = None) -> dict:
    """Сводка стоимости по каждой задаче (включая задачи без вызовов — нули)."""
    task_ids = sorted({int(pk) for pk in task_ids if pk is not None})
    attribution = attribution or attribute_calls(task_ids)
    return {task_id: attribution.task_summary(task_id) for task_id in task_ids}
