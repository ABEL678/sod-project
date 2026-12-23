"""S-35a: общий eval-harness — целостность набора, пороги, параметризация, воспроизводимость.

Только синтетические тестовые фикстуры (маленькие наборы, вымышленные метки);
реальные данные S-43a/G-B13 не создаются. Прогоны без персистентности
(persist=False) — чистая логика harness/метрик.
"""

from __future__ import annotations

import ast
import json
import tempfile
from pathlib import Path

from django.test import SimpleTestCase

from institute.domain import eval_metrics
from institute.domain.eval_metrics import (
    MetricConfigError,
    bootstrap_median_ci,
    clopper_pearson,
    evaluate_metrics,
    zero_event_upper_bound,
)
from institute.domain.services.eval_dataset import load_dataset
from institute.domain.services.eval_harness import run_eval
from institute.tests import eval_fixtures as fx


class EvalDatasetIntegrityTests(SimpleTestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _accuracy_catalog(self, eval_ref='synth.accuracy.v1', **kwargs):
        metrics = kwargs.pop('metrics', [
            {'id': 'ACC', 'metric': 'accuracy', 'comparator': 'gte', 'threshold': 0.8,
             'params': {'pred_field': 'label'}},
        ])
        return fx.build_catalog(
            self.root, eval_ref=eval_ref,
            cases=kwargs.pop('cases', fx.ACCURACY_CASES),
            reference=kwargs.pop('reference', fx.ACCURACY_REFERENCE),
            holdout_ids=kwargs.pop('holdout_ids', fx.ACCURACY_IDS),
            metrics=metrics, **kwargs,
        )

    def test_missing_eval_ref_is_blocked(self):
        outcome = run_eval('', evaluator=fx.accuracy_evaluator(), persist=False)
        self.assertEqual(outcome.status, 'blocked')
        self.assertFalse(outcome.access_allowed)
        self.assertIn('eval_ref_missing', outcome.invalid_reason)

    def test_path_like_eval_ref_is_blocked(self):
        for bad in ('../escape', 'a/b', 'a:b', '..'):
            outcome = run_eval(bad, evaluator=fx.accuracy_evaluator(), persist=False)
            self.assertEqual(outcome.status, 'blocked', bad)
            self.assertFalse(outcome.access_allowed)
            self.assertIn('eval_ref_invalid', outcome.invalid_reason)

    def test_unknown_dataset_is_blocked(self):
        outcome = run_eval('synth.absent.v1', evaluator=fx.accuracy_evaluator(),
                           catalog_dir=self.root, persist=False)
        self.assertEqual(outcome.status, 'blocked')
        self.assertIn('dataset_not_found', outcome.invalid_reason)

    def test_catalog_not_configured_is_blocked(self):
        outcome = run_eval('synth.accuracy.v1', evaluator=fx.accuracy_evaluator(), persist=False)
        self.assertEqual(outcome.status, 'blocked')
        self.assertIn('catalog_not_configured', outcome.invalid_reason)

    def test_missing_reference_case_is_invalid(self):
        catalog = self._accuracy_catalog()
        # эталон без последнего кейса + пере-закреплённый манифест
        fx.build_catalog(
            self.root, eval_ref=catalog.eval_ref, cases=fx.ACCURACY_CASES,
            reference=fx.ACCURACY_REFERENCE[:-1], holdout_ids=fx.ACCURACY_IDS,
            metrics=[{'id': 'ACC', 'metric': 'accuracy', 'comparator': 'gte', 'threshold': 0.8}],
        )
        outcome = run_eval(catalog.eval_ref, evaluator=fx.accuracy_evaluator(),
                           catalog_dir=self.root, persist=False)
        self.assertEqual(outcome.status, 'invalid')
        self.assertFalse(outcome.access_allowed)
        self.assertIn('reference_missing_cases', outcome.invalid_reason)

    def test_extra_reference_case_is_invalid(self):
        reference = fx.ACCURACY_REFERENCE + [{'case_id': 'SYN-GHOST-9999', 'label': 'no'}]
        self._accuracy_catalog(reference=reference)
        outcome = run_eval('synth.accuracy.v1', evaluator=fx.accuracy_evaluator(),
                           catalog_dir=self.root, persist=False)
        self.assertEqual(outcome.status, 'invalid')
        self.assertIn('reference_extra_cases', outcome.invalid_reason)

    def test_hash_mismatch_is_invalid(self):
        catalog = self._accuracy_catalog()
        # подмена случаев после заморозки (SHA-256 в манифесте не совпадает)
        catalog.cases_path.write_bytes(catalog.cases_path.read_bytes() + b'\n')
        outcome = run_eval(catalog.eval_ref, evaluator=fx.accuracy_evaluator(),
                           catalog_dir=self.root, persist=False)
        self.assertEqual(outcome.status, 'invalid')
        self.assertFalse(outcome.access_allowed)
        self.assertIn('artifact_hash_mismatch', outcome.invalid_reason)

    def test_missing_artifact_is_invalid(self):
        catalog = self._accuracy_catalog()
        catalog.holdout_path.unlink()
        outcome = run_eval(catalog.eval_ref, evaluator=fx.accuracy_evaluator(),
                           catalog_dir=self.root, persist=False)
        self.assertEqual(outcome.status, 'invalid')
        self.assertIn('holdout_missing', outcome.invalid_reason)

    def test_holdout_used_for_tuning_is_invalid(self):
        catalog = self._accuracy_catalog(holdout_extra={'used_for_tuning': True})
        outcome = run_eval(catalog.eval_ref, evaluator=fx.accuracy_evaluator(),
                           catalog_dir=self.root, persist=False)
        self.assertEqual(outcome.status, 'invalid')
        self.assertIn('holdout_used_for_tuning', outcome.invalid_reason)

    def test_manifest_tuning_flag_not_false_is_invalid(self):
        catalog = self._accuracy_catalog(manifest_extra={'holdout_used_for_tuning': True})
        outcome = run_eval(catalog.eval_ref, evaluator=fx.accuracy_evaluator(),
                           catalog_dir=self.root, persist=False)
        self.assertEqual(outcome.status, 'invalid')
        self.assertIn('holdout_used_for_tuning', outcome.invalid_reason)

    def test_holdout_flag_mismatch_is_invalid(self):
        cases = [dict(row) for row in fx.ACCURACY_CASES]
        cases[0]['holdout'] = False
        catalog = self._accuracy_catalog(cases=cases)
        outcome = run_eval(catalog.eval_ref, evaluator=fx.accuracy_evaluator(),
                           catalog_dir=self.root, persist=False)
        self.assertEqual(outcome.status, 'invalid')
        self.assertIn('holdout_flag_mismatch', outcome.invalid_reason)

    def test_not_frozen_or_unregistered_thresholds_is_invalid(self):
        catalog = self._accuracy_catalog(manifest_extra={'status': 'draft'})
        outcome = run_eval(catalog.eval_ref, evaluator=fx.accuracy_evaluator(),
                           catalog_dir=self.root, persist=False)
        self.assertEqual(outcome.status, 'invalid')
        self.assertIn('dataset_not_frozen', outcome.invalid_reason)

        catalog2 = self._accuracy_catalog(eval_ref='synth.accuracy.v2',
                                          thresholds_extra={'status': 'draft'})
        outcome2 = run_eval(catalog2.eval_ref, evaluator=fx.accuracy_evaluator(),
                            catalog_dir=self.root, persist=False)
        self.assertEqual(outcome2.status, 'invalid')
        self.assertIn('thresholds_not_registered', outcome2.invalid_reason)

    def test_unknown_metric_or_unregistered_threshold_is_invalid(self):
        catalog = self._accuracy_catalog(metrics=[
            {'id': 'X', 'metric': 'no_such_metric', 'comparator': 'gte', 'threshold': 0.9},
        ])
        outcome = run_eval(catalog.eval_ref, evaluator=fx.accuracy_evaluator(),
                           catalog_dir=self.root, persist=False)
        self.assertEqual(outcome.status, 'invalid')
        self.assertIn('metric_config_invalid', outcome.invalid_reason)

        catalog2 = self._accuracy_catalog(eval_ref='synth.accuracy.v3', metrics=[
            {'id': 'T9', 'metric': 'result_identical_baseline_sh0',
             'comparator': 'as_defined', 'threshold': None},
        ])
        outcome2 = run_eval(catalog2.eval_ref, evaluator=fx.accuracy_evaluator(),
                            catalog_dir=self.root, persist=False)
        self.assertEqual(outcome2.status, 'invalid')
        self.assertIn('metric_config_invalid', outcome2.invalid_reason)

    def test_dev_cases_not_scored_only_holdout(self):
        cases = fx.ACCURACY_CASES + [{'case_id': 'SYN-A-0006', 'inputs': {}, 'holdout': False}]
        reference = fx.ACCURACY_REFERENCE + [{'case_id': 'SYN-A-0006', 'label': 'no'}]
        preds = dict(fx.ACCURACY_PREDICTIONS)
        preds['SYN-A-0006'] = {'label': 'wrong'}
        # dev-кейс испорчен, но в holdout-оценку не входит
        fx.build_catalog(
            self.root, eval_ref='synth.accuracy.dev.v1', cases=cases, reference=reference,
            holdout_ids=fx.ACCURACY_IDS,
            metrics=[{'id': 'ACC', 'metric': 'accuracy', 'comparator': 'gte', 'threshold': 0.8}],
        )
        outcome = run_eval('synth.accuracy.dev.v1', evaluator=fx.accuracy_evaluator(preds),
                           catalog_dir=self.root, persist=False)
        self.assertEqual(outcome.status, 'pass')
        self.assertEqual(outcome.report['sample']['evaluated'], 5)
        self.assertEqual(outcome.report['sample']['holdout_total'], 5)
        self.assertEqual([m['denominator'] for m in outcome.report['metrics']], [5])


class GenericMetricParameterisationTests(SimpleTestCase):
    """Контрактный тест параметризации: не-сверочная метрика/фикстура (G-B13-ready)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _catalog(self, eval_ref, metrics):
        return fx.build_catalog(
            self.root, eval_ref=eval_ref, cases=fx.ACCURACY_CASES,
            reference=fx.ACCURACY_REFERENCE, holdout_ids=fx.ACCURACY_IDS, metrics=metrics,
        )

    def test_accuracy_pass_and_fail_by_configured_threshold(self):
        self._catalog('synth.accuracy.loose.v1', [
            {'id': 'ACC', 'metric': 'accuracy', 'comparator': 'gte', 'threshold': 0.8},
        ])
        self._catalog('synth.accuracy.strict.v1', [
            {'id': 'ACC', 'metric': 'accuracy', 'comparator': 'gte', 'threshold': 0.9},
        ])
        loose = run_eval('synth.accuracy.loose.v1', evaluator=fx.accuracy_evaluator(),
                         catalog_dir=self.root, persist=False)
        strict = run_eval('synth.accuracy.strict.v1', evaluator=fx.accuracy_evaluator(),
                          catalog_dir=self.root, persist=False)
        self.assertEqual(loose.status, 'pass')
        self.assertTrue(loose.access_allowed)
        self.assertEqual(strict.status, 'fail')
        self.assertFalse(strict.access_allowed)
        metric = loose.report['metrics'][0]
        self.assertEqual(metric['metric'], 'accuracy')
        self.assertAlmostEqual(metric['value'], 0.8)
        self.assertEqual(metric['numerator'], 4)
        self.assertEqual(metric['denominator'], 5)
        self.assertEqual(metric['threshold'], 0.8)
        self.assertTrue(metric['met'])
        self.assertFalse(strict.report['metrics'][0]['met'])
        self.assertEqual(strict.report['decisions']['failed_metrics'], ['ACC'])
        # §12-метрики не зашиты: в отчёте только сконфигурированная accuracy
        self.assertEqual([m['metric'] for m in loose.report['metrics']], ['accuracy'])

    def test_f1_metric_with_different_eval_ref_and_threshold(self):
        # tp=2 (A1,A2,A4 positive predicted positive among positives? см. fixture):
        # expected yes: A1,A2,A4; predicted yes: A1,A2,A3,A4 -> tp=3, fp=1, fn=0
        self._catalog('synth.f1.loose.v1', [
            {'id': 'F1', 'metric': 'f1', 'comparator': 'gte', 'threshold': 0.8,
             'params': {'positive_label': 'yes', 'pred_field': 'label'}},
        ])
        self._catalog('synth.f1.strict.v1', [
            {'id': 'F1', 'metric': 'f1', 'comparator': 'gte', 'threshold': 0.9,
             'params': {'positive_label': 'yes', 'pred_field': 'label'}},
        ])
        loose = run_eval('synth.f1.loose.v1', evaluator=fx.accuracy_evaluator(),
                         catalog_dir=self.root, persist=False)
        strict = run_eval('synth.f1.strict.v1', evaluator=fx.accuracy_evaluator(),
                          catalog_dir=self.root, persist=False)
        self.assertEqual(loose.status, 'pass')
        self.assertEqual(strict.status, 'fail')
        metric = loose.report['metrics'][0]
        self.assertEqual(metric['metric'], 'f1')
        self.assertEqual(metric['id'], 'F1')
        self.assertAlmostEqual(metric['value'], 6.0 / 7.0)
        self.assertEqual(metric['detail']['tp'], 3)
        self.assertEqual(metric['detail']['fp'], 1)
        self.assertEqual(metric['detail']['fn'], 0)
        self.assertEqual(strict.report['metrics'][0]['threshold'], 0.9)
        self.assertNotIn('critical_false_confirmations',
                         [m['metric'] for m in loose.report['metrics']])

    def test_custom_metric_kind_via_registry(self):
        def always_one(spec, cases, confidence):
            return {'value': 1.0, 'numerator': len(cases), 'denominator': len(cases),
                    'unit': 'ratio', 'zero_denominator': False, 'ci_low': None,
                    'ci_high': None, 'ci_method': None}

        eval_metrics.register_metric_kind('synthetic_always_one', always_one)
        try:
            self._catalog('synth.custom.kind.v1', [
                {'id': 'CUSTOM', 'metric': 'synthetic_always_one', 'comparator': 'gte',
                 'threshold': 1.0},
            ])
            outcome = run_eval('synth.custom.kind.v1', evaluator=fx.accuracy_evaluator(),
                               catalog_dir=self.root, persist=False)
            self.assertEqual(outcome.status, 'pass')
            self.assertEqual(outcome.report['metrics'][0]['metric'], 'synthetic_always_one')
        finally:
            eval_metrics.unregister_metric_kind('synthetic_always_one')


class DeterminismAndStatisticsTests(SimpleTestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_repeated_run_is_reproducible(self):
        fx.build_rec_catalog(self.root)
        first = run_eval(fx.REC_EVAL_REF, evaluator=fx.rec_scripted_evaluator(),
                         catalog_dir=self.root, persist=False, seed=17)
        second = run_eval(fx.REC_EVAL_REF, evaluator=fx.rec_scripted_evaluator(),
                          catalog_dir=self.root, persist=False, seed=17)
        self.assertEqual(first.status, 'pass')
        self.assertEqual(first.report['report_sha256'], second.report['report_sha256'])
        self.assertEqual(first.report['metrics'], second.report['metrics'])
        self.assertEqual([c['case_id'] for c in first.report['case_results']],
                         sorted(fx.REC_CASES[i]['case_id'] for i in range(len(fx.REC_CASES))))

    def test_different_seed_changes_only_bootstrap_ci_not_point_estimate(self):
        fx.build_rec_catalog(self.root)
        first = run_eval(fx.REC_EVAL_REF, evaluator=fx.rec_scripted_evaluator(),
                         catalog_dir=self.root, persist=False, seed=1)
        second = run_eval(fx.REC_EVAL_REF, evaluator=fx.rec_scripted_evaluator(),
                          catalog_dir=self.root, persist=False, seed=2)
        m1 = {m['id']: m for m in first.report['metrics']}
        m2 = {m['id']: m for m in second.report['metrics']}
        self.assertEqual(m1['T6']['value'], m2['T6']['value'])
        self.assertEqual(m1['T6']['value'], m2['T6']['value'])
        self.assertNotEqual(first.report['report_sha256'], second.report['report_sha256'])

    def test_clopper_pearson_reference_values(self):
        low, high = clopper_pearson(0, 10)
        self.assertEqual(low, 0.0)
        self.assertAlmostEqual(high, 1 - 0.025 ** 0.1, places=4)
        low, high = clopper_pearson(10, 10)
        self.assertAlmostEqual(low, 0.025 ** 0.1, places=4)
        self.assertEqual(high, 1.0)
        low, high = clopper_pearson(5, 10)
        self.assertAlmostEqual(low, 0.1871, places=3)
        self.assertAlmostEqual(high, 0.8129, places=3)
        self.assertAlmostEqual(zero_event_upper_bound(8), 1 - 0.025 ** (1 / 8), places=12)

    def test_bootstrap_seed_deterministic(self):
        values = [0.1, 0.2, 0.3, 0.45, 0.5]
        a = bootstrap_median_ci(values, resamples=500, seed=3)
        b = bootstrap_median_ci(values, resamples=500, seed=3)
        self.assertEqual(a, b)
        self.assertEqual(a['median'], 0.3)
        self.assertLessEqual(a['ci_low'], a['median'])
        self.assertGreaterEqual(a['ci_high'], a['median'])

    def test_zero_denominator_metric_is_not_met(self):
        cases = [{'case_id': 'X1', 'reference': {'verdict': 'not_confirmed'},
                  'result': {'candidate_status': 'not_confirmed', 'quotes': []}}]
        metrics = evaluate_metrics([
            {'id': 'T3', 'metric': 'recall_positive', 'comparator': 'gte', 'threshold': 0.85},
        ], cases)
        self.assertIsNone(metrics[0]['value'])
        self.assertTrue(metrics[0]['zero_denominator'])
        self.assertFalse(metrics[0]['met'])

    def test_metric_config_rejects_missing_threshold(self):
        with self.assertRaises(MetricConfigError):
            evaluate_metrics([
                {'id': 'A', 'metric': 'accuracy', 'comparator': 'gte', 'threshold': None},
            ], [])


class NoDirectLlmOrHttpTests(SimpleTestCase):
    """Harness не содержит прямого HTTP/LLM-клиента и не вызывает LLM сам."""

    FILES = (
        'institute/domain/eval_metrics.py',
        'institute/domain/eval_models.py',
        'institute/domain/services/eval_dataset.py',
        'institute/domain/services/eval_harness.py',
    )
    BANNED_ROOTS = {
        'requests', 'httpx', 'urllib', 'urllib3', 'aiohttp', 'openai', 'anthropic',
        'socket', 'subprocess', 'ai_checks',
    }
    FORBIDDEN_ATTRS = {'complete_and_log', 'get_llm_provider', 'complete'}

    def test_eval_modules_have_no_http_or_llm_client(self):
        base = Path(__file__).resolve().parents[2]
        for rel in self.FILES:
            source = (base / rel).read_text(encoding='utf-8')
            tree = ast.parse(source)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertNotIn(alias.name.split('.')[0], self.BANNED_ROOTS, rel)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    self.assertNotIn(node.module.split('.')[0], self.BANNED_ROOTS, rel)
                elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                    self.assertNotIn(node.func.attr, self.FORBIDDEN_ATTRS, rel)

    def test_run_eval_contract_has_no_hardcoded_reconciliation_thresholds(self):
        base = Path(__file__).resolve().parents[2]
        source = (base / 'institute/domain/services/eval_harness.py').read_text(encoding='utf-8')
        for literal in ('0.98', '0.85', '0.95', '0.25', '0.30', '0.70'):
            self.assertNotIn(literal, source)


class DatasetShapeTests(SimpleTestCase):
    def test_thresholds_format_hypotheses_rejected_explicitly(self):
        with tempfile.TemporaryDirectory() as tmp:
            fx.build_catalog(
                tmp, eval_ref='synth.hyp.v1', cases=fx.ACCURACY_CASES,
                reference=fx.ACCURACY_REFERENCE, holdout_ids=fx.ACCURACY_IDS,
                metrics=[], thresholds_extra={'hypotheses': []},
            )
            # metrics пуст → invalid; подмена на hypotheses без metrics → явный отказ
            path = Path(tmp) / 'synth.hyp.v1' / 'thresholds.json'
            doc = json.loads(path.read_text(encoding='utf-8'))
            doc.pop('metrics', None)
            doc['hypotheses'] = [{'hypothesis_id': 'T1'}]
            path.write_text(json.dumps(doc), encoding='utf-8')
            manifest_path = Path(tmp) / 'synth.hyp.v1' / 'manifest.json'
            manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
            manifest['files']['thresholds']['sha256'] = fx.sha256_bytes(path.read_bytes())
            manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
            with self.assertRaises(Exception) as ctx:
                load_dataset('synth.hyp.v1', tmp)
            self.assertIn('thresholds_format_unsupported', str(ctx.exception))
