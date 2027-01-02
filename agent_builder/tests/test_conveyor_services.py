"""Тесты сервисов конвейера ИИ-задач (шаг 2.1, change agent-task-conveyor).

Проверяют: ``create_batch`` (якоря комплект/раздел/цикл, ошибки
``anchor_empty``/``anchor_invalid``/``batch_auto_kind_not_allowed``/
``limits_invalid``/``adapter_missing``/``graph_invalid``, событие ``created``
с ``task_count``), ``preview_task_count`` (совпадает с числом задач),
``start_batch`` (``draft → running`` и повтор), ``start_task`` (запуск
через ``create_run`` с input ``document_version_id``, ошибки
``task_not_pending``/``batch_not_running``), ``sync_batch_tasks``
(``succeeded``, ``paused_human``, ``guardrail_blocked``, завершение пакета,
идемпотентность).

Запуск ``execute_run.delay`` и ``_enqueue_execute`` замоканы — Celery-задачи
не исполняются, сеть и LLM не используются.
"""

from datetime import date
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import transaction
from django.test import TestCase

from agent_builder.domain.conveyor import dispatch as conveyor_dispatch
from agent_builder.domain.conveyor import plan
from agent_builder.models import (
    AgentGraph,
    AgentGraphVersion,
    AgentRun,
    AgentTask,
    AgentTaskBatch,
    AgentTaskEvent,
)
from agent_builder.services import conveyor
from agent_builder.tests.graph_helpers import linear_graph
from storage.domain.models import (
    Company,
    Document,
    DocumentVersion,
    Project,
    Section,
    UserProfile,
)
from waves.domain.models import Increment, IncrementItem, Wave


