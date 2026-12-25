"""Приватность трасс (волна 8, шаг 8.3).

Проверяют по содержимому БД (все поля ``AgentRunEvent``, ``AgentTraceSpan``,
``AgentAuditLog``, ``LLMCallLog``) и по ответам API ``/runs/<id>/``,
``/events/``, ``/trace/`` и странице детальной трассы: исходные секреты
(``Authorization: Bearer ...``, ``api_key``, Fernet ``gAAAA…``) и уникальные
маркеры текста промпта/ответа LLM не сохраняются и не отдаются; маскированные
версии (``***``) присутствуют. Тексты промптов/ответов LLM не попадают в
события/спаны/аудит/журнал вызовов LLM (только метаданные). Сети и реальных
LLM/инструментов нет: fake-адаптер и fake-провайдер.
"""

from unittest.mock import patch

from django.urls import reverse

from agent_builder.adapters.llm import LLMProviderError, call_llm
from agent_builder.models import (
    AgentAuditLog,
    AgentRunEvent,
    AgentTraceSpan,
)
from agent_builder.ports.tool import ToolResult
from agent_builder.services import execute_run, resume_run
from agent_builder.tests.api_helpers import APITestBase
from agent_builder.tests.graph_helpers import edge, make_graph, node, valid_settings
from agent_builder.tests.service_helpers import (
    FakeTool,
    fake_llm,
    registry_with,
)
from ai_checks.domain.models import LLMCallLog

PROMPT_MARKER = 'PROMPT_MARKER_UNIQUE_9911'
ANSWER_MARKER = 'ANSWER_MARKER_UNIQUE_8822'
TOOL_BEARER = 'sk-live-TOOLSECRET-1234567890'
TOOL_API_KEY = 'AKIA-PRIV-APIKEY-000111222'
FERNET_SECRET = 'gAAAAABkPrivTestSecretValue1234567890'
TOOL_OUTPUT_SECRET = 'sk-output-secret-55555'
HUMAN_COMMENT_VALUE = 'comment-secret-value-777'
RAW_VALUES = (
    TOOL_BEARER,
    TOOL_API_KEY,
    FERNET_SECRET,
    TOOL_OUTPUT_SECRET,
    HUMAN_COMMENT_VALUE,
    PROMPT_MARKER,
    ANSWER_MARKER,
)


def graph_privacy():
    arguments = {
        'headers': {'Authorization': 'Bearer ' + TOOL_BEARER},
        'api_key': TOOL_API_KEY,
        'fernet': FERNET_SECRET,
        'query': 'ok',
    }
    return make_graph(
        [
            node('start', 'start'),
            node('llm', 'llm', model='m-1',
                 prompt='Секретный системный текст {{query}} ' + PROMPT_MARKER),
            node('hitl', 'human-in-the-loop', message='Подтвердить?',
                 options=['approve', 'reject']),
            node(
                'tool', 'tool', tool_name='calc',
                input_schema={'type': 'object'}, arguments=arguments,
                dangerous=False, requires_approval=False, idempotent=False,
            ),
            node('end', 'end'),
        ],
        [
            edge('e1', 'start', 'llm'),
            edge('e2', 'llm', 'hitl'),
            edge('e3', 'hitl', 'tool'),
            edge('e4', 'tool', 'end'),
        ],
        settings=valid_settings(),
    )


