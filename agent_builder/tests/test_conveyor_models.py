"""Тесты моделей конвейера ИИ-задач (шаг 1.2, change agent-task-conveyor).

Проверяют: создание пакета с каждым якорем (wave / increment / section) и
запрет пакета без якоря (CheckConstraint ``batch_anchor_required``),
запрет прямой смены статуса пакета и задачи в ``save()`` (и обход флагом
``allow_status_change=True``), append-only журнал ``AgentTaskEvent`` и
PROTECT-защиту якорей от удаления.
"""

from datetime import date

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.test import TestCase

from agent_builder.models import (
    APPEND_ONLY_ERROR,
    BATCH_STATUS_CHANGE_ERROR,
    TASK_STATUS_CHANGE_ERROR,
    AgentTask,
    AgentTaskBatch,
    AgentTaskEvent,
)
from storage.domain.models import Company, Project, Section
from waves.domain.models import Increment, Wave


class ConveyorModelTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Компания конвейера')
        self.user = User.objects.create_user(username='gip_conv', password='x')
        self.project = Project.objects.create(
            company=self.company,
            code='CONV-1',
            name='Проект конвейера',
            status='active',
            created_by=self.user,
        )
        self.section = Section.objects.create(
            project=self.project, code='АР',
            name='Архитектурные решения', order=1,
        )
        self.wave = Wave.objects.create(
            project=self.project,
            number=1,
            goal='Цикл для конвейера',
            start_date=date(2027, 1, 1),
            end_date=date(2027, 1, 10),
            created_by=self.user,
        )
        self.increment = Increment.objects.create(
            project=self.project,
            wave=self.wave,
            number=1,
            name='Комплект 1',
            created_by=self.user,
        )

    def _batch(self, **kwargs):
        defaults = {
            'company': self.company,
            'project': self.project,
            'name': 'Пакет проверок',
            'created_by': self.user,
        }
        defaults.update(kwargs)
        return AgentTaskBatch.objects.create(**defaults)

    def _task(self, batch, **kwargs):
        defaults = {
            'batch': batch,
            'kind': 'graph_run',
            'title': 'Задача проверки',
        }
        defaults.update(kwargs)
        return AgentTask.objects.create(**defaults)

    # --- создание пакета с якорями ------------------------------------

    def test_batch_with_wave_anchor(self):
        batch = self._batch(wave=self.wave)
        batch.refresh_from_db()
        self.assertEqual(batch.wave, self.wave)
        self.assertIsNone(batch.increment)
        self.assertIsNone(batch.section)
        self.assertEqual(batch.mode, 'manual')
        self.assertEqual(batch.status, 'draft')
        self.assertEqual(batch.max_parallel, 5)
        self.assertEqual(batch.max_retries, 2)
        self.assertEqual(batch.task_timeout_s, 900)
        self.assertIsNone(batch.report)
        self.assertIsNone(batch.stopped_by)
        self.assertIsNone(batch.stopped_at)

    def test_batch_with_increment_anchor(self):
        batch = self._batch(increment=self.increment)
        batch.refresh_from_db()
        self.assertEqual(batch.increment, self.increment)
        self.assertIsNone(batch.wave)
        self.assertIsNone(batch.section)

    def test_batch_with_section_anchor(self):
        batch = self._batch(section=self.section)
        batch.refresh_from_db()
        self.assertEqual(batch.section, self.section)
        self.assertIsNone(batch.wave)
        self.assertIsNone(batch.increment)

    def test_batch_without_anchor_rejected_by_constraint(self):
        batch = AgentTaskBatch(
            company=self.company,
            project=self.project,
            name='Пакет без якоря',
            created_by=self.user,
        )
        with self.assertRaises(ValidationError):
            batch.full_clean()
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                AgentTaskBatch.objects.create(
                    company=self.company,
                    project=self.project,
                    name='Пакет без якоря',
                    created_by=self.user,
                )
        self.assertEqual(AgentTaskBatch.objects.count(), 0)

    # --- запрет прямой смены статуса ----------------------------------

    def test_batch_status_change_via_save_rejected(self):
        batch = self._batch(section=self.section)
        batch.status = 'running'
        with self.assertRaises(ValidationError) as ctx:
            batch.save()
        self.assertEqual(ctx.exception.messages[0], BATCH_STATUS_CHANGE_ERROR)
        batch.refresh_from_db()
        self.assertEqual(batch.status, 'draft')

    def test_batch_status_change_with_allow_flag_passes(self):
        batch = self._batch(section=self.section)
        batch.status = 'running'
        batch.save(allow_status_change=True)
        batch.refresh_from_db()
        self.assertEqual(batch.status, 'running')

    def test_batch_save_without_status_change_passes(self):
        batch = self._batch(section=self.section)
        batch.name = 'Новое имя пакета'
        batch.save()
        batch.refresh_from_db()
        self.assertEqual(batch.name, 'Новое имя пакета')

    def test_task_status_change_via_save_rejected(self):
        batch = self._batch(section=self.section)
        task = self._task(batch)
        self.assertEqual(task.status, 'pending')
        self.assertEqual(task.attempts, 0)
        self.assertEqual(task.input_ref, {})
        self.assertEqual(task.error_code, '')
        self.assertEqual(task.verdict, '')
        self.assertIsNone(task.result_ref)
        task.status = 'running'
        with self.assertRaises(ValidationError) as ctx:
            task.save()
        self.assertEqual(ctx.exception.messages[0], TASK_STATUS_CHANGE_ERROR)
        task.refresh_from_db()
        self.assertEqual(task.status, 'pending')

    def test_task_status_change_with_allow_flag_passes(self):
        batch = self._batch(section=self.section)
        task = self._task(batch)
        task.status = 'running'
        task.save(allow_status_change=True)
        task.refresh_from_db()
        self.assertEqual(task.status, 'running')

    # --- append-only журнал -------------------------------------------

    def test_event_insert_allowed(self):
        batch = self._batch(section=self.section)
        task = self._task(batch)
        event = AgentTaskEvent.objects.create(
            batch=batch, task=task, kind='created', actor=self.user,
            meta={'safe': True},
        )
        event.refresh_from_db()
        self.assertEqual(event.kind, 'created')
        self.assertEqual(event.meta, {'safe': True})
        self.assertEqual(event.actor_label, '')
        self.assertIsNotNone(event.created_at)

    def test_event_resave_rejected(self):
        batch = self._batch(section=self.section)
        event = AgentTaskEvent.objects.create(batch=batch, kind='created')
        event.kind = 'started'
        with self.assertRaises(ValidationError) as ctx:
            event.save()
        self.assertEqual(ctx.exception.messages[0], APPEND_ONLY_ERROR)
        event.refresh_from_db()
        self.assertEqual(event.kind, 'created')

    def test_event_batch_level_without_task_and_dispatcher_label(self):
        batch = self._batch(section=self.section)
        event = AgentTaskEvent.objects.create(
            batch=batch, kind='report_built', actor_label='dispatcher',
        )
        self.assertIsNone(event.task)
        self.assertEqual(event.actor_label, 'dispatcher')
        self.assertEqual(
            list(batch.events.values_list('kind', flat=True)),
            ['report_built'],
        )

    # --- PROTECT-якоря ------------------------------------------------

    def test_wave_anchor_protected_from_delete(self):
        wave = Wave.objects.create(
            project=self.project, number=2, goal='Цикл для удаления',
            start_date=date(2027, 2, 1), end_date=date(2027, 2, 10),
            created_by=self.user,
        )
        self._batch(wave=wave)
        with self.assertRaises(ProtectedError):
            wave.delete()

    def test_increment_anchor_protected_from_delete(self):
        self._batch(increment=self.increment)
        with self.assertRaises(ProtectedError):
            self.increment.delete()

    def test_section_anchor_protected_from_delete(self):
        self._batch(section=self.section)
        with self.assertRaises(ProtectedError):
            self.section.delete()
