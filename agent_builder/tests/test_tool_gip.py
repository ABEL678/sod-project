"""Тесты адаптера инструментов GIP (волна 2.3, задачи 4.3–4.6).

Без сети: httpx.MockTransport. Проверяются контракт gateway GIP (методы,
пути, заголовки, тело), флаги инструментов, схемы аргументов, периметр
проекта, approval-gated запись, ошибки/таймауты и отсутствие токена в
сообщениях/представлении конфигурации.
"""

import json

import httpx
from django.test import SimpleTestCase, override_settings

from agent_builder.adapters.tools import gip_tools
from agent_builder.adapters.tools.gip_tools import (
    DEFAULT_SCOPES,
    GATEWAY_PREFIX,
    GIP_TOOL_NAMES,
    GipCreateTaskTool,
    GipGetProjectTool,
    GipGetTaskTool,
    GipListOverdueRfisTool,
    GipListTasksTool,
    GipToolsConfig,
    GipUpdateTaskTool,
    build_gip_tools,
)
from agent_builder.adapters.tools.registry import (
    BUILTIN_TOOL_NAMES,
    build_default_tools,
    get_tool,
)
from agent_builder.ports.tool import (
    ERROR_APPROVAL_REQUIRED,
    ERROR_HTTP_STATUS,
    ERROR_INVALID_ARGUMENTS,
    ERROR_NETWORK,
    ERROR_TIMEOUT,
    ERROR_TOOL_ERROR,
    ERROR_TOOL_UNAVAILABLE,
    ToolArgumentError,
    validate_arguments,
)

TOKEN = 'gip-service-jwt-SECRET-token-0123456789'
BASE_URL = 'http://gip.test:8000'
PROJECT = 'gip-proj-A'
TASK_ID = '11111111-2222-3333-4444-555555555555'
PREFIX = f'{BASE_URL}{GATEWAY_PREFIX}'
WRITE_APPROVAL = 'sod-hitl-run-7-audit-3'


def make_config(**overrides):
    values = {
        'enabled': True,
        'base_url': BASE_URL,
        'token': TOKEN,
        'scopes': frozenset(DEFAULT_SCOPES),
        'timeout_ms': 5000,
    }
    values.update(overrides)
    return GipToolsConfig(**values)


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


def make_tool(cls, recorder=None, *, project=PROJECT, approval_provider=None,
              run_id=7, config=None, **kwargs):
    transport = httpx.MockTransport(recorder) if recorder is not None else None
    return cls(
        project,
        config=config if config is not None else make_config(),
        transport=transport,
        approval_provider=approval_provider,
        run_id=run_id,
        **kwargs,
    )


def request_json(request):
    return json.loads(request.content.decode('utf-8'))


PROJECT_PAYLOAD = {
    'id': PROJECT, 'name': 'Проект GIP', 'code': 'P-1', 'status': 'PD',
}
TASK_PAYLOAD = {
    'id': TASK_ID, 'project_id': PROJECT, 'title': 'Задача',
    'description': None, 'status': 'IN_PROGRESS', 'deadline': '2026-12-31',
}
RFI_PAYLOAD = {
    'id': '22222222-2222-2222-2222-222222222222', 'project_id': PROJECT,
    'title': 'RFI', 'rfi_due_date': '2026-12-01', 'rfi_state': 'OPEN',
}


