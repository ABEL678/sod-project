"""S-35a: общий воспроизводимый eval-harness (параметризуемый набор/метрики/пороги).

Назначение — аттестация зарегистрированного навыка/модели на замороженном
наборе по ``eval_ref``. Численные пороги и состав метрик берутся из
конфигурации аттестации (``thresholds.json`` набора), а не из кода; §12 —
лишь один из профилей (виды метрик ``institute.domain.eval_metrics``).

Исполнение идёт через адаптер-оценщик:
- ``HandlerEvaluator`` — утверждённый скилл реестра S-11, его детерминированные
  шаги исполняются зарегистрированными обработчиками
  ``institute.domain.services.handlers`` (тот же контракт, что у шагов
  ``SkillRun`` координатора S-31a); модельные шаги здесь не исполняются
  (живой LLM запрещён, прямого HTTP/нового LLM-клиента нет);
- ``CallableEvaluator`` — scripted/fake оценщик для тестов и синтетических
  контрактных фикстур.

Результат: отчёт с версиями (skill/model/dataset/prompt/thresholds), метриками,
доверительными интервалами, размерами выборки, решениями pass/fail/degraded/
invalid/blocked. ``access_allowed`` — структурированный вход для S-35:
открыт только при ``pass``; ``fail``/``degraded``/``invalid``/``blocked`` —
красный статус и блокировка допуска/выдачи. Персистентность — ``EvalRun`` и
``EvalCaseResult``; ``verify_eval_run`` ловит смену порогов/набора после
прогона и переводит прогон в ``invalid`` с закрытием допуска.

Доверенный хронометраж T6: ``t1_seconds`` из выхода оценщика игнорируется.
Время принимается только из отдельного журнала измерений, переданного в
``run_eval(trusted_timings={case_id: timed_measurement})`` по контракту
``mpi.eval_timed_measurement.v1`` (см. ``institute.domain.eval_timing``).
Без доверенных измерений или при недоборе ``min_pairs``/``min_coverage`` T6
становится ``invalid`` (``met=False``, ``access_allowed=False``).
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone

from institute.domain.eval_metrics import (
    DEFAULT_BOOTSTRAP_RESAMPLES,
    DEFAULT_CONFIDENCE,
    VERDICTS,
    MetricConfigError,
    canonical_json,
    evaluate_metrics,
    sha256_json,
)
from institute.domain.eval_models import EvalCaseResult, EvalRun, EvalRunStatus
from institute.domain.models import SkillStatus, SkillStep
from institute.domain.services.eval_dataset import (
    EvalBlockedError,
    EvalIntegrityError,
    load_dataset,
)
from institute.domain.services.handlers import get_handler

logger = logging.getLogger(__name__)

REPORT_SCHEMA = 'mpi.eval_report.v1'
INTEGRITY_CHECKS = (
    'manifest_frozen',
    'artifact_hashes_ok',
    'cases_reference_bijection',
    'holdout_closed_not_tuned',
    'thresholds_preregistered',
    'metrics_registered',
)


class EvaluatorBlocked(Exception):
    """Адаптер исполнения недоступен/недопущен (навык, шаг, обработчик)."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class EvalEvaluator:
    """Базовый протокол адаптера-оценщика: один кейс → dict-результат."""

    identity = 'evaluator'
    model = ''
    #: S-33: провайдер, которому принадлежит аттестуемая модель ('' — неизвестен).
    provider = ''
    prompt_versions: tuple[str, ...] = ()

    def validate(self, eval_ref: str) -> None:
        return None

    def evaluate(self, case: dict) -> dict:
        raise NotImplementedError


class CallableEvaluator(EvalEvaluator):
    """Scripted/fake оценщик для тестов: fn(case) -> dict (без сети и LLM)."""

    def __init__(self, fn, *, identity: str = 'callable-evaluator', model: str = '',
                 provider: str = ''):
        if not callable(fn):
            raise TypeError('CallableEvaluator: fn должна быть callable(case).')
        self._fn = fn
        self.identity = identity
        self.model = model or ''
        self.provider = (provider or '').strip().lower()

    def evaluate(self, case: dict) -> dict:
        return self._fn(dict(case))


