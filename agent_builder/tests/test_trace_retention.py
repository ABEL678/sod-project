"""Ретеншн трасс запусков (волна 8, шаг 8.5).

Проверяют: настройку ``AGENT_BUILDER_TRACE_RETENTION_DAYS`` (по умолчанию 30,
override settings), очистку старых событий/спанов и сохранение свежих,
пометку ``AgentRun.trace_purged_at`` при полной очистке трассы, строгую
границу возраста, идемпотентность, неприкосновенность чужих моделей,
Celery-задачу и запись в ``CELERY_BEAT_SCHEDULE``, отображение пометки в API
и на странице детальной трассы. Сети/LLM нет.
"""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.urls import reverse
from django.utils import timezone

from agent_builder import tasks
from agent_builder.models import (
    AgentAuditLog,
    AgentGraphVersion,
    AgentRun,
    AgentRunEvent,
    AgentTraceSpan,
)
from agent_builder.services import purge_traces, retention_days
from agent_builder.services.events import append_events
from agent_builder.services.retention import DEFAULT_TRACE_RETENTION_DAYS
from agent_builder.tests.api_helpers import APITestBase
from agent_builder.tests.service_helpers import ServiceTestBase
from ai_checks.domain.models import LLMCallLog


def make_event(run, seq, created_at):
    event = AgentRunEvent.objects.create(
        run=run, seq=seq, type='node.started', payload={'k': 'v'},
    )
    AgentRunEvent.objects.filter(pk=event.pk).update(created_at=created_at)
    return event


def make_span(run, started_at, name='n'):
    return AgentTraceSpan.objects.create(
        run=run, kind='node', name=name, node_id=name, started_at=started_at,
        ended_at=started_at, duration_ms=1, meta={},
    )


class RetentionConfigTests(ServiceTestBase):
    def test_default_and_override(self):
        self.assertEqual(DEFAULT_TRACE_RETENTION_DAYS, 30)
        with patch(
            'agent_builder.services.retention.settings', SimpleNamespace(),
        ):
            self.assertEqual(retention_days(), 30)
        with self.settings(AGENT_BUILDER_TRACE_RETENTION_DAYS=7):
            self.assertEqual(retention_days(), 7)
        for bad in (0, -5, 'abc', None):
            with self.settings(AGENT_BUILDER_TRACE_RETENTION_DAYS=bad):
                self.assertEqual(retention_days(), 30)
        self.assertEqual(
            settings.CELERY_BEAT_SCHEDULE['agent-builder-purge-traces']['task'],
            'agent_builder.purge_traces',
        )
        self.assertIsNotNone(
            settings.CELERY_BEAT_SCHEDULE['agent-builder-purge-traces']['schedule'],
        )
        self.assertIn('agent-builder-sweep-runs', settings.CELERY_BEAT_SCHEDULE)