class GipReadToolsTests(SimpleTestCase):
    def test_get_project_success(self):
        rec = Recorder((200, PROJECT_PAYLOAD))
        tool = make_tool(GipGetProjectTool, rec)
        result = tool.call({})
        self.assertTrue(result.ok)
        self.assertEqual(result.output, PROJECT_PAYLOAD)
        self.assertEqual(result.attempts, 1)
        self.assertEqual(len(rec.requests), 1)
        request = rec.requests[0]
        self.assertEqual(request.method, 'GET')
        self.assertEqual(str(request.url), f'{PREFIX}/projects/{PROJECT}')
        self.assertEqual(request.headers['Authorization'], f'Bearer {TOKEN}')
        self.assertEqual(request.headers['Accept'], 'application/json')

    def test_list_tasks_success_and_empty_list(self):
        rec = Recorder((200, [TASK_PAYLOAD]), (200, []))
        tool = make_tool(GipListTasksTool, rec)
        first = tool.call({})
        second = tool.call({})
        self.assertTrue(first.ok)
        self.assertEqual(first.output, [TASK_PAYLOAD])
        self.assertTrue(second.ok)
        self.assertEqual(second.output, [])
        self.assertEqual(
            str(rec.requests[0].url), f'{PREFIX}/projects/{PROJECT}/tasks',
        )
        self.assertEqual(rec.requests[0].method, 'GET')

    def test_get_task_success(self):
        rec = Recorder((200, TASK_PAYLOAD))
        tool = make_tool(GipGetTaskTool, rec)
        result = tool.call({'task_id': TASK_ID})
        self.assertTrue(result.ok)
        self.assertEqual(result.output, TASK_PAYLOAD)
        self.assertEqual(
            str(rec.requests[0].url),
            f'{PREFIX}/projects/{PROJECT}/tasks/{TASK_ID}',
        )

    def test_list_overdue_rfis_success(self):
        rec = Recorder((200, [RFI_PAYLOAD]))
        tool = make_tool(GipListOverdueRfisTool, rec)
        result = tool.call({})
        self.assertTrue(result.ok)
        self.assertEqual(result.output, [RFI_PAYLOAD])
        self.assertEqual(
            str(rec.requests[0].url),
            f'{PREFIX}/projects/{PROJECT}/rfis/overdue',
        )

    def test_flags_read_and_write(self):
        for cls in (GipGetProjectTool, GipListTasksTool, GipGetTaskTool,
                    GipListOverdueRfisTool):
            self.assertEqual(cls.sources, ('gip',))
            self.assertTrue(cls.idempotent)
            self.assertFalse(cls.dangerous)
            self.assertFalse(cls.requires_approval)
        for cls in (GipCreateTaskTool, GipUpdateTaskTool):
            self.assertEqual(cls.sources, ('gip',))
            self.assertFalse(cls.idempotent)
            self.assertTrue(cls.dangerous)
            self.assertTrue(cls.requires_approval)

    def test_names_contract(self):
        tools = build_gip_tools(project_external_id=PROJECT, config=make_config())
        self.assertEqual(tuple(tool.name for tool in tools), GIP_TOOL_NAMES)
        self.assertEqual(len(GIP_TOOL_NAMES), 6)

    def test_schemas_valid_for_port(self):
        samples = {
            GipGetProjectTool: [({}, True), ({'project_id': 'x'}, False)],
            GipListTasksTool: [
                ({}, True), ({'project_external_id': 'x'}, False),
            ],
            GipGetTaskTool: [
                ({'task_id': TASK_ID}, True), ({'task_id': 1}, False),
            ],
            GipListOverdueRfisTool: [({}, True), ({'company_id': 1}, False)],
            GipCreateTaskTool: [
                ({'title': 'T'}, True),
                ({'title': 'T', 'description': 'd', 'status': 'IN_PROGRESS',
                  'deadline': '2027-01-15'}, True),
                ({'title': 'T', 'description': None, 'status': None,
                  'deadline': None}, True),
                ({'title': ''}, False),
                ({'title': 'T', 'status': 'ARCHIVED'}, False),
                ({'title': 'T', 'deadline': '15.01.2027'}, True),
                ({}, False),
            ],
            GipUpdateTaskTool: [
                ({'task_id': TASK_ID, 'status': 'DONE'}, True),
                ({'task_id': TASK_ID, 'title': 'Новое', 'deadline': None,
                  'description': None}, True),
                ({'task_id': TASK_ID}, True),
                ({'task_id': TASK_ID, 'status': None}, False),
                ({'task_id': TASK_ID, 'title': None}, False),
            ],
        }
        for cls, cases in samples.items():
            tool = cls(PROJECT, config=make_config())
            for sample, expected_valid in cases:
                if expected_valid:
                    self.assertEqual(
                        validate_arguments(tool.input_schema, sample), sample,
                    )
                else:
                    with self.assertRaises(ToolArgumentError):
                        validate_arguments(tool.input_schema, sample)