class HandlerEvaluator(EvalEvaluator):
    """Адаптер: шаги утверждённого скилла через реестр обработчиков S-31a."""

    def __init__(self, *, skill, model: str = '', provider: str = ''):
        self.skill = skill
        self.model = (model or '').strip()
        self.provider = (provider or '').strip().lower()
        if skill is not None:
            self.identity = f'skill-handler:{skill.code}@v{skill.version}'
        else:
            self.identity = 'skill-handler:none'
        self._steps: list = []
        self.prompt_versions = ()

    def validate(self, eval_ref: str) -> None:
        skill = self.skill
        if skill is None:
            raise EvaluatorBlocked('skill_missing', 'Для исполнения навыка не указана версия скилла.')
        if skill.status != SkillStatus.APPROVED:
            raise EvaluatorBlocked(
                'skill_not_approved',
                f'Скилл {skill.code} v{skill.version} не утверждён — исполнение запрещено (И6).',
            )
        if (skill.eval_ref or '') != eval_ref:
            raise EvaluatorBlocked(
                'skill_eval_ref_mismatch',
                f'eval_ref скилла {skill.eval_ref!r} не совпадает с набором {eval_ref!r}.',
            )
        steps = list(SkillStep.objects.filter(skill=skill).order_by('order', 'pk'))
        if not steps:
            raise EvaluatorBlocked('skill_has_no_steps', 'У версии скилла нет шагов (И4).')
        for step in steps:
            if step.kind != SkillStep.Kind.DETERMINISTIC:
                raise EvaluatorBlocked(
                    'llm_step_not_executable_here',
                    f'Шаг {step.step_id!r} модельный: harness не вызывает LLM напрямую '
                    f'(исполнение — через координатор S-31a, не в этом адаптере).',
                )
            if get_handler(step.action) is None:
                raise EvaluatorBlocked(
                    'handler_not_found',
                    f'Шаг {step.step_id!r}: обработчик {step.action!r} не зарегистрирован.',
                )
        self._steps = steps
        self.prompt_versions = tuple(
            dict.fromkeys(s.prompt_ref for s in steps if (s.prompt_ref or '').strip())
        )

    def evaluate(self, case: dict) -> dict:
        skill = self.skill
        previous: dict = {}
        last: dict = {}
        for step in self._steps:
            handler = get_handler(step.action)
            if handler is None:
                raise EvaluatorBlocked('handler_not_found', f'Обработчик {step.action!r} снят.')
            ctx = {
                'correlation_id': f'eval:{case.get("case_id", "")}:{step.step_id}'[:64],
                'run_id': None,
                'task_id': None,
                'position_code': '',
                'model': self.model,
                'skill': {'code': skill.code, 'version': skill.version},
                'step': {
                    'step_id': step.step_id, 'kind': step.kind, 'action': step.action or '',
                    'prompt_ref': step.prompt_ref or '', 'description': step.description or '',
                    'requires_citations': bool(step.requires_citations),
                    'tools': tuple(step.tools or ()),
                },
                'inputs': dict(case.get('inputs') or {}),
                'previous_outputs': {k: v for k, v in previous.items()},
            }
            result = handler(ctx)
            if result is None:
                result = {}
            if not isinstance(result, dict):
                raise ValueError(f'Обработчик {step.action!r} вернул не dict.')
            try:
                json.dumps(result, allow_nan=False)
            except (TypeError, ValueError) as exc:
                raise ValueError(f'Обработчик {step.action!r} вернул не JSON-объект: {exc}') from exc
            previous[step.step_id] = result
            last = result
        return last


@dataclass
class EvalOutcome:
    status: str
    access_allowed: bool
    degraded: bool = False
    invalid_reason: str = ''
    report: dict = field(default_factory=dict)
    run: object | None = None

    @property
    def passed(self) -> bool:
        return self.status == EvalRunStatus.PASS and self.access_allowed


