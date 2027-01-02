"""Тесты адаптеров конвейера: ВОР и отчёт по пакету (шаги 6.1, 6.3).

Сетевой клиент Вор-билдера замокан patch'ем
``vor_builder.adapters.client.call_vor_generations``; файл версии СО —
подменой ``conveyor_adapters._load_spec_bytes`` (реального файла в тестах нет).
"""

from __future__ import annotations

from unittest.mock import patch

from django.core.exceptions import ValidationError

from agent_builder.models import (
    AgentRun,
    AgentTask,
    AgentTaskBatch,
    AgentTaskEvent,
)
from agent_builder.services import conveyor, conveyor_adapters
from agent_builder.tests.test_conveyor_services import ConveyorServiceTestBase
from storage.domain.models import ProjectMembership, Section
from vor_builder.errors import VorBuilderError, VorBuilderTimeoutError

VOR_OK = {
    'spec_id': 11,
    'vor_id': 42,
    'metrics': {'rows': 12},
    'validation_errors': [],
    'output_reference': 'ВОР-42.xlsx',
    'status': 'done',
}
VOR_WITH_ERRORS = {
    **VOR_OK,
    'validation_errors': ['ВСЕГО: сумма не сходится'],
}


class _AdapterBase(ConveyorServiceTestBase):
    def setUp(self):
        super().setUp()
        self.increment = self._increment(versions=[self.version_ar])
        # Получатель уведомлений об эскалации — ГИП проекта.
        ProjectMembership.objects.update_or_create(
            project=self.project, user=self.gip,
            defaults={'role_in_project': 'gip'},
        )
        self.load_patch = patch.object(
            conveyor_adapters, '_load_spec_bytes',
            return_value=(b'xlsx-bytes', 'spec.xlsx', ''),
        )
        self.load = self.load_patch.start()
        self.addCleanup(self.load_patch.stop)

    def _vor_batch(self, *, mode='manual', discipline='ВК', **overrides):
        kwargs = self._create_kwargs(
            kind='vor_generation', mode=mode, discipline=discipline,
            graph=None,
        )
        kwargs.update(overrides)
        return conveyor.create_batch(**kwargs)

    def _report_batch(self, *, mode='manual', **overrides):
        kwargs = self._create_kwargs(
            kind='report', mode=mode, graph=None, anchor_type='section',
            anchor_id=self.section_ar.pk,
        )
        kwargs.update(overrides)
        return conveyor.create_batch(**kwargs)

    def _running_task(self, batch):
        conveyor.start_batch(batch, self.gip)
        batch.refresh_from_db()
        task = batch.tasks.order_by('pk').first()
        conveyor.start_task(task, self.gip)
        task.refresh_from_db()
        return batch, task