class ConveyorServiceTestBase(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Компания конвейера')
        self.other_company = Company.objects.create(name='Чужая компания')
        self.gip = self._user('gip_c', self.company, 'gip')
        self.other_admin = self._user('admin_o', self.other_company, 'admin')
        self.project = Project.objects.create(
            company=self.company, code='CONV-1', name='Проект конвейера',
            status='active', created_by=self.gip,
        )
        self.section_ar = Section.objects.create(
            project=self.project, code='АР', name='Архитектурные решения',
            order=1,
        )
        self.section_kr = Section.objects.create(
            project=self.project, code='КР', name='Конструкции', order=2,
        )
        self.doc_ar = self._document(self.section_ar, 'АР-01')
        self.doc_ar2 = self._document(self.section_ar, 'АР-02')
        self.doc_kr = self._document(self.section_kr, 'КР-01')
        self.version_ar = self._version(self.doc_ar, 1)
        self.version_ar2 = self._version(self.doc_ar2, 1)
        self.version_kr = self._version(self.doc_kr, 1)
        self.wave = Wave.objects.create(
            project=self.project, number=1, goal='Цикл для конвейера',
            start_date=date(2027, 1, 1), end_date=date(2027, 1, 10),
            created_by=self.gip,
        )
        self.graph = self._graph(self.company, 'Граф проверок')
        self.delay_patch = patch('agent_builder.tasks.execute_run.delay')
        self.delay = self.delay_patch.start()
        self.addCleanup(self.delay_patch.stop)
        enqueue_patch = patch(
            'agent_builder.services.runs._enqueue_execute',
        )
        self.enqueue = enqueue_patch.start()
        self.addCleanup(enqueue_patch.stop)

    def _user(self, username, company, role):
        user = User.objects.create_user(username=username, password='x')
        profile = UserProfile.objects.get(user=user)
        profile.company = company
        profile.role = role
        profile.save(update_fields=['company', 'role'])
        return user

    def _document(self, section, code):
        return Document.objects.create(
            project=self.project, section=section, code=code,
            name=f'Документ {code}', doc_type='drawing', status='draft',
            created_by=self.gip,
        )

    def _version(self, document, number):
        version = DocumentVersion.objects.create(
            document=document, version_number=number,
            file=f'documents/test-{document.code}-v{number}.pdf',
            file_size=1024, uploaded_by=self.gip, reason_text='Тест',
        )
        # Текущая версия документа — как после upload_document (для якоря
        # «раздел» состав берётся по текущим версиям).
        Document.objects.filter(pk=document.pk).update(current_version=version)
        return version

    def _increment(self, versions=None, name='Комплект 1', number=None):
        number = number or (Increment.objects.filter(project=self.project).count() + 1)
        increment = Increment.objects.create(
            project=self.project, wave=self.wave, number=number,
            name=name, created_by=self.gip,
        )
        for version in (versions or [self.version_ar, self.version_kr]):
            IncrementItem.objects.create(
                increment=increment, document_version=version,
            )
        return increment

    def _graph(self, company, name, graph_json=None, version=1):
        graph = AgentGraph.objects.create(
            company=company, name=name, mode='workflow', created_by=self.gip,
        )
        AgentGraphVersion.objects.create(
            graph=graph, version=version,
            graph_json=graph_json if graph_json is not None else linear_graph(),
            created_by=self.gip,
        )
        return graph

    def _increment(self, versions=None, name='Комплект 1', number=None):
        number = number or (Increment.objects.filter(project=self.project).count() + 1)
        increment = Increment.objects.create(
            project=self.project, wave=self.wave, number=number,
            name=name, created_by=self.gip,
        )
        for version in (versions or [self.version_ar, self.version_kr]):
            IncrementItem.objects.create(
                increment=increment, document_version=version,
            )
        return increment

    def _create_kwargs(self, **overrides):
        increment = getattr(self, 'increment', None)
        kwargs = {
            'project': self.project,
            'anchor_type': 'increment',
            'anchor_id': increment.pk if increment is not None else None,
            'name': 'Пакет проверок комплекта',
            'mode': 'manual',
            'kind': 'graph_run',
            'graph': self.graph,
            'max_parallel': 5,
            'max_retries': 2,
            'task_timeout_s': 900,
            'created_by': self.gip,
        }
        kwargs.update(overrides)
        return kwargs

    def _batch(self, **overrides):
        return conveyor.create_batch(**self._create_kwargs(**overrides))

    def _running_batch(self, **overrides):
        batch = self._batch(**overrides)
        conveyor.start_batch(batch, self.gip)
        batch.refresh_from_db()
        return batch

    def _set_run_status(self, task, status, error_code=''):
        run = task.agent_run
        run.status = status
        run.error_code = error_code
        run.save(update_fields=['status', 'error_code'])
        return run


class CreateBatchTests(ConveyorServiceTestBase):
    def setUp(self):
        super().setUp()
        self.increment = self._increment()

    def test_create_by_increment_generates_tasks_per_item(self):
        batch = self._batch()
        self.assertEqual(batch.status, 'draft')
        self.assertEqual(batch.mode, 'manual')
        self.assertEqual(batch.company, self.company)
        self.assertEqual(batch.increment, self.increment)
        self.assertIsNone(batch.wave)
        self.assertIsNone(batch.section)
        tasks = list(batch.tasks.order_by('pk'))
        self.assertEqual(len(tasks), 2)
        expected_versions = [self.version_ar.pk, self.version_kr.pk]
        self.assertEqual(
            [t.input_ref['document_version_id'] for t in tasks],
            expected_versions,
        )
        self.assertEqual(
            sorted(t.input_ref['document_id'] for t in tasks),
            sorted([self.doc_ar.pk, self.doc_kr.pk]),
        )
        for task in tasks:
            self.assertEqual(set(task.input_ref), {
                'document_version_id', 'document_id',
            })
            self.assertEqual(task.status, 'pending')
            self.assertEqual(task.kind, 'graph_run')
            self.assertEqual(task.graph, self.graph)
            self.assertTrue(task.title.startswith('Проверка: '))
        event = AgentTaskEvent.objects.get(batch=batch)
        self.assertEqual(event.kind, 'created')
        self.assertIsNone(event.task)
        self.assertEqual(event.actor, self.gip)
        self.assertEqual(event.meta, {
            'anchor_type': 'increment',
            'anchor_id': self.increment.pk,
            'kind': 'graph_run',
            'task_count': 2,
        })

    def test_create_by_section_uses_current_versions(self):
        batch = self._batch(anchor_type='section', anchor_id=self.section_ar.pk)
        tasks = list(batch.tasks.order_by('pk'))
        self.assertEqual(batch.section, self.section_ar)
        self.assertEqual(len(tasks), 2)
        self.assertEqual(
            sorted(t.input_ref['document_version_id'] for t in tasks),
            sorted([self.version_ar.pk, self.version_ar2.pk]),
        )

    def test_create_by_wave_collects_all_increments_of_wave(self):
        inc2 = self._increment(
            versions=[self.version_ar2], name='Комплект 2', number=2,
        )
        self.assertEqual(inc2.wave_id, self.increment.wave_id)
        batch = self._batch(anchor_type='wave', anchor_id=self.increment.wave_id)
        self.assertEqual(batch.wave, self.increment.wave)
        self.assertEqual(batch.tasks.count(), 3)

    def test_empty_anchor_raises_anchor_empty(self):
        empty_section = Section.objects.create(
            project=self.project, code='ЭОМ', name='Электрика', order=3,
        )
        with self.assertRaises(ValidationError) as ctx:
            self._batch(anchor_type='section', anchor_id=empty_section.pk)
        self.assertEqual(ctx.exception.code, 'anchor_empty')
        self.assertEqual(AgentTaskBatch.objects.count(), 0)

    def test_foreign_and_missing_anchor_invalid(self):
        other_project = Project.objects.create(
            company=self.other_company, code='OTHER-1', name='Чужой проект',
            status='active', created_by=self.other_admin,
        )
        other_section = Section.objects.create(
            project=other_project, code='АР', name='Чужой раздел', order=1,
        )
        for anchor_type, anchor_id in (
            ('section', other_section.pk),
            ('section', 999999),
            ('increment', 999999),
            ('wave', 999999),
            ('unknown', 1),
            ('section', 'abc'),
        ):
            with self.subTest(anchor_type=anchor_type, anchor_id=anchor_id):
                with self.assertRaises(ValidationError) as ctx:
                    self._batch(anchor_type=anchor_type, anchor_id=anchor_id)
                self.assertEqual(ctx.exception.code, 'anchor_invalid')
        self.assertEqual(AgentTaskBatch.objects.count(), 0)

    def test_auto_with_graph_run_rejected(self):
        with self.assertRaises(ValidationError) as ctx:
            self._batch(mode='auto')
        self.assertEqual(ctx.exception.code, 'batch_auto_kind_not_allowed')
        self.assertEqual(AgentTaskBatch.objects.count(), 0)

    def test_manual_mode_validated_too(self):
        with self.assertRaises(ValidationError) as ctx:
            self._batch(mode='turbo')
        self.assertEqual(ctx.exception.code, 'batch_mode_invalid')

    def test_limits_invalid(self):
        for field, value in (
            ('max_parallel', 0), ('max_parallel', 21),
            ('max_retries', 6), ('task_timeout_s', 10),
        ):
            with self.subTest(field=field, value=value):
                with self.assertRaises(ValidationError) as ctx:
                    self._batch(**{field: value})
                self.assertEqual(ctx.exception.code, 'limits_invalid')
        self.assertEqual(AgentTaskBatch.objects.count(), 0)

    def test_kind_report_raises_adapter_missing(self):
        # Шаг 6: вид report поддержан адаптером; неподдерживаемый вид
        # (ai_check отменён задачей 0 Шага 6) остаётся fail-closed.
        with self.assertRaises(ValidationError) as ctx:
            self._batch(kind='ai_check', mode='manual')
        self.assertEqual(ctx.exception.code, 'adapter_missing')
        self.assertEqual(AgentTaskBatch.objects.count(), 0)

    def test_foreign_graph_raises_graph_invalid(self):
        foreign_graph = self._graph(self.other_company, 'Чужой граф')
        for graph in (foreign_graph, None):
            with self.subTest(graph=graph):
                with self.assertRaises(ValidationError) as ctx:
                    self._batch(graph=graph)
                self.assertEqual(ctx.exception.code, 'graph_invalid')
        self.assertEqual(AgentTaskBatch.objects.count(), 0)


class PreviewTaskCountTests(ConveyorServiceTestBase):
    def setUp(self):
        super().setUp()
        self.increment = self._increment()

    def test_preview_matches_create_batch_count(self):
        for anchor_type, anchor_id in (
            ('increment', self.increment.pk),
            ('section', self.section_ar.pk),
            ('wave', self.increment.wave_id),
        ):
            with self.subTest(anchor_type=anchor_type):
                count = conveyor.preview_task_count(
                    self.project, anchor_type, anchor_id,
                )
                batch = self._batch(anchor_type=anchor_type, anchor_id=anchor_id)
                self.assertEqual(count, batch.tasks.count())
                batch.delete()

    def test_preview_does_not_write(self):
        conveyor.preview_task_count(self.project, 'increment', self.increment.pk)
        self.assertEqual(AgentTaskBatch.objects.count(), 0)
        self.assertEqual(AgentTaskEvent.objects.count(), 0)

    def test_preview_invalid_anchor(self):
        with self.assertRaises(ValidationError) as ctx:
            conveyor.preview_task_count(self.project, 'section', 999999)
        self.assertEqual(ctx.exception.code, 'anchor_invalid')


class StartBatchTests(ConveyorServiceTestBase):
    def setUp(self):
        super().setUp()
        self.increment = self._increment()

    def test_start_batch_draft_to_running_and_event(self):
        batch = self._batch()
        result = conveyor.start_batch(batch, self.gip)
        self.assertEqual(result.status, 'running')
        batch.refresh_from_db()
        self.assertEqual(batch.status, 'running')
        event = AgentTaskEvent.objects.get(batch=batch, kind='started')
        self.assertIsNone(event.task)
        self.assertEqual(event.actor, self.gip)

    def test_start_batch_twice_raises_invalid_transition(self):
        batch = self._running_batch()
        with self.assertRaises(ValidationError) as ctx:
            conveyor.start_batch(batch, self.gip)
        self.assertEqual(ctx.exception.code, 'invalid_transition')
        self.assertEqual(
            AgentTaskEvent.objects.filter(batch=batch, kind='started').count(),
            1,
        )


class StartTaskTests(ConveyorServiceTestBase):
    def setUp(self):
        super().setUp()
        self.increment = self._increment()

    def test_start_task_creates_run_and_updates_task(self):
        batch = self._running_batch()
        task = batch.tasks.order_by('pk').first()
        conveyor.start_task(task, self.gip)
        task.refresh_from_db()
        self.assertEqual(task.status, 'running')
        self.assertEqual(task.attempts, 1)
        self.assertIsNotNone(task.agent_run_id)
        run = task.agent_run
        self.assertEqual(run.status, 'queued')
        self.assertEqual(run.company, self.company)
        self.assertEqual(run.project, self.project)
        self.assertEqual(
            run.input, {'document_version_id': task.input_ref['document_version_id']},
        )
        self.assertEqual(run.graph_version.graph_id, self.graph.pk)
        event = AgentTaskEvent.objects.get(
            batch=batch, task=task, kind='started',
        )
        self.assertEqual(event.run_id, run.pk)
        self.assertEqual(event.actor, self.gip)

    def test_start_task_not_pending_raises(self):
        batch = self._running_batch()
        task = batch.tasks.order_by('pk').first()
        conveyor.start_task(task, self.gip)
        with self.assertRaises(ValidationError) as ctx:
            conveyor.start_task(task, self.gip)
        self.assertEqual(ctx.exception.code, 'task_not_pending')

    def test_start_task_batch_in_draft_raises(self):
        batch = self._batch()
        task = batch.tasks.order_by('pk').first()
        with self.assertRaises(ValidationError) as ctx:
            conveyor.start_task(task, self.gip)
        self.assertEqual(ctx.exception.code, 'batch_not_running')
        self.assertEqual(AgentRun.objects.count(), 0)

    def test_start_task_uses_latest_graph_version(self):
        AgentGraphVersion.objects.create(
            graph=self.graph, version=2, graph_json=linear_graph(),
            created_by=self.gip,
        )
        batch = self._running_batch()
        task = batch.tasks.order_by('pk').first()
        conveyor.start_task(task, self.gip)
        task.refresh_from_db()
        self.assertEqual(task.agent_run.graph_version.version, 2)

    def test_input_ref_only_ids(self):
        batch = self._running_batch()
        task = batch.tasks.order_by('pk').first()
        self.assertEqual(set(task.input_ref), {'document_version_id', 'document_id'})
        for value in task.input_ref.values():
            self.assertIsInstance(value, int)

    def test_start_task_race_second_call_gets_task_not_pending(self):
        """TOCTOU: второй вызов со старым инстансом задачи перечитывает строку под блокировкой."""
        batch = self._running_batch()
        task = batch.tasks.order_by('pk').first()
        stale_instance = task
        conveyor.start_task(stale_instance, self.gip)
        with self.assertRaises(ValidationError) as ctx:
            conveyor.start_task(stale_instance, self.gip)
        self.assertEqual(ctx.exception.code, 'task_not_pending')
        task.refresh_from_db()
        self.assertIsNotNone(task.agent_run_id)
        self.assertEqual(AgentRun.objects.filter(pk=task.agent_run_id).count(), 1)

    def test_start_task_dispatcher_event_has_no_actor(self):
        batch = self._running_batch()
        task = batch.tasks.order_by('pk').first()
        conveyor.start_task(task, actor_label='dispatcher')
        task.refresh_from_db()
        self.assertEqual(task.status, 'running')
        event = AgentTaskEvent.objects.get(batch=batch, task=task, kind='started')
        self.assertIsNone(event.actor)
        self.assertEqual(event.actor_label, 'dispatcher')

    def test_start_task_idempotency_key_prevents_double_attempt(self):
        batch = self._running_batch()
        task = batch.tasks.order_by('pk').first()
        conveyor.start_task(task, self.gip)
        task.refresh_from_db()
        self.assertEqual(
            task.agent_run.idempotency_key, f'conveyor:task:{task.pk}:1',
        )

    def test_start_batch_semi_schedules_dispatch_tick_on_commit(self):
        batch = self._batch(mode='semi')
        with patch('agent_builder.tasks.conveyor_dispatch_tick.delay') as tick:
            with self.captureOnCommitCallbacks(execute=True):
                conveyor.start_batch(batch, self.gip)
        tick.assert_called_once_with()

    def test_start_batch_manual_does_not_schedule_tick(self):
        batch = self._batch(mode='manual')
        with patch('agent_builder.tasks.conveyor_dispatch_tick.delay') as tick:
            with self.captureOnCommitCallbacks(execute=True):
                conveyor.start_batch(batch, self.gip)
        tick.assert_not_called()


class SyncBatchTasksTests(ConveyorServiceTestBase):
    def setUp(self):
        super().setUp()
        self.increment = self._increment()
        self.batch = self._running_batch()
        task_qs = self.batch.tasks.order_by('pk')
        self.first = task_qs[0]
        self.second = task_qs[1]
        conveyor.start_task(self.first, self.gip)
        conveyor.start_task(self.second, self.gip)
        self.first.refresh_from_db()
        self.second.refresh_from_db()

    def test_queued_and_running_kept_unchanged(self):
        self._set_run_status(self.first, 'running')
        conveyor.sync_batch_tasks(self.batch)
        self.first.refresh_from_db()
        self.batch.refresh_from_db()
        self.assertEqual(self.first.status, 'running')
        self.assertEqual(
            AgentTaskEvent.objects.filter(
                batch=self.batch, task=self.first, actor_label='dispatcher',
            ).count(),
            0,
        )
        self.assertEqual(self.batch.status, 'running')

    def test_succeeded_task_completed_and_batch_completed(self):
        self._set_run_status(self.first, 'succeeded')
        self._set_run_status(self.second, 'succeeded')
        conveyor.sync_batch_tasks(self.batch)
        self.first.refresh_from_db()
        self.second.refresh_from_db()
        self.batch.refresh_from_db()
        self.assertEqual(self.first.status, 'succeeded')
        self.assertEqual(self.second.status, 'succeeded')
        self.assertEqual(self.batch.status, 'completed')
        events = list(
            AgentTaskEvent.objects.filter(batch=self.batch, kind='completed')
            .order_by('pk')
        )
        task_events = [e for e in events if e.task_id is not None]
        batch_events = [e for e in events if e.task_id is None]
        self.assertEqual(len(task_events), 2)
        self.assertEqual(len(batch_events), 1)
        for event in task_events + batch_events:
            self.assertIsNone(event.actor)
            self.assertEqual(event.actor_label, 'dispatcher')

    def test_partial_completion_does_not_complete_batch(self):
        self._set_run_status(self.first, 'succeeded')
        conveyor.sync_batch_tasks(self.batch)
        self.first.refresh_from_db()
        self.second.refresh_from_db()
        self.batch.refresh_from_db()
        self.assertEqual(self.first.status, 'succeeded')
        self.assertEqual(self.second.status, 'running')
        self.assertEqual(self.batch.status, 'running')

    def test_paused_human_escalates(self):
        self._set_run_status(self.first, 'paused_human')
        conveyor.sync_batch_tasks(self.batch)
        self.first.refresh_from_db()
        self.assertEqual(self.first.status, 'awaiting_human')
        event = AgentTaskEvent.objects.get(
            batch=self.batch, task=self.first, kind='escalated',
        )
        self.assertEqual(event.meta, {'reason': 'hitl_pause'})
        self.assertEqual(event.actor_label, 'dispatcher')
        self.assertIsNone(event.actor)

    def test_guardrail_blocked_failed_with_code(self):
        self._set_run_status(self.first, 'guardrail_blocked')
        conveyor.sync_batch_tasks(self.batch)
        self.first.refresh_from_db()
        self.assertEqual(self.first.status, 'failed')
        self.assertEqual(self.first.error_code, 'guardrail_blocked')
        event = AgentTaskEvent.objects.get(
            batch=self.batch, task=self.first, kind='failed',
        )
        self.assertEqual(event.actor_label, 'dispatcher')

    def test_failed_and_budget_and_cancelled_mappings(self):
        # Нетранзиентный код — без retry (retry-политика проверяется отдельно).
        self._set_run_status(self.first, 'failed', error_code='verification_failed')
        self._set_run_status(self.second, 'budget_exceeded')
        conveyor.sync_batch_tasks(self.batch)
        self.first.refresh_from_db()
        self.second.refresh_from_db()
        self.batch.refresh_from_db()
        self.assertEqual(self.first.status, 'failed')
        self.assertEqual(self.first.error_code, 'verification_failed')
        self.assertEqual(self.second.status, 'failed')
        self.assertEqual(self.second.error_code, 'budget_exceeded')
        self.assertEqual(self.batch.status, 'completed')

    def test_cancelled_run_cancels_task(self):
        self._set_run_status(self.first, 'cancelled')
        self._set_run_status(self.second, 'succeeded')
        conveyor.sync_batch_tasks(self.batch)
        self.first.refresh_from_db()
        self.assertEqual(self.first.status, 'cancelled')
        self.assertEqual(
            AgentTaskEvent.objects.filter(
                batch=self.batch, task=self.first, kind='cancelled',
            ).count(),
            1,
        )
        self.batch.refresh_from_db()
        self.assertEqual(self.batch.status, 'completed')

    def test_failed_without_code_uses_failed(self):
        self._set_run_status(self.first, 'failed', error_code='')
        conveyor.sync_batch_tasks(self.batch)
        self.first.refresh_from_db()
        self.assertEqual(self.first.error_code, 'failed')

    def test_sync_is_idempotent_without_duplicate_events(self):
        self._set_run_status(self.first, 'succeeded')
        self._set_run_status(self.second, 'failed', error_code='timeout')
        conveyor.sync_batch_tasks(self.batch)
        events_after_first = AgentTaskEvent.objects.filter(batch=self.batch).count()
        self.batch.refresh_from_db()
        statuses_after_first = (
            self.batch.status,
            {t.pk: t.status for t in self.batch.tasks.all()},
        )
        conveyor.sync_batch_tasks(self.batch)
        conveyor.sync_batch_tasks(self.batch)
        self.batch.refresh_from_db()
        self.assertEqual(
            AgentTaskEvent.objects.filter(batch=self.batch).count(),
            events_after_first,
        )
        self.assertEqual(
            statuses_after_first,
            (self.batch.status, {t.pk: t.status for t in self.batch.tasks.all()}),
        )

    def test_sync_skips_tasks_without_run(self):
        batch = self._running_batch(
            anchor_type='section', anchor_id=self.section_ar.pk,
        )
        conveyor.sync_batch_tasks(batch)
        batch.refresh_from_db()
        self.assertEqual(batch.status, 'running')
        self.assertTrue(all(
            t.status == 'pending' for t in batch.tasks.all()
        ))

    def test_sync_paused_human_then_resumed_running(self):
        self._set_run_status(self.first, 'paused_human')
        conveyor.sync_batch_tasks(self.batch)
        self.first.refresh_from_db()
        self.assertEqual(self.first.status, 'awaiting_human')
        self._set_run_status(self.first, 'running')
        conveyor.sync_batch_tasks(self.batch)
        self.first.refresh_from_db()
        self.assertEqual(self.first.status, 'running')


class RetryPolicySyncTests(ConveyorServiceTestBase):
    """Retry-политика сверки (шаг 3.1): транзиентные коды → pending."""

    def setUp(self):
        super().setUp()
        self.increment = self._increment()
        self.batch = self._running_batch(max_retries=2)
        qs = self.batch.tasks.order_by('pk')
        self.task = qs[0]
        self.second = qs[1]

    def test_transient_timeout_retries_while_attempts_below_limit(self):
        conveyor.start_task(self.task, self.gip)
        self.task.refresh_from_db()
        self._set_run_status(self.task, 'failed', error_code='timeout')
        conveyor.sync_batch_tasks(self.batch)
        self.task.refresh_from_db()
        self.batch.refresh_from_db()
        self.assertEqual(self.task.status, 'pending')
        self.assertEqual(self.task.error_code, 'timeout')
        self.assertEqual(self.task.attempts, 1)
        event = AgentTaskEvent.objects.get(
            batch=self.batch, task=self.task, kind='retry',
        )
        self.assertIsNone(event.actor)
        self.assertEqual(event.actor_label, 'dispatcher')
        self.assertEqual(event.meta, {'error_code': 'timeout', 'attempt': 1})
        self.assertEqual(self.batch.status, 'running')

    def test_retry_exhausted_after_max_attempts_fails_without_retry(self):
        conveyor.start_task(self.task, self.gip)
        self.task.refresh_from_db()
        self._set_run_status(self.task, 'failed', error_code='timeout')
        conveyor.sync_batch_tasks(self.batch)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, 'pending')
        conveyor.start_task(self.task, self.gip)
        self.task.refresh_from_db()
        self.assertEqual(self.task.attempts, 2)
        self._set_run_status(self.task, 'failed', error_code='timeout')
        conveyor.sync_batch_tasks(self.batch)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, 'failed')
        self.assertEqual(self.task.error_code, 'timeout')
        self.assertEqual(
            AgentTaskEvent.objects.filter(
                batch=self.batch, task=self.task, kind='retry',
            ).count(),
            1,
        )
        event = AgentTaskEvent.objects.get(
            batch=self.batch, task=self.task, kind='failed',
        )
        self.assertEqual(event.actor_label, 'dispatcher')

    def test_guardrail_violation_fails_immediately_without_retry(self):
        conveyor.start_task(self.task, self.gip)
        self.task.refresh_from_db()
        run = self.task.agent_run
        run.status = 'failed'
        run.error_code = 'guardrail_violation'
        run.save(update_fields=['status', 'error_code'])
        conveyor.sync_batch_tasks(self.batch)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, 'failed')
        self.assertEqual(self.task.error_code, 'guardrail_violation')
        self.assertFalse(
            AgentTaskEvent.objects.filter(
                batch=self.batch, task=self.task, kind='retry',
            ).exists(),
        )

    def test_zero_max_retries_never_retries_transient(self):
        batch = self._running_batch(
            anchor_type='section', anchor_id=self.section_ar.pk,
            max_retries=0,
        )
        task = batch.tasks.order_by('pk').first()
        conveyor.start_task(task, self.gip)
        task.refresh_from_db()
        self._set_run_status(task, 'failed', error_code='rate_limited')
        conveyor.sync_batch_tasks(batch)
        task.refresh_from_db()
        self.assertEqual(task.status, 'failed')
        self.assertEqual(task.error_code, 'rate_limited')

    def test_transient_retry_then_success_clears_error_code(self):
        """Фикс 2.6 (аудит Шага 3): успех после retry не тащит старый код."""
        conveyor.start_task(self.task, self.gip)
        self.task.refresh_from_db()
        self._set_run_status(self.task, 'failed', error_code='timeout')
        conveyor.sync_batch_tasks(self.batch)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, 'pending')
        self.assertEqual(self.task.error_code, 'timeout')
        conveyor.start_task(self.task, self.gip)
        self.task.refresh_from_db()
        self.assertEqual(self.task.attempts, 2)
        self._set_run_status(self.task, 'succeeded')
        conveyor.sync_batch_tasks(self.batch)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, 'succeeded')
        self.assertEqual(self.task.error_code, '')