def _skill_identity(skill) -> dict | None:
    if skill is None:
        return None
    return {
        'id': skill.pk, 'code': skill.code, 'version': skill.version,
        'eval_ref': skill.eval_ref or '', 'status': str(skill.status),
    }


def _skill_prompt_versions(skill) -> list[str]:
    if skill is None:
        return []
    refs = SkillStep.objects.filter(skill=skill).order_by('order', 'pk').values_list(
        'prompt_ref', flat=True,
    )
    return sorted({ref for ref in refs if (ref or '').strip()})


def _usage_of(output: dict | None) -> dict:
    usage = output.get('usage') if isinstance(output, dict) and isinstance(output.get('usage'), dict) else {}
    tokens = {}
    for name in ('prompt_tokens', 'completion_tokens'):
        value = usage.get(name, 0)
        tokens[name] = int(value) if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0
    raw_cost = usage.get('cost_est')
    cost = None
    try:
        if raw_cost is not None and not isinstance(raw_cost, bool):
            cost = Decimal(str(raw_cost))
            if not cost.is_finite() or cost < 0:
                cost = None
    except (InvalidOperation, ValueError):
        cost = None
    return {'prompt_tokens': tokens['prompt_tokens'], 'completion_tokens': tokens['completion_tokens'],
            'cost_est': cost, 'cost_known': cost is not None}


def _base_report(eval_ref) -> dict:
    return {
        'schema': REPORT_SCHEMA,
        'eval_ref': eval_ref if isinstance(eval_ref, str) else '',
        'status': EvalRunStatus.BLOCKED,
        'access_allowed': False,
        'degraded': False,
        'invalid_reason': '',
    }


def _finish_report(report: dict) -> tuple[dict, str]:
    report['report_sha256'] = ''
    digest = sha256_json({k: v for k, v in report.items() if k != 'report_sha256'})
    report['report_sha256'] = digest
    return report, digest


def _persist_outcome(
    outcome: EvalOutcome, *, skill, model: str, seed: int, provider: str = '',
) -> EvalOutcome:
    report = outcome.report
    integrity = report.get('integrity') or {}
    identity = report.get('identity') or {}
    skill_id = skill.pk if skill is not None else None
    report_digest = report.get('report_sha256') or sha256_json(
        {k: v for k, v in report.items() if k != 'report_sha256'}
    )
    with transaction.atomic():
        run = EvalRun.objects.create(
            eval_ref=str(report.get('eval_ref') or '')[:255],
            skill_id=skill_id,
            model_name=(model or '')[:128],
            provider=(provider or '')[:64],
            dataset_version=str(report.get('dataset_version') or '')[:64],
            manifest_sha256=integrity.get('manifest_sha256') or '',
            cases_sha256=integrity.get('cases_sha256') or '',
            reference_sha256=integrity.get('reference_sha256') or '',
            holdout_sha256=integrity.get('holdout_sha256') or '',
            thresholds_sha256=integrity.get('thresholds_sha256') or '',
            seed=seed,
            status=outcome.status,
            access_allowed=bool(outcome.access_allowed and outcome.status == EvalRunStatus.PASS),
            degraded=bool(outcome.degraded),
            invalid_reason=outcome.invalid_reason or '',
            report=report,
            report_sha256=report_digest,
        )
        rows = []
        for case in report.get('case_results') or ():
            usage = case.get('usage') or {}
            raw_cost = usage.get('cost_est')
            cost = None
            if raw_cost not in (None, ''):
                try:
                    cost = Decimal(str(raw_cost))
                except (InvalidOperation, ValueError):
                    cost = None
            rows.append(EvalCaseResult(
                run=run,
                case_id=str(case.get('case_id') or '')[:64],
                status=case.get('status') or EvalCaseResult.Status.ERROR,
                machine_status=str(case.get('machine_status') or '')[:32],
                output=case.get('output') if isinstance(case.get('output'), dict) else {},
                error=str(case.get('error') or ''),
                prompt_tokens=int(usage.get('prompt_tokens') or 0),
                completion_tokens=int(usage.get('completion_tokens') or 0),
                cost_est=cost,
            ))
        if rows:
            EvalCaseResult.objects.bulk_create(rows)
    outcome.run = run
    # S-35: after eval обновляет циклы/выдачи (PASS открывает pending, FAIL/
    # DEGRADED приостанавливает active). Сбой хука не подделывает результат
    # S-35a и не превращает красный прогон в PASS — он лишь логируется.
    try:
        from institute.domain.services.attestation import on_eval_run

        on_eval_run(run)
    except Exception:  # noqa: BLE001
        logger.exception('S-35: не удалось обновить кадровый контур после EvalRun #%s', run.pk)
    return outcome


