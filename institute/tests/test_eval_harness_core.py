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
from institute.domain.eval_timing import trusted_timing_error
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

    def _repin_and_mutate(self, catalog, artifact, mutate):
        path = {'thresholds': catalog.thresholds_path, 'holdout': catalog.holdout_path}[artifact]
        doc = json.loads(path.read_text(encoding='utf-8'))
        mutate(doc)
        path.write_text(json.dumps(doc, ensure_ascii=False), encoding='utf-8')
        manifest = json.loads(catalog.manifest_path.read_text(encoding='utf-8'))
        manifest['files'][artifact]['sha256'] = fx.sha256_bytes(path.read_bytes())
        catalog.manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding='utf-8')

    def test_thresholds_schema_eval_ref_status_are_mandatory(self):
        mutations = {
            'no_schema': (lambda d: d.pop('schema'), 'thresholds_invalid'),
            'wrong_schema': (lambda d: d.update(schema='mpi.eval_thresholds.v0'), 'thresholds_invalid'),
            'no_eval_ref': (lambda d: d.pop('eval_ref'), 'thresholds_invalid'),
            'foreign_eval_ref': (lambda d: d.update(eval_ref='synthetic.foreign.v1'),
                                 'thresholds_invalid'),
            'no_status': (lambda d: d.pop('status'), 'thresholds_not_registered'),
            'draft_status': (lambda d: d.update(status='draft'), 'thresholds_not_registered'),
        }
        for index, (name, (mutate, code)) in enumerate(mutations.items()):
            with self.subTest(name=name):
                catalog = self._accuracy_catalog(eval_ref=f'synth.strict.t{index}.v1')
                self._repin_and_mutate(catalog, 'thresholds', mutate)
                outcome = run_eval(catalog.eval_ref, evaluator=fx.accuracy_evaluator(),
                                   catalog_dir=self.root, persist=False)
                self.assertEqual(outcome.status, 'invalid')
                self.assertFalse(outcome.access_allowed)
                self.assertIn(code, outcome.invalid_reason)

    def test_holdout_schema_and_eval_ref_are_mandatory(self):
        mutations = {
            'no_schema': lambda d: d.pop('schema'),
            'no_eval_ref': lambda d: d.pop('eval_ref'),
            'foreign_eval_ref': lambda d: d.update(eval_ref='synthetic.foreign.v1'),
        }
        for index, (name, mutate) in enumerate(mutations.items()):
            with self.subTest(name=name):
                catalog = self._accuracy_catalog(eval_ref=f'synth.strict.h{index}.v1')
                self._repin_and_mutate(catalog, 'holdout', mutate)
                outcome = run_eval(catalog.eval_ref, evaluator=fx.accuracy_evaluator(),
                                   catalog_dir=self.root, persist=False)
                self.assertEqual(outcome.status, 'invalid')
                self.assertFalse(outcome.access_allowed)
                self.assertIn('holdout_invalid', outcome.invalid_reason)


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
                         catalog_dir=self.root, persist=False, seed=17,
                         trusted_timings=fx.rec_timings())
        second = run_eval(fx.REC_EVAL_REF, evaluator=fx.rec_scripted_evaluator(),
                          catalog_dir=self.root, persist=False, seed=17,
                          trusted_timings=fx.rec_timings())
        self.assertEqual(first.status, 'pass')
        self.assertEqual(first.report['report_sha256'], second.report['report_sha256'])
        self.assertEqual(first.report['metrics'], second.report['metrics'])
        self.assertEqual([c['case_id'] for c in first.report['case_results']],
                         sorted(fx.REC_CASES[i]['case_id'] for i in range(len(fx.REC_CASES))))

    def test_different_seed_keeps_point_estimate_and_changes_report_hash(self):
        fx.build_rec_catalog(self.root)
        first = run_eval(fx.REC_EVAL_REF, evaluator=fx.rec_scripted_evaluator(),
                         catalog_dir=self.root, persist=False, seed=1,
                         trusted_timings=fx.rec_timings())
        second = run_eval(fx.REC_EVAL_REF, evaluator=fx.rec_scripted_evaluator(),
                          catalog_dir=self.root, persist=False, seed=2,
                          trusted_timings=fx.rec_timings())
        m1 = {m['id']: m for m in first.report['metrics']}
        m2 = {m['id']: m for m in second.report['metrics']}
        self.assertEqual(m1['T6']['value'], m2['T6']['value'])
        self.assertEqual(first.report['identity']['seed'], 1)
        self.assertEqual(second.report['identity']['seed'], 2)
        # на 8 дискретных парах процентильный bootstrap может дать одинаковую
        # сетку ДИ для соседних seed — здесь проверяется неизменность оценки
        for metric in (m1['T6'], m2['T6']):
            self.assertLessEqual(metric['ci_low'], metric['value'])
            self.assertGreaterEqual(metric['ci_high'], metric['value'])
        self.assertNotEqual(first.report['report_sha256'], second.report['report_sha256'])

    def test_bootstrap_seed_changes_percentile_ci_on_varied_sample(self):
        values = [0.05, 0.17, 0.21, 0.36, 0.44, 0.52, 0.61, 0.73, 0.88, 0.97]
        first = bootstrap_median_ci(values, seed=1)
        second = bootstrap_median_ci(values, seed=4)
        self.assertEqual(first['median'], second['median'])
        self.assertNotEqual((first['ci_low'], first['ci_high']),
                            (second['ci_low'], second['ci_high']))
        for stats in (first, second):
            self.assertLessEqual(stats['ci_low'], stats['median'])
            self.assertGreaterEqual(stats['ci_high'], stats['median'])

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


