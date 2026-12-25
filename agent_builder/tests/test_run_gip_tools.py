"""Интеграционные тесты инструментов GIP в рантайме (волна 2.3, 4.3–4.6).

Пишущий/читающий граф исполняется через ``execute_run``/``resume_run`` с
настоящим реестром и адаптером ``gip_tools``; сеть подменена
``httpx.MockTransport``. Проверяются: доступность только для source='gip'
с привязкой проекта, approval-gated запись (approval_required без HTTP,
успех после approve с approval_id и Idempotency-Key), идемпотентный повтор,
ретраи только чтения, ошибки -> tool_error и отсутствие секретов в
событиях/трассе/аудите/состоянии.
"""

import json
from unittest.mock import patch

import httpx
from django.test import override_settings

from agent_builder.adapters.tools import gip_tools
from agent_builder.adapters.tools.gip_tools import DEFAULT_SCOPES, GipToolsConfig
from agent_builder.adapters.tools.registry import build_default_tools
from agent_builder.domain.guardrails import check_tool_call
from agent_builder.domain.validation import validate_graph
from agent_builder.models import AgentAuditLog, AgentRun, AgentTraceSpan
from agent_builder.services import execute_run, resume_run
from agent_builder.services.hitl_approvals import approval_id_for
from agent_builder.tests.graph_helpers import edge, make_graph, node, valid_settings
from agent_builder.tests.service_helpers import ServiceTestBase

GIP_TOKEN = 'gip-service-jwt-SECRET-token-0123456789'
BASE_URL = 'http://gip.test:8000'
PREFIX = f'{BASE_URL}/api/agent-gateway/agent-tools'
PROJECT = 'gip-proj-1'
TASK_ID = '11111111-2222-3333-4444-555555555555'
TASK_PAYLOAD = {
    'id': TASK_ID, 'project_id': PROJECT, 'title': 'Задача',
    'description': None, 'status': 'IN_PROGRESS', 'deadline': '2026-12-31',
}
CREATED_PAYLOAD = {
    'id': 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee', 'project_id': PROJECT,
    'title': 'Новая задача', 'description': None, 'status': 'NOT_STARTED',
    'deadline': '2027-01-15',
}


