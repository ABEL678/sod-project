"""S-35a: контракт доверенного хронометража T6 (чистый домен, без Django).

T6 (``median_time_saving``) не доверяет ``t1_seconds`` из выхода оценщика:
значение из ``result`` игнорируется. Время ``t1`` принимается только как
отдельное измерение по контракту ``mpi.eval_timed_measurement.v1``
(``case['trusted_timing']``), которое harness получает из журнала
хронометража пилота / baseline-мер, а не из результата оценщика:

    {
      "schema": "mpi.eval_timed_measurement.v1",
      "eval_ref": "<eval_ref набора>",
      "case_id": "<case_id>",
      "timing_source": "measured" | "baseline",
      "t1_seconds": <конечное число > 0>,
      "measured_at": "<ISO-время измерения>",
      "measurement_id": "<идентификатор записи журнала>",
      "evidence_sha256": "<64 hex — отпечаток записи журнала>"
    }

Любое нарушение контракта (нет записи, чужой ``case_id``/``eval_ref``,
неизвестный источник, ``t1 <= 0``, ``t1`` ниже зарегистрированного нижнего
порога ``params.min_t1_seconds``, нет обязательных полей) → кейс исключается
из пар и попадает в ``missing_time_cases``. T6 считается выполненной только
при достаточном числе валидных пар и покрытии оцениваемых holdout-кейсов:
``params.min_pairs`` (по умолчанию 2) и ``params.min_coverage`` (по умолчанию
0.8). Иначе метрика помечается ``invalid``/``force_unmet`` (``met=False``), и
harness не открывает допуск.
"""

from __future__ import annotations

import math
import re

TIMED_MEASUREMENT_SCHEMA = 'mpi.eval_timed_measurement.v1'
TRUSTED_TIMING_SOURCES = frozenset({'measured', 'baseline'})
DEFAULT_TIME_MIN_PAIRS = 2
DEFAULT_TIME_MIN_COVERAGE = 0.8

_EVIDENCE_RE = re.compile(r'^[0-9a-f]{64}$')


class MetricConfigError(ValueError):
    """Конфигурация метрики некорректна (неизвестная метрика/компаратор/порог/параметры)."""


def _finite_number(value) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) or hasattr(value, '__float__'):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return number if math.isfinite(number) else None
    return None


def trusted_timing_error(
    timing, *, case_id=None, eval_ref=None, min_t1_seconds: float | None = None,
) -> str:
    """Проверить запись доверенного измерения; вернуть код ошибки или ''.

    Пустая строка — запись валидна. Оценщик не может передать ``t1`` этим
    путём: ``trusted_timing`` формируется вне его выхода (журнал пилота).
    """
    if not isinstance(timing, dict):
        return 'timing_missing'
    if timing.get('schema') != TIMED_MEASUREMENT_SCHEMA:
        return 'timing_schema_invalid'
    record_ref = timing.get('eval_ref')
    if not isinstance(record_ref, str) or not record_ref.strip():
        return 'timing_eval_ref_missing'
    if eval_ref is not None and record_ref != eval_ref:
        return 'timing_eval_ref_mismatch'
    record_case = timing.get('case_id')
    if not isinstance(record_case, str) or not record_case.strip():
        return 'timing_case_id_missing'
    if case_id is not None and record_case != case_id:
        return 'timing_case_mismatch'
    if timing.get('timing_source') not in TRUSTED_TIMING_SOURCES:
        return 'timing_source_invalid'
    for field in ('measured_at', 'measurement_id'):
        if not isinstance(timing.get(field), str) or not timing[field].strip():
            return f'timing_{field}_missing'
    evidence = timing.get('evidence_sha256')
    if not isinstance(evidence, str) or not _EVIDENCE_RE.match(evidence):
        return 'timing_evidence_invalid'
    t1 = _finite_number(timing.get('t1_seconds'))
    if t1 is None or t1 <= 0:
        return 't1_not_positive'
    if min_t1_seconds is not None and t1 < min_t1_seconds:
        return 't1_below_baseline_floor'
    return ''


def time_limits(params: dict) -> tuple[int, float, float | None]:
    """Валидировать конфиг T6 из thresholds: min_pairs/min_coverage/min_t1_seconds."""
    min_pairs = params.get('min_pairs', DEFAULT_TIME_MIN_PAIRS)
    if isinstance(min_pairs, bool) or not isinstance(min_pairs, int) or min_pairs < 1:
        raise MetricConfigError('median_time_saving: params.min_pairs должен быть целым >= 1.')
    min_coverage = _finite_number(params.get('min_coverage', DEFAULT_TIME_MIN_COVERAGE))
    if min_coverage is None or not (0 < min_coverage <= 1.0):
        raise MetricConfigError(
            'median_time_saving: params.min_coverage должен быть числом из (0, 1].'
        )
    floor = params.get('min_t1_seconds')
    if floor is not None:
        floor = _finite_number(floor)
        if floor is None or floor <= 0:
            raise MetricConfigError(
                'median_time_saving: params.min_t1_seconds должен быть положительным числом.'
            )
    return min_pairs, min_coverage, floor