@override_settings(
    AGENT_BUILDER_GIP_ENABLED=True,
    AGENT_BUILDER_GIP_BASE_URL=BASE_URL,
    AGENT_BUILDER_GIP_TOKEN=TOKEN,
)
class GipRegistryTests(SimpleTestCase):
    def test_no_gip_tools_for_sod_source(self):
        registry = build_default_tools(
            source='sod', project_external_id=PROJECT,
        )
        self.assertEqual(registry.names(), BUILTIN_TOOL_NAMES)
        for name in GIP_TOOL_NAMES:
            self.assertNotIn(name, registry.names())

    def test_gip_tools_only_for_gip_source_with_project(self):
        registry = build_default_tools(
            source='gip', project_external_id=PROJECT,
        )
        for name in GIP_TOOL_NAMES:
            self.assertIn(name, registry.names())
        self.assertIn('calculator', registry.names())
        specs = {spec['name']: spec for spec in registry.specs()}
        self.assertTrue(specs['gip_create_task']['dangerous'])
        self.assertTrue(specs['gip_create_task']['requires_approval'])
        self.assertFalse(specs['gip_create_task']['idempotent'])
        self.assertTrue(specs['gip_list_tasks']['idempotent'])
        self.assertFalse(specs['gip_list_tasks']['dangerous'])

    def test_no_gip_tools_without_project_binding(self):
        registry = build_default_tools(source='gip', project_external_id=None)
        for name in GIP_TOOL_NAMES:
            self.assertNotIn(name, registry.names())
        registry = build_default_tools(source='gip', project_external_id='  ')
        for name in GIP_TOOL_NAMES:
            self.assertNotIn(name, registry.names())

    def test_disabled_integration_gives_no_tools(self):
        with override_settings(AGENT_BUILDER_GIP_ENABLED=False):
            registry = build_default_tools(
                source='gip', project_external_id=PROJECT,
            )
        for name in GIP_TOOL_NAMES:
            self.assertNotIn(name, registry.names())

    def test_missing_token_or_url_fails_closed(self):
        with override_settings(AGENT_BUILDER_GIP_TOKEN=''):
            registry = build_default_tools(
                source='gip', project_external_id=PROJECT,
            )
        for name in GIP_TOOL_NAMES:
            self.assertNotIn(name, registry.names())
        with override_settings(AGENT_BUILDER_GIP_BASE_URL=''):
            registry = build_default_tools(
                source='gip', project_external_id=PROJECT,
            )
        for name in GIP_TOOL_NAMES:
            self.assertNotIn(name, registry.names())

    def test_empty_scopes_no_tools_partial_scopes_filtered(self):
        with override_settings(AGENT_BUILDER_GIP_SCOPES=''):
            registry = build_default_tools(
                source='gip', project_external_id=PROJECT,
            )
        for name in GIP_TOOL_NAMES:
            self.assertNotIn(name, registry.names())
        with override_settings(
            AGENT_BUILDER_GIP_SCOPES='agent-tools:tasks:read',
        ):
            registry = build_default_tools(
                source='gip', project_external_id=PROJECT,
            )
        self.assertEqual(
            [name for name in registry.names() if name.startswith('gip_')],
            ['gip_list_tasks', 'gip_get_task'],
        )

    def test_get_tool_gip_requires_project(self):
        tool = get_tool(
            'gip_get_project', source='gip', project_external_id=PROJECT,
        )
        self.assertEqual(tool.name, 'gip_get_project')
        with self.assertRaises(ValueError):
            get_tool('gip_get_project', source='gip')

    def test_invalid_base_url_scheme_fails_closed(self):
        with override_settings(AGENT_BUILDER_GIP_BASE_URL='ftp://gip.test'):
            registry = build_default_tools(
                source='gip', project_external_id=PROJECT,
            )
        for name in GIP_TOOL_NAMES:
            self.assertNotIn(name, registry.names())