class PurgeTracesTests(ServiceTestBase):
    def setUp(self):
        super().setUp()
        self.version = self.make_version({
            'schema_version': 1, 'name': 'v', 'mode': 'workflow',
            'nodes': [], 'edges': [], 'settings': {},
        })

    def test_old_deleted_fresh_kept_run_marked(self):
        now = timezone.now()
        old_ts = now - timedelta(days=31)
        fresh_ts = now - timedelta(days=1)
        old_run = self.make_run(self.version, status='succeeded')
        fresh_run = self.make_run(self.version, status='succeeded')
        mixed_run = self.make_run(self.version, status='succeeded')
        old_event = make_event(old_run, 1, old_ts)
        old_span = make_span(old_run, old_ts, 'old')
        fresh_event = make_event(fresh_run, 1, fresh_ts)
        fresh_span = make_span(fresh_run, fresh_ts, 'fresh')
        mixed_old_event = make_event(mixed_run, 1, old_ts)
        mixed_fresh_event = make_event(mixed_run, 2, fresh_ts)
        mixed_old_span = make_span(mixed_run, old_ts, 'mixed-old')
        mixed_fresh_span = make_span(mixed_run, fresh_ts, 'mixed-fresh')

        result = purge_traces(now=now)

        self.assertFalse(AgentRunEvent.objects.filter(pk=old_event.pk).exists())
        self.assertFalse(AgentTraceSpan.objects.filter(pk=old_span.pk).exists())
        self.assertFalse(AgentRunEvent.objects.filter(pk=mixed_old_event.pk).exists())
        self.assertFalse(AgentTraceSpan.objects.filter(pk=mixed_old_span.pk).exists())
        self.assertTrue(AgentRunEvent.objects.filter(pk=fresh_event.pk).exists())
        self.assertTrue(AgentTraceSpan.objects.filter(pk=fresh_span.pk).exists())
        self.assertTrue(AgentRunEvent.objects.filter(pk=mixed_fresh_event.pk).exists())
        self.assertTrue(AgentTraceSpan.objects.filter(pk=mixed_fresh_span.pk).exists())
        # AgentRun сохранён; полностью очищенный помечен, свежие/смешанные — нет
        old_run.refresh_from_db()
        fresh_run.refresh_from_db()
        mixed_run.refresh_from_db()
        self.assertEqual(old_run.trace_purged_at, now)
        self.assertEqual(old_run.status, 'succeeded')
        self.assertIsNone(fresh_run.trace_purged_at)
        self.assertIsNone(mixed_run.trace_purged_at)
        self.assertEqual(result['events_deleted'], 2)
        self.assertEqual(result['spans_deleted'], 2)
        self.assertEqual(result['runs_marked'], 1)
        self.assertEqual(result['cutoff'], (now - timedelta(days=30)).isoformat())

    def test_boundary_exactly_at_cutoff_kept(self):
        now = timezone.now()
        cutoff = now - timedelta(days=30)
        run = self.make_run(self.version, status='succeeded')
        at_event = make_event(run, 1, cutoff)
        older_event = make_event(run, 2, cutoff - timedelta(microseconds=1))
        at_span = make_span(run, cutoff, 'at')
        older_span = make_span(run, cutoff - timedelta(microseconds=1), 'older')

        result = purge_traces(now=now)

        self.assertTrue(AgentRunEvent.objects.filter(pk=at_event.pk).exists())
        self.assertTrue(AgentTraceSpan.objects.filter(pk=at_span.pk).exists())
        self.assertFalse(AgentRunEvent.objects.filter(pk=older_event.pk).exists())
        self.assertFalse(AgentTraceSpan.objects.filter(pk=older_span.pk).exists())
        self.assertEqual(result['events_deleted'], 1)
        self.assertEqual(result['spans_deleted'], 1)
        run.refresh_from_db()
        self.assertIsNone(run.trace_purged_at)

    def test_other_models_untouched_and_idempotent(self):
        now = timezone.now()
        old_ts = now - timedelta(days=60)
        run = self.make_run(self.version, status='succeeded')
        event = make_event(run, 1, old_ts)
        span = make_span(run, old_ts, 'old')
        audit = AgentAuditLog.objects.create(
            company=self.company, run=run, action='guardrail.triggered',
            details={'rule': 'injection_defense'},
        )
        AgentAuditLog.objects.filter(pk=audit.pk).update(created_at=old_ts)
        log = LLMCallLog.objects.create(
            provider='fake', model='m', purpose='agent_builder',
            correlation_id='retention-llm-log',
        )
        LLMCallLog.objects.filter(pk=log.pk).update(created_at=old_ts)
        graph_id = self.version.graph_id

        first = purge_traces(now=now)

        self.assertEqual(first['runs_marked'], 1)
        self.assertFalse(AgentRunEvent.objects.filter(pk=event.pk).exists())
        self.assertFalse(AgentTraceSpan.objects.filter(pk=span.pk).exists())
        run.refresh_from_db()
        self.assertEqual(run.trace_purged_at, now)
        self.assertTrue(AgentAuditLog.objects.filter(pk=audit.pk).exists())
        self.assertTrue(LLMCallLog.objects.filter(pk=log.pk).exists())
        self.assertTrue(AgentGraphVersion.objects.filter(pk=self.version.pk).exists())
        self.assertTrue(AgentRun.objects.filter(pk=run.pk).exists())

        second = purge_traces(now=now + timedelta(days=1))
        self.assertEqual(second['events_deleted'], 0)
        self.assertEqual(second['spans_deleted'], 0)
        self.assertEqual(second['runs_marked'], 0)
        run.refresh_from_db()
        self.assertEqual(run.trace_purged_at, now)
        self.assertTrue(AgentGraphVersion.objects.filter(graph_id=graph_id).exists())

    def test_celery_task_runs_purge(self):
        now = timezone.now()
        run = self.make_run(self.version, status='succeeded')
        old_event = make_event(run, 1, now - timedelta(days=45))
        outcome = tasks.purge_traces()
        self.assertGreaterEqual(outcome['events_deleted'], 1)
        self.assertFalse(AgentRunEvent.objects.filter(pk=old_event.pk).exists())
        run.refresh_from_db()
        self.assertIsNotNone(run.trace_purged_at)

    def test_new_event_after_purge_clears_outdated_marker(self):
        now = timezone.now()
        run = self.make_run(self.version, status='paused_human')
        make_event(run, 1, now - timedelta(days=45))
        purge_traces(now=now)
        run.refresh_from_db()
        self.assertIsNotNone(run.trace_purged_at)
        # Возобновление/новая запись трассы (human.decision, шаг воркера):
        # пометка «трасса очищена» устарела и снимается.
        append_events(run.pk, [{
            'type': 'human.decision', 'node_id': None,
            'payload': {'decision': 'approve'},
        }])
        run.refresh_from_db()
        self.assertIsNone(run.trace_purged_at)
        self.assertTrue(
            AgentRunEvent.objects.filter(run_id=run.pk, seq=1).exists(),
        )
        # Следующая очистка удаляет и новое событие — пометка ставится снова.
        purge_traces(now=now + timedelta(days=31))
        run.refresh_from_db()
        self.assertIsNotNone(run.trace_purged_at)


class PurgedMarkerApiTests(APITestBase):
    def test_purged_run_marked_in_api_and_page(self):
        run = self.make_run(self.make_graph(), status='succeeded')
        now = timezone.now()
        AgentRun.objects.filter(pk=run.pk).update(trace_purged_at=now)
        detail = self.get_api('api-run-detail', run.pk).json()['run']
        self.assertIsNotNone(detail['trace_purged_at'])
        trace = self.get_api('api-run-trace', run.pk).json()
        self.assertIsNotNone(trace['run']['trace_purged_at'])
        self.assertEqual(trace['events'], [])
        self.assertEqual(trace['spans'], [])
        page = self.client.get(
            reverse('agent_builder:run-detail', args=[run.pk]),
        ).content.decode('utf-8')
        self.assertIn('data-role="run-trace-purged"', page)
        self.assertIn('Трасса очищена по сроку хранения', page)

    def test_live_run_has_no_purged_marker(self):
        run = self.make_run(self.make_graph(), status='succeeded')
        detail = self.get_api('api-run-detail', run.pk).json()['run']
        self.assertIsNone(detail['trace_purged_at'])
        page = self.client.get(
            reverse('agent_builder:run-detail', args=[run.pk]),
        ).content.decode('utf-8')
        self.assertNotIn('data-role="run-trace-purged"', page)
