"""Тесты тонкого API (волна 6, шаг 6.5): HTTP-запрос не вызывает LLM/инструменты.

Постановка Celery-задачи ``execute_run.delay`` замокана (eager не исполняет
задачу в запросе); LLM-адаптер, фабрика провайдера и реестр инструментов —
моки с проверкой «не вызывались». Планирование — только через
``transaction.on_commit`` в сервисе.
"""

from __future__ import annotations

from unittest.mock import patch

from agent_builder.models import AgentRun
from agent_builder.services.events import append_events
from agent_builder.tests.api_helpers import APITestBase
from agent_builder.tests.graph_helpers import linear_graph


class ThinAPITests(APITestBase):
    def test_create_run_http_does_not_call_llm_or_tools(self):
        graph = self.make_graph()
        version = graph.versions.get()
        with patch('agent_builder.adapters.llm.call_llm') as call_llm, patch(
            'agent_builder.adapters.llm.get_llm_provider',
        ) as provider, patch(
            'agent_builder.services.execution.build_default_tools',
        ) as exec_tools, patch(
            'agent_builder.adapters.tools.registry.build_default_tools',
        ) as registry_tools:
            resp = self.post_api('api-runs', {
                'graph_version': version.pk, 'input': {'query': 'x'},
            })
            self.assertEqual(resp.status_code, 201, resp.content[:400])
            call_llm.assert_not_called()
            provider.assert_not_called()
            exec_tools.assert_not_called()
            registry_tools.assert_not_called()
            self.assertEqual(self.delay.call_count, 0)
            run = AgentRun.objects.get()
            self.assertEqual(run.status, 'queued')
            self.assertIsNone(run.started_at)
            self.assertEqual(run.events.count(), 0)

    def test_create_run_schedules_through_on_commit(self):
        graph = self.make_graph()
        version = graph.versions.get()
        with patch('agent_builder.tasks.execute_run.delay') as delay:
            with self.captureOnCommitCallbacks(execute=True) as callbacks:
                resp = self.post_api('api-runs', {
                    'graph_version': version.pk, 'input': {},
                })
            self.assertEqual(resp.status_code, 201, resp.content[:400])
            run = AgentRun.objects.get()
            delay.assert_called_once_with(run.pk)
            self.assertEqual(len(callbacks), 1)
            self.assertEqual(run.status, 'queued')

    def test_read_endpoints_do_not_call_llm_or_tools(self):
        graph = self.make_graph()
        run = self.make_run(graph, input={'query': 'x'})
        append_events(run.pk, [{'type': 'run.started', 'payload': {}}])
        with patch('agent_builder.adapters.llm.call_llm') as call_llm, patch(
            'agent_builder.adapters.llm.get_llm_provider',
        ) as provider, patch(
            'agent_builder.services.execution.build_default_tools',
        ) as build_tools:
            reads = [
                ('api-graphs', ()),
                ('api-graph-detail', (graph.pk,)),
                ('api-graph-versions', (graph.pk,)),
                ('api-graph-version', (graph.pk, 1)),
                ('api-graph-export', (graph.pk,)),
                ('api-runs', ()),
                ('api-run-detail', (run.pk,)),
                ('api-run-events', (run.pk,)),
                ('api-run-trace', (run.pk,)),
            ]
            for name, args in reads:
                resp = self.get_api(name, *args)
                self.assertEqual(resp.status_code, 200, (name, resp.content[:200]))
            resp = self.post_api('api-validate', {'graph_json': linear_graph()})
            self.assertEqual(resp.status_code, 200)
            call_llm.assert_not_called()
            provider.assert_not_called()
            build_tools.assert_not_called()
            self.assertEqual(self.delay.call_count, 0)

    def test_writes_without_execution_do_not_call_llm(self):
        graph = self.make_graph()
        run = self.make_run(graph)
        with patch('agent_builder.adapters.llm.call_llm') as call_llm, patch(
            'agent_builder.services.execution.build_default_tools',
        ) as build_tools:
            resp = self.post_api('api-run-cancel', None, run.pk)
            self.assertEqual(resp.status_code, 200, resp.content[:300])
            resp = self.post_api('api-graph-versions', {
                'graph_json': linear_graph(), 'base_version': 1,
            }, graph.pk)
            self.assertEqual(resp.status_code, 201, resp.content[:300])
            resp = self.post_api('api-import', {'graph': linear_graph()})
            self.assertEqual(resp.status_code, 201, resp.content[:300])
            call_llm.assert_not_called()
            build_tools.assert_not_called()
            self.assertEqual(self.delay.call_count, 0)