class GipPerimeterTests(SimpleTestCase):
    def test_foreign_project_arguments_rejected_without_network(self):
        rec = Recorder()
        tool = make_tool(GipListTasksTool, rec)
        for arguments in (
            {'project_id': 'other-proj'},
            {'project_external_id': 'other-proj'},
            {'company_id': 2},
            {'project_id': PROJECT},
        ):
            result = tool.call(arguments)
            self.assertFalse(result.ok)
            self.assertEqual(result.error_code, ERROR_INVALID_ARGUMENTS)
        self.assertEqual(rec.requests, [])

    def test_foreign_project_argument_rejected_for_task_and_write(self):
        rec = Recorder()
        cases = [
            (GipGetTaskTool, {'task_id': TASK_ID, 'project_id': 'other'}),
            (GipCreateTaskTool, {'title': 'T', 'project_external_id': 'other'}),
            (GipUpdateTaskTool, {
                'task_id': TASK_ID, 'status': 'DONE', 'project_id': 'other',
            }),
        ]
        for cls, arguments in cases:
            tool = make_tool(
                cls, rec,
                approval_provider=lambda: {'approval_id': WRITE_APPROVAL},
            )
            result = tool.call(arguments)
            self.assertFalse(result.ok, result)
            self.assertEqual(result.error_code, ERROR_INVALID_ARGUMENTS)
            self.assertNotIn('other', result.error_message)
        self.assertEqual(rec.requests, [])

    def test_url_contains_only_context_project(self):
        rec = Recorder((200, [TASK_PAYLOAD]))
        tool = make_tool(GipListTasksTool, rec, project=PROJECT)
        self.assertTrue(tool.call({}).ok)
        url = str(rec.requests[0].url)
        self.assertIn(f'/projects/{PROJECT}/tasks', url)
        self.assertNotIn('other', url)

    def test_project_segment_is_quoted(self):
        rec = Recorder((200, []))
        tool = make_tool(GipListTasksTool, rec, project='proj A/../b')
        result = tool.call({})
        self.assertTrue(result.ok)
        url = str(rec.requests[0].url)
        self.assertIn('proj%20A%2F..%2Fb', url)
        self.assertNotIn('/projects/proj A', url)

    def test_project_outside_binding_404_without_leak(self):
        rec = Recorder((404, {'detail': 'Объект не найден'}))
        tool = make_tool(GipGetProjectTool, rec, project='unbound-project')
        result = tool.call({})
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, ERROR_HTTP_STATUS)
        self.assertIsNone(result.output)
        self.assertIn('404', result.error_message)
        self.assertIn('Объект не найден', result.error_message)
        self.assertNotIn(TOKEN, result.error_message)
        self.assertEqual(len(rec.requests), 1)

    def test_forbidden_403_maps_to_http_error(self):
        rec = Recorder((403, {'detail': 'scope required: agent-tools:tasks:read'}))
        tool = make_tool(GipListTasksTool, rec)
        result = tool.call({})
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, ERROR_HTTP_STATUS)
        self.assertIn('403', result.error_message)
        self.assertIsNone(result.output)