class DispatchBatchTests(ConveyorServiceTestBase):
    """Диспетчер semi/auto (шаги 3.1–3.2)."""

    def setUp(self):
        super().setUp()
        self.section_batch = self._batch(
            anchor_type='section', anchor_id=self.section_ar.pk, mode='semi',
        )

    def test_manual_batch_not_touched(self):
        manual = self._batch(
            anchor_type='section', anchor_id=self.section_kr.pk, mode='manual',
        )
        started = conveyor.dispatch_batch(manual)
        self.assertEqual(started, 0)
        self.assertFalse(
            AgentTaskEvent.objects.filter(batch=manual, kind='dispatched').exists(),
        )
        self.assertTrue(
            all(t.status == 'pending' for t in manual.tasks.all()),
        )

    def test_semi_without_verification_node_skips_tasks_and_completes(self):
        detail_before = AgentTaskEvent.objects.filter(
            batch=self.section_batch, kind='dispatched',
        ).count()
        self.assertEqual(detail_before, 0)
        conveyor.start_batch(self.section_batch, self.gip)
        self.section_batch.refresh_from_db()
        self.assertEqual(self.section_batch.status, 'running')
        started = conveyor.dispatch_batch(self.section_batch)
        self.assertEqual(started, 0)
        self.section_batch.refresh_from_db()
        self.assertEqual(self.section_batch.status, 'completed')
        tasks = list(self.section_batch.tasks.order_by('pk'))
        self.assertEqual(len(tasks), 2)
        for task in tasks:
            self.assertEqual(task.status, 'skipped')
            self.assertEqual(task.error_code, 'verification_required')
            event = AgentTaskEvent.objects.get(
                batch=self.section_batch, task=task, kind='dispatched',
            )
            self.assertEqual(
                event.meta, {'result': 'skipped', 'reason': 'verification_required'},
            )
            self.assertEqual(event.actor_label, 'dispatcher')
            self.assertIsNone(event.actor)
        self.assertEqual(AgentRun.objects.count(), 0)

    def test_semi_with_verification_node_starts_tasks(self):
        sections_batch = self._batch(
            anchor_type='section', anchor_id=self.section_ar.pk, mode='semi',
        )
        conveyor.start_batch(sections_batch, self.gip)
        with patch.object(
            conveyor_dispatch, 'graph_has_verification_node', return_value=True,
        ):
            started = conveyor.dispatch_batch(sections_batch)
        self.assertEqual(started, 2)
        sections_batch.refresh_from_db()
        self.assertEqual(sections_batch.status, 'running')
        for task in sections_batch.tasks.order_by('pk'):
            self.assertEqual(task.status, 'running')
            self.assertEqual(task.attempts, 1)
            self.assertIsNotNone(task.agent_run_id)
            dispatched = AgentTaskEvent.objects.get(
                batch=sections_batch, task=task, kind='dispatched',
            )
            self.assertEqual(dispatched.meta, {})
            self.assertEqual(dispatched.actor_label, 'dispatcher')
            started_event = AgentTaskEvent.objects.get(
                batch=sections_batch, task=task, kind='started',
            )
            self.assertIsNone(started_event.actor)
            self.assertEqual(started_event.actor_label, 'dispatcher')
            self.assertEqual(started_event.run_id, task.agent_run_id)

    def _three_doc_batch(self, *, max_parallel=2):
        """Пакет semi по разделу АР с тремя задачами (два документа + дубль)."""
        original = conveyor._collect_anchor_items
        doc_ar_pk, version_ar_pk = self.doc_ar.pk, self.version_ar.pk

        def fake_items(project, anchor_type, anchor):
            items = original(project, anchor_type, anchor)
            if (
                anchor_type == 'section'
                and getattr(anchor, 'pk', None) == self.section_ar.pk
            ):
                return items + [(doc_ar_pk, 'Доп. документ', version_ar_pk)]
            return items

        with patch.object(conveyor, '_collect_anchor_items', side_effect=fake_items):
            batch = conveyor.create_batch(**self._create_kwargs(
                anchor_type='section', anchor_id=self.section_ar.pk,
                mode='semi', max_parallel=max_parallel,
            ))
        conveyor.start_batch(batch, self.gip)
        return batch

    def test_max_parallel_two_three_pending_starts_two(self):
        batch = self._three_doc_batch(max_parallel=2)
        self.assertEqual(batch.tasks.count(), 3)
        with patch.object(
            conveyor_dispatch, 'graph_has_verification_node', return_value=True,
        ):
            started = conveyor.dispatch_batch(batch)
        self.assertEqual(started, 2)
        statuses = list(batch.tasks.order_by('pk').values_list('status', flat=True))
        self.assertEqual(statuses.count('running'), 2)
        self.assertEqual(statuses.count('pending'), 1)

    def test_awaiting_human_holds_slot_blocking_third(self):
        batch = self._three_doc_batch(max_parallel=2)
        with patch.object(
            conveyor_dispatch, 'graph_has_verification_node', return_value=True,
        ):
            conveyor.dispatch_batch(batch)
        tasks = list(batch.tasks.order_by('pk'))
        self.assertEqual([t.status for t in tasks], ['running', 'running', 'pending'])
        self._set_run_status(tasks[0], 'paused_human')
        conveyor.sync_batch_tasks(batch)
        tasks[0].refresh_from_db()
        self.assertEqual(tasks[0].status, 'awaiting_human')
        # awaiting_human держит слот (1) + running держит второй → третья
        # pending не стартует. Освобождаем running → succeeded, тогда третий
        # pending стартует (слот freeing 1 из 2).
        self._set_run_status(tasks[1], 'succeeded')
        conveyor.sync_batch_tasks(batch)
        tasks[0].refresh_from_db()
        tasks[1].refresh_from_db()
        self.assertEqual(tasks[0].status, 'awaiting_human')
        self.assertEqual(tasks[1].status, 'succeeded')
        with patch.object(
            conveyor_dispatch, 'graph_has_verification_node', return_value=True,
        ):
            started = conveyor.dispatch_batch(batch)
        self.assertEqual(started, 1)
        tasks[2].refresh_from_db()
        self.assertEqual(tasks[2].status, 'running')

    def test_other_kind_skips_adapter_missing(self):
        batch = self.section_batch
        for task in batch.tasks.order_by('pk'):
            # Шаг 6: report исполняется адаптером; без адаптера — ai_check.
            task.kind = 'ai_check'
            task.save()
        conveyor.start_batch(batch, self.gip)
        with patch.object(
            conveyor_dispatch, 'graph_has_verification_node', return_value=True,
        ):
            started = conveyor.dispatch_batch(batch)
        batch.refresh_from_db()
        self.assertEqual(started, 0)
        self.assertEqual(batch.status, 'completed')
        for task in batch.tasks.order_by('pk'):
            self.assertEqual(task.status, 'skipped')
            self.assertEqual(task.error_code, 'adapter_missing')
            event = AgentTaskEvent.objects.get(
                batch=batch, task=task, kind='dispatched',
            )
            self.assertEqual(
                event.meta, {'result': 'skipped', 'reason': 'adapter_missing'},
            )


