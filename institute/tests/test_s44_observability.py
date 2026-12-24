"""S-44 (FR-24): наблюдаемость, трассы скиллов/шагов, агрегация стоимости.

Проверяется доменный слой ``institute.domain.services.observability``:
- трассы прогонов/шагов и связь ``SkillRunStep.llm_call`` ↔ ``LLMCallLog``;
- атрибуция вызовов к задаче/прогону: несколько шагов, повторы и один
  correlation не дублируют стоимость; разные строки журнала суммируются;
- unknown/not_applicable не подменяются нулём, known и unknown разделены;
- агрегация до задачи/дня/должности/скилла/провайдера/модели;
- панели звеньев/бригад (S-36) с Company-изоляцией через S-19;
- маскирование секретов/ПД в ошибках, отсутствие сырого output;
- пустые данные, детерминизм/идемпотентность (БД не меняется).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from decimal import Decimal

from django.utils import timezone

from ai_checks.domain.models import LLMCallLog
from institute.domain.coordinator_models import SkillRun, SkillRunStep
from institute.domain.models import Finding, SkillGrant, SkillStep
from institute.domain.services import brigade as brigade_services
from institute.domain.services import links as link_services
from institute.domain.services.observability import (
    CostSummary,
    attribute_calls,
    build_dashboard,
    build_panels,
    build_run_trace,
    build_run_traces,
    call_breakdown,
    call_groups,
    clean_filters,
    combine,
    filter_runs,
    humanize_error,
    run_breakdown,
    run_groups,
    summarize_logs,
)
from institute.tests import db_helpers
from institute.tests.ui_fixtures import InstituteDataTestCase, make_user


def _aware(day=10, hour=10, minute=0, *, month=12, year=2026):
    """Локальное время (по умолчанию 10.12.2026): ``_aware(day, hour, minute)``."""
    return timezone.make_aware(datetime(year, month, day, hour, minute))


class ObservabilityBase(InstituteDataTestCase):
    """Общие фабрики: прогон/шаг/вызов журнала поверх фикстуры S-17."""

    def _grant(self, position=None, skill=None):
        return SkillGrant.objects.filter(
            position=position or self.position,
            skill=skill or self.skill,
            status='active',
        ).first()

    def _run(self, *, task=None, position=None, skill=None, correlation_id=None,
             status='done', attempts=1, cost_spent='0', cost_unknown=False,
             manual=False, failure_reason='', last_error='', started_at=None,
             finished_at=None, created_at=None):
        run = SkillRun.objects.create(
            task=task or self.task,
            position=position or self.position,
            skill=skill or self.skill,
            grant=self._grant(position or self.position, skill or self.skill),
            correlation_id=correlation_id or uuid.uuid4().hex,
            status=status,
            attempts=attempts,
            cost_spent=Decimal(str(cost_spent)),
            cost_unknown=cost_unknown,
            manual_review_required=manual,
            failure_reason=failure_reason,
            last_error=last_error,
            started_at=started_at,
            finished_at=finished_at,
        )
        if created_at is not None:
            SkillRun.objects.filter(pk=run.pk).update(created_at=created_at)
            run.refresh_from_db()
        return run

    def _step(self, run, *, step_id='s2', kind='llm', skill_step=None,
              status='done', attempts=1, max_attempts=3, model='test-model-primary',
              provider='fake', prompt_ref='TEST-SKILL-01/s2-v1', prompt_tokens=0,
              completion_tokens=0, cost_est=None, cost_status='',
              latency_ms=None, stop_reason='', error='', llm_call=None,
              output=None, started_at=None, finished_at=None):
        if skill_step is None:
            skill_step = (
                SkillStep.objects.filter(skill=run.skill, step_id=step_id).first()
                or SkillStep.objects.filter(skill=run.skill).order_by('order').first()
            )
        return SkillRunStep.objects.create(
            run=run, skill_step=skill_step, step_id=step_id, order=0,
            kind=kind, action='test_action', prompt_ref=prompt_ref,
            status=status, attempts=attempts, max_attempts=max_attempts,
            model=model if kind == 'llm' else '', provider=provider if kind == 'llm' else '',
            prompt_tokens=prompt_tokens, completion_tokens=completion_tokens,
            cost_est=cost_est, cost_status=cost_status, latency_ms=latency_ms,
            stop_reason=stop_reason, error=error, llm_call=llm_call,
            correlation_id=run.correlation_id,
            output=output or {}, started_at=started_at, finished_at=finished_at,
        )

    def _log(self, *, correlation_id='', purpose=LLMCallLog.Purpose.SKILL_STEP,
             provider='fake', model='test-model-primary', status='ok',
             cost_status='priced', cost_est='1.0000', prompt_tokens=100,
             completion_tokens=50, latency_ms=120, stop_reason='',
             error_message='', created_at=None, company_id=None):
        log = LLMCallLog.objects.create(
            correlation_id=correlation_id, purpose=purpose, provider=provider,
            model=model, status=status, cost_status=cost_status,
            cost_est=(Decimal(str(cost_est)) if cost_est is not None else None),
            prompt_tokens=prompt_tokens, completion_tokens=completion_tokens,
            latency_ms=latency_ms, stop_reason=stop_reason,
            error_message=error_message, company_id=company_id,
        )
        if created_at is not None:
            LLMCallLog.objects.filter(pk=log.pk).update(created_at=created_at)
            log.refresh_from_db()
        return log

    def _task_ids(self):
        return [self.task.pk]


class AttributionCostTests(ObservabilityBase):
    def test_several_steps_and_unlinked_correlation_count_each_call_once(self):
        run = self._run(cost_spent='3.7500')
        log_step_a = self._log(correlation_id=run.correlation_id, cost_est='1.5000')
        log_step_b = self._log(correlation_id=run.correlation_id, cost_est='2.0000')
        log_corr_only = self._log(correlation_id=run.correlation_id, cost_est='0.2500')
        self._step(run, step_id='s2', llm_call=log_step_a)
        self._step(run, step_id='s3', llm_call=log_step_b)
        # log_corr_only не привязан к шагу (например, падение до фиксации шага),
        # но correlation_id = correlation_id прогона.

        attribution = attribute_calls(self._task_ids())
        summary = attribution.task_summary(self.task.pk)
        self.assertEqual(summary.calls, 3)
        self.assertEqual(summary.known_calls, 3)
        self.assertEqual(summary.cost_known, Decimal('3.7500'))
        self.assertFalse(summary.cost_unknown)
        self.assertEqual(
            {log.pk for log in attribution.task_logs(self.task.pk)},
            {log_step_a.pk, log_step_b.pk, log_corr_only.pk},
        )
        # Тот же набор — у прогона (шаги + correlation), без дублей.
        run_summary = attribution.run_summary(run.pk)
        self.assertEqual(run_summary.calls, 3)
        self.assertEqual(run_summary.cost_known, Decimal('3.7500'))
        trace = build_run_trace(run)
        self.assertEqual(trace.cost.cost_known, Decimal('3.7500'))
        self.assertTrue(trace.cost_matches_snapshot)

    def test_same_log_linked_to_two_steps_is_counted_once(self):
        run = self._run(cost_spent='1.5000')
        log = self._log(correlation_id=run.correlation_id, cost_est='1.5000')
        self._step(run, step_id='s2', llm_call=log)
        self._step(run, step_id='s3', llm_call=log)
        summary = attribute_calls(self._task_ids()).task_summary(self.task.pk)
        self.assertEqual(summary.calls, 1)
        self.assertEqual(summary.cost_known, Decimal('1.5000'))

    def test_retry_call_with_same_correlation_is_a_distinct_fact(self):
        run = self._run(cost_spent='3.0000')
        first = self._log(correlation_id=run.correlation_id, cost_est='1.0000')
        retry = self._log(correlation_id=run.correlation_id, cost_est='2.0000')
        self._step(run, step_id='s2', llm_call=retry)
        summary = attribute_calls(self._task_ids()).task_summary(self.task.pk)
        # Один correlation, но две реальные строки журнала — это два вызова.
        self.assertEqual(summary.calls, 2)
        self.assertEqual(summary.cost_known, Decimal('3.0000'))
        self.assertNotEqual(first.pk, retry.pk)

    def test_two_runs_of_same_task_both_counted(self):
        run_a = self._run(correlation_id='corr-a', cost_spent='1.0000')
        run_b = self._run(correlation_id='corr-b', cost_spent='2.0000')
        self._log(correlation_id='corr-a', cost_est='1.0000')
        self._log(correlation_id='corr-b', cost_est='2.0000')
        attribution = attribute_calls(self._task_ids())
        self.assertEqual(attribution.run_summary(run_a.pk).cost_known, Decimal('1.0000'))
        self.assertEqual(attribution.run_summary(run_b.pk).cost_known, Decimal('2.0000'))
        self.assertEqual(attribution.task_summary(self.task.pk).cost_known, Decimal('3.0000'))

    def test_unknown_cost_is_not_zero_and_known_unknown_are_separate(self):
        run = self._run(cost_spent='1.2500', cost_unknown=True)
        self._log(correlation_id=run.correlation_id, cost_status='priced', cost_est='1.2500')
        self._log(correlation_id=run.correlation_id, cost_status='unknown', cost_est=None)
        self._log(
            correlation_id=run.correlation_id, cost_status='not_applicable',
            cost_est=None, status='stopped', stop_reason='cost_call',
        )
        summary = attribute_calls(self._task_ids()).task_summary(self.task.pk)
        self.assertEqual(summary.calls, 3)
        self.assertEqual(summary.known_calls, 1)
        self.assertEqual(summary.unknown_calls, 1)
        self.assertEqual(summary.not_applicable_calls, 1)
        self.assertEqual(summary.cost_known, Decimal('1.2500'))
        self.assertTrue(summary.cost_unknown)
        self.assertFalse(summary.cost_complete)
        self.assertEqual(summary.stopped_calls, 1)

    def test_only_unknown_price_flag_is_set_and_known_is_zero_by_absence(self):
        run = self._run(cost_unknown=True)
        self._log(correlation_id=run.correlation_id, cost_status='unknown', cost_est=None)
        summary = attribute_calls(self._task_ids()).task_summary(self.task.pk)
        self.assertEqual(summary.calls, 1)
        self.assertEqual(summary.known_calls, 0)
        self.assertEqual(summary.unknown_calls, 1)
        self.assertEqual(summary.cost_known, Decimal('0'))
        self.assertTrue(summary.cost_unknown)
        self.assertFalse(summary.cost_complete)

    def test_summarize_logs_empty_is_zero_summary(self):
        summary = summarize_logs([])
        self.assertEqual(summary, CostSummary())
        self.assertFalse(summary.cost_unknown)
        self.assertFalse(summary.cost_complete)
        self.assertIsNone(summary.latency_ms_avg)

    def test_combine_preserves_unknown_and_sums_known(self):
        left = CostSummary(calls=2, known_calls=1, unknown_calls=1, cost_known=Decimal('1.5'),
                           prompt_tokens=10, completion_tokens=5, latency_ms_total=100,
                           latency_samples=2, latency_ms_max=80)
        right = CostSummary(calls=1, known_calls=1, not_applicable_calls=0, cost_known=Decimal('2.5'),
                            prompt_tokens=1, completion_tokens=1, latency_ms_total=50,
                            latency_samples=1, latency_ms_max=50)
        merged = combine(left, right)
        self.assertEqual(merged.calls, 3)
        self.assertEqual(merged.known_calls, 2)
        self.assertEqual(merged.unknown_calls, 1)
        self.assertEqual(merged.cost_known, Decimal('4.0'))
        self.assertTrue(merged.cost_unknown)
        self.assertEqual(merged.prompt_tokens, 11)
        self.assertEqual(merged.latency_ms_max, 80)
        self.assertEqual(merged.latency_ms_avg, 50)
        self.assertEqual(combine(), CostSummary())

    def test_finding_correlation_calls_belong_to_task_not_to_run(self):
        from institute.domain.services import save_finding
        from institute.tests import builders

        save_finding(
            task=self.task,
            draft=builders.make_draft(
                collector_correlation_id='corr-collector',
                verifier_correlation_id='corr-verifier',
            ),
        )
        self.assertTrue(
            Finding.objects.filter(
                task=self.task, collector_correlation_id='corr-collector',
            ).exists(),
        )
        run = self._run(correlation_id='corr-run')
        task_log = self._log(correlation_id='corr-run', cost_est='1.0000')
        self._step(run, step_id='s2', llm_call=task_log)
        collector = self._log(
            correlation_id='corr-collector',
            purpose=LLMCallLog.Purpose.FINDING_COLLECTOR, cost_est='0.5000',
        )
        verifier = self._log(
            correlation_id='corr-verifier',
            purpose=LLMCallLog.Purpose.FINDING_VERIFIER, cost_est='0.7500',
        )
        unrelated = self._log(correlation_id='corr-other', cost_est='9.9900')

        attribution = attribute_calls(self._task_ids())
        summary = attribution.task_summary(self.task.pk)
        self.assertEqual(summary.calls, 3)
        self.assertEqual(summary.cost_known, Decimal('2.2500'))
        self.assertEqual(
            {log.pk for log in attribution.task_logs(self.task.pk)},
            {task_log.pk, collector.pk, verifier.pk},
        )
        self.assertNotIn(unrelated.pk, {log.pk for log in attribution.task_logs(self.task.pk)})
        # В прогон попадает только вызов, связанный с шагом прогона.
        self.assertEqual(attribution.run_summary(run.pk).calls, 1)
        self.assertEqual(attribution.run_summary(run.pk).cost_known, Decimal('1.0000'))

    def test_attribution_does_not_see_other_task_calls(self):
        other_task = self._task_for_new_document()
        run = self._run(task=other_task, correlation_id='corr-t2', cost_spent='4.0000')
        log = self._log(correlation_id='corr-t2', cost_est='4.0000')
        self._step(run, step_id='s2', llm_call=log)

        attribution = attribute_calls(self._task_ids())
        self.assertEqual(attribution.task_summary(self.task.pk).calls, 0)
        self.assertEqual(attribution.task_summary(self.task.pk).cost_known, Decimal('0'))
        both = attribute_calls([self.task.pk, other_task.pk])
        self.assertEqual(both.task_summary(other_task.pk).calls, 1)
        self.assertEqual(both.task_summary(other_task.pk).cost_known, Decimal('4.0000'))
        self.assertEqual(both.task_summary(self.task.pk).calls, 0)

    def test_empty_task_ids_gives_empty_attribution(self):
        attribution = attribute_calls([])
        self.assertEqual(attribution.by_task, {})
        self.assertEqual(attribution.by_run, {})
        self.assertEqual(attribution.all_logs(), ())

    def _task_for_new_document(self):
        document, version, author = db_helpers.make_document_fixture()
        from institute.domain.services import create_review_task

        return create_review_task(
            position=self.position, document=document, version=version,
            skill=self.skill, tools=('mcp-norms.search',),
        )


class TraceTests(ObservabilityBase):
    def test_run_trace_exposes_steps_llm_log_and_reproduces_cost(self):
        started = _aware(10, 10, 0)
        finished = started + timedelta(seconds=3)
        run = self._run(
            correlation_id='corr-trace', cost_spent='1.5000',
            started_at=started, finished_at=finished,
        )
        log = self._log(
            correlation_id='corr-trace', cost_est='1.5000', model='model-x',
            provider='prov-x', prompt_tokens=120, completion_tokens=30,
            latency_ms=456, status='ok',
        )
        self._step(
            run, step_id='s2', llm_call=log, model='model-x', provider='prov-x',
            prompt_tokens=120, completion_tokens=30, cost_est=Decimal('1.5000'),
            cost_status='priced', latency_ms=456, started_at=started,
            finished_at=finished, attempts=2,
        )
        trace = build_run_trace(run)
        self.assertEqual(trace.status_label, 'Готово')
        self.assertEqual(trace.correlation_id, 'corr-trace')
        self.assertEqual(trace.position_code, self.position.code)
        self.assertEqual(trace.skill_code, self.skill.code)
        self.assertEqual(trace.duration_ms, 3000)
        self.assertEqual(len(trace.steps), 1)
        step = trace.steps[0]
        self.assertEqual(step.step_id, 's2')
        self.assertEqual(step.llm_call_id, log.pk)
        self.assertEqual(step.llm_status, 'ok')
        self.assertEqual(step.model, 'model-x')
        self.assertEqual(step.provider, 'prov-x')
        self.assertEqual(step.attempts, 2)
        self.assertEqual(step.max_attempts, 3)
        self.assertEqual(step.cost_est, Decimal('1.5000'))
        self.assertEqual(step.cost_status_label, 'Рассчитана')
        self.assertEqual(step.latency_ms, 456)
        self.assertEqual(step.duration_ms, 3000)
        self.assertEqual(trace.cost.cost_known, Decimal('1.5000'))
        self.assertTrue(trace.cost_matches_snapshot)

    def test_trace_sanitizes_secrets_and_pii_and_never_carries_output(self):
        run = self._run(
            failure_reason='provider_error', manual=True,
            last_error='Authorization: Bearer topsecret-token-123 email user@example.com',
        )
        log = self._log(
            correlation_id=run.correlation_id, status='error',
            cost_status='not_applicable', cost_est=None,
            error_message='raw provider said SECRET_LLM_ANSWER',
        )
        self._step(
            run, step_id='s2', llm_call=log, status='failed',
            stop_reason='provider_error', cost_status='not_applicable',
            error='api_key=sk-ABCDEF1234567890 phone +7 999 123-45-67 user@example.com',
            output={'sha256': 'abc', 'length': 5, 'raw': 'SECRET_LLM_ANSWER'},
        )
        trace = build_run_trace(run)
        self.assertNotIn('topsecret-token-123', trace.last_error)
        self.assertNotIn('user@example.com', trace.last_error)
        step = trace.steps[0]
        self.assertNotIn('sk-ABCDEF1234567890', step.error)
        self.assertNotIn('+7 999 123-45-67', step.error)
        self.assertNotIn('user@example.com', step.error)
        self.assertIn('api_key=[скрыто]', step.error)
        self.assertIn('[телефон скрыт]', step.error)
        self.assertIn('[почта скрыта]', step.error)
        self.assertEqual(step.stop_reason_label, 'Ошибка вызова провайдера')
        self.assertEqual(step.cost_status_label, 'Без тарификации (вызов не выполнен)')
        # output шага (сырой ответ LLM) в трассу не входит вовсе
        self.assertFalse(hasattr(step, 'output'))
        self.assertNotIn('SECRET_LLM_ANSWER', repr(trace))

    def test_humanize_error_handles_empty_and_truncates(self):
        self.assertEqual(humanize_error(''), '')
        self.assertEqual(humanize_error(None), '')
        long_text = 'ошибка ' * 200
        result = humanize_error(long_text)
        self.assertLessEqual(len(result), 240)
        self.assertTrue(result.endswith('…'))
        self.assertIn('почта скрыта', humanize_error('a@b.ru'))
        self.assertIn('скрыто', humanize_error('token: abcdef'))

    def test_unknown_step_cost_status_label_and_stop_reason_labels(self):
        run = self._run(status='failed', failure_reason='cost_unknown', manual=True)
        self._log(correlation_id=run.correlation_id, cost_status='unknown', cost_est=None)
        self._step(
            run, step_id='s2', status='failed', cost_status='unknown',
            cost_est=None, stop_reason='cost_unknown', error='',
        )
        trace = build_run_trace(run)
        self.assertEqual(trace.failure_reason_label, 'Цена вызова неизвестна при лимите стоимости — остановка')
        step = trace.steps[0]
        self.assertEqual(step.cost_status_label, 'Цена неизвестна')
        self.assertEqual(step.cost_est_display, '')
        self.assertEqual(step.stop_reason_label, 'Цена вызова неизвестна при лимите стоимости — остановка')
        self.assertTrue(trace.cost.cost_unknown)
        self.assertEqual(trace.cost.known_calls, 0)

    def test_build_run_traces_empty_and_deterministic(self):
        self.assertEqual(build_run_traces([]), [])
        run = self._run(correlation_id='corr-det')
        self._log(correlation_id='corr-det', cost_est='1.0000')
        first = build_run_traces([run])
        second = build_run_traces([run])
        self.assertEqual(first, second)


class FilterAndGroupTests(ObservabilityBase):
    def _setup_runs(self):
        self.other_position = db_helpers.make_position(
            code='TEST-POS-02', primary_model='test-model-other',
        )
        self.other_skill = db_helpers.make_approved_skill(
            code='TEST-SKILL-02', title='Второй скилл (фикстура)',
            steps=[{'step_id': 's2', 'kind': 'llm', 'prompt_ref': 'TEST-SKILL-02/s2-v1'}],
        )
        db_helpers.make_active_grant(self.other_position, self.other_skill)
        run_done = self._run(
            correlation_id='c-done', status='done', cost_spent='1.0000',
            created_at=_aware(10, 10, 0),
        )
        self._log(correlation_id='c-done', cost_est='1.0000', provider='fake',
                  model='test-model-primary', created_at=_aware(10, 10, 5))
        self._step(run_done, step_id='s2', model='test-model-primary', provider='fake')
        run_failed = self._run(
            correlation_id='c-fail', status='failed', manual=True,
            failure_reason='step_timeout', cost_spent='2.5000',
            created_at=_aware(11, 10, 0),
        )
        self._log(correlation_id='c-fail', cost_est='2.5000', provider='other',
                  model='test-model-other', created_at=_aware(11, 10, 5))
        self._step(run_failed, step_id='s2', status='failed', model='test-model-other',
                   provider='other', stop_reason='step_timeout')
        run_canceled = self._run(
            correlation_id='c-cancel', status='canceled',
            created_at=_aware(11, 12, 0),
        )
        self._step(run_canceled, step_id='s2', status='canceled')
        return run_done, run_failed, run_canceled

    def test_filter_runs_by_each_dimension(self):
        run_done, run_failed, run_canceled = self._setup_runs()
        base = SkillRun.objects.filter(task_id=self.task.pk)

        def ids(filters):
            return {r.pk for r in filter_runs(base, filters)}

        self.assertEqual(ids({'status': 'failed'}), {run_failed.pk})
        self.assertEqual(ids({'day': '2026-12-11'}), {run_failed.pk, run_canceled.pk})
        self.assertEqual(ids({'task': self.task.pk}), {run_done.pk, run_failed.pk, run_canceled.pk})
        self.assertEqual(ids({'position': self.position.pk}), {run_done.pk, run_failed.pk, run_canceled.pk})
        self.assertEqual(ids({'skill': self.skill.pk}), {run_done.pk, run_failed.pk, run_canceled.pk})
        self.assertEqual(ids({'provider': 'other'}), {run_failed.pk})
        self.assertEqual(ids({'model': 'test-model-other'}), {run_failed.pk})
        # Невалидные значения молча сняты (не 500 и не пустой набор).
        self.assertEqual(ids({'status': 'hacker', 'day': 'not-a-date'}),
                         {run_done.pk, run_failed.pk, run_canceled.pk})
        self.assertEqual(ids({'position': 'abc', 'task': '-5'}), 
                         {run_done.pk, run_failed.pk, run_canceled.pk})
        cleaned = clean_filters({'status': 'hacker', 'day': '2026-13-40', 'task': 'x'})
        self.assertEqual(cleaned['status'], '')
        self.assertEqual(cleaned['day'], '')
        self.assertIsNone(cleaned['task'])

    def test_run_groups_by_day_position_skill_task_are_consistent(self):
        run_done, run_failed, run_canceled = self._setup_runs()
        qs = SkillRun.objects.filter(task_id=self.task.pk)
        attribution = attribute_calls([self.task.pk])
        breakdown = run_breakdown(qs, attribution)

        day_rows = {row.key: row for row in breakdown['day']}
        self.assertEqual(day_rows['2026-12-10'].runs, 1)
        self.assertEqual(day_rows['2026-12-10'].done, 1)
        self.assertEqual(day_rows['2026-12-10'].cost.cost_known, Decimal('1.0000'))
        self.assertEqual(day_rows['2026-12-11'].runs, 2)
        self.assertEqual(day_rows['2026-12-11'].failed, 1)
        self.assertEqual(day_rows['2026-12-11'].canceled, 1)
        self.assertEqual(day_rows['2026-12-11'].manual, 1)
        self.assertEqual(day_rows['2026-12-11'].cost.cost_known, Decimal('2.5000'))
        self.assertEqual([row.key for row in breakdown['day']], ['2026-12-11', '2026-12-10'])

        position_rows = breakdown['position']
        self.assertEqual(len(position_rows), 1)
        self.assertEqual(position_rows[0].runs, 3)
        self.assertEqual(position_rows[0].done, 1)
        self.assertEqual(position_rows[0].failed, 1)
        self.assertEqual(position_rows[0].canceled, 1)
        self.assertEqual(position_rows[0].manual, 1)
        self.assertEqual(position_rows[0].cost.cost_known, Decimal('3.5000'))

        skill_rows = breakdown['skill']
        self.assertEqual(len(skill_rows), 1)
        self.assertEqual(skill_rows[0].label, f'{self.skill.code} v{self.skill.version}')
        self.assertEqual(skill_rows[0].runs, 3)

        task_rows = breakdown['task']
        self.assertEqual(task_rows[0].key, str(self.task.pk))
        self.assertEqual(task_rows[0].runs, 3)
        # Сумма по любому измерению равна общей стоимости (нет двойного счёта).
        total = attribution.task_summary(self.task.pk).cost_known
        for rows in breakdown.values():
            self.assertEqual(sum((row.cost.cost_known for row in rows), Decimal('0')), total)

    def test_call_groups_by_provider_model_day(self):
        self._setup_runs()
        logs = list(LLMCallLog.objects.filter(correlation_id__in=['c-done', 'c-fail']))
        breakdown = call_breakdown(logs)
        providers = {row.key: row for row in breakdown['provider']}
        self.assertEqual(providers['fake'].calls, 1)
        self.assertEqual(providers['fake'].cost.cost_known, Decimal('1.0000'))
        self.assertEqual(providers['other'].calls, 1)
        self.assertEqual(providers['other'].cost.cost_known, Decimal('2.5000'))
        models = {row.key: row for row in breakdown['model']}
        self.assertIn('test-model-other', models)
        days = {row.key: row for row in breakdown['day']}
        self.assertEqual(days['2026-12-10'].calls, 1)
        self.assertEqual(days['2026-12-11'].calls, 1)
        self.assertEqual(call_groups([], 'provider'), [])

    def test_invalid_dimension_raises(self):
        with self.assertRaises(ValueError):
            run_groups(SkillRun.objects.none(), attribute_calls([]), 'nonsense')
        with self.assertRaises(ValueError):
            call_groups([], 'nonsense')


class PanelTests(ObservabilityBase):
    def _admin(self):
        return self.user('admin', name=f's44-admin-{uuid.uuid4().hex[:8]}')

    def _make_link(self, actor, **overrides):
        data = dict(
            actor=actor, company=self.company, human_user=actor,
            agent_position=self.position, project=self.project,
            human_role='проверяющий', priority=100,
        )
        data.update(overrides)
        return link_services.create_link(**data)

    def setUp(self):
        super().setUp()
        self.admin = self._admin()
        self.human = make_user(f's44-human-{uuid.uuid4().hex[:8]}', self.company, 'developer')

    def test_task_attributed_to_one_link_and_cost_not_doubled(self):
        run = self._run(correlation_id='corr-link', cost_spent='1.5000')
        log = self._log(correlation_id='corr-link', cost_est='1.5000')
        self._step(run, step_id='s2', llm_call=log)
        # Два подходящих звена: менее точное (проект) и более точное (раздел).
        broad = self._make_link(self.admin, human_user=self.human, priority=1)
        narrow = self._make_link(self.admin, human_user=self.human, section=self.section, priority=100)

        panels = build_panels(self.admin)
        by_id = {panel.link_id: panel for panel in panels['links']}
        self.assertEqual(by_id[narrow.pk].tasks_count, 1)
        self.assertEqual(by_id[narrow.pk].cost.cost_known, Decimal('1.5000'))
        self.assertEqual(by_id[broad.pk].tasks_count, 0)
        self.assertEqual(by_id[broad.pk].cost.cost_known, Decimal('0'))
        total = sum((p.cost.cost_known for p in panels['links']), Decimal('0'))
        self.assertEqual(total, Decimal('1.5000'))

    def test_link_by_position_only_gets_matching_tasks(self):
        other_position = db_helpers.make_position(code='TEST-POS-ALT', primary_model='m-alt')
        other_skill = db_helpers.make_approved_skill(
            code='TEST-SKILL-ALT', title='Альтернативный скилл (фикстура)',
            steps=[{'step_id': 's2', 'kind': 'llm', 'prompt_ref': 'TEST-SKILL-ALT/s2-v1'}],
        )
        db_helpers.make_active_grant(other_position, other_skill)
        run = self._run(correlation_id='corr-pos')
        self._log(correlation_id='corr-pos', cost_est='1.0000')
        matching = self._make_link(self.admin, human_user=self.human)
        foreign_position_link = self._make_link(
            self.admin, human_user=self.human, agent_position=other_position, priority=1,
        )
        panels = build_panels(self.admin)
        by_id = {p.link_id: p for p in panels['links']}
        self.assertEqual(by_id[matching.pk].tasks_count, 1)
        self.assertEqual(by_id[foreign_position_link.pk].tasks_count, 0)
        self.assertEqual(by_id[foreign_position_link.pk].cost.cost_known, Decimal('0'))

    def test_archived_link_receives_history_but_active_wins(self):
        run = self._run(correlation_id='corr-arch')
        self._log(correlation_id='corr-arch', cost_est='1.0000')
        archived = self._make_link(self.admin, human_user=self.human)
        link_services.archive_link(archived, actor=self.admin, reason='тест архива')
        panels = build_panels(self.admin)
        by_id = {p.link_id: p for p in panels['links']}
        self.assertEqual(by_id[archived.pk].status, 'archived')
        self.assertEqual(by_id[archived.pk].tasks_count, 1)
        self.assertEqual(by_id[archived.pk].cost.cost_known, Decimal('1.0000'))

        active = self._make_link(self.admin, human_user=self.human, priority=100)
        panels = build_panels(self.admin)
        by_id = {p.link_id: p for p in panels['links']}
        self.assertEqual(by_id[active.pk].tasks_count, 1)
        self.assertEqual(by_id[archived.pk].tasks_count, 0)

    def test_brigade_totals_sum_members_and_expose_participants(self):
        run = self._run(correlation_id='corr-brg', cost_spent='2.0000')
        log = self._log(correlation_id='corr-brg', cost_est='2.0000')
        self._step(run, step_id='s2', llm_call=log)
        link = self._make_link(self.admin, human_user=self.human, human_role='исполнитель')
        brigade = brigade_services.create_brigade(
            actor=self.admin, company=self.company, name='Бригада S-44',
            task='Сверка раздела', coordinator=self.admin, project=self.project,
            coordinator_role='координатор',
        )
        brigade_services.add_brigade_link(
            brigade, link, actor=self.admin, role_in_brigade='сборщик',
        )
        panels = build_panels(self.admin)
        self.assertEqual(len(panels['brigades']), 1)
        panel = panels['brigades'][0]
        self.assertEqual(panel.brigade_id, brigade.pk)
        self.assertEqual(panel.name, 'Бригада S-44')
        self.assertEqual(panel.coordinator, self.admin.username)
        self.assertEqual(panel.links_count, 1)
        self.assertEqual(panel.tasks_count, 1)
        self.assertEqual(panel.runs_count, 1)
        self.assertEqual(panel.cost.cost_known, Decimal('2.0000'))
        self.assertEqual(len(panel.members), 1)
        member = panel.members[0]
        self.assertEqual(member.human, self.human.username)
        self.assertEqual(member.agent_code, self.position.code)
        self.assertEqual(member.role_in_brigade, 'сборщик')
        self.assertEqual(member.cost.cost_known, Decimal('2.0000'))

    def test_same_link_in_two_brigades_does_not_change_task_cost(self):
        run = self._run(correlation_id='corr-two')
        self._log(correlation_id='corr-two', cost_est='1.0000')
        link = self._make_link(self.admin, human_user=self.human)
        first = brigade_services.create_brigade(
            actor=self.admin, company=self.company, name='Бригада A',
            task='Задача A', coordinator=self.admin,
        )
        second = brigade_services.create_brigade(
            actor=self.admin, company=self.company, name='Бригада B',
            task='Задача B', coordinator=self.admin,
        )
        brigade_services.add_brigade_link(first, link, actor=self.admin)
        brigade_services.add_brigade_link(second, link, actor=self.admin)
        panels = build_panels(self.admin)
        by_name = {p.name: p for p in panels['brigades']}
        self.assertEqual(by_name['Бригада A'].cost.cost_known, Decimal('1.0000'))
        self.assertEqual(by_name['Бригада B'].cost.cost_known, Decimal('1.0000'))
        # Стоимость задачи при этом одна — у звена.
        link_panel = {p.link_id: p for p in panels['links']}[link.pk]
        self.assertEqual(link_panel.cost.cost_known, Decimal('1.0000'))

    def test_foreign_user_sees_no_links_or_brigades_of_other_company(self):
        link = self._make_link(self.admin, human_user=self.human)
        brigade_services.create_brigade(
            actor=self.admin, company=self.company, name='Бригада чужая',
            task='Задача', coordinator=self.admin,
        )
        outsider = make_user(f's44-outsider-{uuid.uuid4().hex[:8]}', self.foreign_company(), 'admin')
        panels = build_panels(outsider)
        self.assertEqual(panels['links'], [])
        self.assertEqual(panels['brigades'], [])
        self.assertEqual(panels['links'], [p for p in panels['links'] if p.link_id == link.pk and False])


class DashboardDeterminismTests(ObservabilityBase):
    def test_build_dashboard_empty_scope_returns_zero_summary(self):
        empty_user = make_user(
            f's44-empty-{uuid.uuid4().hex[:8]}', self.foreign_company(), 'viewer',
        )
        context = build_dashboard(empty_user, {})
        self.assertEqual(context['overview']['runs']['runs'], 0)
        self.assertEqual(context['overview']['run_cost'], CostSummary())
        self.assertEqual(context['overview']['calls'], CostSummary())
        for rows in context['run_breakdown'].values():
            self.assertEqual(rows, [])
        for rows in context['call_breakdown'].values():
            self.assertEqual(rows, [])
        self.assertEqual(context['panels']['links'], [])
        self.assertEqual(context['panels']['brigades'], [])
        self.assertFalse(context['filters_active'])

    def test_build_dashboard_is_deterministic_and_read_only(self):
        run = self._run(correlation_id='corr-dash', cost_spent='1.0000')
        self._log(correlation_id='corr-dash', cost_est='1.0000')
        self._step(run, step_id='s2', llm_call=None)
        admin = self.user('admin', name=f's44-dash-{uuid.uuid4().hex[:8]}')

        before = {
            'runs': list(SkillRun.objects.order_by('pk').values()),
            'steps': list(SkillRunStep.objects.order_by('pk').values()),
            'logs': list(LLMCallLog.objects.order_by('pk').values()),
        }
        first = build_dashboard(admin, {})
        second = build_dashboard(admin, {})
        after = {
            'runs': list(SkillRun.objects.order_by('pk').values()),
            'steps': list(SkillRunStep.objects.order_by('pk').values()),
            'logs': list(LLMCallLog.objects.order_by('pk').values()),
        }
        self.assertEqual(first, second)
        self.assertEqual(before, after)
        self.assertEqual(first['overview']['runs']['runs'], 1)
        self.assertEqual(first['overview']['run_cost'].cost_known, Decimal('1.0000'))

    def test_dashboard_filters_provider_model_and_day(self):
        run_a = self._run(correlation_id='corr-fa', cost_spent='1.0000',
                          created_at=_aware(10, 9, 0))
        log_a = self._log(correlation_id='corr-fa', cost_est='1.0000',
                          provider='prov-a', model='model-a',
                          created_at=_aware(10, 9, 5))
        self._step(run_a, step_id='s2', llm_call=log_a, provider='prov-a', model='model-a')
        run_b = self._run(correlation_id='corr-fb', cost_spent='2.0000',
                          created_at=_aware(11, 9, 0))
        log_b = self._log(correlation_id='corr-fb', cost_est='2.0000',
                          provider='prov-b', model='model-b',
                          created_at=_aware(11, 9, 5))
        self._step(run_b, step_id='s2', llm_call=log_b, provider='prov-b', model='model-b')
        admin = self.user('admin', name=f's44-flt-{uuid.uuid4().hex[:8]}')

        context = build_dashboard(admin, {'provider': 'prov-b'})
        self.assertEqual(context['overview']['runs']['runs'], 1)
        self.assertEqual(context['overview']['run_cost'].cost_known, Decimal('2.0000'))
        self.assertEqual(context['overview']['calls'].calls, 1)
        self.assertEqual(context['overview']['calls'].cost_known, Decimal('2.0000'))
        self.assertTrue(context['filters_active'])

        context_day = build_dashboard(admin, {'day': '2026-12-10'})
        self.assertEqual(context_day['overview']['runs']['runs'], 1)
        self.assertEqual(context_day['overview']['run_cost'].cost_known, Decimal('1.0000'))
        self.assertEqual(context_day['overview']['calls'].calls, 1)

        context_all = build_dashboard(admin, {})
        self.assertEqual(context_all['overview']['runs']['runs'], 2)
        self.assertEqual(context_all['overview']['run_cost'].cost_known, Decimal('3.0000'))
        self.assertEqual(context_all['overview']['calls'].calls, 2)
