"""Вьюхи Шага 5 конвейера: живой холст (5.1) и «Повтор сеанса» (5.2).

Вынесено в отдельный модуль, чтобы ``test_conveyor_views.py`` (Шаги 2–4)
оставался в лимите 800 строк; базовый класс и импортируемый тест-класс
подключаются в ``test_conveyor_views.py``, поэтому прогон
``agent_builder.tests.test_conveyor_views`` собирает все тесты.
"""

from __future__ import annotations

from django.urls import reverse

from agent_builder.models import (
    AgentTask,
    AgentTaskEvent,
)
from agent_builder.services import conveyor
from agent_builder.tests.test_conveyor_views import ConveyorViewsTestBase
from storage.domain.models import Document, DocumentVersion


class ConveyorStep5ViewsTests(ConveyorViewsTestBase):
    """Холст пакета (partial, фильтры, поллинг) и лента «Повтор сеанса»."""

    def _tasks_url(self, batch, **query):
        return self._url('batch_tasks', self.project.pk, batch.pk, **query)

    def _detail_url(self, batch, **query):
        return self._url('batch_detail', self.project.pk, batch.pk, **query)

    def _running_batch(self, **kwargs):
        batch = self._batch(**kwargs)
        conveyor.start_batch(batch, self.gip)
        batch.refresh_from_db()
        return batch

    def _add_second_doc(self):
        doc = Document.objects.create(
            project=self.project, section=self.section, code='АР-02',
            name='Разрез 1-1', doc_type='drawing', status='draft',
            created_by=self.gip,
        )
        version = DocumentVersion.objects.create(
            document=doc, version_number=1,
            file='documents/test-AR-02-v1.pdf', file_size=1024,
            uploaded_by=self.gip, reason_text='Тест',
        )
        Document.objects.filter(pk=doc.pk).update(current_version=version)
        return doc

    def test_urls(self):
        self.assertEqual(
            self._url('batch_tasks', 7, 3),
            '/projects/7/conveyor/3/tasks/',
        )

    def test_tasks_partial_200_lists_rows_and_polls_active_batch(self):
        batch = self._running_batch()
        self.client.force_login(self.gip)
        response = self.client.get(self._tasks_url(batch))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode('utf-8')
        self.assertIn('data-role="conveyor-tasks-table"', html)
        self.assertIn('Проверка: План этажа', html)
        self.assertNotIn('<!DOCTYPE html>', html)
        self.assertIn(
            f'hx-get="{self._tasks_url(batch)}"', html,
        )
        self.assertIn('hx-trigger="every 5s"', html)
        self.assertIn('hx-swap="innerHTML"', html)
        self.assertIn('hx-swap-oob="innerHTML"', html)
        self.assertIn('data-role="conveyor-progress-bar"', html)

    def test_terminal_batch_partial_has_no_polling_attrs(self):
        batch = self._running_batch()
        self.client.force_login(self.gip)
        active_html = self.client.get(self._tasks_url(batch)).content.decode('utf-8')
        self.assertIn('hx-get', active_html)
        self.assertIn('every 5s', active_html)
        # draft тоже поллит (ТЗ: draft/paused/stopping — продолжается).
        draft = self._batch()
        draft_html = self.client.get(self._tasks_url(draft)).content.decode('utf-8')
        self.assertIn('every 5s', draft_html)
        conveyor.stop_batch(batch, self.gip)
        batch.refresh_from_db()
        self.assertEqual(batch.status, 'cancelled')
        html = self.client.get(self._tasks_url(batch)).content.decode('utf-8')
        self.assertNotIn('hx-get', html)
        self.assertNotIn('every 5s', html)
        self.assertNotIn('hx-trigger', html)
        page_html = self.client.get(self._detail_url(batch)).content.decode('utf-8')
        self.assertNotIn('every 5s', page_html)

    def test_tasks_filter_by_status(self):
        self._add_second_doc()
        batch = self._running_batch()
        first, second = list(batch.tasks.order_by('pk'))
        first.status = 'failed'
        first.error_code = 'invalid_input'
        first.save(allow_status_change=True)
        self.client.force_login(self.gip)
        html = self.client.get(
            self._tasks_url(batch, task_status='failed'),
        ).content.decode('utf-8')
        self.assertIn(first.title, html)
        self.assertNotIn(second.title, html)
        self.assertIn('data-value="failed" data-active="true"', html)
        self.assertNotIn('data-value="pending" data-active="true"', html)
        # Неизвестный статус игнорируется — показывает всех.
        html = self.client.get(
            self._tasks_url(batch, task_status='bogus'),
        ).content.decode('utf-8')
        self.assertIn(first.title, html)
        self.assertIn(second.title, html)

    def test_tasks_filter_by_kind(self):
        self._add_second_doc()
        batch = self._running_batch()
        first, second = list(batch.tasks.order_by('pk'))
        second.kind = 'report'
        second.save()
        self.client.force_login(self.gip)
        html = self.client.get(
            self._tasks_url(batch, task_kind='report'),
        ).content.decode('utf-8')
        self.assertIn(second.title, html)
        self.assertNotIn(first.title, html)
        self.assertIn('data-value="report" data-active="true"', html)
        html = self.client.get(
            self._tasks_url(batch, task_kind='bogus'),
        ).content.decode('utf-8')
        self.assertIn(first.title, html)
        self.assertIn(second.title, html)

    def test_tasks_partial_access_checks(self):
        batch = self._running_batch()
        self.client.force_login(self.dev)
        response = self.client.get(self._tasks_url(batch))
        self.assertEqual(response.status_code, 403)
        self.client.force_login(self.gip)
        response = self.client.get(
            self._url('batch_tasks', self.other_project.pk, batch.pk),
        )
        self.assertEqual(response.status_code, 404)
        response = self.client.get(
            self._url('batch_tasks', self.project.pk, 999999),
        )
        self.assertEqual(response.status_code, 404)

    def test_partial_url_keeps_filters(self):
        batch = self._running_batch()
        self.client.force_login(self.gip)
        page_html = self.client.get(
            self._detail_url(batch, task_status='failed', task_kind='graph_run'),
        ).content.decode('utf-8')
        self.assertIn(
            'task_status=failed&amp;task_kind=graph_run', page_html,
        )
        partial_html = self.client.get(
            self._tasks_url(batch, task_status='failed', task_kind='graph_run'),
        ).content.decode('utf-8')
        self.assertIn(
            f'hx-get="{self._tasks_url(batch, task_status="failed", task_kind="graph_run")}"',
            partial_html,
        )

    def test_progress_bar_and_oob_on_detail(self):
        self._add_second_doc()
        batch = self._running_batch()
        first, _second = list(batch.tasks.order_by('pk'))
        first.status = 'succeeded'
        first.save(allow_status_change=True)
        self.client.force_login(self.gip)
        html = self.client.get(self._detail_url(batch)).content.decode('utf-8')
        self.assertIn('data-role="conveyor-progress-bar"', html)
        self.assertIn('role="progressbar"', html)
        self.assertIn('aria-valuenow="50"', html)
        self.assertIn('aria-valuemin="0"', html)
        self.assertIn('aria-valuemax="100"', html)
        self.assertIn('Прогресс: 1/2', html)
        self.assertNotIn('hx-swap-oob', html)

    def test_session_replay_shows_events_actors_and_run_link(self):
        batch = self._running_batch()
        task = batch.tasks.order_by('pk').first()
        conveyor.start_task(task, self.gip)
        task.refresh_from_db()
        run = task.agent_run
        run.status = 'succeeded'
        run.save(update_fields=['status'])
        self.client.force_login(self.gip)
        html = self.client.get(self._detail_url(batch)).content.decode('utf-8')
        self.assertIn('data-role="conveyor-session-replay"', html)
        self.assertIn('Повтор сеанса', html)
        for kind in ('created', 'started', 'completed'):
            self.assertIn(f'data-event-kind="{kind}"', html)
        self.assertIn('Создан', html)
        self.assertIn('Начат', html)
        self.assertIn('Завершён', html)
        self.assertIn('data-role="conveyor-event-actor">Диспетчер<', html)
        self.assertIn('data-role="conveyor-event-actor">gip_v<', html)
        self.assertIn(
            f'href="{reverse("agent_builder:run-detail", args=[run.pk])}"',
            html,
        )
        self.assertIn('data-role="conveyor-event-run-link"', html)
        self.assertIn('data-role="conveyor-event-task">—<', html)

    def test_events_all_shows_more_than_50(self):
        batch = self._batch()
        AgentTaskEvent.objects.bulk_create([
            AgentTaskEvent(
                batch=batch, task=None,
                kind=AgentTaskEvent.EventKind.PAUSED,
                actor=None, actor_label='dispatcher',
            )
            for _ in range(60)
        ])
        self.client.force_login(self.gip)
        html = self.client.get(self._detail_url(batch)).content.decode('utf-8')
        self.assertEqual(html.count('data-event-kind='), 50)
        self.assertIn('data-role="conveyor-events-all"', html)
        self.assertIn('Показать все (', html)
        html_all = self.client.get(
            self._detail_url(batch, events='all'),
        ).content.decode('utf-8')
        self.assertGreaterEqual(html_all.count('data-event-kind='), 60)
        self.assertNotIn('data-role="conveyor-events-all"', html_all)
