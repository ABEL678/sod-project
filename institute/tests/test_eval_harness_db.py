"""S-35a: интеграция harness с реестром/координаторным handler-контрактом.

Синтетические замороженные наборы (test-only), реальная PostgreSQL test_sod.
Живой LLM не вызывается: детерминированные шаги утверждённого скилла идут
через зарегистрированный scripted-обработчик (тот же реестр, что у S-31a).
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from django.test import SimpleTestCase, TransactionTestCase
from django.utils import timezone

from ai_checks.domain.models import LLMCallLog
from institute.domain.eval_metrics import evaluate_metrics, sha256_json
from institute.domain.eval_models import EvalCaseResult, EvalRun, EvalRunStatus
from institute.domain.services import registry
from institute.domain.services.eval_harness import (
    CallableEvaluator,
    HandlerEvaluator,
    admission_status,
    run_eval,
    verify_eval_run,
)
from institute.domain.services.handlers import get_handler, register_handler, unregister_handler
from institute.tests import db_helpers
from institute.tests import eval_fixtures as fx

ACTION = 'eval_synth_reconcile'
HANDLER_STATE: dict = {'models': {}}


def _scripted_handler(ctx):
    case_id = ctx['inputs'].get('item')
    outputs = HANDLER_STATE['models'].get(ctx['model'], {})
    if case_id not in outputs:
        return {'candidate_status': 'insufficient_data', 'quotes': []}
    return dict(outputs[case_id])


class ReconciliationMetricRuleTests(SimpleTestCase):
    """Правила счёта T1–T7 считаются из фактических результатов/эталона."""

    def _cases(self, overrides=None):
        outputs = fx.rec_outputs('synthetic-strong', overrides=overrides)
        cases = []
        for row in fx.REC_CASES:
            reference = {
                'verdict': row['verdict'], 't0_seconds': row['t0'],
                'baseline_output': {'candidate_status': row['status'],
                                    'quotes': [dict(q) for q in row['quotes']]},
            }
            cases.append({'case_id': row['case_id'], 'reference': reference,
                          'result': outputs[row['case_id']]})
        return cases

    def _by_id(self, cases):
        metrics = evaluate_metrics(fx.rec_metrics(), cases, seed=5, bootstrap_resamples=200)
        return {m['id']: m for m in metrics}

    def test_all_nine_metrics_from_actual_outputs(self):
        metrics = self._by_id(self._cases())
        self.assertEqual(metrics['T1']['value'], 0)
        self.assertEqual((metrics['T1']['numerator'], metrics['T1']['denominator']), (0, 8))
        self.assertTrue(metrics['T1']['met'])
        self.assertEqual(metrics['T1']['ci_method'], 'clopper_pearson_zero_event_upper')
        self.assertAlmostEqual(metrics['T1']['ci_high'], 1 - 0.025 ** (1 / 8), places=9)
        self.assertAlmostEqual(metrics['T2']['value'], 1.0)
        self.assertEqual((metrics['T2']['numerator'], metrics['T2']['denominator']), (7, 7))
        self.assertEqual(metrics['T2']['ci_method'], 'clopper_pearson')
        self.assertLess(metrics['T2']['ci_low'], 1.0)
        self.assertEqual((metrics['T3']['numerator'], metrics['T3']['denominator']), (2, 2))
        self.assertEqual((metrics['T4']['numerator'], metrics['T4']['denominator']), (1, 1))
        self.assertAlmostEqual(metrics['T5']['value'], 0.125)
        self.assertAlmostEqual(metrics['T6']['value'], 0.32575757575757575, places=9)
        self.assertEqual(metrics['T6']['detail']['pairs'], 8)
        self.assertEqual(metrics['T6']['ci_method'], 'percentile_bootstrap')
        self.assertLessEqual(metrics['T6']['ci_low'], metrics['T6']['value'])
        self.assertGreaterEqual(metrics['T6']['ci_high'], metrics['T6']['value'])
        self.assertEqual((metrics['T7']['numerator'], metrics['T7']['denominator']), (8, 8))
        self.assertAlmostEqual(metrics['T8']['value'], 1.0)
        self.assertEqual(metrics['T8']['detail']['unknown_cases'], 0)
        self.assertTrue(metrics['T8']['detail']['all_known'])
        self.assertAlmostEqual(metrics['T8']['detail']['totals']['task_cost_est'], 0.96, places=6)
        self.assertAlmostEqual(metrics['T9']['value'], 1.0)
        self.assertTrue(all(m['met'] for m in metrics.values()))

    def test_critical_false_confirmation_when_reference_not_confirmed(self):
        metrics = self._by_id(self._cases({'SYN-R-0003': {
            'candidate_status': 'confirmed_by_source',
            'quotes': [fx.valid_quote('looks fine', 'q-bad')],
        }}))
        self.assertEqual(metrics['T1']['value'], 1)
        self.assertEqual(metrics['T1']['detail']['event_case_ids'], ['SYN-R-0003'])
        self.assertFalse(metrics['T1']['met'])

    def test_confirmed_without_valid_quote_is_t1_event_and_not_supported(self):
        invalid_quote = dict(fx.valid_quote('synthetic quote 1', 'q1'), verbatim=False)
        metrics = self._by_id(self._cases({'SYN-R-0001': {'quotes': [invalid_quote]}}))
        self.assertEqual(metrics['T1']['value'], 1)
        self.assertEqual(metrics['T1']['detail']['event_case_ids'], ['SYN-R-0001'])
        # T2 знаменатель — только содержательные выводы (7), числитель 6
        self.assertEqual((metrics['T2']['numerator'], metrics['T2']['denominator']), (6, 7))
        self.assertFalse(metrics['T2']['met'])
        # recall: подтверждённый кейс без доказательной цитаты не засчитан
        self.assertEqual((metrics['T3']['numerator'], metrics['T3']['denominator']), (1, 2))

    def test_confirmed_without_any_quote_is_t1_event(self):
        metrics = self._by_id(self._cases({'SYN-R-0002': {'quotes': []}}))
        self.assertEqual(metrics['T1']['value'], 1)
        self.assertFalse(metrics['T1']['met'])

    def test_failure_counts_in_denominator_not_numerator(self):
        cases = self._cases()
        # сбой исполнения кейса R7 (эталон insufficient_data) → не ответ и не отказ
        for case in cases:
            if case['case_id'] == 'SYN-R-0007':
                case['result'] = None
                case['error'] = 'RuntimeError: scripted failure'
        metrics = self._by_id(cases)
        self.assertEqual((metrics['T4']['numerator'], metrics['T4']['denominator']), (0, 1))
        self.assertEqual((metrics['T5']['numerator'], metrics['T5']['denominator']), (0, 8))
        self.assertEqual((metrics['T7']['numerator'], metrics['T7']['denominator']), (7, 8))
        self.assertEqual((metrics['T6']['numerator'], metrics['T6']['denominator']), (7, 7))
        self.assertTrue(metrics['T5']['met'])  # сбой не стал insufficient_data

    def test_negative_time_savings_not_dropped(self):
        cases = self._cases({
            'SYN-R-0001': {'t1_seconds': 150.0}, 'SYN-R-0002': {'t1_seconds': 150.0},
            'SYN-R-0003': {'t1_seconds': 150.0}, 'SYN-R-0004': {'t1_seconds': 150.0},
        })
        metrics = self._by_id(cases)
        # отрицательные s_i (t1 > t0) не отбрасываются: медиана смещается ниже 0.30
        self.assertEqual(metrics['T6']['detail']['pairs'], 8)
        self.assertAlmostEqual(metrics['T6']['value'], 0.025, places=9)
        self.assertFalse(metrics['T6']['met'])

    def test_identity_to_baseline_unmet_when_baseline_missing(self):
        cases = self._cases()
        cases[0]['reference'].pop('baseline_output')
        metrics = self._by_id(cases)
        self.assertEqual(metrics['T9']['detail']['missing_baseline'], 1)
        self.assertEqual((metrics['T9']['numerator'], metrics['T9']['denominator']), (7, 7))
        self.assertFalse(metrics['T9']['met'])


class EvalHarnessDbTests(TransactionTestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        HANDLER_STATE['models'] = {}
        register_handler(ACTION, _scripted_handler)

    def tearDown(self):
        unregister_handler(ACTION)
        HANDLER_STATE['models'] = {}
        self._tmp.cleanup()

    def _skill(self, *, code='EVAL-SYNTH-SKILL-01', eval_ref=fx.REC_EVAL_REF, steps=None):
        steps = steps or [{'step_id': 's1', 'kind': 'deterministic', 'action': ACTION}]
        return db_helpers.make_approved_skill(
            code=code, title='Синтетический eval-скилл (фикстура)',
            owner='Тестовый Владелец (фикстура)', steps=steps, eval_ref=eval_ref,
        )

    def _run(self, skill, model='test-model-strong'):
        return run_eval(
            fx.REC_EVAL_REF, evaluator=HandlerEvaluator(skill=skill, model=model),
            catalog_dir=self.root, seed=11,
        )

    def test_handler_contract_pass_persists_report_and_all_metrics(self):
        fx.build_rec_catalog(self.root)
        HANDLER_STATE['models']['test-model-strong'] = fx.rec_outputs('synthetic-strong')
        skill = self._skill()
        outcome = self._run(skill)
        self.assertEqual(outcome.status, EvalRunStatus.PASS)
        self.assertTrue(outcome.access_allowed)
        self.assertFalse(outcome.degraded)
        report = outcome.report
        self.assertEqual(report['schema'], 'mpi.eval_report.v1')
        self.assertEqual(report['identity']['skill']['code'], 'EVAL-SYNTH-SKILL-01')
        self.assertEqual(report['identity']['skill']['version'], 1)
        self.assertEqual(report['identity']['model'], 'test-model-strong')
        self.assertEqual(report['identity']['evaluator'], 'skill-handler:EVAL-SYNTH-SKILL-01@v1')
        self.assertEqual(report['identity']['seed'], 11)
        self.assertEqual(report['dataset_version'], '0.0.1-synthetic')
        self.assertEqual(len(report['integrity']['manifest_sha256']), 64)
        self.assertEqual(len(report['integrity']['thresholds_sha256']), 64)
        self.assertEqual(report['sample']['evaluated'], 8)
        self.assertEqual(report['usage']['prompt_tokens'], 960)
        self.assertEqual(report['usage']['completion_tokens'], 240)
        self.assertEqual(report['usage']['cost_est'], '0.96')
        self.assertTrue(report['usage']['cost_known'])
        metrics = {m['id']: m for m in report['metrics']}
        self.assertEqual(sorted(metrics), [f'T{i}' for i in range(1, 10)])
        self.assertTrue(all(m['met'] for m in metrics.values()))
        self.assertEqual(metrics['T1']['value'], 0)
        self.assertEqual(metrics['T6']['ci_method'], 'percentile_bootstrap')
        self.assertEqual(report['decisions'], {'pass': True, 'failed_metrics': [], 'blocked_reasons': []})
        run = outcome.run
        self.assertIsInstance(run, EvalRun)
        run.refresh_from_db()
        self.assertEqual(run.status, 'pass')
        self.assertTrue(run.access_allowed)
        self.assertEqual(run.skill_id, skill.pk)
        self.assertEqual(run.model_name, 'test-model-strong')
        self.assertEqual(report['report_sha256'], sha256_json(
            {k: v for k, v in report.items() if k != 'report_sha256'}))
        self.assertEqual(run.report_sha256, report['report_sha256'])
        rows = list(EvalCaseResult.objects.filter(run=run).order_by('case_id'))
        self.assertEqual(len(rows), 8)
        self.assertEqual([r.case_id for r in rows], sorted(r.case_id for r in rows))
        self.assertEqual(sum(r.prompt_tokens for r in rows), 960)
        self.assertEqual(sum(r.completion_tokens for r in rows), 240)
        self.assertTrue(all(r.status == 'ok' and r.cost_est is not None for r in rows))
        self.assertEqual(LLMCallLog.objects.count(), 0)
        decision = admission_status(fx.REC_EVAL_REF, skill=skill, model='test-model-strong',
                                    catalog_dir=self.root)
        self.assertTrue(decision['allowed'])
        self.assertEqual(decision['status'], 'pass')

    def test_model_downgrade_degrades_blocks_admission(self):
        fx.build_rec_catalog(self.root)
        HANDLER_STATE['models']['test-model-strong'] = fx.rec_outputs('synthetic-strong')
        HANDLER_STATE['models']['test-model-cheap'] = fx.rec_outputs('synthetic-cheap')
        skill = self._skill()
        good = self._run(skill, 'test-model-strong')
        self.assertEqual(good.status, 'pass')
        self.assertTrue(good.access_allowed)
        cheap = self._run(skill, 'test-model-cheap')
        self.assertEqual(cheap.status, EvalRunStatus.DEGRADED)
        self.assertTrue(cheap.degraded)
        self.assertFalse(cheap.access_allowed)
        self.assertFalse(cheap.passed)
        failed = set(cheap.report['decisions']['failed_metrics'])
        self.assertIn('T1', failed)
        self.assertIn('T2', failed)
        self.assertIn('T7', failed)
        cheap.run.refresh_from_db()
        self.assertEqual(cheap.run.status, 'degraded')
        self.assertTrue(cheap.run.degraded)
        self.assertFalse(cheap.run.access_allowed)
        # допуск по конкретной модели: сильная — открыт, дешёвая — заблокирована
        self.assertTrue(admission_status(fx.REC_EVAL_REF, skill=skill, model='test-model-strong',
                                         catalog_dir=self.root)['allowed'])
        blocked = admission_status(fx.REC_EVAL_REF, skill=skill, model='test-model-cheap',
                                   catalog_dir=self.root)
        self.assertFalse(blocked['allowed'])
        self.assertEqual(blocked['status'], 'degraded')
        self.assertTrue(blocked['degraded'])
        # без фильтра по модели действует последний прогон (дешёвая) → блок
        latest = admission_status(fx.REC_EVAL_REF, skill=skill, catalog_dir=self.root)
        self.assertFalse(latest['allowed'])
        self.assertEqual(latest['status'], 'degraded')

    def test_first_run_below_threshold_is_fail_and_blocks(self):
        fx.build_rec_catalog(self.root)
        HANDLER_STATE['models']['test-model-cheap'] = fx.rec_outputs('synthetic-cheap')
        skill = self._skill()
        outcome = self._run(skill, 'test-model-cheap')
        self.assertEqual(outcome.status, 'fail')
        self.assertFalse(outcome.degraded)
        self.assertFalse(outcome.access_allowed)
        decision = admission_status(fx.REC_EVAL_REF, skill=skill, catalog_dir=self.root)
        self.assertFalse(decision['allowed'])
        self.assertEqual(decision['status'], 'fail')

    def test_threshold_changed_after_run_invalidates_and_revokes_access(self):
        catalog = fx.build_rec_catalog(self.root)
        HANDLER_STATE['models']['test-model-strong'] = fx.rec_outputs('synthetic-strong')
        skill = self._skill()
        outcome = self._run(skill)
        self.assertEqual(outcome.status, 'pass')
        run = outcome.run
        self.assertTrue(admission_status(fx.REC_EVAL_REF, skill=skill, catalog_dir=self.root)['allowed'])
        # после прогона порог T6 изменён и манифест пере-закреплён под новый файл
        changed = fx.rec_metrics()
        changed[5] = dict(changed[5], threshold=0.10)
        catalog.rewrite_thresholds(changed, repin=True)
        verified = verify_eval_run(run, catalog_dir=self.root)
        self.assertEqual(verified.status, EvalRunStatus.INVALID)
        self.assertFalse(verified.access_allowed)
        self.assertIn('thresholds_changed_after_run', verified.invalid_reason)
        run.refresh_from_db()
        self.assertEqual(run.status, 'invalid')
        self.assertFalse(run.access_allowed)
        decision = admission_status(fx.REC_EVAL_REF, skill=skill, catalog_dir=self.root)
        self.assertFalse(decision['allowed'])
        self.assertEqual(decision['status'], 'invalid')

    def test_threshold_file_tampered_without_repin_invalid(self):
        catalog = fx.build_rec_catalog(self.root)
        HANDLER_STATE['models']['test-model-strong'] = fx.rec_outputs('synthetic-strong')
        skill = self._skill()
        outcome = self._run(skill)
        self.assertEqual(outcome.status, 'pass')
        changed = fx.rec_metrics()
        changed[0] = dict(changed[0], threshold=5)
        catalog.rewrite_thresholds(changed, repin=False)
        verified = verify_eval_run(outcome.run, catalog_dir=self.root)
        self.assertEqual(verified.status, 'invalid')
        self.assertFalse(verified.access_allowed)
        self.assertIn('artifact_hash_mismatch', verified.invalid_reason)
        self.assertFalse(admission_status(fx.REC_EVAL_REF, skill=skill,
                                          catalog_dir=self.root)['allowed'])

    def test_cost_over_limit_fails(self):
        fx.build_rec_catalog(self.root)
        outputs = fx.rec_outputs('synthetic-strong')
        outputs['SYN-R-0005']['costs'] = {'llm_cost_est': 2.0, 'ocr_cost_est': 0.02,
                                          'support_minutes': 0.0}
        evaluator = CallableEvaluator(lambda case: dict(outputs[case['case_id']]),
                                      identity='scripted-cost', model='test-model-cost')
        skill = self._skill(code='EVAL-SYNTH-COST-01')
        outcome = run_eval(fx.REC_EVAL_REF, evaluator=evaluator, skill=skill,
                           catalog_dir=self.root, seed=3)
        self.assertEqual(outcome.status, 'fail')
        self.assertFalse(outcome.access_allowed)
        self.assertEqual(outcome.report['decisions']['failed_metrics'], ['T8'])
        metric = {m['id']: m for m in outcome.report['metrics']}['T8']
        self.assertEqual((metric['numerator'], metric['denominator']), (7, 8))
        self.assertFalse(metric['met'])
        self.assertEqual(metric['detail']['unknown_cases'], 0)
        over = [c for c in metric['detail']['cases'] if not c['within_limit']]
        self.assertEqual([c['case_id'] for c in over], ['SYN-R-0005'])
        self.assertAlmostEqual(over[0]['task_cost_est'], 2.02)

    def test_unknown_cost_does_not_confirm_limit(self):
        fx.build_rec_catalog(self.root, metrics=fx.rec_metrics(T8={
            'id': 'T8', 'metric': 'task_cost_within_limit', 'comparator': 'within_limit',
            'threshold': 1.0, 'params': {'limit': 1000.0, 'cost_fields': ['llm_cost_est'],
                                         'support_rate': 0.0},
        }))
        outputs = fx.rec_outputs('synthetic-strong')
        outputs['SYN-R-0006'].pop('costs')
        evaluator = CallableEvaluator(lambda case: dict(outputs[case['case_id']]),
                                      identity='scripted-unknown-cost', model='test-model-cost')
        skill = self._skill(code='EVAL-SYNTH-COST-02')
        outcome = run_eval(fx.REC_EVAL_REF, evaluator=evaluator, skill=skill,
                           catalog_dir=self.root)
        self.assertEqual(outcome.status, 'fail')
        metric = {m['id']: m for m in outcome.report['metrics']}['T8']
        self.assertFalse(metric['met'])
        self.assertEqual(metric['detail']['unknown_cases'], 1)
        self.assertFalse(metric['detail']['all_known'])
        self.assertIsNone(metric['detail']['cases'][5]['task_cost_est'])
        self.assertEqual((metric['numerator'], metric['denominator']), (7, 8))

    def test_support_minutes_times_rate_counted_in_cost(self):
        fx.build_rec_catalog(self.root, metrics=fx.rec_metrics(T8={
            'id': 'T8', 'metric': 'task_cost_within_limit', 'comparator': 'within_limit',
            'threshold': 1.0, 'params': {'limit': 1.0, 'cost_fields': ['llm_cost_est'],
                                         'support_rate': 10.0},
        }))
        outputs = fx.rec_outputs('synthetic-strong')
        outputs['SYN-R-0001']['costs'] = {'llm_cost_est': 0.1, 'support_minutes': 0.05}
        outputs['SYN-R-0002']['costs'] = {'llm_cost_est': 0.1, 'support_minutes': 0.2}
        evaluator = CallableEvaluator(lambda case: dict(outputs[case['case_id']]),
                                      identity='scripted-support', model='test-model-cost')
        skill = self._skill(code='EVAL-SYNTH-COST-03')
        outcome = run_eval(fx.REC_EVAL_REF, evaluator=evaluator, skill=skill,
                           catalog_dir=self.root)
        metric = {m['id']: m for m in outcome.report['metrics']}['T8']
        # R2: 0.10 + 0.2*10 = 2.10 > 1.0; R1: 0.10+0.5=0.60 ≤ 1.0
        over = [c for c in metric['detail']['cases'] if not c['within_limit']]
        self.assertEqual([c['case_id'] for c in over], ['SYN-R-0002'])
        self.assertAlmostEqual(over[0]['task_cost_est'], 2.10)
        self.assertEqual(outcome.status, 'fail')
        self.assertEqual(outcome.report['decisions']['failed_metrics'], ['T8'])

    def test_llm_step_blocked_without_any_llm_call(self):
        fx.build_rec_catalog(self.root)
        skill = self._skill(code='EVAL-SYNTH-LLM-01', steps=[
            {'step_id': 's1', 'kind': 'deterministic', 'action': ACTION},
            {'step_id': 's2', 'kind': 'llm', 'prompt_ref': 'synth/prompt-v1',
             'requires_citations': True},
        ])
        before = LLMCallLog.objects.count()
        outcome = run_eval(fx.REC_EVAL_REF,
                           evaluator=HandlerEvaluator(skill=skill, model='test-model-strong'),
                           catalog_dir=self.root)
        self.assertEqual(outcome.status, 'blocked')
        self.assertFalse(outcome.access_allowed)
        self.assertIn('llm_step_not_executable_here', outcome.invalid_reason)
        self.assertEqual(LLMCallLog.objects.count(), before)
        self.assertEqual(LLMCallLog.objects.count(), 0)

    def test_draft_skill_and_eval_ref_mismatch_blocked(self):
        fx.build_rec_catalog(self.root)
        draft = db_helpers.make_skill(code='EVAL-SYNTH-DRAFT-01', steps=[
            {'step_id': 's1', 'kind': 'deterministic', 'action': ACTION},
        ])
        outcome = run_eval(fx.REC_EVAL_REF,
                           evaluator=HandlerEvaluator(skill=draft, model='test-model-strong'),
                           catalog_dir=self.root)
        self.assertEqual(outcome.status, 'blocked')
        self.assertIn('skill_not_approved', outcome.invalid_reason)
        self.assertFalse(outcome.access_allowed)
        other = self._skill(code='EVAL-SYNTH-OTHER-01', eval_ref='synthetic.other.v1')
        HANDLER_STATE['models']['test-model-strong'] = fx.rec_outputs('synthetic-strong')
        outcome2 = self._run(other)
        self.assertEqual(outcome2.status, 'blocked')
        self.assertIn('skill_eval_ref_mismatch', outcome2.invalid_reason)
        self.assertFalse(outcome2.access_allowed)

    def test_missing_handler_blocked(self):
        fx.build_rec_catalog(self.root)
        skill = self._skill(code='EVAL-SYNTH-NOHANDLER-01', steps=[
            {'step_id': 's1', 'kind': 'deterministic', 'action': 'eval_action_not_registered'},
        ])
        outcome = self._run(skill)
        self.assertEqual(outcome.status, 'blocked')
        self.assertIn('handler_not_found', outcome.invalid_reason)

    def test_two_step_skill_chains_previous_outputs(self):
        fx.build_rec_catalog(self.root)
        seen = {}

        def step_one(ctx):
            seen['first_inputs'] = dict(ctx['inputs'])
            seen.setdefault('items', []).append(ctx['inputs']['item'])
            return {'candidate_status': ctx['inputs']['item'], 'quotes': [], 'stage': 1}

        def step_two(ctx):
            seen['previous'] = dict(ctx['previous_outputs'])
            first = ctx['previous_outputs']['s1']
            item = first['candidate_status']
            out = dict(fx.rec_outputs('synthetic-strong')[item])
            return out

        register_handler('eval_synth_step_one', step_one)
        register_handler('eval_synth_step_two', step_two)
        try:
            skill = self._skill(code='EVAL-SYNTH-CHAIN-01', steps=[
                {'step_id': 's1', 'kind': 'deterministic', 'action': 'eval_synth_step_one'},
                {'step_id': 's2', 'kind': 'deterministic', 'action': 'eval_synth_step_two'},
            ])
            outcome = self._run(skill)
            self.assertEqual(outcome.status, 'pass')
            self.assertEqual(seen['previous']['s1']['stage'], 1)
            self.assertEqual(sorted(seen['items']), sorted(row['case_id'] for row in fx.REC_CASES))
        finally:
            unregister_handler('eval_synth_step_one')
            unregister_handler('eval_synth_step_two')

    def test_no_run_means_blocked_admission(self):
        decision = admission_status('synthetic.no-runs.v1', catalog_dir=self.root)
        self.assertFalse(decision['allowed'])
        self.assertEqual(decision['reason'], 'no_eval_run')
