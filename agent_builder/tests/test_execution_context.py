"""Тесты контекста внешнего запуска (К7, волна 2.1A, задачи 1.4–1.5).

* доменный ``ExecutionContext``: допустимые source — только ``sod``/``gip``;
* реестр инструментов: инструмент с ``sources=('gip',)`` доступен только при
  ``source='gip'`` (и в ``names()``/``specs()``, и в ``get()``/``require()``);
* исполнение: контекст запуска доходит до реестра и ``RuntimeEngine``;
  неизвестный source в БД → запуск ``failed``/``invalid_context``;
* внутренний API: необязательный ``context`` сохраняется, неизвестный source →
  422 ``validation_error`` без запуска; запуск без контекста — ``source='sod'``.
"""

from __future__ import annotations

from unittest.mock import patch

from django.test import SimpleTestCase

from agent_builder.adapters.tools.registry import (
    ToolRegistry,
    build_default_tools,
)
from agent_builder.domain.runtime import (
    ALLOWED_SOURCES,
    SOURCE_GIP,
    SOURCE_SOD,
    ExecutionContext,
    ExecutionContextError,
    tool_allowed_for_source,
)
from agent_builder.models import AgentRun
from agent_builder.services import create_run, execute_run
from agent_builder.services import execution as execution_module
from agent_builder.services.errors import InvalidContextError
from agent_builder.tests.api_helpers import APITestBase
from agent_builder.tests.runtime_helpers import graph_tool
from agent_builder.tests.service_helpers import (
    FakeTool,
    ServiceTestBase,
    registry_with,
)

RUN_SUMMARY_KEYS = {
    'id', 'status', 'graph_id', 'graph_version', 'project', 'input', 'output',
    'error_code', 'error_message', 'tokens_in', 'tokens_out', 'cost_estimate',
    'trace_purged_at', 'cancel_requested', 'created_by', 'created_at',
    'started_at', 'finished_at',
}


class GipOnlyTool(FakeTool):
    """Фиктивный GIP-инструмент: объявляет доступ только для source='gip'."""

    name = 'gip_tool'
    description = 'fake gip tool'
    sources = ('gip',)