class GipWriteApprovalTests(SimpleTestCase):
    def test_write_without_approval_returns_approval_required_without_http(self):
        rec = Recorder()
        for cls, arguments in (
            (GipCreateTaskTool, {'title': 'Новая задача'}),
            (GipUpdateTaskTool, {'task_id': TASK_ID, 'status': 'DONE'}),
        ):
            for provider in (None, lambda: None, lambda: {}, lambda: '',
                             lambda: {'approval_id': ''}):
                tool = make_tool(cls, rec, approval_provider=provider)
                result = tool.call(arguments)
                self.assertFalse(result.ok)
                self.assertEqual(result.error_code, ERROR_APPROVAL_REQUIRED)
                self.assertIsNone(result.output)
        self.assertEqual(rec.requests, [])

    def test_approval_provider_failure_is_fail_closed(self):
        rec = Recorder()

        def broken():
            raise RuntimeError('журнал недоступен')

        tool = make_tool(GipCreateTaskTool, rec, approval_provider=broken)
        result = tool.call({'title': 'T'})
        self.assertEqual(result.error_code, ERROR_APPROVAL_REQUIRED)
        self.assertEqual(rec.requests, [])

    def test_create_task_with_approval_sends_id_and_idempotency_key(self):
        rec = Recorder((201, TASK_PAYLOAD))
        tool = make_tool(
            GipCreateTaskTool, rec,
            approval_provider=lambda: {'approval_id': WRITE_APPROVAL},
        )
        result = tool.call({
            'title': 'Новая задача', 'description': 'описание',
            'status': 'IN_PROGRESS', 'deadline': '2027-01-15',
        })
        self.assertTrue(result.ok)
        self.assertEqual(result.output, TASK_PAYLOAD)
        request = rec.requests[0]
        self.assertEqual(request.method, 'POST')
        self.assertEqual(
            str(request.url), f'{PREFIX}/projects/{PROJECT}/tasks',
        )
        self.assertEqual(request.headers['Authorization'], f'Bearer {TOKEN}')
        body = request_json(request)
        self.assertEqual(body, {
            'approval_id': WRITE_APPROVAL, 'title': 'Новая задача',
            'description': 'описание', 'status': 'IN_PROGRESS',
            'deadline': '2027-01-15',
        })
        key = request.headers['Idempotency-Key']
        self.assertTrue(0 < len(key) <= 100)
        self.assertTrue(key.startswith('sod-gip-'))

    def test_update_task_with_approval_sends_patch(self):
        rec = Recorder((200, TASK_PAYLOAD))
        tool = make_tool(
            GipUpdateTaskTool, rec,
            approval_provider=lambda: {'approval_id': WRITE_APPROVAL},
        )
        result = tool.call({'task_id': TASK_ID, 'status': 'DONE',
                            'title': 'Новое название'})
        self.assertTrue(result.ok)
        request = rec.requests[0]
        self.assertEqual(request.method, 'PATCH')
        self.assertEqual(
            str(request.url),
            f'{PREFIX}/projects/{PROJECT}/tasks/{TASK_ID}',
        )
        body = request_json(request)
        self.assertEqual(body, {
            'approval_id': WRITE_APPROVAL, 'title': 'Новое название',
            'status': 'DONE',
        })
        self.assertNotIn('description', body)
        self.assertNotIn('deadline', body)
        self.assertIn('Idempotency-Key', request.headers)

    def test_idempotency_key_deterministic_and_argument_sensitive(self):
        rec = Recorder((201, TASK_PAYLOAD), (201, TASK_PAYLOAD),
                       (201, TASK_PAYLOAD), (201, TASK_PAYLOAD))
        provider = lambda: {'approval_id': WRITE_APPROVAL}  # noqa: E731
        tool = make_tool(GipCreateTaskTool, rec, approval_provider=provider)
        arguments = {'title': 'T', 'deadline': '2027-01-15'}
        self.assertTrue(tool.call(arguments).ok)
        self.assertTrue(tool.call(dict(reversed(list(arguments.items())))).ok)
        self.assertTrue(tool.call({'title': 'Другая'}).ok)
        other = make_tool(
            GipCreateTaskTool, rec,
            approval_provider=lambda: {'approval_id': 'sod-hitl-run-7-audit-9'},
        )
        self.assertTrue(other.call(arguments).ok)
        keys = [r.headers['Idempotency-Key'] for r in rec.requests]
        self.assertEqual(keys[0], keys[1])
        self.assertNotEqual(keys[0], keys[2])
        self.assertNotEqual(keys[0], keys[3])
        self.assertTrue(all(len(key) <= 100 for key in keys))

    def test_write_validation_without_network(self):
        rec = Recorder()
        provider = lambda: {'approval_id': WRITE_APPROVAL}  # noqa: E731
        cases = [
            (GipCreateTaskTool, {}),
            (GipCreateTaskTool, {'title': 'T', 'status': 'BAD'}),
            (GipCreateTaskTool, {'title': 'T', 'deadline': '2027-13-40'}),
            (GipUpdateTaskTool, {'task_id': TASK_ID}),
            (GipUpdateTaskTool, {'task_id': 'not-a-uuid', 'status': 'DONE'}),
            (GipUpdateTaskTool, {'task_id': TASK_ID, 'deadline': 'bad'}),
        ]
        for cls, arguments in cases:
            tool = make_tool(cls, rec, approval_provider=provider)
            result = tool.call(arguments)
            self.assertFalse(result.ok, (cls, arguments))
            self.assertEqual(result.error_code, ERROR_INVALID_ARGUMENTS)
        self.assertEqual(rec.requests, [])