def _strings(value):
    """Все строки JSON-значения (рекурсивно), включая ключи словарей."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from _strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item)
    elif value is not None:
        yield str(value)


def _model_blob(objects):
    return '\n'.join(
        text for obj in objects for text in _strings(
            [getattr(obj, field.attname) for field in obj._meta.fields],
        )
    )


class PrivacyTraceTests(APITestBase):
    def _run(self):
        graph = self.make_graph(graph_json=graph_privacy())
        run = self.make_run(graph, input={'query': 'привет'})
        fake, calls = fake_llm([ANSWER_MARKER], tokens=(8, 4))
        fake_tool = FakeTool(results=[ToolResult.success({
            'echo': 'Authorization: Bearer ' + TOOL_OUTPUT_SECRET,
            'data': 'ok',
            'big': 'x' * 1500,
        })])
        with patch('agent_builder.adapters.llm.call_llm', fake):
            with patch(
                'agent_builder.services.execution.build_default_tools',
                return_value=registry_with(fake_tool),
            ):
                paused = execute_run(run.pk)
                self.assertEqual(paused.status, 'paused_human')
                with patch('agent_builder.tasks.execute_run.delay'):
                    with self.captureOnCommitCallbacks(execute=True):
                        resume_run(
                            run.pk,
                            {'decision': 'approve',
                             'comment': 'согласовано api_key=' + HUMAN_COMMENT_VALUE},
                            actor=self.admin,
                        )
                result = execute_run(run.pk)
        self.assertEqual(result.status, 'succeeded')
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(fake_tool.calls), 1)
        return result

    def test_db_has_no_raw_secrets_or_llm_texts(self):
        result = self._run()
        events = list(AgentRunEvent.objects.filter(run=result))
        spans = list(AgentTraceSpan.objects.filter(run=result))
        audits = list(AgentAuditLog.objects.filter(run=result))
        logs = list(LLMCallLog.objects.all())
        self.assertTrue(events)
        self.assertTrue(spans)
        self.assertTrue(audits)
        self.assertEqual(logs, [])  # fake-адаптер: журнал LLM не писался
        blob = '\n'.join([
            _model_blob(events), _model_blob(spans), _model_blob(audits),
        ])
        for raw in RAW_VALUES:
            self.assertNotIn(raw, blob)
        # Маскированные версии в событиях и спанах присутствуют
        called = [e for e in events if e.type == 'tool.called'][0]
        arguments = called.payload['arguments']
        self.assertEqual(arguments['headers']['Authorization'], '***')
        self.assertEqual(arguments['api_key'], '***')
        self.assertEqual(arguments['fernet'], '***')
        span_tool = [s for s in spans if s.kind == 'tool'][0]
        self.assertEqual(span_tool.meta['arguments']['api_key'], '***')
        self.assertIn('***', span_tool.meta['output']['echo'])
        self.assertIn('truncated', span_tool.meta['output']['big'])
        decision = [e for e in events if e.type == 'human.decision'][0]
        self.assertEqual(
            decision.payload['comment'], 'согласовано api_key=***',
        )
        # LLM-спан: только метаданные (модель/токены/длительность)
        span_llm = [s for s in spans if s.kind == 'llm'][0]
        self.assertEqual(span_llm.model, 'm-1')
        self.assertEqual(span_llm.tokens_in, 8)
        self.assertEqual(span_llm.tokens_out, 4)
        self.assertNotIn(PROMPT_MARKER, str(span_llm.meta))
        self.assertNotIn(ANSWER_MARKER, str(span_llm.meta))
        for event in events:
            if event.type == 'token.usage':
                self.assertEqual(event.payload['model'], 'm-1')
                self.assertEqual(event.payload['prompt_tokens'], 8)

    def test_api_and_detail_page_do_not_leak(self):
        result = self._run()
        detail = self.get_api('api-run-detail', result.pk)
        events = self.get_api('api-run-events', result.pk, limit=500)
        trace = self.get_api('api-run-trace', result.pk)
        page = self.client.get(
            reverse('agent_builder:run-detail', args=[result.pk]),
        )
        for response in (detail, events, trace, page):
            self.assertEqual(response.status_code, 200)
        blobs = [
            detail.content.decode('utf-8'),
            events.content.decode('utf-8'),
            trace.content.decode('utf-8'),
            page.content.decode('utf-8'),
        ]
        for blob in blobs:
            for raw in RAW_VALUES:
                self.assertNotIn(raw, blob)
        for raw in RAW_VALUES:
            self.assertNotIn(raw, events.content.decode('utf-8'))
        self.assertIn('***', events.content.decode('utf-8'))
        self.assertIn('***', trace.content.decode('utf-8'))
        self.assertIn('***', page.content.decode('utf-8'))
        # Токены и модель в ответах есть, текстов промпта/ответа — нет
        trace_data = trace.json()
        self.assertEqual(trace_data['run']['tokens_in'], 8)
        self.assertEqual(trace_data['run']['tokens_out'], 4)
        event_data = events.json()['events']
        types = [item['type'] for item in event_data]
        for expected in ('run.started', 'token.usage', 'tool.called',
                         'tool.result', 'human.requested', 'run.finished'):
            self.assertIn(expected, types)
        self.assertNotIn(PROMPT_MARKER, events.content.decode('utf-8'))
        self.assertNotIn(ANSWER_MARKER, events.content.decode('utf-8'))


class _Resp:
    def __init__(self, text):
        self.text = text
        self.model = 'm-priv'
        self.prompt_tokens = 3
        self.completion_tokens = 4
        self.latency_ms = 5


class _FakeProvider:
    name = 'fake'
    model = 'm-priv'

    def complete(self, messages, *, model=None, json_mode=False):
        return _Resp(ANSWER_MARKER)


class _FailingProvider:
    name = 'fake'
    model = 'm-priv'

    def complete(self, messages, *, model=None, json_mode=False):
        raise RuntimeError('Authorization: Bearer ' + TOOL_BEARER + ' failed')


class LlmCallLogPrivacyTests(APITestBase):
    def test_llm_call_log_keeps_only_metadata(self):
        messages = [{
            'role': 'user',
            'content': PROMPT_MARKER + ' api_key=' + TOOL_API_KEY,
        }]
        result = call_llm(
            messages, company=self.company, model='m-priv', user=self.admin,
            correlation_id='agent-run-privacy', provider=_FakeProvider(),
        )
        self.assertEqual(result.text, ANSWER_MARKER)
        log = LLMCallLog.objects.get(correlation_id='agent-run-privacy')
        blob = _model_blob([log])
        self.assertNotIn(PROMPT_MARKER, blob)
        self.assertNotIn(ANSWER_MARKER, blob)
        self.assertNotIn(TOOL_API_KEY, blob)
        self.assertEqual(log.purpose, LLMCallLog.Purpose.AGENT_BUILDER)
        self.assertEqual(log.prompt_tokens, 3)
        self.assertEqual(log.completion_tokens, 4)
        self.assertEqual(log.model, 'm-priv')
        self.assertEqual(log.status, LLMCallLog.Status.OK)

    def test_llm_call_log_error_is_masked_and_has_no_texts(self):
        messages = [{'role': 'user', 'content': PROMPT_MARKER}]
        with self.assertRaises(LLMProviderError):
            call_llm(
                messages, company=self.company, model='m-priv', user=self.admin,
                correlation_id='agent-run-privacy-error',
                provider=_FailingProvider(),
            )
        log = LLMCallLog.objects.get(correlation_id='agent-run-privacy-error')
        blob = _model_blob([log])
        self.assertNotIn(TOOL_BEARER, blob)
        self.assertNotIn(PROMPT_MARKER, blob)
        self.assertEqual(log.status, LLMCallLog.Status.ERROR)
        self.assertIn('***', log.error_message)
        self.assertIsNone(log.cost_est)