class ExecutionContextDomainTests(SimpleTestCase):
    def test_allowed_sources_are_sod_and_gip(self):
        self.assertEqual(tuple(ALLOWED_SOURCES), ('sod', 'gip'))
        self.assertEqual(SOURCE_SOD, 'sod')
        self.assertEqual(SOURCE_GIP, 'gip')

    def test_default_context_is_sod_without_external_ids(self):
        ctx = ExecutionContext()
        self.assertEqual(ctx.source, 'sod')
        self.assertFalse(ctx.is_external)
        self.assertIsNone(ctx.project_external_id)
        self.assertIsNone(ctx.actor_external_id)
        self.assertIsNone(ctx.on_behalf_of)

    def test_gip_context_keeps_all_fields(self):
        ctx = ExecutionContext(
            source='gip', project_external_id='gip-proj-1',
            actor_external_id='user-uuid-1', on_behalf_of='ivan@example.com',
        )
        self.assertTrue(ctx.is_external)
        self.assertEqual(ctx.to_dict(), {
            'source': 'gip', 'project_external_id': 'gip-proj-1',
            'actor_external_id': 'user-uuid-1',
            'on_behalf_of': 'ivan@example.com',
        })

    def test_unknown_source_rejected(self):
        with self.assertRaises(ExecutionContextError):
            ExecutionContext(source='other')
        with self.assertRaises(ValueError):
            ExecutionContext(source='gip ')

    def test_non_string_or_missing_source_rejected(self):
        for bad in (None, 1, ['gip'], True):
            with self.assertRaises(ExecutionContextError):
                ExecutionContext(source=bad)

    def test_text_fields_must_be_strings_or_null_and_bounded(self):
        with self.assertRaises(ExecutionContextError):
            ExecutionContext(source='gip', project_external_id=123)
        with self.assertRaises(ExecutionContextError):
            ExecutionContext(source='gip', actor_external_id=['x'])
        with self.assertRaises(ExecutionContextError):
            ExecutionContext(source='gip', project_external_id='p' * 101)
        with self.assertRaises(ExecutionContextError):
            ExecutionContext(source='gip', actor_external_id='a' * 101)
        with self.assertRaises(ExecutionContextError):
            ExecutionContext(source='gip', on_behalf_of='o' * 256)

    def test_from_data_defaults_and_values(self):
        self.assertEqual(ExecutionContext.from_data(None).source, 'sod')
        self.assertEqual(ExecutionContext.from_data({}).source, 'sod')
        ctx = ExecutionContext.from_data({'source': 'gip', 'actor_external_id': 'u-1'})
        self.assertEqual(ctx.source, 'gip')
        self.assertEqual(ctx.actor_external_id, 'u-1')
        self.assertIsNone(ctx.project_external_id)

    def test_from_data_rejects_unknown_fields_and_non_object(self):
        with self.assertRaises(ExecutionContextError):
            ExecutionContext.from_data({'source': 'gip', 'company_id': 2})
        with self.assertRaises(ExecutionContextError):
            ExecutionContext.from_data(['gip'])
        with self.assertRaises(ExecutionContextError):
            ExecutionContext.from_data({'source': 'unknown'})

    def test_allows_tool_by_source(self):
        neutral = FakeTool()
        gip_tool = GipOnlyTool()
        self.assertTrue(tool_allowed_for_source(neutral, 'sod'))
        self.assertTrue(tool_allowed_for_source(neutral, 'gip'))
        self.assertTrue(tool_allowed_for_source(gip_tool, 'gip'))
        self.assertFalse(tool_allowed_for_source(gip_tool, 'sod'))
        self.assertTrue(ExecutionContext(source='gip').allows_tool(gip_tool))
        self.assertFalse(ExecutionContext(source='sod').allows_tool(gip_tool))
        self.assertTrue(ExecutionContext().allows_tool(neutral))


class ToolRegistrySourceFilterTests(SimpleTestCase):
    def test_registry_for_source_filters_gip_tools(self):
        registry = ToolRegistry([FakeTool(), GipOnlyTool()])
        sod = registry.for_source('sod')
        gip = registry.for_source('gip')
        self.assertEqual(sod.names(), ('calc',))
        self.assertEqual(gip.names(), ('calc', 'gip_tool'))
        self.assertNotIn('gip_tool', sod)
        self.assertIsNone(sod.get('gip_tool'))
        with self.assertRaises(ValueError):
            sod.require('gip_tool')
        self.assertNotIn('gip_tool', [spec['name'] for spec in sod.specs()])
        self.assertIn('gip_tool', [spec['name'] for spec in gip.specs()])
        # исходный реестр не change: фильтрация возвращает копию
        self.assertEqual(registry.names(), ('calc', 'gip_tool'))

    def test_build_default_tools_filters_extras_by_source(self):
        sod = build_default_tools(extra_tools=[GipOnlyTool()])
        gip = build_default_tools(extra_tools=[GipOnlyTool()], source='gip')
        self.assertNotIn('gip_tool', sod.names())
        self.assertEqual(sod.names(), ('calculator', 'search_project_documents', 'http_request'))
        self.assertIn('gip_tool', gip.names())
        self.assertNotIn('gip_tool', [spec['name'] for spec in sod.specs()])
        self.assertIn('gip_tool', [spec['name'] for spec in gip.specs()])


