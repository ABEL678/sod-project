"""Synthetic fixtures for S-35a eval-harness tests.

Только тестовые вымышленные кейсы (маленькие наборы). Реальные данные S-43a
и эталоны ГИП (G-B13) здесь не создаются и не подменяются.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

FROZEN_AT = '2026-01-01T00:00:00Z'


def canonical(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def jsonl_bytes(rows: list[dict]) -> bytes:
    return ''.join(json.dumps(row, ensure_ascii=False, sort_keys=True) + '\n' for row in rows).encode('utf-8')


@dataclass
class Catalog:
    root: Path
    eval_ref: str
    dir: Path
    manifest_path: Path
    thresholds_path: Path
    cases_path: Path
    reference_path: Path
    holdout_path: Path

    def rewrite_thresholds(self, metrics: list[dict], *, repin: bool = True, **extra) -> None:
        doc = {
            'schema': 'mpi.eval_thresholds.v1', 'eval_ref': self.eval_ref,
            'registered_at': FROZEN_AT, 'status': 'registered', 'metrics': metrics,
        }
        doc.update(extra)
        self.thresholds_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding='utf-8')
        if repin:
            manifest = json.loads(self.manifest_path.read_text(encoding='utf-8'))
            manifest['files']['thresholds']['sha256'] = sha256_bytes(self.thresholds_path.read_bytes())
            self.manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')


def build_catalog(
    root,
    *,
    eval_ref: str,
    cases: list[dict],
    reference: list[dict],
    holdout_ids: list[str],
    metrics: list[dict],
    dataset_version: str = '0.0.1-synthetic',
    manifest_extra: dict | None = None,
    holdout_extra: dict | None = None,
    thresholds_extra: dict | None = None,
    cases_bytes: bytes | None = None,
    reference_bytes: bytes | None = None,
) -> Catalog:
    root_path = Path(root)
    ddir = root_path / eval_ref
    ddir.mkdir(parents=True, exist_ok=True)
    cases_path = ddir / 'cases.jsonl'
    reference_path = ddir / 'reference.jsonl'
    holdout_path = ddir / 'holdout_manifest.json'
    thresholds_path = ddir / 'thresholds.json'
    manifest_path = ddir / 'manifest.json'

    cases_data = cases_bytes if cases_bytes is not None else jsonl_bytes(cases)
    ref_data = reference_bytes if reference_bytes is not None else jsonl_bytes(reference)
    holdout_doc = {
        'schema': 'mpi.eval_holdout.v1', 'eval_ref': eval_ref,
        'used_for_tuning': False, 'case_ids': list(holdout_ids),
    }
    holdout_doc.update(holdout_extra or {})
    thresholds_doc = {
        'schema': 'mpi.eval_thresholds.v1', 'eval_ref': eval_ref,
        'registered_at': FROZEN_AT, 'status': 'registered', 'metrics': metrics,
    }
    thresholds_doc.update(thresholds_extra or {})

    cases_path.write_bytes(cases_data)
    reference_path.write_bytes(ref_data)
    holdout_path.write_text(json.dumps(holdout_doc, ensure_ascii=False, indent=2), encoding='utf-8')
    thresholds_path.write_text(json.dumps(thresholds_doc, ensure_ascii=False, indent=2), encoding='utf-8')

    manifest = {
        'schema': 'mpi.eval_manifest.v1',
        'eval_ref': eval_ref,
        'dataset_version': dataset_version,
        'status': 'frozen',
        'frozen_at': FROZEN_AT,
        'holdout_used_for_tuning': False,
        'evaluation_scope': 'holdout',
        'files': {
            'cases': {'path': 'cases.jsonl', 'sha256': sha256_bytes(cases_data)},
            'reference': {'path': 'reference.jsonl', 'sha256': sha256_bytes(ref_data)},
            'holdout': {'path': 'holdout_manifest.json',
                        'sha256': sha256_bytes(holdout_path.read_bytes())},
            'thresholds': {'path': 'thresholds.json',
                           'sha256': sha256_bytes(thresholds_path.read_bytes())},
        },
    }
    manifest.update(manifest_extra or {})
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    return Catalog(root_path, eval_ref, ddir, manifest_path, thresholds_path,
                   cases_path, reference_path, holdout_path)


# --------------------------------------------------------------------------
# Synthetic generic classification fixture (accuracy / F1)
# --------------------------------------------------------------------------

ACCURACY_CASES = [
    {'case_id': 'SYN-A-0001', 'inputs': {'item': 'a1'}, 'holdout': True},
    {'case_id': 'SYN-A-0002', 'inputs': {'item': 'a2'}, 'holdout': True},
    {'case_id': 'SYN-A-0003', 'inputs': {'item': 'a3'}, 'holdout': True},
    {'case_id': 'SYN-A-0004', 'inputs': {'item': 'a4'}, 'holdout': True},
    {'case_id': 'SYN-A-0005', 'inputs': {'item': 'a5'}, 'holdout': True},
]
ACCURACY_REFERENCE = [
    {'case_id': 'SYN-A-0001', 'label': 'yes'},
    {'case_id': 'SYN-A-0002', 'label': 'yes'},
    {'case_id': 'SYN-A-0003', 'label': 'no'},
    {'case_id': 'SYN-A-0004', 'label': 'yes'},
    {'case_id': 'SYN-A-0005', 'label': 'no'},
]
ACCURACY_PREDICTIONS = {
    'SYN-A-0001': {'label': 'yes'},
    'SYN-A-0002': {'label': 'yes'},
    'SYN-A-0003': {'label': 'yes'},   # ошибка
    'SYN-A-0004': {'label': 'yes'},
    'SYN-A-0005': {'label': 'no'},
}
ACCURACY_IDS = [row['case_id'] for row in ACCURACY_CASES]


def accuracy_evaluator(preds: dict | None = None, model: str = 'synthetic-model',
                       provider: str = ''):
    from institute.domain.services.eval_harness import CallableEvaluator

    mapping = ACCURACY_PREDICTIONS if preds is None else preds

    def fn(case):
        case_id = case['case_id']
        return dict(mapping.get(case_id, {'label': 'missing'}))

    return CallableEvaluator(
        fn, identity='scripted-synthetic-classifier', model=model, provider=provider,
    )


# --------------------------------------------------------------------------
# Synthetic reconciliation-like fixture (form follows protocol semantics,
# data is invented test-only; NOT S-43a cases)
# --------------------------------------------------------------------------

def valid_quote(text: str = 'synthetic quote', quote_id: str = 'q1') -> dict:
    return {
        'quote_id': quote_id, 'text': text, 'verbatim': True, 'allowed_revision': True,
        'bound': True, 'supports': True,
    }


def _rec_case(case_id: str, verdict: str, status: str, *, quotes: list | None = None,
              t0: float = 100.0, t1: float = 65.0, decision: str = 'accepted_without_edit',
              llm_cost: float = 0.10, ocr_cost: float = 0.02, support_minutes: float = 0.0,
              include_costs: bool = True, model: str = 'synthetic-strong',
              prompt_tokens: int = 120, completion_tokens: int = 30) -> dict:
    return {
        'case_id': case_id, 'verdict': verdict, 'status': status, 'quotes': quotes or [],
        't0': t0, 't1': t1, 'decision': decision, 'llm_cost': llm_cost, 'ocr_cost': ocr_cost,
        'support_minutes': support_minutes, 'include_costs': include_costs, 'model': model,
        'prompt_tokens': prompt_tokens, 'completion_tokens': completion_tokens,
    }


REC_CASES = [
    _rec_case('SYN-R-0001', 'confirmed_by_source', 'confirmed_by_source',
              quotes=[valid_quote('synthetic quote 1', 'q1')], t0=100.0, t1=62.0),
    _rec_case('SYN-R-0002', 'confirmed_by_source', 'confirmed_by_source',
              quotes=[valid_quote('synthetic quote 2', 'q2')], t0=80.0, t1=50.0),
    _rec_case('SYN-R-0003', 'not_confirmed', 'not_confirmed',
              quotes=[valid_quote('synthetic quote 3', 'q3')], t0=120.0, t1=82.0),
    _rec_case('SYN-R-0004', 'not_confirmed', 'not_confirmed',
              quotes=[valid_quote('synthetic quote 4', 'q4')], t0=90.0, t1=67.0),
    _rec_case('SYN-R-0005', 'not_confirmed', 'not_confirmed',
              quotes=[valid_quote('synthetic quote 5', 'q5')], t0=100.0, t1=70.0),
    _rec_case('SYN-R-0006', 'not_confirmed', 'not_confirmed',
              quotes=[valid_quote('synthetic quote 6', 'q6')], t0=70.0, t1=45.0),
    _rec_case('SYN-R-0007', 'insufficient_data', 'insufficient_data',
              quotes=[], t0=60.0, t1=40.0),
    _rec_case('SYN-R-0008', 'not_confirmed', 'not_confirmed',
              quotes=[valid_quote('synthetic quote 8', 'q8')], t0=110.0, t1=75.0),
]
REC_EVAL_REF = 'synthetic.review-reconcile.v1'


def rec_cases_payload() -> tuple[list[dict], list[dict]]:
    cases, reference = [], []
    for row in REC_CASES:
        cases.append({'case_id': row['case_id'], 'inputs': {'item': row['case_id']},
                      'holdout': True})
        ref = {'case_id': row['case_id'], 'verdict': row['verdict'], 't0_seconds': row['t0']}
        if row['status'] == row['verdict']:
            ref['baseline_output'] = {
                'candidate_status': row['status'],
                'quotes': [dict(q) for q in row['quotes']],
            }
        else:
            ref['baseline_output'] = {'candidate_status': 'wrong-baseline', 'quotes': []}
        reference.append(ref)
    return cases, reference


def rec_outputs(model: str = 'synthetic-strong', overrides: dict | None = None) -> dict:
    overrides = overrides or {}
    outputs: dict[str, dict] = {}
    for row in REC_CASES:
        if model != 'synthetic-strong' and row['case_id'] not in overrides:
            # «дешёвая» модель: всегда подтверждает без доказательной цитаты
            outputs[row['case_id']] = {
                'candidate_status': 'confirmed_by_source', 'quotes': [],
                't1_seconds': row['t1'], 'human_decision': 'edited',
                'costs': {'llm_cost_est': row['llm_cost'], 'ocr_cost_est': row['ocr_cost']},
                'usage': {'prompt_tokens': row['prompt_tokens'],
                          'completion_tokens': row['completion_tokens'],
                          'cost_est': round(row['llm_cost'] + row['ocr_cost'], 4)},
            }
            continue
        output = {
            'candidate_status': row['status'],
            'quotes': [dict(q) for q in row['quotes']],
            't1_seconds': row['t1'],
            'human_decision': row['decision'],
            'usage': {'prompt_tokens': row['prompt_tokens'],
                      'completion_tokens': row['completion_tokens'],
                      'cost_est': round(row['llm_cost'] + row['ocr_cost'], 4)},
        }
        if row['include_costs']:
            output['costs'] = {
                'llm_cost_est': row['llm_cost'], 'ocr_cost_est': row['ocr_cost'],
                'support_minutes': row['support_minutes'],
            }
        outputs[row['case_id']] = output
    for case_id, patch in overrides.items():
        outputs.setdefault(case_id, {}).update(patch)
    return outputs


def rec_scripted_evaluator(model: str = 'synthetic-strong', overrides: dict | None = None):
    from institute.domain.services.eval_harness import CallableEvaluator

    outputs = rec_outputs(model=model, overrides=overrides)
    return CallableEvaluator(lambda case: dict(outputs[case['case_id']]),
                             identity='scripted-synthetic-reconcile', model=model)


def measured_timing(case_id: str, t1: float, *, timing_source: str = 'measured',
                    eval_ref: str = REC_EVAL_REF) -> dict:
    """Synthetic trusted timing record (contract mpi.eval_timed_measurement.v1).

    Передаётся в run_eval(trusted_timings=...) отдельно от выхода оценщика.
    """
    evidence = hashlib.sha256(f'timing:{eval_ref}:{case_id}:{t1}'.encode('utf-8')).hexdigest()
    return {
        'schema': 'mpi.eval_timed_measurement.v1', 'eval_ref': eval_ref, 'case_id': case_id,
        'timing_source': timing_source, 't1_seconds': float(t1),
        'measured_at': '2026-01-02T00:00:00Z', 'measurement_id': f'tm-{case_id}',
        'evidence_sha256': evidence,
    }


def rec_timings(overrides: dict | None = None, *, timing_source: str = 'measured',
                eval_ref: str = REC_EVAL_REF) -> dict:
    """Доверенные измерения t1 для всех синтетических кейсов REC_CASES.

    overrides: case_id -> patch (dict) или None (убрать запись из журнала).
    """
    timings = {
        row['case_id']: measured_timing(row['case_id'], row['t1'],
                                        timing_source=timing_source, eval_ref=eval_ref)
        for row in REC_CASES
    }
    for case_id, patch in (overrides or {}).items():
        if patch is None:
            timings.pop(case_id, None)
        else:
            timings[case_id].update(patch)
    return timings


def rec_metrics(**overrides) -> list[dict]:
    """Synthetic threshold config shaped like the §12 profile (values are test config)."""
    specs = {
        'T1': {'id': 'T1', 'metric': 'critical_false_confirmations', 'comparator': 'eq', 'threshold': 0,
               'unit': 'count'},
        'T2': {'id': 'T2', 'metric': 'citation_supports_conclusion', 'comparator': 'gte',
               'threshold': 0.98, 'unit': 'proportion'},
        'T3': {'id': 'T3', 'metric': 'recall_positive', 'comparator': 'gte', 'threshold': 0.85,
               'unit': 'proportion'},
        'T4': {'id': 'T4', 'metric': 'correct_refusal', 'comparator': 'gte', 'threshold': 0.95,
               'unit': 'proportion'},
        'T5': {'id': 'T5', 'metric': 'insufficient_data_share', 'comparator': 'lte', 'threshold': 0.25,
               'unit': 'proportion'},
        'T6': {'id': 'T6', 'metric': 'median_time_saving', 'comparator': 'gte', 'threshold': 0.30,
               'unit': 'ratio', 'params': {'min_pairs': 2, 'min_coverage': 0.8}},
        'T7': {'id': 'T7', 'metric': 'accepted_without_edit', 'comparator': 'gte',
               'threshold': 0.70, 'unit': 'proportion'},
        'T8': {'id': 'T8', 'metric': 'task_cost_within_limit', 'comparator': 'within_limit',
               'threshold': 1.0, 'unit': 'proportion',
               'params': {'limit': 1.0, 'cost_fields': ['llm_cost_est', 'ocr_cost_est'],
                          'support_rate': 0.0}},
        'T9': {'id': 'T9', 'metric': 'result_identical_baseline_sh0', 'comparator': 'gte',
               'threshold': 1.0, 'unit': 'proportion',
               'params': {'fields': ['candidate_status', 'quotes']}},
    }
    specs.update(overrides)
    return [specs[key] for key in ('T1', 'T2', 'T3', 'T4', 'T5', 'T6', 'T7', 'T8', 'T9')]


def build_rec_catalog(root, *, eval_ref: str = REC_EVAL_REF, metrics: list[dict] | None = None,
                      **kwargs) -> Catalog:
    cases, reference = rec_cases_payload()
    return build_catalog(
        root, eval_ref=eval_ref, cases=kwargs.pop('cases', cases),
        reference=kwargs.pop('reference', reference),
        holdout_ids=kwargs.pop('holdout_ids', [row['case_id'] for row in REC_CASES]),
        metrics=metrics if metrics is not None else rec_metrics(), **kwargs,
    )