def _prior_pass_exists(eval_ref: str, skill) -> bool:
    if skill is None:
        return False
    return EvalRun.objects.filter(
        eval_ref=eval_ref, skill__code=skill.code, status=EvalRunStatus.PASS, access_allowed=True,
    ).exists()


def _evaluate_cases(dataset, evaluator: EvalEvaluator, seed: int, confidence: float,
                    bootstrap_resamples: int,
                    trusted_timings: dict | None = None) -> tuple[list[dict], list[dict], list[dict], str, str]:
    """Вернуть (case_results, metric_cases, metric_results, blocked_code, blocked_msg)."""
    case_results: list[dict] = []
    metric_cases: list[dict] = []
    timings = trusted_timings if isinstance(trusted_timings, dict) else {}
    for case in dataset.holdout_cases:
        case_id = case['case_id']
        reference = dataset.reference.get(case_id) or {}
        entry = {'case_id': case_id, 'status': 'ok', 'machine_status': '', 'output': {},
                 'error': '', 'usage': {}}
        blocked_code = blocked_msg = ''
        try:
            output = evaluator.evaluate(case)
            if output is None:
                output = {}
            if not isinstance(output, dict):
                raise ValueError('Результат кейса должен быть JSON-объектом (dict).')
            json.dumps(output, allow_nan=False)
            raw_status = output.get('candidate_status')
            if raw_status not in (None, '') and (
                not isinstance(raw_status, str) or raw_status not in VERDICTS
            ):
                raise ValueError(f'invalid_candidate_status: {raw_status!r}')
            entry['output'] = output
            status = raw_status
            entry['machine_status'] = status if isinstance(status, str) else ''
            usage = _usage_of(output)
            entry['usage'] = {
                'prompt_tokens': usage['prompt_tokens'],
                'completion_tokens': usage['completion_tokens'],
                'cost_est': None if usage['cost_est'] is None else str(usage['cost_est']),
                'cost_known': usage['cost_known'],
            }
        except EvaluatorBlocked as exc:
            blocked_code, blocked_msg = exc.code, exc.message
            entry['status'] = 'error'
            entry['error'] = f'{exc.code}: {exc.message}'
        except Exception as exc:  # noqa: BLE001 — сбой кейса фиксируется как ошибка исполнения
            logger.info('Eval %s: кейс %s завершился ошибкой: %s', dataset.eval_ref, case_id, exc)
            entry['status'] = 'error'
            entry['error'] = f'{type(exc).__name__}: {exc}'[:1000]
        case_results.append(entry)
        metric_cases.append({
            'case_id': case_id, 'eval_ref': dataset.eval_ref, 'reference': reference,
            'result': entry['output'] if entry['status'] == 'ok' else None,
            'error': entry['error'],
            # Доверенный хронометраж приходит только из журнала измерений
            # (аргумент run_eval), никогда из выхода оценщика.
            'trusted_timing': timings.get(case_id) if entry['status'] == 'ok' else None,
        })
        if blocked_code:
            return case_results, metric_cases, [], blocked_code, blocked_msg
    metrics = evaluate_metrics(
        dataset.metrics, metric_cases, seed=seed, confidence=confidence,
        bootstrap_resamples=bootstrap_resamples,
    )
    return case_results, metric_cases, metrics, '', ''