class GipErrorsTests(SimpleTestCase):
    def test_timeout_maps_to_timeout_error(self):
        rec = Recorder(httpx.ReadTimeout('timed out'))
        tool = make_tool(GipListTasksTool, rec)
        result = tool.call({})
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, ERROR_TIMEOUT)
        self.assertEqual(result.attempts, 1)
        self.assertEqual(len(rec.requests), 1)
        self.assertNotIn(TOKEN, result.error_message)

    def test_network_error(self):
        rec = Recorder(httpx.ConnectError('refused'))
        tool = make_tool(GipListTasksTool, rec)
        result = tool.call({})
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, ERROR_NETWORK)
        self.assertEqual(result.attempts, 1)

    def test_5xx_maps_to_http_error_without_body_leak(self):
        rec = Recorder((500, {'detail': 'Internal Server Error'}))
        tool = make_tool(GipListTasksTool, rec)
        result = tool.call({})
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, ERROR_HTTP_STATUS)
        self.assertIsNone(result.output)
        self.assertIn('500', result.error_message)
        self.assertEqual(result.attempts, 1)

    def test_429_maps_to_rate_limited(self):
        rec = Recorder((429, {'detail': 'too many'}))
        tool = make_tool(GipListTasksTool, rec)
        result = tool.call({})
        self.assertEqual(result.error_code, 'rate_limited')

    def test_redirect_is_not_followed(self):
        rec = Recorder((302, None))
        tool = make_tool(GipListTasksTool, rec)
        result = tool.call({})
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, ERROR_HTTP_STATUS)
        self.assertIn('302', result.error_message)
        self.assertEqual(len(rec.requests), 1)

    def test_invalid_json_is_tool_error(self):
        def bad_json(request):
            return httpx.Response(200, content=b'not-json', request=request)

        rec = Recorder(bad_json)
        tool = make_tool(GipListTasksTool, rec)
        result = tool.call({})
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, ERROR_TOOL_ERROR)

    def test_unavailable_when_disabled_or_unconfigured(self):
        rec = Recorder()
        cases = [
            (make_config(enabled=False), PROJECT),
            (make_config(token=''), PROJECT),
            (make_config(base_url=''), PROJECT),
            (make_config(scopes=frozenset()), PROJECT),
            (make_config(), ''),
        ]
        for config, project in cases:
            tool = make_tool(GipListTasksTool, rec, config=config, project=project)
            result = tool.call({})
            self.assertFalse(result.ok)
            self.assertEqual(result.error_code, ERROR_TOOL_UNAVAILABLE)
        self.assertEqual(rec.requests, [])

    def test_token_not_in_repr_or_error_messages(self):
        config = make_config()
        self.assertNotIn(TOKEN, repr(config))
        self.assertIn('<set>', repr(config))
        rec = Recorder((500, {'detail': f'bad token {TOKEN}'}))
        tool = make_tool(GipListTasksTool, rec)
        result = tool.call({})
        self.assertNotIn(TOKEN, result.error_message)
        self.assertNotIn('Bearer', result.error_message)

    def test_timeout_argument_overrides_default(self):
        seen = {}

        def capture(request):
            seen['timeout'] = request.extensions.get('timeout')
            return httpx.Response(200, json=[], request=request)

        rec = Recorder(capture)
        tool = make_tool(GipListTasksTool, rec)
        self.assertTrue(tool.call({}, timeout_ms=1500).ok)
        self.assertIsNotNone(seen['timeout'])

    def test_load_config_validation(self):
        with override_settings(
            AGENT_BUILDER_GIP_ENABLED=True,
            AGENT_BUILDER_GIP_BASE_URL='http://gip.test:8000/',
            AGENT_BUILDER_GIP_TOKEN=f' {TOKEN} ',
            AGENT_BUILDER_GIP_SCOPES='agent-tools:tasks:read, agent-tools:rfi:read',
            AGENT_BUILDER_GIP_TIMEOUT_MS=0,
        ):
            config = gip_tools.load_gip_config()
        self.assertTrue(config.ready)
        self.assertEqual(config.base_url, 'http://gip.test:8000')
        self.assertEqual(config.token, TOKEN)
        self.assertEqual(
            config.scopes,
            frozenset({'agent-tools:tasks:read', 'agent-tools:rfi:read'}),
        )
        self.assertEqual(config.timeout_ms, gip_tools.DEFAULT_TIMEOUT_MS)
        with override_settings(
            AGENT_BUILDER_GIP_BASE_URL='http://user:pass@gip.test',
        ):
            self.assertFalse(gip_tools.load_gip_config().ready)
        with override_settings(AGENT_BUILDER_GIP_TOKEN='bad\ntoken'):
            self.assertFalse(gip_tools.load_gip_config().ready)
