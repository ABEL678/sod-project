"""Спаны трассы: узлы, LLM, инструменты, токены и иерархия (волна 8, шаг 8.2).

Проверяют: спан узла открывается ``node.started`` и закрывается
``node.finished`` (длительность/статус); LLM- и инструментальные спаны —
дети спана своего узла (в цикле agent — тоже, через несколько шагов);
сумма токенов запуска равна сумме по LLM-спанам и сумме ``token.usage``;
ошибки LLM/инструмента дают спан ``status='error'`` без утечки секретов.
LLM/инструменты — fake, сеть не используется.
"""

from unittest.mock import patch

from agent_builder.adapters.llm import LLMProviderError
from agent_builder.models import AgentTraceSpan
from agent_builder.ports.tool import ToolResult
from agent_builder.services import execute_run
from agent_builder.tests.graph_helpers import edge, make_graph, node, valid_settings
from agent_builder.tests.runtime_helpers import graph_agent
from agent_builder.tests.service_helpers import (
    FakeTool,
    ServiceTestBase,
    fake_llm,
    registry_with,
)


def graph_llm_tool(arguments=None):
    return make_graph(
        [
            node('start', 'start'),
            node('llm', 'llm', model='m-1', prompt='Посчитай.'),
            node(
                'tool', 'tool', tool_name='calc',
                input_schema={'type': 'object'},
                arguments=arguments if arguments is not None else {'a': 2},
                dangerous=False, requires_approval=False, idempotent=False,
            ),
            node('end', 'end'),
        ],
        [
            edge('e1', 'start', 'llm'),
            edge('e2', 'llm', 'tool'),
            edge('e3', 'tool', 'end'),
        ],
        settings=valid_settings(),
    )


