"""Трассы прогонов/шагов и агрегаты по измерениям (S-44, FR-24).

Трасса ``SkillRun`` — это состояние прогона (статус, попытки, ручная
проверка, ошибка, корреляция), его шаги ``SkillRunStep`` (модель, провайдер,
версия промпта, попытки, таймауты, стоимость, латентность, ссылка на
``LLMCallLog``) и привязанные вызовы ``LLMCallLog`` (свод стоимости/токенов/
латентности из ``costs.attribute_calls``).

Ни один метод не пишет в БД: чтение детерминировано и идемпотентно.
Сырой ``output`` шага и тексты LLM в трассу не попадают; ошибка проходит
``common.humanize_error``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.utils import timezone

from institute.domain.coordinator_models import (
    SkillRun,
    SkillRunStep,
    SkillRunStatus,
)
from institute.domain.models import Position, ReviewTask, Skill

from .common import (
    COST_STATUS_LABELS,
    RUN_STATUS_LABELS,
    STEP_KIND_LABELS,
    STEP_STATUS_LABELS,
    STOP_REASON_LABELS,
    failure_reason_label,
    format_usd,
    humanize_error,
    stop_reason_label,
)
from .costs import (
    CostSummary,
    attribute_calls,
    combine,
    restrict_attribution,
    summarize_logs,
)

RUN_STATUS_VALUES = tuple(RUN_STATUS_LABELS)
STEP_STATUS_VALUES = tuple(STEP_STATUS_LABELS)


# --------------------------------------------------------------------------
# Фильтры и выборки
# --------------------------------------------------------------------------

def parse_day(raw: str) -> date | None:
    """Строгий разбор ``YYYY-MM-DD``; иное значение — ``None`` (фильтр снят)."""
    text = (raw or '').strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def day_bounds(day: date):
    """Границы локальных суток в текущей таймзоне (aware datetime)."""
    tz = timezone.get_current_timezone()
    start = timezone.make_aware(datetime.combine(day, time.min), tz)
    end = timezone.make_aware(
        datetime.combine(day + timedelta(days=1), time.min), tz,
    )
    return start, end


def clean_filters(raw: dict | None) -> dict:
    """Нормализовать параметры фильтра (неизвестные значения отбрасываются)."""
    data = raw or {}
    filters = {}
    status = str(data.get('status') or '').strip()
    filters['status'] = status if status in RUN_STATUS_VALUES else ''
    day = parse_day(str(data.get('day') or ''))
    filters['day'] = day.isoformat() if day else ''
    for name in ('task', 'position', 'skill'):
        value = data.get(name)
        if isinstance(value, int):
            filters[name] = value
        else:
            text = str(value or '').strip()
            filters[name] = int(text) if text.isdigit() else None
    filters['provider'] = str(data.get('provider') or '').strip()[:50]
    filters['model'] = str(data.get('model') or '').strip()[:100]
    return filters


def filter_runs(runs_qs, filters: dict):
    """Отфильтровать прогоны: статус/день/задача/должность/скилл/провайдер/модель."""
    filters = clean_filters(filters)
    qs = runs_qs
    if filters['status']:
        qs = qs.filter(status=filters['status'])
    if filters['task']:
        qs = qs.filter(task_id=filters['task'])
    if filters['position']:
        qs = qs.filter(position_id=filters['position'])
    if filters['skill']:
        qs = qs.filter(skill_id=filters['skill'])
    if filters['day']:
        start, end = day_bounds(date.fromisoformat(filters['day']))
        qs = qs.filter(created_at__gte=start, created_at__lt=end)
    if filters['provider']:
        qs = qs.filter(steps__provider=filters['provider'])
    if filters['model']:
        qs = qs.filter(steps__model=filters['model'])
    if filters['provider'] or filters['model']:
        qs = qs.distinct()
    return qs


def filter_logs(logs, filters: dict) -> list:
    """Отфильтровать вызовы журнала по дню/провайдеру/модели (в памяти)."""
    filters = clean_filters(filters)
    result = list(logs)
    if filters['day']:
        day_value = date.fromisoformat(filters['day'])
        tz = timezone.get_current_timezone()
        result = [
            log for log in result
            if timezone.localtime(log.created_at, tz).date() == day_value
        ]
    if filters['provider']:
        result = [log for log in result if log.provider == filters['provider']]
    if filters['model']:
        result = [log for log in result if log.model == filters['model']]
    return result


def filter_choices(runs_qs) -> dict:
    """Варианты значений для выпадающих фильтров (из доступных прогонов)."""
    position_ids = set(
        runs_qs.exclude(position_id__isnull=True).values_list('position_id', flat=True)
    )
    skill_ids = set(
        runs_qs.exclude(skill_id__isnull=True).values_list('skill_id', flat=True)
    )
    positions = list(
        Position.objects.filter(pk__in=position_ids).order_by('code', 'pk')
        .values('pk', 'code', 'title')
    )
    skills = list(
        Skill.objects.filter(pk__in=skill_ids).order_by('code', 'version', 'pk')
        .values('pk', 'code', 'version', 'title')
    )
    provider_values = list(
        SkillRunStep.objects.filter(run__in=runs_qs)
        .exclude(provider='').values_list('provider', flat=True).distinct().order_by('provider')
    )
    model_values = list(
        SkillRunStep.objects.filter(run__in=runs_qs)
        .exclude(model='').values_list('model', flat=True).distinct().order_by('model')
    )
    return {
        'statuses': list(RUN_STATUS_LABELS.items()),
        'positions': positions,
        'skills': skills,
        'providers': provider_values,
        'models': model_values,
    }


# --------------------------------------------------------------------------
# Трассы
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class StepTrace:
    pk: int
    step_id: str
    order: int
    kind: str
    kind_label: str
    action: str
    prompt_ref: str
    status: str
    status_label: str
    attempts: int
    max_attempts: int
    model: str
    provider: str
    prompt_tokens: int
    completion_tokens: int
    cost_est: Decimal | None
    cost_status: str
    cost_status_label: str
    cost_est_display: str
    latency_ms: int | None
    stop_reason: str
    stop_reason_label: str
    error: str
    llm_call_id: int | None
    llm_status: str
    llm_stop_reason: str
    llm_stop_reason_label: str
    started_at: object
    finished_at: object
    duration_ms: int | None


@dataclass(frozen=True)
class RunTrace:
    run_id: int
    task_id: int
    status: str
    status_label: str
    attempts: int
    manual_review_required: bool
    failure_reason: str
    failure_reason_label: str
    last_error: str
    correlation_id: str
    position_id: int | None
    position_code: str
    position_title: str
    skill_id: int | None
    skill_code: str
    skill_version: int | None
    skill_title: str
    created_at: object
    started_at: object
    finished_at: object
    duration_ms: int | None
    cost_limit: Decimal | None
    time_limit_seconds: int | None
    cost_spent_snapshot: Decimal
    cost_unknown_snapshot: bool
    cost: CostSummary
    cost_matches_snapshot: bool
    steps: tuple

    @property
    def skill_label(self) -> str:
        if not self.skill_id:
            return '—'
        return f'{self.skill_code} v{self.skill_version}'

    @property
    def position_label(self) -> str:
        if not self.position_id:
            return '—'
        return self.position_code or f'#{self.position_id}'

    @property
    def llm_steps(self) -> tuple:
        return tuple(step for step in self.steps if step.kind == 'llm')


def _duration_ms(started, finished):
    if started and finished and finished >= started:
        return int((finished - started).total_seconds() * 1000)
    return None


def _step_trace(step) -> StepTrace:
    llm_call = step.llm_call
    return StepTrace(
        pk=step.pk,
        step_id=step.step_id,
        order=step.order,
        kind=step.kind,
        kind_label=STEP_KIND_LABELS.get(step.kind, step.kind),
        action=step.action or '',
        prompt_ref=step.prompt_ref or '',
        status=step.status,
        status_label=STEP_STATUS_LABELS.get(step.status, step.status),
        attempts=step.attempts,
        max_attempts=step.max_attempts,
        model=step.model or '',
        provider=step.provider or '',
        prompt_tokens=int(step.prompt_tokens or 0),
        completion_tokens=int(step.completion_tokens or 0),
        cost_est=step.cost_est,
        cost_status=step.cost_status or '',
        cost_status_label=COST_STATUS_LABELS.get(step.cost_status or '', ''),
        cost_est_display=format_usd(step.cost_est) if step.cost_est is not None else '',
        latency_ms=step.latency_ms,
        stop_reason=step.stop_reason or '',
        stop_reason_label=stop_reason_label(step.stop_reason),
        error=humanize_error(step.error),
        llm_call_id=step.llm_call_id,
        llm_status=(llm_call.status if llm_call is not None else '') or '',
        llm_stop_reason=(llm_call.stop_reason if llm_call is not None else '') or '',
        llm_stop_reason_label=stop_reason_label(
            llm_call.stop_reason if llm_call is not None else '',
        ),
        started_at=step.started_at,
        finished_at=step.finished_at,
        duration_ms=_duration_ms(step.started_at, step.finished_at),
    )


def build_run_traces(runs, filters=None) -> list:
    """Собрать ``RunTrace`` для списка/страницы прогонов (без N+1 по шагам).

    Если передан ``filters`` с ``day``/``provider``/``model``, стоимость,
    токены и латентность трассы считаются только по вызовам
    ``LLMCallLog``, прошедшим те же фильтры (шаги — по provider/model).
    Без фильтров трасса показывает прогон целиком.
    """
    run_list = list(runs)
    if not run_list:
        return []
    task_ids = sorted({run.task_id for run in run_list})
    attribution = attribute_calls(task_ids)
    call_filters = clean_filters(filters) if filters else None
    if call_filters and any(
        call_filters.get(name) for name in ('day', 'provider', 'model')
    ):
        attribution = restrict_attribution(
            attribution, filter_logs(attribution.all_logs(), call_filters),
        )
    else:
        call_filters = None
    run_ids = [run.pk for run in run_list]
    steps = (
        SkillRunStep.objects.filter(run_id__in=run_ids)
        .select_related('llm_call')
        .order_by('run_id', 'order', 'step_id')
    )
    steps_by_run: dict = {}
    for step in steps:
        steps_by_run.setdefault(step.run_id, []).append(step)
    traces = []
    for run in run_list:
        cost = attribution.run_summary(run.pk)
        run_steps = list(steps_by_run.get(run.pk, ()))
        if call_filters:
            if call_filters['provider']:
                run_steps = [s for s in run_steps if s.provider == call_filters['provider']]
            if call_filters['model']:
                run_steps = [s for s in run_steps if s.model == call_filters['model']]
        snapshot = run.cost_spent or Decimal('0')
        position = run.position
        skill = run.skill
        traces.append(RunTrace(
            run_id=run.pk,
            task_id=run.task_id,
            status=run.status,
            status_label=RUN_STATUS_LABELS.get(run.status, run.status),
            attempts=run.attempts,
            manual_review_required=run.manual_review_required,
            failure_reason=run.failure_reason or '',
            failure_reason_label=failure_reason_label(run.failure_reason),
            last_error=humanize_error(run.last_error),
            correlation_id=run.correlation_id or '',
            position_id=run.position_id,
            position_code=(position.code if position is not None else ''),
            position_title=(position.title if position is not None else ''),
            skill_id=run.skill_id,
            skill_code=(skill.code if skill is not None else ''),
            skill_version=(skill.version if skill is not None else None),
            skill_title=(skill.title if skill is not None else ''),
            created_at=run.created_at,
            started_at=run.started_at,
            finished_at=run.finished_at,
            duration_ms=_duration_ms(run.started_at, run.finished_at),
            cost_limit=run.cost_limit,
            time_limit_seconds=run.time_limit_seconds,
            cost_spent_snapshot=snapshot,
            cost_unknown_snapshot=run.cost_unknown,
            cost=cost,
            cost_matches_snapshot=(cost.cost_known == snapshot),
            steps=tuple(_step_trace(s) for s in run_steps),
        ))
    return traces


def build_run_trace(run, filters=None) -> RunTrace:
    """Трасса одного прогона (без фильтров — целиком)."""
    return build_run_traces([run], filters)[0]


# --------------------------------------------------------------------------
# Агрегаты по измерениям
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class RunGroupRow:
    key: str
    label: str
    runs: int = 0
    done: int = 0
    failed: int = 0
    canceled: int = 0
    queued: int = 0
    running: int = 0
    manual: int = 0
    attempts: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost: CostSummary | None = None

    @property
    def tokens_total(self) -> int:
        return self.prompt_tokens + self.completion_tokens


@dataclass(frozen=True)
class CallGroupRow:
    key: str
    label: str
    calls: int = 0
    error_calls: int = 0
    stopped_calls: int = 0
    cost: CostSummary | None = None


def _run_dimension(run_row: dict, dimension: str, tz) -> tuple:
    if dimension == 'task':
        return str(run_row['task_id']), f"Задача #{run_row['task_id']}"
    if dimension == 'day':
        day_value = timezone.localtime(run_row['created_at'], tz).date()
        return day_value.isoformat(), day_value.strftime('%d.%m.%Y')
    if dimension == 'position':
        code = run_row.get('position__code') or ''
        title = run_row.get('position__title') or ''
        pk = run_row.get('position_id')
        if pk is None:
            return '0', '—'
        label = f'{code} — {title}' if title else code
        return str(pk), label or f'#{pk}'
    if dimension == 'skill':
        code = run_row.get('skill__code') or ''
        version = run_row.get('skill__version')
        pk = run_row.get('skill_id')
        if pk is None:
            return '0', '—'
        return str(pk), f'{code} v{version}' if code else f'#{pk}'
    raise ValueError(f'Неизвестное измерение прогонов: {dimension!r}')


def run_groups(runs_qs, attribution, dimension: str) -> list:
    """Агрегат прогонов по измерению: задача/день/должность/скилл.

    Считаются: число запусков, успех/ошибка/отмена/очередь/выполняется,
    ручные (``manual_review_required``), попытки, токены, стоимость из
    привязанных ``LLMCallLog``. Стоимость, токены и латентность прогона
    берутся из переданной ``attribution`` (``run_summary``): один вызов
    учитывается один раз, а отфильтрованная атрибуция сужает все показатели
    до того же набора вызовов, что и call-разрез.
    """
    if dimension not in ('task', 'day', 'position', 'skill'):
        raise ValueError(f'Неизвестное измерение прогонов: {dimension!r}')
    tz = timezone.get_current_timezone()
    rows = (
        runs_qs.order_by()
        .values(
            'pk', 'status', 'manual_review_required', 'attempts',
            'prompt_tokens', 'completion_tokens', 'created_at',
            'task_id', 'position_id', 'skill_id',
            'position__code', 'position__title',
            'skill__code', 'skill__version',
        )
    )
    buckets: dict = {}
    for run_row in rows:
        key, label = _run_dimension(run_row, dimension, tz)
        bucket = buckets.get(key)
        if bucket is None:
            bucket = {
                'label': label, 'runs': 0, 'done': 0, 'failed': 0,
                'canceled': 0, 'queued': 0, 'running': 0, 'manual': 0,
                'attempts': 0, 'prompt_tokens': 0, 'completion_tokens': 0,
                'costs': [],
            }
            buckets[key] = bucket
        bucket['runs'] += 1
        status = run_row['status']
        if status in ('done', 'failed', 'canceled', 'queued', 'running'):
            bucket[status] += 1
        if run_row['manual_review_required']:
            bucket['manual'] += 1
        bucket['attempts'] += int(run_row['attempts'] or 0)
        summary = attribution.run_summary(run_row['pk'])
        bucket['prompt_tokens'] += summary.prompt_tokens
        bucket['completion_tokens'] += summary.completion_tokens
        bucket['costs'].append(summary)
    result = []
    for key, bucket in buckets.items():
        result.append(RunGroupRow(
            key=key,
            label=bucket['label'],
            runs=bucket['runs'],
            done=bucket['done'],
            failed=bucket['failed'],
            canceled=bucket['canceled'],
            queued=bucket['queued'],
            running=bucket['running'],
            manual=bucket['manual'],
            attempts=bucket['attempts'],
            prompt_tokens=bucket['prompt_tokens'],
            completion_tokens=bucket['completion_tokens'],
            cost=combine(*bucket['costs']),
        ))
    if dimension == 'day':
        result.sort(key=lambda r: r.key, reverse=True)
    elif dimension in ('task', 'position', 'skill'):
        result.sort(key=lambda r: int(r.key) if r.key.isdigit() else 0)
    return result


def call_groups(logs, dimension: str) -> list:
    """Агрегат вызовов LLM по измерению: день/провайдер/модель."""
    if dimension not in ('day', 'provider', 'model'):
        raise ValueError(f'Неизвестное измерение вызовов: {dimension!r}')
    tz = timezone.get_current_timezone()
    buckets: dict = {}
    for log in logs:
        if dimension == 'day':
            day_value = timezone.localtime(log.created_at, tz).date()
            key = day_value.isoformat()
            label = day_value.strftime('%d.%m.%Y')
        elif dimension == 'provider':
            key = log.provider or '—'
            label = key
        else:
            key = log.model or '—'
            label = key
        bucket = buckets.setdefault(key, {'label': label, 'logs': []})
        bucket['logs'].append(log)
    result = []
    for key, bucket in buckets.items():
        summary = summarize_logs(bucket['logs'])
        result.append(CallGroupRow(
            key=key,
            label=bucket['label'],
            calls=summary.calls,
            error_calls=summary.error_calls,
            stopped_calls=summary.stopped_calls,
            cost=summary,
        ))
    if dimension == 'day':
        result.sort(key=lambda r: r.key, reverse=True)
    else:
        result.sort(key=lambda r: r.label.lower())
    return result


def run_breakdown(runs_qs, attribution) -> dict:
    """Агрегаты прогонов по задаче/дню/должности/скиллу."""
    return {
        dimension: run_groups(runs_qs, attribution, dimension)
        for dimension in ('task', 'day', 'position', 'skill')
    }


def call_breakdown(logs) -> dict:
    """Агрегаты вызовов LLM по дню/провайдеру/модели."""
    logs = list(logs)
    return {
        dimension: call_groups(logs, dimension)
        for dimension in ('day', 'provider', 'model')
    }


def overview(runs_qs, attribution, logs) -> dict:
    """Верхнеуровневые карточки панели (те же источники, без ручного счёта)."""
    run_rows = list(runs_qs.order_by().values('pk', 'status', 'manual_review_required'))
    counters = {
        'runs': len(run_rows),
        'done': sum(1 for r in run_rows if r['status'] == 'done'),
        'failed': sum(1 for r in run_rows if r['status'] == 'failed'),
        'canceled': sum(1 for r in run_rows if r['status'] == 'canceled'),
        'running': sum(1 for r in run_rows if r['status'] == 'running'),
        'queued': sum(1 for r in run_rows if r['status'] == 'queued'),
        'manual': sum(1 for r in run_rows if r['manual_review_required']),
    }
    run_cost = combine(*(attribution.run_summary(r['pk']) for r in run_rows))
    log_cost = summarize_logs(logs)
    return {
        'runs': counters,
        'run_cost': run_cost,
        'calls': log_cost,
    }


def review_task_status_labels() -> dict:
    """Подписи статусов ``ReviewTask`` (для карточки задачи в панели)."""
    from institute.domain.models import ReviewTaskStatus

    return dict(ReviewTaskStatus.choices)