class CreateBatchByKindTests(_AdapterBase):
    """Генерация задач по виду: vor_generation и report."""

    def test_vor_without_discipline_raises_discipline_required(self):
        for discipline in ('', '   ', None):
            with self.subTest(discipline=discipline):
                with self.assertRaises(ValidationError) as ctx:
                    self._vor_batch(discipline=discipline)
                self.assertEqual(ctx.exception.code, 'discipline_required')
        self.assertEqual(AgentTaskBatch.objects.count(), 0)

    def test_vor_with_discipline_builds_tasks_by_composition(self):
        increment = self._increment(
            versions=[self.version_ar, self.version_kr], number=2,
        )
        batch = self._vor_batch(
            anchor_type='increment', anchor_id=increment.pk, discipline='ОВ1',
        )
        self.assertEqual(batch.tasks.count(), 2)
        self.assertEqual(batch.status, 'draft')
        versions = {
            self.version_ar.pk: self.doc_ar.pk,
            self.version_kr.pk: self.doc_kr.pk,
        }
        for task in batch.tasks.order_by('pk'):
            self.assertEqual(task.kind, 'vor_generation')
            self.assertIsNone(task.graph_id)
            ref = task.input_ref
            version_id = ref['document_version_id']
            self.assertEqual(ref['discipline'], 'ОВ1')
            self.assertEqual(ref['document_id'], versions[version_id])

    def test_vor_does_not_require_graph(self):
        batch = self._vor_batch(graph=None)
        self.assertEqual(batch.tasks.count(), 1)
        self.assertIsNone(batch.tasks.first().graph_id)

    def test_report_creates_exactly_one_task_regardless_of_composition(self):
        batch = self._report_batch()
        self.assertEqual(batch.tasks.count(), 1)
        task = batch.tasks.first()
        self.assertEqual(task.kind, 'report')
        self.assertEqual(task.title, 'Отчёт по пакету')
        self.assertEqual(task.input_ref, {})
        self.assertIsNone(task.graph_id)

    def test_report_with_empty_anchor_composition_still_creates_task(self):
        empty_section = Section.objects.create(
            project=self.project, code='ОВ', name='Отопление', order=3,
        )
        batch = self._report_batch(
            anchor_type='section', anchor_id=empty_section.pk,
        )
        self.assertEqual(batch.tasks.count(), 1)

    def test_auto_allowed_for_report(self):
        batch = self._report_batch(mode='auto')
        self.assertEqual(batch.mode, 'auto')
        self.assertEqual(batch.tasks.count(), 1)

    def test_auto_with_vor_generation_rejected(self):
        with self.assertRaises(ValidationError) as ctx:
            self._vor_batch(mode='auto')
        self.assertEqual(ctx.exception.code, 'batch_auto_kind_not_allowed')
        self.assertEqual(AgentTaskBatch.objects.count(), 0)

    def test_preview_report_always_one(self):
        self.assertEqual(
            conveyor.preview_task_count(
                self.project, 'increment', self.increment.pk, kind='report',
            ),
            1,
        )
        self.assertEqual(
            conveyor.preview_task_count(
                self.project, 'increment', self.increment.pk,
                kind='vor_generation',
            ),
            1,
        )


class RunVorTaskTests(_AdapterBase):
    """``run_vor_task``: успех, validation_errors, retry/failed, идемпотентность."""

    def _start_vor(self, *, max_retries=2):
        batch = self._vor_batch(max_retries=max_retries)
        return self._running_task(batch)

    def test_success_201_empty_errors_marks_succeeded_and_stores_result(self):
        batch, task = self._start_vor()
        with patch(
            'vor_builder.adapters.client.call_vor_generations',
            return_value=VOR_OK,
        ) as client:
            result = conveyor_adapters.run_vor_task(task.pk)
        client.assert_called_once_with(
            discipline='ВК', spec_bytes=b'xlsx-bytes',
            spec_filename='spec.xlsx', generator_type='template',
        )
        task.refresh_from_db()
        batch.refresh_from_db()
        self.assertEqual(result.pk, task.pk)
        self.assertEqual(task.status, 'succeeded')
        self.assertEqual(task.error_code, '')
        self.assertEqual(task.result_ref, {
            key: VOR_OK[key] for key in (
                'spec_id', 'vor_id', 'metrics', 'validation_errors',
                'output_reference', 'status',
            )
        })
        event = AgentTaskEvent.objects.get(
            batch=batch, task=task, kind='completed',
        )
        self.assertIsNone(event.actor)
        self.assertEqual(event.actor_label, 'dispatcher')
        self.assertEqual(batch.status, 'completed')
        self.assertEqual(AgentRun.objects.count(), 0)

    def test_validation_errors_escalate_and_notify_gip(self):
        from issues.models import Notification

        batch, task = self._start_vor()
        with patch(
            'vor_builder.adapters.client.call_vor_generations',
            return_value=VOR_WITH_ERRORS,
        ):
            conveyor_adapters.run_vor_task(task.pk)
        task.refresh_from_db()
        batch.refresh_from_db()
        self.assertEqual(task.status, 'awaiting_human')
        self.assertEqual(task.error_code, '')
        self.assertEqual(task.result_ref['validation_errors'], VOR_WITH_ERRORS['validation_errors'])
        event = AgentTaskEvent.objects.get(
            batch=batch, task=task, kind='escalated',
        )
        self.assertEqual(event.meta, {'reason': 'validation_errors'})
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.gip, project=self.project,
            ).exists(),
        )
        self.assertEqual(batch.status, 'running')

    def test_timeout_retries_then_fails_when_attempts_exhausted(self):
        # can_retry(unavailable, attempts, max_retries): attempts < max_retries.
        # max_retries=2 → после попытки 1 (attempts=1) retry; после попытки 2
        # (attempts=2) предел исчерпан → failed.
        batch, task = self._start_vor(max_retries=2)
        self.assertEqual(task.attempts, 1)
        with patch(
            'vor_builder.adapters.client.call_vor_generations',
            side_effect=VorBuilderTimeoutError('таймаут'),
        ):
            conveyor_adapters.run_vor_task(task.pk)
        task.refresh_from_db()
        self.assertEqual(task.status, 'pending')
        self.assertEqual(task.error_code, 'unavailable')
        retry_event = AgentTaskEvent.objects.get(
            batch=batch, task=task, kind='retry',
        )
        self.assertEqual(
            retry_event.meta, {'error_code': 'unavailable', 'attempt': 1},
        )
        # Вторая попытка: attempts=2, лимит max_retries=2 исчерпан → failed.
        conveyor.start_task(task, self.gip)
        task.refresh_from_db()
        self.assertEqual(task.attempts, 2)
        with patch(
            'vor_builder.adapters.client.call_vor_generations',
            side_effect=VorBuilderError('HTTP 503'),
        ):
            conveyor_adapters.run_vor_task(task.pk)
        task.refresh_from_db()
        batch.refresh_from_db()
        self.assertEqual(task.status, 'failed')
        self.assertEqual(task.error_code, 'unavailable')
        failed_event = AgentTaskEvent.objects.get(
            batch=batch, task=task, kind='failed',
        )
        self.assertEqual(failed_event.actor_label, 'dispatcher')
        self.assertEqual(batch.status, 'completed')

    def test_non_running_task_is_noop(self):
        batch, task = self._start_vor()
        with patch(
            'vor_builder.adapters.client.call_vor_generations',
            return_value=VOR_OK,
        ):
            conveyor_adapters.run_vor_task(task.pk)
        events_before = AgentTaskEvent.objects.filter(batch=batch).count()
        with patch(
            'vor_builder.adapters.client.call_vor_generations',
        ) as client:
            result = conveyor_adapters.run_vor_task(task.pk)
        self.assertEqual(result.pk, task.pk)
        client.assert_not_called()
        self.assertEqual(
            AgentTaskEvent.objects.filter(batch=batch).count(), events_before,
        )

    def test_missing_version_file_fails_invalid_input(self):
        batch, task = self._start_vor()
        self.load_patch.stop()
        try:
            conveyor_adapters.run_vor_task(task.pk)
        finally:
            self.load_patch.start()
        task.refresh_from_db()
        self.assertEqual(task.status, 'failed')
        self.assertEqual(task.error_code, 'invalid_input')