def _sample_summary(dataset, evaluated: int) -> dict:
    outcomes: dict[str, int] = {}
    traps: dict[str, int] = {}
    holdout_cases = dataset.holdout_cases
    for case in holdout_cases:
        verdict = str((dataset.reference.get(case['case_id']) or {}).get('verdict') or 'unspecified')
        outcomes[verdict] = outcomes.get(verdict, 0) + 1
        for flag in case.get('trap_flags') or ():
            traps[str(flag)] = traps.get(str(flag), 0) + 1
    return {
        'cases_total': len(dataset.cases),
        'holdout_total': len(dataset.holdout_ids),
        'evaluated': evaluated,
        'outcomes': dict(sorted(outcomes.items())),
        'traps': dict(sorted(traps.items())),
    }


def run_eval(
    eval_ref,
    *,
    evaluator: EvalEvaluator,
    skill=None,
    model: str | None = None,
    provider: str | None = None,
    catalog_dir=None,
    seed: int = 0,
    persist: bool = True,
    trusted_timings: dict | None = None,
) -> EvalOutcome:
    """Прогнать оценку по замороженному набору и вернуть структурированный итог.

    ``trusted_timings`` — словарь ``case_id -> timed_measurement`` из журнала
    хронометража пилота / baseline-мер (контракт
    ``mpi.eval_timed_measurement.v1``). ``t1_seconds`` в выходе оценщика не
    используется для T6: без доверенных записей T6 invalid и допуск закрыт.
    """
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise ValueError('seed должен быть целым числом.')
    if trusted_timings is not None and not isinstance(trusted_timings, dict):
        raise ValueError('trusted_timings должен быть словарём case_id -> timed_measurement.')
    if not isinstance(evaluator, EvalEvaluator) and not (
        hasattr(evaluator, 'evaluate') and hasattr(evaluator, 'validate')
    ):
        raise TypeError('evaluator должен реализовать протокол EvalEvaluator.')
    if skill is None and isinstance(evaluator, HandlerEvaluator):
        skill = evaluator.skill
    if model is None:
        model = getattr(evaluator, 'model', '') or ''
    model = (model or '').strip()
    # S-33 (MAJOR-2): фактический провайдер прогона — явный аргумент маршрута
    # или атрибут оценщика; пишется в отчёт (identity.provider) и в EvalRun.
    if provider is None:
        provider = getattr(evaluator, 'provider', '') or ''
    provider = str(provider or '').strip().lower()
    if persist and skill is None:
        raise ValueError('persist=True требует зарегистрированный skill (EvalRun.skill).')

    report = _base_report(eval_ref)

    def finalize(outcome: EvalOutcome) -> EvalOutcome:
        return _finalize(
            outcome, skill=skill, model=model, seed=seed, persist=persist,
            provider=provider,
        )

    def blocked(code: str, message: str) -> EvalOutcome:
        report.update({'status': EvalRunStatus.BLOCKED, 'access_allowed': False,
                       'invalid_reason': f'{code}: {message}'})
        report['decisions'] = {'pass': False, 'failed_metrics': [], 'blocked_reasons': [code]}
        _finish_report(report)
        return EvalOutcome(status=EvalRunStatus.BLOCKED, access_allowed=False,
                           invalid_reason=f'{code}: {message}', report=report)

    def invalid(code: str, message: str) -> EvalOutcome:
        report.update({'status': EvalRunStatus.INVALID, 'access_allowed': False,
                       'invalid_reason': f'{code}: {message}'})
        report['decisions'] = {'pass': False, 'failed_metrics': [], 'blocked_reasons': [code]}
        _finish_report(report)
        return EvalOutcome(status=EvalRunStatus.INVALID, access_allowed=False,
                           invalid_reason=f'{code}: {message}', report=report)

    try:
        dataset = load_dataset(eval_ref, catalog_dir)
    except EvalBlockedError as exc:
        return finalize(blocked(exc.code, exc.message))
    except EvalIntegrityError as exc:
        return finalize(invalid(exc.code, exc.message))

    report.update({
        'dataset_version': dataset.dataset_version,
        'integrity': {
            'manifest_sha256': dataset.manifest_sha256,
            'cases_sha256': dataset.cases_sha256,
            'reference_sha256': dataset.reference_sha256,
            'holdout_sha256': dataset.holdout_sha256,
            'thresholds_sha256': dataset.thresholds_sha256,
            'checks': list(INTEGRITY_CHECKS),
        },
        'rules': dict(dataset.rules),
        'seed': seed,
    })

    if skill is not None:
        if skill.status != SkillStatus.APPROVED:
            outcome = blocked('skill_not_approved',
                              f'Скилл {skill.code} v{skill.version} не утверждён (И6).')
            return finalize(outcome)
        if (skill.eval_ref or '') != dataset.eval_ref:
            outcome = blocked('skill_eval_ref_mismatch',
                              f'eval_ref скилла {skill.eval_ref!r} != {dataset.eval_ref!r}.')
            return finalize(outcome)

    try:
        evaluator.validate(dataset.eval_ref)
    except EvaluatorBlocked as exc:
        outcome = blocked(exc.code, exc.message)
        return finalize(outcome)

    thresholds = dataset.thresholds
    confidence = thresholds.get('confidence_level', DEFAULT_CONFIDENCE)
    resamples = thresholds.get('bootstrap_resamples', DEFAULT_BOOTSTRAP_RESAMPLES)
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not (0 < confidence < 1):
        outcome = invalid('thresholds_invalid', 'confidence_level должен быть числом из (0, 1).')
        return finalize(outcome)
    if isinstance(resamples, bool) or not isinstance(resamples, int) or resamples < 1:
        outcome = invalid('thresholds_invalid', 'bootstrap_resamples должен быть целым >= 1.')
        return finalize(outcome)

    try:
        case_results, _metric_cases, metrics, bcode, bmsg = _evaluate_cases(
            dataset, evaluator, seed, float(confidence), resamples, trusted_timings,
        )
    except MetricConfigError as exc:
        outcome = invalid('metric_config_invalid', str(exc))
        return finalize(outcome)
    if bcode:
        report['case_results'] = case_results
        outcome = blocked(bcode, bmsg)
        return finalize(outcome)

    failed = [m['id'] for m in metrics if not m['met']]
    passed = not failed
    status = EvalRunStatus.PASS if passed else EvalRunStatus.FAIL
    degraded = False
    invalid_metrics = [m for m in metrics if m.get('invalid')]
    invalid_reason = ''
    if invalid_metrics:
        # Недостаточное покрытие/пары T6 или иная структурно невалидная
        # метрика — прогон invalid, допуск закрыт (не fail/degraded/pass).
        passed = False
        status = EvalRunStatus.INVALID
        invalid_reason = 'metric_invalid: ' + '; '.join(
            f"{m['id']}:{m.get('invalid_reason') or 'invalid'}" for m in invalid_metrics
        )
    elif not passed and persist and _prior_pass_exists(dataset.eval_ref, skill):
        status = EvalRunStatus.DEGRADED
        degraded = True

    prompt_versions = list(_skill_prompt_versions(skill) or getattr(evaluator, 'prompt_versions', ()) or ())
    usage_totals = {'prompt_tokens': 0, 'completion_tokens': 0, 'cost_est': Decimal('0'),
                    'cost_known': True, 'cases_with_usage': 0}
    for entry in case_results:
        usage = entry.get('usage') or {}
        usage_totals['prompt_tokens'] += int(usage.get('prompt_tokens') or 0)
        usage_totals['completion_tokens'] += int(usage.get('completion_tokens') or 0)
        if usage.get('cost_known'):
            usage_totals['cases_with_usage'] += 1
            usage_totals['cost_est'] += Decimal(str(usage.get('cost_est')))
        else:
            usage_totals['cost_known'] = False
    report.update({
        'status': status,
        'access_allowed': passed,
        'degraded': degraded,
        'invalid_reason': invalid_reason,
        'identity': {
            'skill': _skill_identity(skill),
            'model': model,
            'provider': provider,
            'prompt_versions': sorted(prompt_versions),
            'evaluator': getattr(evaluator, 'identity', type(evaluator).__name__),
            'seed': seed,
            'confidence_level': float(confidence),
            'bootstrap_resamples': resamples,
        },
        'sample': _sample_summary(dataset, len(case_results)),
        'metrics': metrics,
        'decisions': {'pass': passed, 'failed_metrics': failed, 'blocked_reasons': []},
        'usage': {
            'prompt_tokens': usage_totals['prompt_tokens'],
            'completion_tokens': usage_totals['completion_tokens'],
            'cost_est': str(usage_totals['cost_est']) if usage_totals['cost_known'] else None,
            'cost_known': usage_totals['cost_known'],
            'cases_with_usage': usage_totals['cases_with_usage'],
        },
        'case_results': case_results,
    })
    _finish_report(report)
    outcome = EvalOutcome(status=status, access_allowed=passed, degraded=degraded,
                          invalid_reason=invalid_reason, report=report)
    return finalize(outcome)


