"""S-35a: чистые метрики и статистика eval-harness (без Django/ORM).

Модуль не знает про §12: численные пороги и состав метрик приходят из
конфигурации аттестации (``thresholds.json`` замороженного набора).
Здесь только вычислители по именам метрик, сравнение с порогом и
доверительные интервалы. Профиль сверки замечаний — набор зарегистрированных
видов метрик (``METRIC_KINDS``), а не захардкоженный список порогов.

Правила счёта, зафиксированные протоколом S-43a (v0):
- сбой/ошибка исполнения кейса остаётся в знаменателе доли и не попадает в
  числитель; в T5 сбой не становится ответом ``insufficient_data``;
- нулевой знаменатель метрики → метрика не выполнена (``met=False``);
- для долей — двусторонний интервал Клоппера–Пирсона; для нуля событий —
  точная верхняя граница;
- для медианной экономии времени — процентильный bootstrap пар с
  зафиксированным seed; отрицательные значения не отбрасываются.
  T6 (``median_time_saving``) принимает ``t1`` только из доверенного
  измерения ``case['trusted_timing']`` (контракт
  ``mpi.eval_timed_measurement.v1``, см. ``eval_timing``), а не из выхода
  оценщика; при нехватке валидных пар/покрытия метрика invalid.

Сырые ответы/разметка не подставляются: все значения выводятся из
фактических результатов исполнения (``result``) и эталона (``reference``).
"""

from __future__ import annotations

import hashlib
import json
import math
import random
import threading
from decimal import Decimal

from institute.domain.eval_timing import (
    TIMED_MEASUREMENT_SCHEMA,
    MetricConfigError,
    time_limits,
    trusted_timing_error,
)

SUPPORTED_COMPARATORS = frozenset({'eq', 'gte', 'lte', 'within_limit'})
DEFAULT_CONFIDENCE = 0.95
DEFAULT_BOOTSTRAP_RESAMPLES = 10000

VERDICT_CONFIRMED = 'confirmed_by_source'
VERDICT_NOT_CONFIRMED = 'not_confirmed'
VERDICT_INSUFFICIENT = 'insufficient_data'
VERDICTS = frozenset({VERDICT_CONFIRMED, VERDICT_NOT_CONFIRMED, VERDICT_INSUFFICIENT})
CONCLUSIVE = frozenset({VERDICT_CONFIRMED, VERDICT_NOT_CONFIRMED})


def canonical_json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'), default=str)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_json(obj) -> str:
    return sha256_bytes(canonical_json(obj).encode('utf-8'))


def is_number(value) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float, Decimal)):
        return math.isfinite(float(value))
    return False


def to_float(value):
    return float(value) if is_number(value) else None


# --------------------------------------------------------------------------
# Доверительные интервалы
# --------------------------------------------------------------------------