class ExecutionContextServiceTests(ServiceTestBase):
    def test_create_run_saves_context_and_defaults_to_sod(self):
        version = self.make_version(graph_tool('calc'))
        run = create_run(version, input={}, user=self.user, company=self.company)
        self.assertEqual(run.source, 'sod')
        self.assertIsNone(run.project_external_id)
        self.assertIsNone(run.actor_external_id)
        self.assertIsNone(run.on_behalf_of)
        gip_run = create_run(
            version, input={}, user=self.user, company=self.company,
            context={
                'source': 'gip', 'project_external_id': 'gip-proj-1',
                'actor_external_id': 'user-uuid-1', 'on_behalf_of': 'ivan@example.com',
            },
        )
        gip_run.refresh_from_db()
        self.assertEqual(gip_run.source, 'gip')
        self.assertEqual(gip_run.project_external_id, 'gip-proj-1')
        self.assertEqual(gip_run.actor_external_id, 'user-uuid-1')
        self.assertEqual(gip_run.on_behalf_of, 'ivan@example.com')

    def test_create_run_invalid_context_422_and_no_run(self):
        version = self.make_version(graph_tool('calc'))
        with self.assertRaises(InvalidContextError) as ctx:
            create_run(
                version, input={}, user=self.user, company=self.company,
                context={'source': 'martian'},
            )
        self.assertEqual(ctx.exception.http_status, 422)
        self.assertEqual(ctx.exception.code, 'validation_error')
        self.assertEqual(ctx.exception.issues[0]['path'], 'context.source')
        self.assertEqual(AgentRun.objects.count(), 0)

    def test_execution_context_reaches_registry_and_engine(self):
        version = self.make_version(graph_tool('calc'))
        run = self.make_run(
            version, source='gip', project_external_id='gip-proj-1',
            actor_external_id='user-uuid-1', on_behalf_of='ivan@example.com',
        )
        fake_tool = FakeTool()
        captured = {}
        real_engine = execution_module.RuntimeEngine

        def engine_factory(graph_json, **kwargs):
            captured.update(kwargs)
            return real_engine(graph_json, **kwargs)

        with patch(
            'agent_builder.services.execution.build_default_tools',
            return_value=registry_with(fake_tool),
        ) as tools_factory:
            with patch.object(
                execution_module, 'RuntimeEngine', side_effect=engine_factory,
            ):
                result = execute_run(run.pk)
        self.assertEqual(result.status, 'succeeded')
        self.assertEqual(tools_factory.call_args.kwargs['source'], 'gip')
        context = captured['context']
        self.assertEqual(context.source, 'gip')
        self.assertEqual(context.project_external_id, 'gip-proj-1')
        self.assertEqual(context.actor_external_id, 'user-uuid-1')
        self.assertEqual(context.on_behalf_of, 'ivan@example.com')
        self.assertEqual(len(fake_tool.calls), 1)

    def test_sod_run_passes_sod_source_by_default(self):
        version = self.make_version(graph_tool('calc'))
        run = self.make_run(version)
        with patch(
            'agent_builder.services.execution.build_default_tools',
            return_value=registry_with(FakeTool()),
        ) as tools_factory:
            result = execute_run(run.pk)
        self.assertEqual(result.status, 'succeeded')
        self.assertEqual(tools_factory.call_args.kwargs['source'], 'sod')

    def test_unknown_source_in_run_fails_with_invalid_context(self):
        version = self.make_version(graph_tool('calc'))
        run = self.make_run(version)
        AgentRun.objects.filter(pk=run.pk).update(source='martian')
        result = execute_run(run.pk)
        self.assertEqual(result.status, 'failed')
        self.assertEqual(result.error_code, 'invalid_context')

    def _run_tool_node_with_gip_tool_available(self, source):
        version = self.make_version(graph_tool('gip_tool'))
        run = self.make_run(version, source=source)

        def real_registry(**kwargs):
            return build_default_tools(extra_tools=[GipOnlyTool()], **kwargs)

        with patch(
            'agent_builder.services.execution.build_default_tools',
            side_effect=real_registry,
        ):
            result = execute_run(run.pk)
        return result

    def test_gip_tool_filtered_out_for_sod_execution(self):
        result = self._run_tool_node_with_gip_tool_available('sod')
        self.assertEqual(result.status, 'succeeded')
        record = result.state['tool_results'][-1]
        self.assertEqual(record['tool_name'], 'gip_tool')
        self.assertFalse(record['ok'])
        self.assertEqual(record['error_code'], 'tool_unavailable')

    def test_gip_tool_available_for_gip_execution(self):
        result = self._run_tool_node_with_gip_tool_available('gip')
        self.assertEqual(result.status, 'succeeded')
        record = result.state['tool_results'][-1]
        self.assertEqual(record['tool_name'], 'gip_tool')
        self.assertTrue(record['ok'])
        self.assertIsNone(record['error_code'])