class ConveyorOnRunFinishedTests(ConveyorServiceTestBase):
    def setUp(self):
        super().setUp()
        self.batch = self._running_batch(
            anchor_type='section', anchor_id=self.section_ar.pk,
        )
        self.task = self.batch.tasks.order_by('pk').first()
        conveyor.start_task(self.task, self.gip)
        self.task.refresh_from_db()

    def test_run_without_task_is_noop(self):
        other = AgentRun.objects.create(
            graph_version=AgentGraphVersion.objects.filter(graph=self.graph).first(),
            company=self.company, created_by=self.gip, status='succeeded',
        )
        with patch('agent_builder.tasks.conveyor_dispatch_tick.delay') as tick:
            with self.captureOnCommitCallbacks(execute=True):
                result = conveyor.conveyor_on_run_finished(other.pk)
        self.assertIsNone(result)
        tick.assert_not_called()

    def test_run_with_task_syncs_and_schedules_tick(self):
        self._set_run_status(self.task, 'succeeded')
        with patch('agent_builder.tasks.conveyor_dispatch_tick.delay') as tick:
            with self.captureOnCommitCallbacks(execute=True):
                conveyor.conveyor_on_run_finished(self.task.agent_run_id)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, 'succeeded')
        tick.assert_called_once_with()

    def test_append_events_run_finished_calls_hook_after_commit(self):
        from agent_builder.services.events import append_events

        with patch('agent_builder.tasks.conveyor_on_run_finished.delay') as hook:
            with self.captureOnCommitCallbacks(execute=True):
                with transaction.atomic():
                    append_events(self.task.agent_run_id, [{
                        'type': 'run.finished', 'node_id': None,
                        'payload': {'status': 'failed', 'error_code': 'timeout'},
                    }])
            hook.assert_called_once_with(self.task.agent_run_id)

    def test_append_events_without_run_finished_does_not_call_hook(self):
        from agent_builder.services.events import append_events

        with patch('agent_builder.tasks.conveyor_on_run_finished.delay') as hook:
            with self.captureOnCommitCallbacks(execute=True):
                with transaction.atomic():
                    append_events(self.task.agent_run_id, [{
                        'type': 'node.started', 'node_id': 'n1',
                        'payload': {},
                    }])
            hook.assert_not_called()