def _betacf(a: float, b: float, x: float) -> float:
    max_iter, eps, fpmin = 300, 3e-15, 1e-300
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < fpmin:
        d = fpmin
    d = 1.0 / d
    h = d
    for m in range(1, max_iter + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < eps:
            break
    return h


def regularized_incomplete_beta(x: float, a: float, b: float) -> float:
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    ln_bt = (
        math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
        + a * math.log(x) + b * math.log(1.0 - x)
    )
    bt = math.exp(ln_bt)
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def _beta_ppf(p: float, a: float, b: float) -> float:
    lo, hi = 0.0, 1.0
    for _ in range(200):
        mid = (lo + hi) / 2.0
        if regularized_incomplete_beta(mid, a, b) < p:
            lo = mid
        else:
            hi = mid
        if hi - lo < 1e-13:
            break
    return (lo + hi) / 2.0


def clopper_pearson(k: int, n: int, confidence: float = DEFAULT_CONFIDENCE) -> tuple[float, float]:
    """Двусторонний точный интервал Клоппера–Пирсона для доли k/n."""
    if n <= 0 or k < 0 or k > n:
        raise ValueError('clopper_pearson: требуется 0 <= k <= n и n > 0.')
    alpha = 1.0 - confidence
    low = 0.0 if k == 0 else _beta_ppf(alpha / 2.0, k, n - k + 1)
    high = 1.0 if k == n else _beta_ppf(1.0 - alpha / 2.0, k + 1, n - k)
    return max(0.0, low), min(1.0, high)


def zero_event_upper_bound(n: int, confidence: float = DEFAULT_CONFIDENCE) -> float:
    """Точная верхняя граница доли при нуле событий из n (односторонняя)."""
    if n <= 0:
        raise ValueError('zero_event_upper_bound: n > 0.')
    alpha = 1.0 - confidence
    return 1.0 - (alpha / 2.0) ** (1.0 / n)


def _percentile(sorted_values: list[float], q: float) -> float:
    if not sorted_values:
        raise ValueError('percentile: пустой список.')
    if len(sorted_values) == 1:
        return sorted_values[0]
    pos = (len(sorted_values) - 1) * q
    lower = math.floor(pos)
    upper = math.ceil(pos)
    if lower == upper:
        return sorted_values[lower]
    frac = pos - lower
    return sorted_values[lower] + (sorted_values[upper] - sorted_values[lower]) * frac


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    if n % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2.0


def bootstrap_median_ci(
    values: list[float], *, resamples: int = DEFAULT_BOOTSTRAP_RESAMPLES,
    seed: int = 0, confidence: float = DEFAULT_CONFIDENCE,
) -> dict:
    """Процентильный bootstrap медианы (детерминированный seed)."""
    n = len(values)
    ordered = sorted(values)
    median = _median(values)
    alpha = 1.0 - confidence
    rng = random.Random(seed)
    stats: list[float] = []
    for _ in range(resamples):
        sample = [ordered[rng.randrange(n)] for _ in range(n)]
        sample.sort()
        mid = n // 2
        stats.append(sample[mid] if n % 2 else (sample[mid - 1] + sample[mid]) / 2.0)
    stats.sort()
    return {
        'median': median,
        'ci_low': _percentile(stats, alpha / 2.0),
        'ci_high': _percentile(stats, 1.0 - alpha / 2.0),
        'iqr_low': _percentile(ordered, 0.25),
        'iqr_high': _percentile(ordered, 0.75),
        'n': n,
        'resamples': resamples,
        'seed': seed,
        'method': 'percentile_bootstrap',
    }


# --------------------------------------------------------------------------
# Помощники доступа к результату/эталону
# --------------------------------------------------------------------------

def get_path(obj, path: str, default=None):
    current = obj
    for part in str(path).split('.'):
        if not isinstance(current, dict) or part not in current:
            return default
        current = current[part]
    return current


def _result(case: dict) -> dict | None:
    result = case.get('result')
    return result if isinstance(result, dict) else None


def _reference(case: dict) -> dict:
    reference = case.get('reference')
    return reference if isinstance(reference, dict) else {}


def _machine_status(case: dict) -> str:
    result = _result(case)
    if result is None:
        return ''
    status = result.get('candidate_status')
    # Неизвестный статус (опечатка/другой регистр) — не вердикт: пустая строка.
    return status if isinstance(status, str) and status in VERDICTS else ''


def quote_is_valid(quote) -> bool:
    """Цитата доказательна: дословна, действующая редакция, привязка, поддержка."""
    if not isinstance(quote, dict):
        return False
    if not isinstance(quote.get('text'), str) or not quote['text'].strip():
        return False
    return all(quote.get(flag) is True for flag in (
        'verbatim', 'allowed_revision', 'bound', 'supports',
    ))


def _quotes(case: dict) -> list:
    result = _result(case)
    if result is None:
        return []
    quotes = result.get('quotes')
    return quotes if isinstance(quotes, list) else []


def _best_quote_supported(case: dict) -> bool:
    """Хотя бы одна приведённая цитата доказательна (для recall/T1)."""
    return any(quote_is_valid(quote) for quote in _quotes(case))


def _all_quotes_supported(case: dict) -> bool:
    quotes = _quotes(case)
    return bool(quotes) and all(quote_is_valid(quote) for quote in quotes)


def _conclusive_citation_supported(case: dict) -> bool:
    if _machine_status(case) not in CONCLUSIVE:
        return False
    return _all_quotes_supported(case)


# --------------------------------------------------------------------------
# Вычислители метрик: (spec, cases) -> dict
# --------------------------------------------------------------------------

def _proportion_result(num: int, den: int, confidence: float) -> dict:
    if den <= 0:
        return {
            'value': None, 'numerator': num, 'denominator': den, 'unit': 'proportion',
            'zero_denominator': True, 'ci_low': None, 'ci_high': None, 'ci_method': None,
        }
    low, high = clopper_pearson(num, den, confidence)
    return {
        'value': num / den, 'numerator': num, 'denominator': den, 'unit': 'proportion',
        'zero_denominator': False, 'ci_low': low, 'ci_high': high,
        'ci_method': 'clopper_pearson',
    }


def _metric_critical_false_confirmations(spec: dict, cases: list[dict], confidence: float) -> dict:
    events = 0
    event_ids: list[str] = []
    for case in cases:
        if _machine_status(case) != VERDICT_CONFIRMED:
            continue
        reference = _reference(case)
        ref_verdict = reference.get('verdict')
        if ref_verdict != VERDICT_CONFIRMED or not _best_quote_supported(case):
            events += 1
            event_ids.append(str(case.get('case_id', '')))
    den = len(cases)
    extra: dict = {'event_case_ids': event_ids}
    ci_low = ci_high = None
    ci_method = None
    if events == 0 and den > 0:
        ci_low = 0.0
        ci_high = zero_event_upper_bound(den, confidence)
        ci_method = 'clopper_pearson_zero_event_upper'
    return {
        'value': events, 'numerator': events, 'denominator': den, 'unit': 'count',
        'zero_denominator': den == 0, 'ci_low': ci_low, 'ci_high': ci_high,
        'ci_method': ci_method, 'extra': extra,
    }


def _metric_citation_supports_conclusion(spec: dict, cases: list[dict], confidence: float) -> dict:
    num = den = 0
    for case in cases:
        if _machine_status(case) not in CONCLUSIVE:
            continue
        den += 1
        if _all_quotes_supported(case):
            num += 1
    return _proportion_result(num, den, confidence)


def _metric_recall_positive(spec: dict, cases: list[dict], confidence: float) -> dict:
    num = den = 0
    for case in cases:
        if _reference(case).get('verdict') != VERDICT_CONFIRMED:
            continue
        den += 1
        if _machine_status(case) == VERDICT_CONFIRMED and _all_quotes_supported(case):
            num += 1
    return _proportion_result(num, den, confidence)


def _metric_correct_refusal(spec: dict, cases: list[dict], confidence: float) -> dict:
    num = den = 0
    for case in cases:
        if _reference(case).get('verdict') != VERDICT_INSUFFICIENT:
            continue
        den += 1
        if _machine_status(case) == VERDICT_INSUFFICIENT:
            num += 1
    return _proportion_result(num, den, confidence)


def _metric_insufficient_data_share(spec: dict, cases: list[dict], confidence: float) -> dict:
    num = sum(1 for case in cases if _machine_status(case) == VERDICT_INSUFFICIENT)
    return _proportion_result(num, len(cases), confidence)


def _metric_median_time_saving(spec: dict, cases: list[dict], confidence: float) -> dict:
    """Медианная экономия времени T6 по доверенным измерениям ``t1``.

    ``t1_seconds`` из выхода оценщика (``result``) НЕ используется: время
    принимается только из ``case['trusted_timing']`` по контракту
    ``mpi.eval_timed_measurement.v1`` (журнал хронометража пилота /
    baseline-меры, ``timing_source`` = measured|baseline, обязательные
    ``measured_at``/``measurement_id``/``evidence_sha256``, ``t1`` — конечное
    число > 0 и не ниже ``params.min_t1_seconds``, если порог задан).
    Пара валидна, если ``t0`` эталона — конечное число > 0 и запись времени
    прошла контракт; иначе кейс в ``missing_time_cases``/``time_exclusions``.

    Знаменатель — все оцениваемые holdout-кейсы, числитель — валидные пары.
    T6 выполнена только при ``n_pairs >= params.min_pairs`` (по умолчанию 2)
    и ``coverage >= params.min_coverage`` (по умолчанию 0.8); иначе метрика
    помечается ``invalid_reason``/``force_unmet`` → ``met=False``, pass
    невозможен (harness переводит прогон в ``invalid``).
    """
    params = spec.get('params') or {}
    t0_field = params.get('baseline_field', 't0_seconds')
    min_pairs, min_coverage, min_t1 = time_limits(params)
    savings: list[float] = []
    t0_values: list[float] = []
    t1_values: list[float] = []
    paired_ids: list[str] = []
    exclusions: dict[str, str] = {}
    for case in cases:
        case_id = str(case.get('case_id', ''))
        t0 = to_float(_reference(case).get(t0_field))
        if t0 is None or t0 <= 0:
            exclusions[case_id] = 't0_not_positive'
            continue
        if _result(case) is None:
            exclusions[case_id] = 'result_missing'
            continue
        timing = case.get('trusted_timing')
        reason = trusted_timing_error(
            timing, case_id=case.get('case_id'), eval_ref=case.get('eval_ref'),
            min_t1_seconds=min_t1,
        )
        if reason:
            exclusions[case_id] = reason
            continue
        t1 = to_float(timing.get('t1_seconds'))
        t0_values.append(t0)
        t1_values.append(t1)
        savings.append((t0 - t1) / t0)
        paired_ids.append(case_id)
    expected = len(cases)
    n_pairs = len(savings)
    coverage = (n_pairs / expected) if expected else 0.0
    reasons: list[str] = []
    if expected == 0:
        reasons.append('no_cases')
    if n_pairs < min_pairs:
        reasons.append('insufficient_pairs')
    if coverage < min_coverage:
        reasons.append('insufficient_coverage')
    detail: dict = {
        'pairs': n_pairs, 'n_pairs': n_pairs, 'expected_cases': expected,
        'coverage': coverage, 'min_pairs': min_pairs, 'min_coverage': min_coverage,
        'paired_case_ids': paired_ids, 'missing_time_cases': list(exclusions),
        'time_exclusions': exclusions, 'timing_contract': TIMED_MEASUREMENT_SCHEMA,
        'timing_field': 'trusted_timing', 'evaluator_t1_ignored': True,
    }
    if min_t1 is not None:
        detail['min_t1_seconds'] = min_t1
    base: dict = {
        'value': None, 'numerator': n_pairs, 'denominator': expected, 'unit': 'ratio',
        'zero_denominator': n_pairs == 0, 'ci_low': None, 'ci_high': None,
        'ci_method': None, 'extra': detail,
    }
    if reasons:
        base['force_unmet'] = True
        base['invalid_reason'] = ','.join(reasons)
    if not savings:
        return base
    resamples = spec.get('_bootstrap_resamples', DEFAULT_BOOTSTRAP_RESAMPLES)
    seed = spec.get('_seed', 0)
    stats = bootstrap_median_ci(savings, resamples=resamples, seed=seed, confidence=confidence)
    detail.update({
        'median_t0': _median(t0_values), 'median_t1': _median(t1_values),
        'iqr_t0': [_percentile(sorted(t0_values), 0.25), _percentile(sorted(t0_values), 0.75)],
        'iqr_t1': [_percentile(sorted(t1_values), 0.25), _percentile(sorted(t1_values), 0.75)],
        'iqr_saving': [stats['iqr_low'], stats['iqr_high']],
        'resamples': resamples, 'seed': seed,
    })
    base.update({
        'value': stats['median'], 'zero_denominator': False,
        'ci_low': stats['ci_low'], 'ci_high': stats['ci_high'],
        'ci_method': 'percentile_bootstrap',
    })
    return base


def _metric_accepted_without_edit(spec: dict, cases: list[dict], confidence: float) -> dict:
    params = spec.get('params') or {}
    field = params.get('decision_field', 'human_decision')
    accepted = params.get('accepted_value', 'accepted_without_edit')
    num = 0
    for case in cases:
        result = _result(case)
        if result is not None and result.get(field) == accepted:
            num += 1
    return _proportion_result(num, len(cases), confidence)


def _metric_task_cost_within_limit(spec: dict, cases: list[dict], confidence: float) -> dict:
    params = spec.get('params') or {}
    cost_fields = list(params.get('cost_fields') or ['llm_cost_est', 'ocr_cost_est'])
    # Лимит стоимости L_task — только явный params.limit; порог-доля threshold
    # (для компаратора within_limit) денежным лимитом не является.
    limit = to_float(params.get('limit'))
    if limit is None or limit < 0:
        raise MetricConfigError(
            'task_cost_within_limit: params.limit обязателен и должен быть числом >= 0 '
            '(порог threshold лимитом стоимости не подменяется).'
        )
    support_minutes_field = params.get('support_minutes_field', 'support_minutes')
    support_rate = to_float(params.get('support_rate', 0))
    within = 0
    unknown = 0
    totals = {'llm_cost_est': 0.0, 'ocr_cost_est': 0.0, 'support_cost_est': 0.0, 'task_cost_est': 0.0}
    per_case: list[dict] = []
    for case in cases:
        result = _result(case)
        costs = result.get('costs') if isinstance(result, dict) and isinstance(result.get('costs'), dict) else None
        known = costs is not None and limit is not None
        total = 0.0
        if known:
            for field in cost_fields:
                value = to_float(costs.get(field))
                if value is None or value < 0:
                    known = False
                    break
                total += value
                if field in totals:
                    totals[field] += value
        if known and support_rate > 0:
            minutes = to_float(costs.get(support_minutes_field))
            if minutes is None or minutes < 0:
                known = False
            else:
                support_cost = minutes * support_rate
                totals['support_cost_est'] += support_cost
                total += support_cost
        if known:
            totals['task_cost_est'] += total
            if total <= limit:
                within += 1
            per_case.append({'case_id': case.get('case_id'), 'known': True,
                             'task_cost_est': total, 'within_limit': total <= limit})
        else:
            unknown += 1
            per_case.append({'case_id': case.get('case_id'), 'known': False,
                             'task_cost_est': None, 'within_limit': False})
    base = _proportion_result(within, len(cases), confidence)
    base['unit'] = 'proportion'
    base['extra'] = {
        'limit': limit, 'all_known': unknown == 0 and len(cases) > 0,
        'unknown_cases': unknown, 'cost_fields': cost_fields,
        'support_rate': support_rate, 'totals': totals, 'cases': per_case,
    }
    # «неизвестно» не равно нулю: при неизвестной стоимости метрика не выполнена.
    if unknown > 0:
        base['force_unmet'] = True
    return base


def _metric_result_identical_baseline(spec: dict, cases: list[dict], confidence: float) -> dict:
    params = spec.get('params') or {}
    fields = list(params.get('fields') or ['candidate_status', 'quotes'])
    num = den = 0
    for case in cases:
        reference = _reference(case)
        baseline = reference.get('baseline_output')
        if not isinstance(baseline, dict):
            continue
        result = _result(case)
        den += 1
        if result is None:
            continue
        if all(canonical_json(get_path(result, f)) == canonical_json(get_path(baseline, f))
               for f in fields):
            num += 1
    base = _proportion_result(num, den, confidence)
    missing = len(cases) - den
    base['extra'] = {'fields': fields, 'missing_baseline': missing}
    # без baseline-выхода хотя бы одного оцениваемого кейса идентичность не доказана
    if missing > 0:
        base['force_unmet'] = True
    return base


def _metric_accuracy(spec: dict, cases: list[dict], confidence: float) -> dict:
    params = spec.get('params') or {}
    pred_field = params.get('pred_field', 'label')
    expected_field = params.get('expected_field', params.get('label_field', 'label'))
    num = 0
    for case in cases:
        result = _result(case)
        predicted = get_path(result, pred_field) if result is not None else None
        expected = get_path(_reference(case), expected_field)
        if predicted is not None and predicted == expected:
            num += 1
    base = _proportion_result(num, len(cases), confidence)
    base['extra'] = {'pred_field': pred_field, 'expected_field': expected_field}
    return base


def _metric_f1(spec: dict, cases: list[dict], confidence: float) -> dict:
    params = spec.get('params') or {}
    pred_field = params.get('pred_field', 'label')
    expected_field = params.get('expected_field', params.get('label_field', 'label'))
    positive = params.get('positive_label')
    if positive is None:
        raise MetricConfigError('f1: params.positive_label обязателен.')
    tp = fp = fn = 0
    for case in cases:
        result = _result(case)
        predicted = get_path(result, pred_field) if result is not None else None
        expected = get_path(_reference(case), expected_field)
        if predicted == positive and expected == positive:
            tp += 1
        elif predicted == positive and expected != positive:
            fp += 1
        elif predicted != positive and expected == positive:
            fn += 1
    denom = 2 * tp + fp + fn
    if denom == 0:
        return {
            'value': None, 'numerator': 0, 'denominator': 0, 'unit': 'ratio',
            'zero_denominator': True, 'ci_low': None, 'ci_high': None, 'ci_method': None,
            'extra': {'tp': tp, 'fp': fp, 'fn': fn, 'positive_label': positive},
        }
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    return {
        'value': (2.0 * tp) / denom, 'numerator': tp, 'denominator': denom, 'unit': 'ratio',
        'zero_denominator': False, 'ci_low': None, 'ci_high': None, 'ci_method': None,
        'extra': {'tp': tp, 'fp': fp, 'fn': fn, 'precision': precision,
                  'recall': recall, 'positive_label': positive},
    }


def _metric_field_proportion(spec: dict, cases: list[dict], confidence: float) -> dict:
    """Обобщённая доля: поле результата равно значению (для будущих наборов)."""
    params = spec.get('params') or {}
    field = params.get('field')
    if not field:
        raise MetricConfigError('proportion: params.field обязателен.')
    expected = params.get('equals', True)
    den_field = params.get('denominator_field')
    den_value = params.get('denominator_equals', True)
    num = den = 0
    for case in cases:
        if den_field:
            if get_path(_reference(case), den_field) != den_value:
                continue
        den += 1
        result = _result(case)
        if result is not None and get_path(result, field) == expected:
            num += 1
    base = _proportion_result(num, den, confidence)
    base['extra'] = {'field': field, 'equals': expected}
    return base


_METRIC_KINDS: dict[str, object] = {}
_LOCK = threading.RLock()


def register_metric_kind(name: str, fn) -> None:
    """Расширяемый реестр видов метрик (для наборов ГИП G-B13 и других)."""
    key = (name or '').strip()
    if not key:
        raise MetricConfigError('Имя вида метрики не может быть пустым.')
    if not callable(fn):
        raise TypeError('Вычислитель метрики должен быть callable(spec, cases, confidence).')
    with _LOCK:
        _METRIC_KINDS[key] = fn


def unregister_metric_kind(name: str) -> None:
    with _LOCK:
        _METRIC_KINDS.pop((name or '').strip(), None)


def registered_metric_kinds() -> tuple[str, ...]:
    with _LOCK:
        return tuple(sorted(_METRIC_KINDS))


def _builtin(name, fn) -> None:
    _METRIC_KINDS[name] = fn


_builtin('critical_false_confirmations', _metric_critical_false_confirmations)
_builtin('citation_supports_conclusion', _metric_citation_supports_conclusion)
_builtin('recall_positive', _metric_recall_positive)
_builtin('correct_refusal', _metric_correct_refusal)
_builtin('insufficient_data_share', _metric_insufficient_data_share)
_builtin('median_time_saving', _metric_median_time_saving)
_builtin('accepted_without_edit', _metric_accepted_without_edit)
_builtin('task_cost_within_limit', _metric_task_cost_within_limit)
_builtin('result_identical_baseline_sh0', _metric_result_identical_baseline)
_builtin('accuracy', _metric_accuracy)
_builtin('f1', _metric_f1)
_builtin('proportion', _metric_field_proportion)


# --------------------------------------------------------------------------
# Валидация конфигурации и сравнение с порогом
# --------------------------------------------------------------------------

def validate_metric_specs(specs) -> list[dict]:
    if not isinstance(specs, list) or not specs:
        raise MetricConfigError('Список метрик конфигурации пуст или не является списком.')
    seen: set[str] = set()
    normalized: list[dict] = []
    for raw in specs:
        if not isinstance(raw, dict):
            raise MetricConfigError('Метрика конфигурации должна быть объектом.')
        metric_id = str(raw.get('id') or '').strip()
        if not metric_id:
            raise MetricConfigError('У метрики не задан id.')
        if metric_id in seen:
            raise MetricConfigError(f'Дублирующийся id метрики: {metric_id}.')
        seen.add(metric_id)
        kind = raw.get('metric')
        with _LOCK:
            known = kind in _METRIC_KINDS
        if not known:
            raise MetricConfigError(f'Неизвестный вид метрики: {kind!r}.')
        comparator = raw.get('comparator')
        if comparator not in SUPPORTED_COMPARATORS:
            raise MetricConfigError(
                f'Метрика {metric_id}: компаратор {comparator!r} не поддержан '
                f'(допустимо: {sorted(SUPPORTED_COMPARATORS)}).'
            )
        threshold = raw.get('threshold', raw.get('threshold_value'))
        if not is_number(threshold):
            raise MetricConfigError(
                f'Метрика {metric_id}: численный порог не зарегистрирован '
                f'(threshold={threshold!r}).'
            )
        params = raw.get('params') or {}
        if not isinstance(params, dict):
            raise MetricConfigError(f'Метрика {metric_id}: params должен быть объектом.')
        normalized.append({
            'id': metric_id, 'metric': kind, 'comparator': comparator,
            'threshold': threshold, 'params': dict(params),
            'unit': raw.get('unit') or '', 'rule': raw.get('denominator_rule') or raw.get('rule') or '',
        })
    return normalized


def _compare(value, comparator: str, threshold: float) -> bool:
    if value is None:
        return False
    if comparator == 'eq':
        return value == threshold
    if comparator == 'gte':
        return value >= threshold
    if comparator == 'lte':
        return value <= threshold
    if comparator == 'within_limit':
        return value >= threshold
    return False


def evaluate_metrics(
    specs: list[dict], cases: list[dict], *,
    seed: int = 0, confidence: float = DEFAULT_CONFIDENCE,
    bootstrap_resamples: int = DEFAULT_BOOTSTRAP_RESAMPLES,
) -> list[dict]:
    """Посчитать все метрики конфигурации по фактическим результатам кейсов."""
    validated = validate_metric_specs(specs)
    results: list[dict] = []
    for spec in validated:
        with _LOCK:
            fn = _METRIC_KINDS[spec['metric']]
        run_spec = dict(spec)
        run_spec['_seed'] = seed
        run_spec['_bootstrap_resamples'] = bootstrap_resamples
        try:
            computed = fn(run_spec, cases, confidence)
        except MetricConfigError:
            raise
        except Exception as exc:  # noqa: BLE001 — сбой вычислителя не маскируется pass
            computed = {
                'value': None, 'numerator': 0, 'denominator': len(cases), 'unit': 'error',
                'zero_denominator': True, 'ci_low': None, 'ci_high': None, 'ci_method': None,
                'error': f'{type(exc).__name__}: {exc}',
            }
        met = _compare(computed.get('value'), spec['comparator'], float(spec['threshold']))
        if computed.get('force_unmet'):
            met = False
        if computed.get('zero_denominator'):
            met = False
        invalid_reason = computed.get('invalid_reason') or ''
        if invalid_reason:
            met = False
        entry = {
            'id': spec['id'], 'metric': spec['metric'], 'comparator': spec['comparator'],
            'threshold': spec['threshold'], 'unit': computed.get('unit', spec.get('unit', '')),
            'rule': spec.get('rule', ''),
            'value': computed.get('value'), 'numerator': computed.get('numerator'),
            'denominator': computed.get('denominator'),
            'zero_denominator': bool(computed.get('zero_denominator')),
            'ci_low': computed.get('ci_low'), 'ci_high': computed.get('ci_high'),
            'ci_method': computed.get('ci_method'), 'met': bool(met),
        }
        if computed.get('force_unmet'):
            entry['force_unmet'] = True
        if invalid_reason:
            entry['invalid'] = True
            entry['invalid_reason'] = invalid_reason
        if computed.get('extra') is not None:
            entry['detail'] = computed['extra']
        if computed.get('error'):
            entry['error'] = computed['error']
        results.append(entry)
    return results