class ExecutionContextAPITests(APITestBase):
    def test_create_run_without_context_defaults_sod(self):
        graph = self.make_graph()
        version = graph.versions.get()
        resp = self.post_api('api-runs', {'graph_version': version.pk, 'input': {}})
        self.assertEqual(resp.status_code, 201, resp.content[:400])
        run = AgentRun.objects.get(pk=resp.json()['run']['id'])
        self.assertEqual(run.source, 'sod')
        self.assertIsNone(run.project_external_id)
        self.assertEqual(set(resp.json()['run']), RUN_SUMMARY_KEYS)

    def test_create_run_with_gip_context_stored(self):
        graph = self.make_graph()
        version = graph.versions.get()
        resp = self.post_api('api-runs', {
            'graph_version': version.pk, 'input': {'query': 'x'},
            'context': {
                'source': 'gip', 'project_external_id': 'gip-proj-1',
                'actor_external_id': 'user-uuid-1',
                'on_behalf_of': 'ivan@example.com',
            },
        })
        self.assertEqual(resp.status_code, 201, resp.content[:400])
        run = AgentRun.objects.get(pk=resp.json()['run']['id'])
        self.assertEqual(run.source, 'gip')
        self.assertEqual(run.project_external_id, 'gip-proj-1')
        self.assertEqual(run.actor_external_id, 'user-uuid-1')
        self.assertEqual(run.on_behalf_of, 'ivan@example.com')
        self.assertEqual(set(resp.json()['run']), RUN_SUMMARY_KEYS)

    def test_create_run_unknown_source_422_no_run(self):
        graph = self.make_graph()
        version = graph.versions.get()
        resp = self.post_api('api-runs', {
            'graph_version': version.pk, 'input': {},
            'context': {'source': 'martian'},
        })
        data = self.assert_error(resp, 422, 'validation_error')
        self.assertEqual(data['issues'][0]['path'], 'context.source')
        self.assertEqual(AgentRun.objects.count(), 0)
        self.assertEqual(self.delay.call_count, 0)

    def test_create_run_context_not_object_400(self):
        graph = self.make_graph()
        version = graph.versions.get()
        resp = self.post_api('api-runs', {
            'graph_version': version.pk, 'context': ['gip'],
        })
        self.assert_error(resp, 400, 'invalid_request')
        self.assertEqual(AgentRun.objects.count(), 0)

    def test_create_run_context_too_long_422(self):
        graph = self.make_graph()
        version = graph.versions.get()
        resp = self.post_api('api-runs', {
            'graph_version': version.pk,
            'context': {'source': 'gip', 'project_external_id': 'p' * 101},
        })
        self.assert_error(resp, 422, 'validation_error')
        self.assertEqual(AgentRun.objects.count(), 0)

    def test_create_run_context_unknown_field_422(self):
        graph = self.make_graph()
        version = graph.versions.get()
        resp = self.post_api('api-runs', {
            'graph_version': version.pk,
            'context': {'source': 'gip', 'company_id': self.other_company.pk},
        })
        self.assert_error(resp, 422, 'validation_error')
        self.assertEqual(AgentRun.objects.count(), 0)