class SpansCompleteTests(ServiceTestBase):
    def _execute(self, graph, replies, tool_results, *, tokens=(12, 7)):
        version = self.make_version(graph)
        run = self.make_run(version)
        fake, calls = fake_llm(replies, tokens=tokens)
        fake_tool = FakeTool(results=tool_results)
        with patch('agent_builder.adapters.llm.call_llm', fake):
            with patch(
                'agent_builder.services.execution.build_default_tools',
                return_value=registry_with(fake_tool),
            ):
                result = execute_run(run.pk)
        return result, calls, fake_tool

    def test_workflow_spans_hierarchy_tokens_durations_and_meta(self):
        result, _calls, _tool = self._execute(
            graph_llm_tool(), ['Черновик'], [ToolResult.success({'result': 42})],
        )
        self.assertEqual(result.status, 'succeeded')
        spans = list(AgentTraceSpan.objects.filter(run=result).order_by('pk'))
        nodes = {
            span.node_id: span for span in spans
            if span.kind == AgentTraceSpan.Kind.NODE
        }
        self.assertEqual(set(nodes), {'start', 'llm', 'tool', 'end'})
        llm_spans = [s for s in spans if s.kind == AgentTraceSpan.Kind.LLM]
        tool_spans = [s for s in spans if s.kind == AgentTraceSpan.Kind.TOOL]
        self.assertEqual(len(llm_spans), 1)
        self.assertEqual(len(tool_spans), 1)
        llm_span, tool_span = llm_spans[0], tool_spans[0]
        # parent/children: LLM и инструмент — дети спана своего узла
        self.assertEqual(llm_span.parent_id, nodes['llm'].pk)
        self.assertEqual(tool_span.parent_id, nodes['tool'].pk)
        self.assertEqual(
            list(nodes['llm'].children.values_list('pk', flat=True)), [llm_span.pk],
        )
        self.assertEqual(
            list(nodes['tool'].children.values_list('pk', flat=True)), [tool_span.pk],
        )
        for span in nodes.values():
            self.assertIsNone(span.parent_id)
            self.assertEqual(span.status, 'ok')
            self.assertIsNotNone(span.duration_ms)
            self.assertIsNotNone(span.ended_at)
        # LLM-спан: модель, токены, длительность, статус
        self.assertEqual(llm_span.model, 'm-1')
        self.assertEqual(llm_span.tokens_in, 12)
        self.assertEqual(llm_span.tokens_out, 7)
        self.assertEqual(llm_span.status, 'ok')
        self.assertIsNotNone(llm_span.duration_ms)
        # Инструментальный спан: имя, длительность, статус, маскированные мета
        self.assertEqual(tool_span.name, 'calc')
        self.assertEqual(tool_span.status, 'ok')
        self.assertIsNotNone(tool_span.duration_ms)
        self.assertEqual(tool_span.model, '')
        self.assertEqual(tool_span.meta['arguments'], {'a': 2})
        self.assertEqual(tool_span.meta['output'], {'result': 42})
        # Сумма токенов запуска = сумма по LLM-спанам = сумма token.usage
        self.assertEqual(result.tokens_in, sum(s.tokens_in for s in llm_spans))
        self.assertEqual(result.tokens_out, sum(s.tokens_out for s in llm_spans))
        self.assertEqual(
            sum(s.tokens_in for s in llm_spans),
            sum(
                event.payload['prompt_tokens'] for event in result.events.all()
                if event.type == 'token.usage'
            ),
        )
        self.assertEqual(
            sum(s.tokens_out for s in llm_spans),
            sum(
                event.payload['completion_tokens'] for event in result.events.all()
                if event.type == 'token.usage'
            ),
        )

    def test_agent_loop_spans_nested_under_one_node_span(self):
        graph = graph_agent(tools=('calc',), settings=valid_settings())
        result, _calls, _tool = self._execute(
            graph,
            [
                '{"action": "tool", "tool": "calc", "arguments": {"a": 1}}',
                '{"action": "finish", "answer": "готово"}',
            ],
            [ToolResult.success({'result': 42})],
            tokens=(10, 5),
        )
        self.assertEqual(result.status, 'succeeded')
        spans = list(AgentTraceSpan.objects.filter(run=result).order_by('pk'))
        agent_node = [
            s for s in spans
            if s.kind == AgentTraceSpan.Kind.NODE and s.node_id == 'agent'
        ]
        self.assertEqual(len(agent_node), 1)
        agent_node = agent_node[0]
        llm_spans = [s for s in spans if s.kind == AgentTraceSpan.Kind.LLM]
        tool_spans = [s for s in spans if s.kind == AgentTraceSpan.Kind.TOOL]
        self.assertEqual(len(llm_spans), 2)
        self.assertEqual(len(tool_spans), 1)
        for span in llm_spans + tool_spans:
            self.assertEqual(span.parent_id, agent_node.pk)
        self.assertEqual(agent_node.children.count(), 3)
        self.assertIsNotNone(agent_node.duration_ms)
        self.assertIsNotNone(agent_node.ended_at)
        # Сумма токенов запуска (2 LLM-вызова по 10/5) равна сумме по спанам
        self.assertEqual(result.tokens_in, 20)
        self.assertEqual(result.tokens_out, 10)
        self.assertEqual(result.tokens_in, sum(s.tokens_in for s in llm_spans))
        self.assertEqual(result.tokens_out, sum(s.tokens_out for s in llm_spans))
        self.assertEqual(result.tokens_in + result.tokens_out, 30)

    def test_tool_error_span_status_and_masked_error(self):
        result, _calls, _tool = self._execute(
            graph_llm_tool(),
            ['Черновик'],
            [ToolResult.failure('tool_error', 'boom Bearer sk-tool-secret-123456')],
        )
        self.assertEqual(result.status, 'succeeded')
        tool_span = AgentTraceSpan.objects.get(
            run=result, kind=AgentTraceSpan.Kind.TOOL,
        )
        self.assertEqual(tool_span.status, 'error')
        self.assertEqual(tool_span.meta['error_code'], 'tool_error')
        self.assertIn('***', tool_span.meta['error_message'])
        self.assertNotIn('sk-tool-secret-123456', str(tool_span.meta))
        node_span = AgentTraceSpan.objects.get(
            run=result, kind=AgentTraceSpan.Kind.NODE, node_id='tool',
        )
        self.assertEqual(node_span.status, 'error')
        self.assertIsNotNone(node_span.duration_ms)

    def test_llm_error_span_parent_and_status(self):
        version = self.make_version(graph_llm_tool())
        run = self.make_run(version)
        fake, _calls = fake_llm([LLMProviderError('провайдер недоступен: таймаут')])
        with patch('agent_builder.adapters.llm.call_llm', fake):
            result = execute_run(run.pk)
        self.assertEqual(result.status, 'failed')
        llm_span = AgentTraceSpan.objects.get(
            run=result, kind=AgentTraceSpan.Kind.LLM,
        )
        node_span = AgentTraceSpan.objects.get(
            run=result, kind=AgentTraceSpan.Kind.NODE, node_id='llm',
        )
        self.assertEqual(llm_span.status, 'error')
        self.assertEqual(llm_span.meta, {'error': True})
        self.assertEqual(llm_span.parent_id, node_span.pk)
        self.assertEqual(node_span.status, 'error')
        self.assertIsNotNone(llm_span.duration_ms)
        self.assertEqual(
            sum(s.tokens_in + s.tokens_out for s in AgentTraceSpan.objects.filter(
                run=result, kind=AgentTraceSpan.Kind.LLM,
            )),
            result.tokens_in + result.tokens_out,
        )