class Recorder:
    """Обработчик MockTransport: очередь ответов/исключений и журнал запросов."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        if not self.replies:
            raise AssertionError('Recorder: нет заготовленного ответа.')
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if callable(reply):
            return reply(request)
        status, payload = reply
        if payload is None:
            return httpx.Response(status, request=request)
        return httpx.Response(status, json=payload, request=request)


def request_json(request):
    return json.loads(request.content.decode('utf-8'))


def graph_read(tool_name, tool_data=None):
    data = {
        'tool_name': tool_name, 'input_schema': {'type': 'object'},
        'dangerous': False, 'requires_approval': False, 'idempotent': True,
        'retries': 0,
    }
    if tool_data:
        data.update(tool_data)
    return make_graph(
        [node('start', 'start'), node('tool', 'tool', **data),
         node('end', 'end')],
        [edge('e1', 'start', 'tool'), edge('e2', 'tool', 'end')],
        settings=valid_settings(timeout_ms=30_000),
    )


def graph_guarded_write(tool_name, arguments):
    """start -> guardrail(stage=tool) -> tool(аргументы) -> end, без HITL."""
    return make_graph(
        [
            node('start', 'start'),
            node('guard', 'guardrail', rule='allowed_tools', stage='tool',
                 allowed_tools=[tool_name]),
            node('tool', 'tool', tool_name=tool_name, arguments=arguments,
                 input_schema={'type': 'object'}, dangerous=True,
                 requires_approval=True, idempotent=False, retries=0),
            node('end', 'end'),
        ],
        [edge('e1', 'start', 'guard'), edge('e2', 'guard', 'tool'),
         edge('e3', 'tool', 'end')],
        settings=valid_settings(),
    )


def graph_hitl_write(tool_name, arguments):
    """start -> hitl -> guardrail(stage=tool) -> tool -> end."""
    return make_graph(
        [
            node('start', 'start'),
            node('hitl', 'human-in-the-loop',
                 message='Подтвердить изменение данных GIP?',
                 options=['approve', 'reject']),
            node('guard', 'guardrail', rule='allowed_tools', stage='tool',
                 allowed_tools=[tool_name]),
            node('tool', 'tool', tool_name=tool_name, arguments=arguments,
                 input_schema={'type': 'object'}, dangerous=True,
                 requires_approval=True, idempotent=False, retries=0),
            node('end', 'end'),
        ],
        [edge('e1', 'start', 'hitl'), edge('e2', 'hitl', 'guard'),
         edge('e3', 'guard', 'tool'), edge('e4', 'tool', 'end')],
        settings=valid_settings(),
    )


class GipRuntimeBase(ServiceTestBase):
    def install_gip(self, recorder, *, timeout_ms=5000):
        real = gip_tools.build_gip_tools
        config = GipToolsConfig(
            enabled=True, base_url=BASE_URL, token=GIP_TOKEN,
            scopes=frozenset(DEFAULT_SCOPES), timeout_ms=timeout_ms,
        )

        def factory(**kwargs):
            return real(
                config=config, transport=httpx.MockTransport(recorder),
                **kwargs,
            )

        return patch(
            'agent_builder.adapters.tools.registry.build_gip_tools',
            side_effect=factory,
        )

    def gip_run(self, graph, **kwargs):
        version = self.make_version(graph)
        return self.make_run(
            version, source='gip', project_external_id=PROJECT, **kwargs,
        )

    def all_text(self, run):
        """Все следы запуска одним текстом (для проверки отсутствия секретов)."""
        run.refresh_from_db()
        events = list(
            run.events.order_by('seq').values('type', 'payload')
        )
        spans = list(
            AgentTraceSpan.objects.filter(run=run).values(
                'node_id', 'kind', 'name', 'status', 'meta',
            )
        )
        audits = list(
            AgentAuditLog.objects.filter(run_id=run.pk).values(
                'action', 'details',
            )
        )
        return json.dumps(
            {
                'events': events, 'spans': spans, 'audits': audits,
                'state': run.state, 'output': run.output,
                'error_message': run.error_message, 'input': run.input,
            },
            ensure_ascii=False, default=str, sort_keys=True,
        )


class GipReadRuntimeTests(GipRuntimeBase):
    def test_gip_read_tool_lists_tasks_via_gateway(self):
        run = self.gip_run(graph_read('gip_list_tasks'))
        rec = Recorder((200, [TASK_PAYLOAD]))
        with self.install_gip(rec):
            result = execute_run(run.pk)
        self.assertEqual(result.status, 'succeeded')
        record = result.state['tool_results'][-1]
        self.assertTrue(record['ok'])
        self.assertEqual(record['output'], [TASK_PAYLOAD])
        self.assertEqual(record['attempts'], 1)
        self.assertEqual(len(rec.requests), 1)
        request = rec.requests[0]
        self.assertEqual(request.method, 'GET')
        self.assertEqual(
            str(request.url), f'{PREFIX}/projects/{PROJECT}/tasks',
        )
        self.assertEqual(
            request.headers['Authorization'], f'Bearer {GIP_TOKEN}',
        )
        events = list(run.events.order_by('seq').values('type', 'payload'))
        called = [e for e in events if e['type'] == 'tool.called']
        self.assertEqual(len(called), 1)
        self.assertEqual(called[0]['payload']['arguments'], {})
        self.assertNotIn(GIP_TOKEN, self.all_text(run))

    def test_sod_run_Has_no_gip_tools_even_when_enabled(self):
        version = self.make_version(graph_read('gip_list_tasks'))
        run = self.make_run(version)  # source='sod'
        rec = Recorder()
        with self.install_gip(rec):
            result = execute_run(run.pk)
        self.assertEqual(result.status, 'succeeded')
        record = result.state['tool_results'][-1]
        self.assertFalse(record['ok'])
        self.assertEqual(record['error_code'], 'tool_unavailable')
        self.assertEqual(rec.requests, [])

    def test_gip_run_without_project_binding_has_no_gip_tools(self):
        version = self.make_version(graph_read('gip_list_tasks'))
        run = self.make_run(version, source='gip', project_external_id=None)
        rec = Recorder()
        with self.install_gip(rec):
            result = execute_run(run.pk)
        record = result.state['tool_results'][-1]
        self.assertFalse(record['ok'])
        self.assertEqual(record['error_code'], 'tool_unavailable')
        self.assertEqual(rec.requests, [])

    def test_disabled_integration_blocks_gip_tools_without_network(self):
        run = self.gip_run(graph_read('gip_list_tasks'))
        rec = Recorder()
        result = execute_run(run.pk)  # настройки по умолчанию выключены
        record = result.state['tool_results'][-1]
        self.assertFalse(record['ok'])
        self.assertEqual(record['error_code'], 'tool_unavailable')
        self.assertEqual(rec.requests, [])

    def test_foreign_project_argument_never_reaches_gateway(self):
        version = self.make_version(graph_read(
            'gip_get_task',
            tool_data={'arguments': {
                'task_id': TASK_ID, 'project_id': 'other-project',
            }},
        ))
        run = self.make_run(
            version, source='gip', project_external_id=PROJECT,
        )
        rec = Recorder()
        with self.install_gip(rec):
            result = execute_run(run.pk)
        record = result.state['tool_results'][-1]
        self.assertFalse(record['ok'])
        self.assertEqual(record['error_code'], 'invalid_arguments')
        self.assertEqual(rec.requests, [])
        self.assertIsNone(record['output'])
        self.assertNotIn('other-project', record['error_message'])

    def test_read_timeout_is_retried_then_succeeds(self):
        run = self.gip_run(graph_read(
            'gip_list_tasks', tool_data={'retries': 1},
        ))
        rec = Recorder(httpx.ReadTimeout('timeout'), (200, [TASK_PAYLOAD]))
        with self.install_gip(rec), patch('time.sleep'):
            result = execute_run(run.pk)
        self.assertEqual(result.status, 'succeeded')
        record = result.state['tool_results'][-1]
        self.assertTrue(record['ok'])
        self.assertEqual(record['attempts'], 2)
        self.assertEqual(len(rec.requests), 2)
        events = list(run.events.order_by('seq').values('type', 'payload'))
        attempts = [
            e['payload']['attempt'] for e in events if e['type'] == 'tool.called'
        ]
        self.assertEqual(attempts, [1, 2])

    def test_read_timeout_exhausted_is_tool_error(self):
        run = self.gip_run(graph_read(
            'gip_list_tasks', tool_data={'retries': 1},
        ))
        rec = Recorder(httpx.ReadTimeout('timeout'), httpx.ReadTimeout('timeout'))
        with self.install_gip(rec), patch('time.sleep'):
            result = execute_run(run.pk)
        self.assertEqual(result.status, 'succeeded')
        record = result.state['tool_results'][-1]
        self.assertFalse(record['ok'])
        self.assertEqual(record['error_code'], 'timeout')
        self.assertEqual(record['attempts'], 2)
        self.assertEqual(len(rec.requests), 2)
        events = list(run.events.order_by('seq').values('type', 'payload'))
        statuses = [
            e['payload']['status'] for e in events
            if e['type'] == 'node.finished' and e['payload'].get('node_id') == 'tool'
        ]
        self.assertEqual(statuses, ['tool_error'])
        results = [e for e in events if e['type'] == 'tool.result']
        self.assertEqual(results[-1]['payload']['error_code'], 'timeout')

    def test_read_5xx_is_tool_error_without_retry(self):
        run = self.gip_run(graph_read(
            'gip_list_tasks', tool_data={'retries': 3},
        ))
        rec = Recorder((500, {'detail': 'Internal Server Error'}))
        with self.install_gip(rec), patch('time.sleep'):
            result = execute_run(run.pk)
        record = result.state['tool_results'][-1]
        self.assertFalse(record['ok'])
        self.assertEqual(record['error_code'], 'http_error')
        self.assertEqual(record['attempts'], 1)
        self.assertEqual(len(rec.requests), 1)
        events = list(run.events.order_by('seq').values('type', 'payload'))
        statuses = [
            e['payload']['status'] for e in events
            if e['type'] == 'node.finished' and e['payload'].get('node_id') == 'tool'
        ]
        self.assertEqual(statuses, ['tool_error'])


class GipWriteApprovalRuntimeTests(GipRuntimeBase):
    ARGUMENTS = {'title': 'Новая задача', 'deadline': '2027-01-15'}

    def _pause_and_approve(self, run):
        with patch('agent_builder.tasks.execute_run.delay') as delay:
            with self.captureOnCommitCallbacks(execute=True):
                resumed = resume_run(run.pk, 'approve', actor=self.user)
            delay.assert_called_once_with(run.pk)
        self.assertEqual(resumed.status, 'running')
        return resumed

    def test_write_without_approval_returns_approval_required_without_http(self):
        run = self.gip_run(graph_guarded_write('gip_create_task', self.ARGUMENTS))
        rec = Recorder()
        with self.install_gip(rec):
            result = execute_run(run.pk)
        self.assertEqual(result.status, 'succeeded')
        record = result.state['tool_results'][-1]
        self.assertFalse(record['ok'])
        self.assertEqual(record['error_code'], 'approval_required')
        self.assertEqual(rec.requests, [])
        self.assertFalse(
            AgentAuditLog.objects.filter(
                run_id=run.pk, action='human.decision',
            ).exists(),
        )
        events = list(run.events.order_by('seq').values('type', 'payload'))
        statuses = [
            e['payload']['status'] for e in events
            if e['type'] == 'node.finished' and e['payload'].get('node_id') == 'tool'
        ]
        self.assertEqual(statuses, ['tool_error'])
        results = [e for e in events if e['type'] == 'tool.result']
        self.assertEqual(len(results), 1)
        self.assertEqual(
            results[0]['payload']['error_code'], 'approval_required',
        )
        self.assertIsNone(results[0]['payload']['output'])

    def test_write_after_approve_sends_approval_id_and_idempotency_key(self):
        run = self.gip_run(graph_hitl_write('gip_create_task', self.ARGUMENTS))
        rec = Recorder((201, CREATED_PAYLOAD))
        with self.install_gip(rec):
            paused = execute_run(run.pk)
            self.assertEqual(paused.status, 'paused_human')
            self.assertEqual(rec.requests, [])
            self._pause_and_approve(paused)
            result = execute_run(run.pk)
        self.assertEqual(result.status, 'succeeded')
        record = result.state['tool_results'][-1]
        self.assertTrue(record['ok'])
        self.assertEqual(record['output'], CREATED_PAYLOAD)
        self.assertEqual(record['attempts'], 1)
        self.assertEqual(len(rec.requests), 1)
        request = rec.requests[0]
        self.assertEqual(request.method, 'POST')
        self.assertEqual(
            str(request.url), f'{PREFIX}/projects/{PROJECT}/tasks',
        )
        self.assertEqual(
            request.headers['Authorization'], f'Bearer {GIP_TOKEN}',
        )
        audit = AgentAuditLog.objects.get(
            run_id=run.pk, action='human.decision',
        )
        self.assertEqual(audit.details['decision'], 'approve')
        expected_approval = approval_id_for(run.pk, audit.pk)
        self.assertEqual(
            expected_approval, f'sod-hitl-run-{run.pk}-audit-{audit.pk}',
        )
        body = request_json(request)
        self.assertEqual(body['approval_id'], expected_approval)
        self.assertEqual(body['title'], 'Новая задача')
        self.assertEqual(body['deadline'], '2027-01-15')
        key = request.headers['Idempotency-Key']
        self.assertTrue(0 < len(key) <= 100)
        self.assertTrue(key.startswith('sod-gip-'))
        events = list(run.events.order_by('seq').values('type', 'payload'))
        called = [e for e in events if e['type'] == 'tool.called']
        self.assertEqual(len(called), 1)
        self.assertEqual(called[0]['payload']['attempt'], 1)
        self.assertEqual(
            [e for e in events if e['type'] == 'tool.result'][-1]
            ['payload']['ok'], True,
        )
        text = self.all_text(run)
        self.assertNotIn(GIP_TOKEN, text)
        self.assertNotIn('Bearer', text)

    def test_replay_same_action_does_not_create_duplicate(self):
        run = self.gip_run(graph_hitl_write('gip_create_task', self.ARGUMENTS))
        rec = Recorder((201, CREATED_PAYLOAD))
        with self.install_gip(rec):
            paused = execute_run(run.pk)
            self._pause_and_approve(paused)
            result = execute_run(run.pk)
        self.assertEqual(result.status, 'succeeded')
        original = rec.requests[0]
        original_key = original.headers['Idempotency-Key']
        original_body = request_json(original)
        # Повторная доставка того же одобренного действия: тот же
        # Idempotency-Key и тело → gateway возвращает сохранённый ответ.
        stored = {}

        def replay_handler(request):
            key = request.headers['Idempotency-Key']
            body = request_json(request)
            signature = (key, json.dumps(body, sort_keys=True))
            if signature in stored:
                return httpx.Response(201, json=stored[signature], request=request)
            stored[signature] = dict(CREATED_PAYLOAD)
            return httpx.Response(201, json=stored[signature], request=request)

        replay = Recorder(replay_handler, replay_handler)
        with override_settings(
            AGENT_BUILDER_GIP_ENABLED=True,
            AGENT_BUILDER_GIP_BASE_URL=BASE_URL,
            AGENT_BUILDER_GIP_TOKEN=GIP_TOKEN,
        ), self.install_gip(replay):
            registry = build_default_tools(
                source='gip', project_external_id=PROJECT,
                run_id=run.pk,
                approval_provider=lambda: {
                    'approval_id': original_body['approval_id'],
                },
            )
            tool = registry.require('gip_create_task')
            first = tool.call(self.ARGUMENTS)
            second = tool.call(self.ARGUMENTS)
        self.assertTrue(first.ok)
        self.assertEqual(first.output, CREATED_PAYLOAD)
        self.assertTrue(second.ok)
        self.assertEqual(second.output, CREATED_PAYLOAD)
        self.assertEqual(len(stored), 1)
        self.assertEqual(len(replay.requests), 2)
        for request in replay.requests:
            self.assertEqual(request.headers['Idempotency-Key'], original_key)
            self.assertEqual(request_json(request), original_body)
        # В трассе исходного запуска шаг зафиксирован один раз.
        record = result.state['tool_results'][-1]
        self.assertEqual(record['attempts'], 1)
        events = list(run.events.order_by('seq').values('type', 'payload'))
        self.assertEqual(
            len([e for e in events if e['type'] == 'tool.called']), 1,
        )
        self.assertEqual(result.state['budgets']['tool_calls'], 1)

    def test_write_timeout_is_not_retried_automatically(self):
        run = self.gip_run(graph_hitl_write('gip_create_task', self.ARGUMENTS))
        rec = Recorder(httpx.ReadTimeout('timeout'))
        with self.install_gip(rec):
            paused = execute_run(run.pk)
            self._pause_and_approve(paused)
            result = execute_run(run.pk)
        self.assertEqual(result.status, 'succeeded')
        record = result.state['tool_results'][-1]
        self.assertFalse(record['ok'])
        self.assertEqual(record['error_code'], 'timeout')
        self.assertEqual(record['attempts'], 1)
        self.assertEqual(len(rec.requests), 1)
        events = list(run.events.order_by('seq').values('type', 'payload'))
        statuses = [
            e['payload']['status'] for e in events
            if e['type'] == 'node.finished' and e['payload'].get('node_id') == 'tool'
        ]
        self.assertEqual(statuses, ['tool_error'])
        called = [e for e in events if e['type'] == 'tool.called']
        self.assertEqual(len(called), 1)

    def test_write_5xx_is_tool_error_without_retry_and_without_secrets(self):
        run = self.gip_run(graph_hitl_write('gip_create_task', self.ARGUMENTS))
        rec = Recorder((503, {'detail': f'token {GIP_TOKEN} rejected'}))
        with self.install_gip(rec):
            paused = execute_run(run.pk)
            self._pause_and_approve(paused)
            result = execute_run(run.pk)
        self.assertEqual(result.status, 'succeeded')
        record = result.state['tool_results'][-1]
        self.assertFalse(record['ok'])
        self.assertEqual(record['error_code'], 'http_error')
        self.assertEqual(record['attempts'], 1)
        self.assertEqual(len(rec.requests), 1)
        self.assertNotIn(GIP_TOKEN, record['error_message'])
        text = self.all_text(run)
        self.assertNotIn(GIP_TOKEN, text)
        self.assertNotIn('Bearer', text)

    def test_reject_does_not_authorize_write(self):
        run = self.gip_run(graph_hitl_write('gip_create_task', self.ARGUMENTS))
        rec = Recorder()
        with self.install_gip(rec):
            paused = execute_run(run.pk)
            rejected = resume_run(run.pk, 'reject', actor=self.user)
            self.assertEqual(rejected.status, 'failed')
            result = execute_run(run.pk)
        self.assertEqual(result.status, 'failed')
        self.assertEqual(rec.requests, [])


class GipGuardrailTests(GipRuntimeBase):
    def test_missing_guardrail_detected_for_approval_tool_node(self):
        graph = make_graph(
            [
                node('start', 'start'),
                node('tool', 'tool', tool_name='gip_create_task',
                     input_schema={'type': 'object'}, dangerous=True,
                     requires_approval=True, idempotent=False),
                node('end', 'end'),
            ],
            [edge('e1', 'start', 'tool'), edge('e2', 'tool', 'end')],
        )
        codes = [issue.code for issue in validate_graph(graph).issues]
        self.assertIn('missing_guardrail', codes)

    def test_hitl_before_write_tool_is_valid(self):
        graph = graph_hitl_write('gip_create_task', {'title': 'T'})
        codes = [issue.code for issue in validate_graph(graph).issues]
        self.assertNotIn('missing_guardrail', codes)

    @override_settings(
        AGENT_BUILDER_GIP_ENABLED=True,
        AGENT_BUILDER_GIP_BASE_URL=BASE_URL,
        AGENT_BUILDER_GIP_TOKEN=GIP_TOKEN,
    )
    def test_check_tool_call_gates_gip_write_tools(self):
        registry = build_default_tools(
            source='gip', project_external_id=PROJECT,
        )
        specs = {spec['name']: spec for spec in registry.specs()}
        flags = specs['gip_create_task']
        self.assertTrue(flags['dangerous'])
        self.assertTrue(flags['requires_approval'])
        blocked = check_tool_call('gip_create_task', flags, None)
        self.assertFalse(blocked.allowed)
        self.assertEqual(blocked.code, 'guardrail_blocked')
        rules = {'rule': 'allowed_tools', 'allowed_tools': ['gip_create_task']}
        self.assertTrue(
            check_tool_call('gip_create_task', flags, rules).allowed,
        )
        read_blocked = check_tool_call(
            'gip_list_tasks', specs['gip_list_tasks'], None,
        )
        self.assertTrue(read_blocked.allowed)

    def test_dangerous_tool_without_guardrail_blocked_before_http(self):
        # Флаги инструмента из реестра (dangerous/requires_approval=True)
        # срабатывают и без флагов в данных узла: ограждения нет → блок.
        run = self.gip_run(graph_read(
            'gip_create_task',
            tool_data={'arguments': {'title': 'T'}, 'idempotent': False},
        ))
        rec = Recorder()
        with self.install_gip(rec):
            result = execute_run(run.pk)
        self.assertEqual(result.status, 'guardrail_blocked')
        self.assertEqual(rec.requests, [])
        self.assertEqual(
            [r for r in result.state['tool_results']], [],
        )