class RunReportTaskTests(_AdapterBase):
    """Синхронное исполнение задачи ``report``."""

    def test_report_task_succeeds_and_batch_completes(self):
        batch = self._report_batch()
        conveyor.start_batch(batch, self.gip)
        batch.refresh_from_db()
        task = batch.tasks.first()
        conveyor.start_task(task, self.gip)
        task.refresh_from_db()
        batch.refresh_from_db()
        self.assertEqual(task.status, 'succeeded')
        self.assertEqual(task.error_code, '')
        self.assertIn('report_generated_at', task.result_ref)
        self.assertEqual(batch.status, 'completed')
        self.assertIsNotNone(batch.report)
        self.assertEqual(batch.report['status_counts']['succeeded'], 1)
        event = AgentTaskEvent.objects.filter(
            batch=batch, task=task, kind='completed',
        ).latest('pk')
        self.assertIsNone(event.actor)
        self.assertEqual(event.actor_label, 'dispatcher')
        built = AgentTaskEvent.objects.filter(batch=batch, kind='completed', task__isnull=True)
        self.assertEqual(built.count(), 1)

    def test_report_failure_sets_report_failed(self):
        batch = self._report_batch()
        conveyor.start_batch(batch, self.gip)
        batch.refresh_from_db()
        task = batch.tasks.first()
        with patch.object(
            conveyor_adapters, 'store_batch_report',
            side_effect=RuntimeError('boom'),
        ):
            conveyor.start_task(task, self.gip)
        task.refresh_from_db()
        self.assertEqual(task.status, 'failed')
        self.assertEqual(task.error_code, 'report_failed')
        self.assertTrue(
            AgentTaskEvent.objects.filter(
                batch=batch, task=task, kind='failed',
            ).exists(),
        )


