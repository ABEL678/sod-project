"""Общие заготовки тестов сервисов запусков agent_builder (волна 5B).

Без сети и реальных LLM/инструментов: ``fake_llm`` подменяет
``adapters.llm.call_llm``, ``FakeTool`` — инструмент в ``ToolRegistry``.
"""

from types import SimpleNamespace

from django.contrib.auth.models import User
from django.test import TestCase

from agent_builder.adapters.tools.registry import ToolRegistry
from agent_builder.models import AgentGraph, AgentGraphVersion, AgentRun
from agent_builder.ports.tool import Tool, ToolResult
from storage.domain.models import Company


class FakeTool(Tool):
    """Фейковый инструмент: фиксирует вызовы и отдаёт заранее заданные результаты."""

    name = 'calc'
    description = 'fake tool'
    input_schema = {'type': 'object', 'additionalProperties': True}
    idempotent = False
    dangerous = False
    requires_approval = False
    timeout_ms = 5000

    def __init__(self, results=None, on_call=None):
        self.results = list(results or [])
        self.calls = []
        self.on_call = on_call

    def call(self, arguments, *, timeout_ms=None):
        self.calls.append({'arguments': dict(arguments), 'timeout_ms': timeout_ms})
        if self.on_call is not None:
            self.on_call()
        if self.results:
            result = self.results.pop(0)
            if isinstance(result, Exception):
                raise result
            return result
        return ToolResult.success({'result': 42}, duration_ms=1)


def registry_with(*tools):
    """``ToolRegistry`` из фейковых инструментов (подмена build_default_tools)."""
    return ToolRegistry(list(tools))


def fake_llm(replies, calls=None, *, tokens=(10, 5), cost=None):
    """Фейковый ``call_llm``: очередь ответов (str/Exception/dict/SimpleNamespace)."""
    queue = list(replies)
    calls = calls if calls is not None else []

    def _call(messages, *, company=None, model=None, json_mode=False, **kwargs):
        calls.append({
            'messages': [dict(item) for item in messages],
            'company': company,
            'model': model,
            'json_mode': json_mode,
            'kwargs': kwargs,
        })
        if not queue:
            raise AssertionError('fake_llm: очередь ответов исчерпана.')
        reply = queue.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, dict):
            return SimpleNamespace(**reply)
        return SimpleNamespace(
            text=reply,
            model=model or 'company-model',
            prompt_tokens=tokens[0],
            completion_tokens=tokens[1],
            cost_estimate=cost,
            cost_status='ok' if cost is not None else 'unknown',
        )

    return _call, calls


class ServiceTestBase(TestCase):
    """Компании A/B, пользователь, граф-версия и запуск."""

    def setUp(self):
        self.company = Company.objects.create(name='Компания A')
        self.other_company = Company.objects.create(name='Компания B')
        self.user = User.objects.create_user(username='runner', password='x')

    def make_version(self, graph, *, company=None, project=None):
        company = company or self.company
        graph_obj = AgentGraph.objects.create(
            company=company, name=str(graph.get('name') or 'Граф'),
            mode=str(graph.get('mode') or 'workflow'), created_by=self.user,
            project=project,
        )
        return AgentGraphVersion.objects.create(
            graph=graph_obj, version=1, graph_json=graph, created_by=self.user,
        )

    def make_run(self, version, *, status=AgentRun.Status.QUEUED, **kwargs):
        defaults = {
            'graph_version': version,
            'company': version.graph.company,
            'created_by': self.user,
            'input': {'query': 'привет'},
            'state': {},
        }
        defaults.update(kwargs)
        return AgentRun.objects.create(status=status, **defaults)

    def event_rows(self, run):
        return list(run.events.order_by('seq').values('seq', 'type', 'payload'))

    def event_types(self, run):
        return [row['type'] for row in self.event_rows(run)]