class EscalationNotificationTests(ConveyorServiceTestBase):
    def _gip_membership(self):
        from storage.domain.models import ProjectMembership

        ProjectMembership.objects.update_or_create(
            project=self.project, user=self.gip,
            defaults={'role_in_project': 'gip'},
        )

    def _assign_leader(self, section, username):
        from storage.domain.models import SectionAssignment

        leader = self._user(username, self.company, 'group_leader')
        SectionAssignment.objects.create(
            project=self.project, section=section,
            user=leader, created_by=self.gip,
        )
        return leader

    def _escalate(self, batch, task):
        conveyor.start_task(task, self.gip)
        task.refresh_from_db()
        self._set_run_status(task, 'paused_human')
        conveyor.sync_batch_tasks(batch)
        task.refresh_from_db()
        self.assertEqual(task.status, 'awaiting_human')
        return task

    def test_awaiting_human_notifies_project_gip(self):
        from issues.models import Notification

        self._gip_membership()
        batch = self._running_batch(
            anchor_type='section', anchor_id=self.section_ar.pk,
        )
        task = batch.tasks.order_by('pk').first()
        self._escalate(batch, task)
        notifications = list(Notification.objects.filter(
            recipient=self.gip, project=self.project,
        ))
        self.assertEqual(len(notifications), 1)
        self.assertEqual(notifications[0].verb, 'status_changed')
        self.assertIn(str(task.agent_run_id), notifications[0].url)
        self.assertIsNone(notifications[0].actor)

    def test_section_leader_receives_escalation_for_section_anchor(self):
        from issues.models import Notification

        self._gip_membership()
        leader = self._assign_leader(self.section_ar, 'leader_ar_c')
        batch = self._running_batch(
            anchor_type='section', anchor_id=self.section_ar.pk,
        )
        task = batch.tasks.order_by('pk').first()
        self._escalate(batch, task)
        notifications = list(Notification.objects.filter(project=self.project))
        self.assertEqual(
            {n.recipient_id for n in notifications},
            {self.gip.pk, leader.pk},
        )
        self.assertEqual(len(notifications), 2)
        for notification in notifications:
            self.assertEqual(notification.verb, 'status_changed')
            self.assertIsNone(notification.actor)
            self.assertIn(str(task.agent_run_id), notification.url)
            self.assertIn('ждёт решения человека', notification.message)

    def test_increment_anchor_leader_resolved_via_input_ref(self):
        from issues.models import Notification

        self._gip_membership()
        leader_ar = self._assign_leader(self.section_ar, 'leader_ar_c')
        leader_kr = self._assign_leader(self.section_kr, 'leader_kr_c')
        increment = self._increment()
        batch = self._running_batch(
            anchor_type='increment', anchor_id=increment.pk,
        )
        task = batch.tasks.order_by('pk').first()
        self.assertEqual(
            task.input_ref['document_version_id'], self.version_ar.pk,
        )
        self._escalate(batch, task)
        recipients = set(
            Notification.objects.filter(project=self.project)
            .values_list('recipient_id', flat=True)
        )
        self.assertEqual(recipients, {self.gip.pk, leader_ar.pk})
        self.assertNotIn(leader_kr.pk, recipients)

    def test_deduplicates_when_gip_is_section_leader(self):
        from issues.models import Notification
        from storage.domain.models import SectionAssignment

        self._gip_membership()
        SectionAssignment.objects.create(
            project=self.project, section=self.section_ar,
            user=self.gip, created_by=self.gip,
        )
        batch = self._running_batch(
            anchor_type='section', anchor_id=self.section_ar.pk,
        )
        task = batch.tasks.order_by('pk').first()
        self._escalate(batch, task)
        self.assertEqual(
            Notification.objects.filter(
                project=self.project, recipient=self.gip,
            ).count(),
            1,
        )
        self.assertEqual(
            Notification.objects.filter(project=self.project).count(), 1,
        )