class DispatchAndManualRoutingTests(_AdapterBase):
    """Роутинг по видам в ``dispatch_batch`` и ``start_task``."""

    def test_semi_vor_dispatches_and_enqueues_celery_task(self):
        batch = self._vor_batch(mode='semi')
        conveyor.start_batch(batch, self.gip)
        batch.refresh_from_db()
        task = batch.tasks.first()
        with patch('agent_builder.tasks.conveyor_run_vor_task.delay') as delay:
            with self.captureOnCommitCallbacks(execute=True):
                started = conveyor.dispatch_batch(batch)
        self.assertEqual(started, 1)
        task.refresh_from_db()
        self.assertEqual(task.status, 'running')
        self.assertEqual(task.attempts, 1)
        delay.assert_called_once_with(task.pk)
        self.assertTrue(
            AgentTaskEvent.objects.filter(
                batch=batch, task=task, kind='dispatched',
            ).exists(),
        )
        # Вор-билдер не вызывался в тике — только постановка в Celery.
        self.load.assert_not_called()

    def test_semi_report_completes_synchronously_without_celery(self):
        batch = self._report_batch(mode='semi')
        conveyor.start_batch(batch, self.gip)
        batch.refresh_from_db()
        task = batch.tasks.first()
        with patch('agent_builder.tasks.conveyor_run_vor_task.delay') as delay:
            with self.captureOnCommitCallbacks(execute=True):
                started = conveyor.dispatch_batch(batch)
        self.assertEqual(started, 1)
        task.refresh_from_db()
        batch.refresh_from_db()
        self.assertEqual(task.status, 'succeeded')
        self.assertEqual(batch.status, 'completed')
        self.assertIsNotNone(batch.report)
        delay.assert_not_called()
        completed_batch_events = AgentTaskEvent.objects.filter(
            batch=batch, task=None, kind='completed',
        )
        self.assertEqual(completed_batch_events.count(), 1)

    def test_semi_vor_without_discipline_skipped_adapter_missing(self):
        batch = self._vor_batch(mode='semi')
        task = batch.tasks.first()
        task.input_ref = {'document_version_id': self.version_ar.pk}
        task.save()
        conveyor.start_batch(batch, self.gip)
        batch.refresh_from_db()
        with patch('agent_builder.tasks.conveyor_run_vor_task.delay') as delay:
            started = conveyor.dispatch_batch(batch)
        self.assertEqual(started, 0)
        task.refresh_from_db()
        self.assertEqual(task.status, 'skipped')
        self.assertEqual(task.error_code, 'adapter_missing')
        delay.assert_not_called()

    def test_manual_vor_start_routes_to_celery_task(self):
        batch = self._vor_batch(mode='manual')
        conveyor.start_batch(batch, self.gip)
        batch.refresh_from_db()
        task = batch.tasks.first()
        with patch('agent_builder.tasks.conveyor_run_vor_task.delay') as delay:
            with self.captureOnCommitCallbacks(execute=True):
                conveyor.start_task(task, self.gip)
        task.refresh_from_db()
        self.assertEqual(task.status, 'running')
        self.assertEqual(task.attempts, 1)
        delay.assert_called_once_with(task.pk)
        started_event = AgentTaskEvent.objects.get(
            batch=batch, task=task, kind='started',
        )
        self.assertEqual(started_event.actor_id, self.gip.pk)

    def test_manual_report_start_executes_immediately(self):
        batch = self._report_batch(mode='manual')
        conveyor.start_batch(batch, self.gip)
        batch.refresh_from_db()
        task = batch.tasks.first()
        with patch('agent_builder.tasks.conveyor_run_vor_task.delay') as delay:
            conveyor.start_task(task, self.gip)
        task.refresh_from_db()
        batch.refresh_from_db()
        self.assertEqual(task.status, 'succeeded')
        self.assertEqual(batch.status, 'completed')
        self.assertIsNotNone(batch.report)
        delay.assert_not_called()

    def test_manual_start_ai_check_raises_adapter_missing(self):
        batch = self._vor_batch(mode='manual')
        conveyor.start_batch(batch, self.gip)
        batch.refresh_from_db()
        task = batch.tasks.first()
        task.kind = 'ai_check'
        task.save()
        with self.assertRaises(ValidationError) as ctx:
            conveyor.start_task(task, self.gip)
        self.assertEqual(ctx.exception.code, 'adapter_missing')