def _finalize(outcome: EvalOutcome, *, skill, model: str, seed: int, persist: bool,
              provider: str = '') -> EvalOutcome:
    if persist:
        return _persist_outcome(
            outcome, skill=skill, model=model, seed=seed, provider=provider,
        )
    return outcome


def _mark_invalid(run: EvalRun, reason: str) -> EvalRun:
    run.status = EvalRunStatus.INVALID
    run.access_allowed = False
    run.invalid_reason = reason
    run.verified_at = timezone.now()
    run.save(update_fields=['status', 'access_allowed', 'invalid_reason', 'verified_at', 'updated_at'])
    return run


def verify_eval_run(run: EvalRun, *, catalog_dir=None) -> EvalRun:
    """Проверить, что заморозка набора/порогов не изменилась после прогона.

    Расхождение SHA-256 (включая смену порога после прогона) → ``invalid``,
    допуск закрывается. Целостный прогон сохраняет прежний статус.
    """
    try:
        dataset = load_dataset(run.eval_ref, catalog_dir)
    except EvalBlockedError as exc:
        return _mark_invalid(run, f'{exc.code}: {exc.message}')
    except EvalIntegrityError as exc:
        return _mark_invalid(run, f'{exc.code}: {exc.message}')
    changed = []
    for field_name, current in (
        ('manifest_sha256', dataset.manifest_sha256),
        ('cases_sha256', dataset.cases_sha256),
        ('reference_sha256', dataset.reference_sha256),
        ('holdout_sha256', dataset.holdout_sha256),
        ('thresholds_sha256', dataset.thresholds_sha256),
    ):
        if getattr(run, field_name) != current:
            changed.append(field_name)
    if dataset.dataset_version != run.dataset_version:
        changed.append('dataset_version')
    if changed:
        if 'thresholds_sha256' in changed:
            reason = 'thresholds_changed_after_run: ' + ', '.join(changed)
        else:
            reason = 'dataset_changed_after_run: ' + ', '.join(changed)
        return _mark_invalid(run, reason)
    expected_report_hash = sha256_json({k: v for k, v in (run.report or {}).items() if k != 'report_sha256'})
    if run.report_sha256 and expected_report_hash != run.report_sha256:
        return _mark_invalid(run, 'report_tampered: sha256 отчёта не совпадает с сохранённым.')
    # S-33 (MAJOR-2): провайдер обязан быть согласован между колонкой и
    # отчётом прогона; расхождение — подмена привязки → invalid.
    column_provider = str(getattr(run, 'provider', '') or '').strip().lower()
    identity_provider = str(((run.report or {}).get('identity') or {}).get('provider') or '').strip().lower()
    if column_provider and identity_provider and column_provider != identity_provider:
        return _mark_invalid(
            run,
            'provider_identity_mismatch: EvalRun.provider не совпадает с '
            'отчётом прогона.',
        )
    if run.status == EvalRunStatus.PASS and not run.access_allowed:
        return _mark_invalid(run, 'inconsistent_state: pass без допуска.')
    run.verified_at = timezone.now()
    run.save(update_fields=['verified_at', 'updated_at'])
    return run