class StopBatchTests(ConveyorServiceTestBase):
    """Стоп-кран пакета (шаг 4.1): ``stop_batch``."""

    def setUp(self):
        super().setUp()
        self.batch = self._running_batch(
            anchor_type='section', anchor_id=self.section_ar.pk,
        )
        self.tasks = list(self.batch.tasks.order_by('pk'))
        # Первая задача — running (активный запуск), вторая — pending.
        conveyor.start_task(self.tasks[0], self.gip)
        self.tasks[0].refresh_from_db()

    def test_stop_running_batch_cancels_runs_tasks_and_batch(self):
        stopped = conveyor.stop_batch(self.batch, self.gip)
        self.batch.refresh_from_db()
        self.assertEqual(self.batch.status, 'cancelled')
        self.assertEqual(self.batch.stopped_by_id, self.gip.pk)
        self.assertIsNotNone(self.batch.stopped_at)
        self.assertEqual(stopped.pk, self.batch.pk)
        self.tasks[0].refresh_from_db()
        self.tasks[1].refresh_from_db()
        self.assertEqual(self.tasks[0].status, 'cancelled')
        self.assertEqual(self.tasks[1].status, 'cancelled')
        run = AgentRun.objects.get(pk=self.tasks[0].agent_run_id)
        self.assertEqual(run.status, 'cancelled')
        self.assertTrue(run.cancel_requested)
        stopped_events = AgentTaskEvent.objects.filter(
            batch=self.batch, task=None, kind='stopped',
        )
        self.assertEqual(stopped_events.count(), 1)
        self.assertEqual(stopped_events.first().actor_id, self.gip.pk)
        for task in self.tasks:
            event = AgentTaskEvent.objects.get(
                batch=self.batch, task=task, kind='cancelled',
            )
            self.assertEqual(event.actor_id, self.gip.pk)

    def test_repeat_stop_on_cancelled_is_noop(self):
        conveyor.stop_batch(self.batch, self.gip)
        events_before = AgentTaskEvent.objects.filter(batch=self.batch).count()
        conveyor.stop_batch(self.batch, self.gip)
        self.batch.refresh_from_db()
        self.assertEqual(self.batch.status, 'cancelled')
        self.assertEqual(
            AgentTaskEvent.objects.filter(batch=self.batch).count(),
            events_before,
        )

    def test_stop_draft_goes_directly_to_cancelled_without_stopping(self):
        draft = self._batch(
            anchor_type='section', anchor_id=self.section_ar.pk,
        )
        conveyor.stop_batch(draft, self.gip)
        draft.refresh_from_db()
        self.assertEqual(draft.status, 'cancelled')
        self.assertEqual(draft.stopped_by_id, self.gip.pk)
        self.assertIsNotNone(draft.stopped_at)
        stopped = AgentTaskEvent.objects.get(
            batch=draft, task=None, kind='stopped',
        )
        self.assertEqual(stopped.actor_id, self.gip.pk)
        for task in draft.tasks.order_by('pk'):
            task.refresh_from_db()
            self.assertEqual(task.status, 'pending')

    def test_stop_during_awaiting_human_cancels_paused_run_and_task(self):
        from storage.domain.models import ProjectMembership

        ProjectMembership.objects.update_or_create(
            project=self.project, user=self.gip,
            defaults={'role_in_project': 'gip'},
        )
        self._set_run_status(self.tasks[0], 'paused_human')
        conveyor.sync_batch_tasks(self.batch)
        self.tasks[0].refresh_from_db()
        self.assertEqual(self.tasks[0].status, 'awaiting_human')
        conveyor.stop_batch(self.batch, self.gip)
        self.tasks[0].refresh_from_db()
        self.batch.refresh_from_db()
        self.assertEqual(self.tasks[0].status, 'cancelled')
        run = AgentRun.objects.get(pk=self.tasks[0].agent_run_id)
        self.assertEqual(run.status, 'cancelled')
        self.assertEqual(self.batch.status, 'cancelled')

    def test_race_task_finished_before_stop_keeps_its_outcome(self):
        # Запуск завершился сам до стопа, задача ещё running в БД.
        self._set_run_status(self.tasks[0], 'succeeded')
        conveyor.stop_batch(self.batch, self.gip)
        self.tasks[0].refresh_from_db()
        self.tasks[1].refresh_from_db()
        self.batch.refresh_from_db()
        self.assertEqual(self.tasks[0].status, 'succeeded')
        run = AgentRun.objects.get(pk=self.tasks[0].agent_run_id)
        self.assertEqual(run.status, 'succeeded')
        self.assertEqual(self.tasks[1].status, 'cancelled')
        self.assertEqual(self.batch.status, 'cancelled')

    def test_race_cancel_run_reports_run_terminal_syncs_task(self):
        from agent_builder.services.errors import InvalidRunStateError

        self._set_run_status(self.tasks[0], 'succeeded')
        original_cancel = conveyor.cancel_run

        def racing_cancel(run_id, actor=None):
            # Пока стоп шёл к запуску, он завершился сам.
            run = AgentRun.objects.get(pk=run_id)
            run.status = 'succeeded'
            run.save(update_fields=['status'])
            raise InvalidRunStateError('терминален', code='run_terminal')

        with patch.object(conveyor, 'cancel_run', side_effect=racing_cancel):
            conveyor.stop_batch(self.batch, self.gip)
        self.assertTrue(callable(original_cancel))
        self.tasks[0].refresh_from_db()
        self.tasks[1].refresh_from_db()
        self.batch.refresh_from_db()
        self.assertEqual(self.tasks[0].status, 'succeeded')
        self.assertEqual(self.tasks[1].status, 'cancelled')
        self.assertEqual(self.batch.status, 'cancelled')