class MedianTimeSavingContractTests(SimpleTestCase):
    """T6: доверенный t1, минимум пар/покрытия, отказ при неполных данных."""

    EVAL_REF = 'synth.timing.v1'

    def _spec(self, **params):
        spec = {'id': 'T6', 'metric': 'median_time_saving', 'comparator': 'gte', 'threshold': 0.30}
        if params:
            spec['params'] = dict(params)
        return spec

    def _case(self, case_id, *, t0=100.0, t1_self=0, timing_record=None):
        case = {'case_id': case_id, 'eval_ref': self.EVAL_REF, 'reference': {'t0_seconds': t0},
                'result': {'t1_seconds': t1_self}}
        if timing_record is not None:
            case['trusted_timing'] = timing_record
        return case

    def _record(self, case_id, t1, **overrides):
        record = fx.measured_timing(case_id, t1, eval_ref=self.EVAL_REF)
        record.update(overrides)
        return record

    def _metric(self, spec, cases):
        return evaluate_metrics([spec], cases, seed=5, bootstrap_resamples=200)[0]

    def _four(self, t1_by_index=None, *, t0_by_index=None, timing_source='measured'):
        t0s = t0_by_index or {0: 100.0, 1: 100.0, 2: 100.0, 3: 100.0}
        cases = []
        for index in range(4):
            case_id = f'TC-{index}'
            record = None
            if t1_by_index and index in t1_by_index:
                record = self._record(case_id, t1_by_index[index],
                                      timing_source=timing_source)
            cases.append(self._case(case_id, t0=t0s[index], t1_self=0, timing_record=record))
        return cases

    def test_one_pair_of_four_is_invalid_not_pass(self):
        metric = self._metric(self._spec(), self._four({0: 10.0}))
        # значение прозрачно (0.9), но метрика invalid и pass невозможен
        self.assertAlmostEqual(metric['value'], 0.9)
        self.assertFalse(metric['met'])
        self.assertTrue(metric['invalid'])
        self.assertTrue(metric['force_unmet'])
        self.assertIn('insufficient_pairs', metric['invalid_reason'])
        self.assertIn('insufficient_coverage', metric['invalid_reason'])
        self.assertEqual((metric['numerator'], metric['denominator']), (1, 4))
        self.assertEqual(metric['detail']['n_pairs'], 1)
        self.assertEqual(metric['detail']['expected_cases'], 4)
        self.assertAlmostEqual(metric['detail']['coverage'], 0.25)
        self.assertEqual(metric['detail']['missing_time_cases'], ['TC-1', 'TC-2', 'TC-3'])
        self.assertEqual(metric['detail']['time_exclusions']['TC-1'], 'timing_missing')

    def test_full_set_computes_median_saving(self):
        metric = self._metric(self._spec(), self._four({0: 80.0, 1: 70.0, 2: 60.0, 3: 50.0}))
        self.assertAlmostEqual(metric['value'], 0.35)
        self.assertTrue(metric['met'])
        self.assertNotIn('invalid', metric)
        self.assertNotIn('force_unmet', metric)
        self.assertEqual((metric['numerator'], metric['denominator']), (4, 4))
        self.assertEqual(metric['detail']['n_pairs'], 4)
        self.assertEqual(metric['detail']['coverage'], 1.0)
        self.assertEqual(metric['detail']['min_pairs'], 2)
        self.assertEqual(metric['detail']['min_coverage'], 0.8)
        self.assertTrue(metric['detail']['evaluator_t1_ignored'])
        self.assertEqual(metric['detail']['timing_contract'], 'mpi.eval_timed_measurement.v1')

    def test_min_pairs_boundary_from_config(self):
        # 2 пары из 4 при min_coverage=0.5 — ровно на границе, метрика валидна
        ok = self._metric(self._spec(min_pairs=2, min_coverage=0.5),
                          self._four({0: 60.0, 1: 50.0}))
        self.assertTrue(ok['met'])
        self.assertNotIn('invalid', ok)
        self.assertEqual(ok['detail']['n_pairs'], 2)
        self.assertAlmostEqual(ok['detail']['coverage'], 0.5)
        # 1 пара при покрытии 0.25 >= 0.25: не хватает именно min_pairs
        short = self._metric(self._spec(min_pairs=2, min_coverage=0.25), self._four({0: 80.0}))
        self.assertFalse(short['met'])
        self.assertTrue(short['invalid'])
        self.assertEqual(short['invalid_reason'], 'insufficient_pairs')
        # 2 пары достаточно, но покрытие 0.5 < 0.75 — не хватает покрытия
        low_cov = self._metric(self._spec(min_pairs=2, min_coverage=0.75),
                               self._four({0: 80.0, 1: 70.0}))
        self.assertFalse(low_cov['met'])
        self.assertEqual(low_cov['invalid_reason'], 'insufficient_coverage')

    def test_defaults_require_two_pairs_and_most_expected_cases(self):
        one = self._metric(self._spec(), self._four({0: 10.0}))
        self.assertFalse(one['met'])
        self.assertEqual(one['detail']['min_pairs'], 2)
        self.assertEqual(one['detail']['min_coverage'], 0.8)
        half = self._metric(self._spec(), self._four({0: 80.0, 1: 70.0}))
        self.assertFalse(half['met'])
        self.assertIn('insufficient_coverage', half['invalid_reason'])
        self.assertNotIn('insufficient_pairs', half['invalid_reason'])
        # 7 из 8 пар (0.875 >= 0.8, 7 >= 2) — достаточно
        cases = [self._case(f'TC-{i}', t1_self=65.0) for i in range(7)]
        cases.append(self._case('TC-7', t1_self=65.0))
        for i in range(7):
            cases[i]['trusted_timing'] = self._record(f'TC-{i}', 65.0)
        enough = self._metric(self._spec(), cases)
        self.assertTrue(enough['met'])
        self.assertAlmostEqual(enough['detail']['coverage'], 7 / 8)
        self.assertEqual(enough['detail']['missing_time_cases'], ['TC-7'])

    def test_missing_t1_is_invalid_even_if_evaluator_reports_time(self):
        cases = [self._case(f'TC-{i}', t1_self=1.0) for i in range(4)]
        metric = self._metric(self._spec(), cases)
        self.assertIsNone(metric['value'])
        self.assertFalse(metric['met'])
        self.assertTrue(metric['invalid'])
        self.assertTrue(metric['zero_denominator'])
        self.assertEqual(metric['detail']['n_pairs'], 0)
        self.assertEqual(metric['detail']['coverage'], 0.0)
        self.assertEqual(set(metric['detail']['time_exclusions'].values()), {'timing_missing'})

    def test_zero_and_negative_times_are_rejected(self):
        cases = self._four({0: 0.0, 1: -5.0, 2: 50.0, 3: 50.0},
                           t0_by_index={0: 100.0, 1: 100.0, 2: 0.0, 3: -10.0})
        metric = self._metric(self._spec(min_pairs=1, min_coverage=0.1), cases)
        self.assertFalse(metric['met'])
        self.assertTrue(metric['invalid'])
        self.assertEqual(metric['detail']['n_pairs'], 0)
        exclusions = metric['detail']['time_exclusions']
        self.assertEqual(exclusions['TC-0'], 't1_not_positive')
        self.assertEqual(exclusions['TC-1'], 't1_not_positive')
        self.assertEqual(exclusions['TC-2'], 't0_not_positive')
        self.assertEqual(exclusions['TC-3'], 't0_not_positive')

    def test_self_reported_small_t1_cannot_pass(self):
        # 1) t1=0 в выходе оценщика без доверенного журнала → invalid
        self_reported = [self._case(f'TC-{i}', t1_self=0) for i in range(4)]
        metric = self._metric(self._spec(min_pairs=1, min_coverage=0.25), self_reported)
        self.assertFalse(metric['met'])
        self.assertTrue(metric['invalid'])
        # 2) доверенный t1 ниже зарегистрированного нижнего порога (baseline floor)
        low = self._metric(self._spec(min_pairs=1, min_coverage=0.25, min_t1_seconds=5.0),
                           self._four({0: 2.0, 1: 2.0, 2: 2.0, 3: 2.0}))
        self.assertFalse(low['met'])
        self.assertTrue(low['invalid'])
        self.assertEqual(set(low['detail']['time_exclusions'].values()),
                         {'t1_below_baseline_floor'})

    def test_trusted_timing_contract_fields_are_mandatory(self):
        valid = self._record('TC-0', 10.0)
        kwargs = {'case_id': 'TC-0', 'eval_ref': self.EVAL_REF}
        self.assertEqual(trusted_timing_error(valid, **kwargs), '')
        bad = {
            'timing_missing': None,
            'timing_schema_invalid': dict(valid, schema='mpi.eval_timed_measurement.v0'),
            'timing_eval_ref_missing': dict(valid, eval_ref=''),
            'timing_eval_ref_mismatch': dict(valid, eval_ref='other.ref'),
            'timing_case_id_missing': dict(valid, case_id=''),
            'timing_case_mismatch': dict(valid, case_id='TC-9'),
            'timing_source_invalid': dict(valid, timing_source='self_report'),
            'timing_measured_at_missing': dict(valid, measured_at=''),
            'timing_measurement_id_missing': dict(valid, measurement_id=' '),
            'timing_evidence_invalid': dict(valid, evidence_sha256='abc'),
            't1_not_positive': dict(valid, t1_seconds=0),
            't1_below_baseline_floor': dict(valid, t1_seconds=9.0),
        }
        for expected, record in bad.items():
            with self.subTest(expected=expected):
                self.assertEqual(
                    trusted_timing_error(record, min_t1_seconds=10.0, **kwargs), expected,
                )
        self.assertEqual(trusted_timing_error(dict(valid, t1_seconds=float('nan')), **kwargs),
                         't1_not_positive')
        self.assertEqual(trusted_timing_error(dict(valid, t1_seconds=float('inf')), **kwargs),
                         't1_not_positive')

    def test_baseline_timing_source_is_accepted(self):
        metric = self._metric(self._spec(), self._four(
            {0: 80.0, 1: 70.0, 2: 60.0, 3: 50.0}, timing_source='baseline',
        ))
        self.assertTrue(metric['met'])
        self.assertNotIn('invalid', metric)

    def test_invalid_t6_config_is_rejected(self):
        cases = self._four({0: 80.0, 1: 70.0, 2: 60.0, 3: 50.0})
        for params in (
            {'min_pairs': 0}, {'min_pairs': 1.5}, {'min_pairs': True}, {'min_pairs': '2'},
            {'min_coverage': 0}, {'min_coverage': 1.2}, {'min_coverage': -0.5},
            {'min_coverage': '0.8'}, {'min_t1_seconds': 0}, {'min_t1_seconds': -1},
        ):
            with self.subTest(params=params):
                with self.assertRaises(MetricConfigError):
                    self._metric(self._spec(**params), cases)

    def test_no_cases_is_invalid(self):
        metric = self._metric(self._spec(), [])
        self.assertIsNone(metric['value'])
        self.assertFalse(metric['met'])
        self.assertTrue(metric['invalid'])
        self.assertIn('no_cases', metric['invalid_reason'])
        self.assertEqual(metric['detail']['expected_cases'], 0)
        self.assertEqual(metric['detail']['coverage'], 0.0)


class NoDirectLlmOrHttpTests(SimpleTestCase):
    """Harness не содержит прямого HTTP/LLM-клиента и не вызывает LLM сам."""

    FILES = (
        'institute/domain/eval_metrics.py',
        'institute/domain/eval_timing.py',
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