def _effective_provider(run) -> str:
    """Провайдер прогона: колонка EvalRun, иначе identity.provider отчёта."""
    provider = str(getattr(run, 'provider', '') or '').strip().lower()
    if provider:
        return provider
    identity = (run.report or {}).get('identity') or {}
    return str(identity.get('provider') or '').strip().lower()


def admission_status(eval_ref, *, skill=None, model: str = '', provider: str = '',
                     catalog_dir=None) -> dict:
    """Структурированный статус допуска для S-35 (последний прогон по eval_ref).

    Допуск открыт только если последний прогон — ``pass`` с целой заморозкой.
    ``fail``/``degraded``/``invalid``/``blocked`` или отсутствие прогона →
    ``allowed=False`` (блокировка допуска/выдачи).

    ``skill`` обязателен: без него статус ``blocked/skill_not_specified``
    (нельзя вернуть pass чужого скилла). Скилл должен быть утверждён и его
    ``eval_ref`` совпадать с запрошенным; иначе ``blocked`` с причиной.
    ``provider`` (S-33 MAJOR-2): при непустом значении рассматриваются только
    прогоны этого провайдера (и legacy-прогоны без провайдера — их оценивает
    gate по однозначности модели в реестре); PASS другого провайдера не
    засчитывается (``provider_not_attested``).
    """
    ref = str(eval_ref or '')
    if skill is None:
        return {'allowed': False, 'status': 'blocked', 'reason': 'skill_not_specified',
                'run_id': None, 'degraded': False}
    if skill.status != SkillStatus.APPROVED:
        return {'allowed': False, 'status': 'blocked', 'reason': 'skill_not_approved',
                'run_id': None, 'degraded': False}
    if (skill.eval_ref or '') != ref:
        return {'allowed': False, 'status': 'blocked', 'reason': 'skill_eval_ref_mismatch',
                'run_id': None, 'degraded': False}
    qs = EvalRun.objects.filter(eval_ref=ref, skill=skill)
    if model:
        qs = qs.filter(model_name=model)
    # S-33 (MAJOR-2): выборка ограничивается запрошенным провайдером; legacy-
    # прогоны без провайдера (колонка и отчёт пусты) остаются кандидатами и
    # оцениваются gate'ом (учитываются только при однозначности модели).
    provider = str(provider or '').strip().lower()
    runs = list(qs.order_by('-created_at', '-pk')[:200])
    if provider:
        for_provider = [
            item for item in runs
            if _effective_provider(item) in ('', provider)
        ]
        if not for_provider and runs:
            return {'allowed': False, 'status': 'blocked', 'reason': 'provider_not_attested',
                    'run_id': None, 'degraded': False}
        runs = for_provider
    run = runs[0] if runs else None
    if run is None:
        return {'allowed': False, 'status': 'blocked', 'reason': 'no_eval_run',
                'run_id': None, 'degraded': False}
    run = verify_eval_run(run, catalog_dir=catalog_dir)
    allowed = run.status == EvalRunStatus.PASS and bool(run.access_allowed)
    reason = '' if allowed else (run.invalid_reason or f'status:{run.status}')
    return {'allowed': allowed, 'status': str(run.status), 'reason': reason,
            'run_id': run.pk, 'degraded': bool(run.degraded)}