class PauseResumeTests(ConveyorServiceTestBase):
    """Пауза/резюм пакета (шаг 4.1)."""

    def setUp(self):
        super().setUp()
        self.batch = self._running_batch(
            anchor_type='section', anchor_id=self.section_ar.pk, mode='semi',
        )

    def test_pause_running_batch_sets_paused_and_event(self):
        conveyor.pause_batch(self.batch, self.gip)
        self.batch.refresh_from_db()
        self.assertEqual(self.batch.status, 'paused')
        event = AgentTaskEvent.objects.get(
            batch=self.batch, task=None, kind='paused',
        )
        self.assertEqual(event.actor_id, self.gip.pk)

    def test_pause_not_running_raises_invalid_transition(self):
        draft = self._batch(
            anchor_type='section', anchor_id=self.section_ar.pk, mode='semi',
        )
        with self.assertRaises(ValidationError) as ctx:
            conveyor.pause_batch(draft, self.gip)
        self.assertEqual(ctx.exception.code, 'invalid_transition')

    def test_paused_batch_not_dispatched(self):
        conveyor.pause_batch(self.batch, self.gip)
        with patch.object(
            conveyor_dispatch, 'graph_has_verification_node', return_value=True,
        ):
            started = conveyor.dispatch_batch(self.batch)
        self.assertEqual(started, 0)
        for task in self.batch.tasks.order_by('pk'):
            self.assertEqual(task.status, 'pending')
        self.assertFalse(
            AgentTaskEvent.objects.filter(
                batch=self.batch, kind='dispatched',
            ).exists(),
        )

    def test_resume_semi_sets_running_event_and_schedules_tick(self):
        conveyor.pause_batch(self.batch, self.gip)
        with patch('agent_builder.tasks.conveyor_dispatch_tick.delay') as tick:
            with self.captureOnCommitCallbacks(execute=True):
                conveyor.resume_batch(self.batch, self.gip)
        self.batch.refresh_from_db()
        self.assertEqual(self.batch.status, 'running')
        event = AgentTaskEvent.objects.get(
            batch=self.batch, task=None, kind='resumed',
        )
        self.assertEqual(event.actor_id, self.gip.pk)
        tick.assert_called_once_with()

    def test_resume_completes_batch_when_all_tasks_terminal(self):
        tasks = list(self.batch.tasks.order_by('pk'))
        conveyor.start_task(tasks[0], self.gip)
        tasks[0].refresh_from_db()
        self._set_run_status(tasks[0], 'succeeded')
        conveyor.sync_batch_tasks(self.batch)
        tasks[0].refresh_from_db()
        self.assertEqual(tasks[0].status, 'succeeded')
        tasks[1].status = 'cancelled'
        tasks[1].save(allow_status_change=True)
        conveyor.pause_batch(self.batch, self.gip)
        conveyor.resume_batch(self.batch, self.gip)
        self.batch.refresh_from_db()
        self.assertEqual(self.batch.status, 'completed')
        built = AgentTaskEvent.objects.get(
            batch=self.batch, task=None, kind='report_built',
        )
        self.assertIsNone(built.actor)
        self.assertEqual(built.actor_label, 'dispatcher')


class StoreBatchReportTests(ConveyorServiceTestBase):
    """Отчёт диспетчера: автосборка и ``store_batch_report`` (шаг 4.2)."""

    def _single_task_batch(self, **overrides):
        increment = self._increment(versions=[self.version_ar])
        return self._batch(
            anchor_type='increment', anchor_id=increment.pk, **overrides,
        )

    def test_auto_report_built_on_batch_completion(self):
        batch = self._single_task_batch()
        conveyor.start_batch(batch, self.gip)
        batch.refresh_from_db()
        task = batch.tasks.order_by('pk').first()
        conveyor.start_task(task, self.gip)
        task.refresh_from_db()
        self._set_run_status(task, 'succeeded')
        conveyor.sync_batch_tasks(batch)
        batch.refresh_from_db()
        self.assertEqual(batch.status, 'completed')
        self.assertIsNotNone(batch.report)
        self.assertEqual(batch.report['total_tasks'], 1)
        self.assertEqual(batch.report['status_counts']['succeeded'], 1)
        self.assertEqual(batch.report['verification']['unchecked'], 1)
        self.assertEqual(
            batch.report['lessons'], {'available': False, 'count': None},
        )
        event = AgentTaskEvent.objects.get(
            batch=batch, task=None, kind='report_built',
        )
        self.assertIsNone(event.actor)
        self.assertEqual(event.actor_label, 'dispatcher')

    def test_report_content_statuses_errors_retries_escalations_timings(self):
        batch = self._three_doc_batch_for_report()
        with patch.object(
            conveyor_dispatch, 'graph_has_verification_node', return_value=True,
        ):
            conveyor.dispatch_batch(batch)
        tasks = list(batch.tasks.order_by('pk'))
        # task0: эскалация → потом succeeded (resolved); task1: retry → succeeded;
        # task2 остаётся running (эскалация awaiting через awaiting_human).
        self._set_run_status(tasks[0], 'paused_human')
        conveyor.sync_batch_tasks(batch)
        tasks[0].refresh_from_db()
        self.assertEqual(tasks[0].status, 'awaiting_human')
        self._set_run_status(tasks[1], 'failed', error_code='timeout')
        conveyor.sync_batch_tasks(batch)
        tasks[1].refresh_from_db()
        self.assertEqual(tasks[1].status, 'pending')
        self._set_run_status(tasks[0], 'succeeded')
        conveyor.sync_batch_tasks(batch)
        tasks[0].refresh_from_db()
        self.assertEqual(tasks[0].status, 'succeeded')
        with patch.object(
            conveyor_dispatch, 'graph_has_verification_node', return_value=True,
        ):
            conveyor.dispatch_batch(batch)
        tasks[1].refresh_from_db()
        self.assertEqual(tasks[1].status, 'running')
        self._set_run_status(tasks[1], 'succeeded')
        conveyor.sync_batch_tasks(batch)
        tasks[1].refresh_from_db()
        self.assertEqual(tasks[1].status, 'succeeded')
        self.assertEqual(tasks[1].error_code, '')
        self._set_run_status(tasks[0], 'succeeded')
        batch.refresh_from_db()
        report = conveyor.store_batch_report(batch, user=self.gip)
        self.assertEqual(report['total_tasks'], 3)
        self.assertEqual(report['status_counts']['succeeded'], 2)
        self.assertEqual(report['status_counts']['running'], 1)
        self.assertEqual(report['error_codes'], {})
        self.assertEqual(report['retries']['tasks_with_retries'], 1)
        self.assertEqual(report['retries']['retry_events'], 1)
        self.assertEqual(report['escalations']['total'], 1)
        self.assertEqual(report['escalations']['resolved'], 1)
        self.assertEqual(report['escalations']['awaiting'], 0)
        self.assertEqual(
            report['verification'], {'checked': 0, 'unchecked': 3},
        )
        self.assertEqual(
            report['lessons'], {'available': False, 'count': None},
        )
        self.assertIsNotNone(report['timings']['avg_dispatch_to_start_ms'])
        self.assertIsNotNone(report['timings']['avg_task_duration_ms'])
        batch.refresh_from_db()
        self.assertEqual(batch.report, report)
        event = AgentTaskEvent.objects.filter(
            batch=batch, task=None, kind='report_built',
        ).latest('pk')
        self.assertEqual(event.actor_id, self.gip.pk)

    def _three_doc_batch_for_report(self, *, max_parallel=3):
        original = conveyor._collect_anchor_items
        doc_ar_pk, version_ar_pk = self.doc_ar.pk, self.version_ar.pk

        def fake_items(project, anchor_type, anchor):
            items = original(project, anchor_type, anchor)
            if (
                anchor_type == 'section'
                and getattr(anchor, 'pk', None) == self.section_ar.pk
            ):
                return items + [(doc_ar_pk, 'Доп. документ', version_ar_pk)]
            return items

        with patch.object(conveyor, '_collect_anchor_items', side_effect=fake_items):
            batch = conveyor.create_batch(**self._create_kwargs(
                anchor_type='section', anchor_id=self.section_ar.pk,
                mode='semi', max_parallel=max_parallel,
            ))
        conveyor.start_batch(batch, self.gip)
        return batch

    def test_skipped_verification_required_in_error_codes(self):
        batch = self._batch(
            anchor_type='section', anchor_id=self.section_kr.pk, mode='semi',
        )
        conveyor.start_batch(batch, self.gip)
        conveyor.dispatch_batch(batch)
        batch.refresh_from_db()
        self.assertEqual(batch.status, 'completed')
        self.assertIsNotNone(batch.report)
        self.assertEqual(
            batch.report['error_codes'], {'verification_required': 1},
        )
        self.assertEqual(batch.report['status_counts']['skipped'], 1)

    def test_manual_report_on_empty_package_timings_unknown(self):
        batch = self._batch(
            anchor_type='section', anchor_id=self.section_ar.pk,
        )
        report = conveyor.store_batch_report(batch, user=self.gip)
        self.assertEqual(report['total_tasks'], 2)
        self.assertEqual(report['status_counts']['pending'], 2)
        self.assertEqual(
            report['timings'],
            {
                'avg_dispatch_to_start_ms': None,
                'avg_task_duration_ms': None,
                'batch_duration_ms': None,
            },
        )
        self.assertEqual(
            report['lessons'], {'available': False, 'count': None},
        )

    def test_rebuild_overwrites_report_and_adds_event(self):
        batch = self._batch(
            anchor_type='section', anchor_id=self.section_ar.pk,
        )
        first = conveyor.store_batch_report(batch, user=self.gip)
        batch.refresh_from_db()
        second = conveyor.store_batch_report(batch, user=self.gip)
        batch.refresh_from_db()
        self.assertEqual(batch.report, second)
        self.assertGreaterEqual(second['generated_at'], first['generated_at'])
        self.assertEqual(
            AgentTaskEvent.objects.filter(
                batch=batch, task=None, kind='report_built', actor=self.gip,
            ).count(),
            2,
        )


class PlanDomainTests(TestCase):
    def test_build_task_specs_preserves_order_and_duplicates(self):
        items = [
            (1, 'Документ А', 11),
            (2, 'Документ Б', 12),
            (1, 'Документ А', 11),
        ]
        specs = plan.build_task_specs(items)
        self.assertEqual(len(specs), 3)
        self.assertIsInstance(specs, tuple)
        self.assertEqual(
            [s.input_ref['document_version_id'] for s in specs], [11, 12, 11],
        )
        self.assertEqual(specs[0].title, 'Проверка: Документ А')
        self.assertEqual(specs[0].kind, 'graph_run')
        self.assertEqual(
            specs[0].input_ref, {'document_version_id': 11, 'document_id': 1},
        )

    def test_build_task_specs_empty_returns_empty_tuple(self):
        self.assertEqual(plan.build_task_specs([]), ())

    def test_title_truncated_to_255(self):
        specs = plan.build_task_specs([(1, 'Д' * 400, 11)])
        self.assertEqual(len(specs[0].title), 255)
