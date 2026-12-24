"""Шаг 4.2: инструмент http_request через net_guard и allowlist.

Сеть не используется: httpx.MockTransport + подмена DNS-резолва
``ai_checks.adapters.net_guard.resolve_host_addresses``.
"""

from __future__ import annotations

import json
from unittest import mock

import httpx
from django.test import SimpleTestCase, override_settings

from agent_builder.adapters.tools import http_request as http_module
from agent_builder.adapters.tools.http_request import (
    ALLOWED_DOMAINS_SETTING,
    HttpRequestTool,
    host_is_allowed,
)
from agent_builder.ports.tool import (
    ERROR_HTTP_STATUS,
    ERROR_INVALID_ARGUMENTS,
    ERROR_NETWORK,
    ERROR_TIMEOUT,
    ERROR_URL_NOT_ALLOWED,
)

PUBLIC_IP = '93.184.216.34'
URL = 'https://api.example.com/v1/items'


def _public_dns():
    return mock.patch(
        'ai_checks.adapters.net_guard.resolve_host_addresses',
        return_value=(PUBLIC_IP,),
    )


class _Transport:
    """MockTransport + журнал запросов и управляемый ответ."""

    def __init__(self, response=None, exc=None):
        self.requests: list[httpx.Request] = []
        self.response = response if response is not None else httpx.Response(
            200, json={'ok': True}, headers={'X-Test': '1'},
        )
        self.exc = exc
        self.transport = httpx.MockTransport(self._handler)

    def _handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.exc is not None:
            raise self.exc
        self.response.request = request
        return self.response


@override_settings(AGENT_BUILDER_HTTP_ALLOWED_DOMAINS=['api.example.com'])
class HttpRequestToolTests(SimpleTestCase):
    def setUp(self):
        patcher = _public_dns()
        patcher.start()
        self.addCleanup(patcher.stop)

    def _tool(self, transport: _Transport | None = None) -> HttpRequestTool:
        self._transport = transport or _Transport()
        return HttpRequestTool(transport=self._transport.transport)

    def test_successful_get(self):
        tool = self._tool()
        result = tool.call({'url': URL})
        self.assertTrue(result.ok, result.error_message)
        self.assertEqual(result.attempts, 1)
        self.assertIsNotNone(result.duration_ms)
        self.assertEqual(len(self._transport.requests), 1)
        request = self._transport.requests[0]
        self.assertEqual(request.method, 'GET')
        self.assertEqual(str(request.url), URL)
        self.assertEqual(result.output['status_code'], 200)
        self.assertEqual(result.output['headers']['x-test'], '1')
        self.assertIn('"ok":true', result.output['body'])
        self.assertFalse(result.output['truncated'])
        self.assertEqual(result.output['method'], 'GET')
        self.assertEqual(result.output['url'], URL)

    def test_post_with_json_body(self):
        tool = self._tool()
        result = tool.call({
            'url': URL,
            'method': 'POST',
            'headers': {'X-Token': 'abc', 'Content-Type': 'application/json'},
            'json': {'query': 'лифты'},
        })
        self.assertTrue(result.ok, result.error_message)
        request = self._transport.requests[0]
        self.assertEqual(request.method, 'POST')
        self.assertEqual(request.headers['X-Token'], 'abc')
        self.assertIn('application/json', request.headers['content-type'])
        self.assertEqual(json.loads(request.content), {'query': 'лифты'})

    def test_post_with_raw_body(self):
        tool = self._tool()
        result = tool.call({
            'url': URL, 'method': 'POST', 'body': 'raw=1',
        })
        self.assertTrue(result.ok, result.error_message)
        self.assertEqual(self._transport.requests[0].content, b'raw=1')

    def test_empty_allowlist_denies_all_without_network(self):
        with override_settings(AGENT_BUILDER_HTTP_ALLOWED_DOMAINS=[]):
            tool = self._tool()
            with mock.patch.object(
                http_module, 'ensure_url_allowed',
            ) as guard:
                result = tool.call({'url': URL})
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, ERROR_URL_NOT_ALLOWED)
        self.assertIn('api.example.com', result.error_message)
        self.assertIn(ALLOWED_DOMAINS_SETTING, result.error_message)
        self.assertEqual(self._transport.requests, [])
        guard.assert_not_called()

    def test_domain_outside_allowlist_denied_without_network(self):
        with override_settings(
            AGENT_BUILDER_HTTP_ALLOWED_DOMAINS=['allowed.example.org'],
        ):
            tool = self._tool()
            with mock.patch.object(
                http_module, 'ensure_url_allowed',
            ) as guard:
                result = tool.call({'url': URL})
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, ERROR_URL_NOT_ALLOWED)
        self.assertIn('api.example.com', result.error_message)
        self.assertEqual(self._transport.requests, [])
        guard.assert_not_called()

    def test_wildcard_allowlist_matches_subdomains_only(self):
        self.assertTrue(host_is_allowed(
            'a.b.example.com', ['*.example.com'],
        ))
        self.assertFalse(host_is_allowed('example.com', ['*.example.com']))
        self.assertFalse(host_is_allowed(
            'evilexample.com', ['*.example.com'],
        ))
        self.assertTrue(host_is_allowed('API.Example.COM', ['api.example.com']))

    def test_nonpublic_address_denied_without_network(self):
        tool = self._tool()
        with mock.patch(
            'ai_checks.adapters.net_guard.resolve_host_addresses',
            return_value=('10.0.0.5',),
        ):
            result = tool.call({'url': URL})
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, ERROR_URL_NOT_ALLOWED)
        self.assertIn('непубличный адрес', result.error_message)
        self.assertEqual(self._transport.requests, [])

    def test_dns_failure_denied_without_network(self):
        tool = self._tool()
        with mock.patch(
            'ai_checks.adapters.net_guard.resolve_host_addresses',
            side_effect=OSError('dns down'),
        ):
            result = tool.call({'url': URL})
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, ERROR_URL_NOT_ALLOWED)
        self.assertEqual(self._transport.requests, [])

    def test_non_https_url_denied_without_network(self):
        tool = self._tool()
        result = tool.call({'url': 'http://api.example.com/v1/items'})
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, ERROR_URL_NOT_ALLOWED)
        self.assertEqual(self._transport.requests, [])

    def test_ensure_url_allowed_called_before_every_call(self):
        tool = self._tool()
        with mock.patch.object(
            http_module, 'ensure_url_allowed', wraps=http_module.ensure_url_allowed,
        ) as guard:
            first = tool.call({'url': URL})
            second = tool.call({'url': URL})
        self.assertTrue(first.ok, first.error_message)
        self.assertTrue(second.ok, second.error_message)
        self.assertEqual(guard.call_count, 2)
        self.assertEqual(guard.call_args_list[0].args, (URL,))
        self.assertEqual(guard.call_args_list[1].args, (URL,))

    def test_redirect_not_followed(self):
        response = httpx.Response(
            302, headers={'Location': 'https://evil.example.com/'},
        )
        transport = _Transport(response=response)
        tool = self._tool(transport)
        result = tool.call({'url': URL})
        self.assertTrue(result.ok, result.error_message)
        self.assertEqual(result.output['status_code'], 302)
        self.assertEqual(result.output['headers']['location'],
                         'https://evil.example.com/')
        self.assertEqual(len(transport.requests), 1)

    def test_timeout_returns_error_with_effective_timeout(self):
        transport = _Transport(exc=httpx.ReadTimeout('slow'))
        tool = self._tool(transport)
        result = tool.call({'url': URL}, timeout_ms=1500)
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, ERROR_TIMEOUT)
        self.assertIn('1.5', result.error_message)
        self.assertEqual(result.attempts, 1)
        self.assertEqual(len(transport.requests), 1)

    def test_timeout_from_arguments_overrides_setting(self):
        transport = _Transport(exc=httpx.ReadTimeout('slow'))
        tool = self._tool(transport)
        with override_settings(AGENT_BUILDER_HTTP_TIMEOUT_MS=9000):
            result = tool.call({'url': URL, 'timeout_ms': 1200})
        self.assertEqual(result.error_code, ERROR_TIMEOUT)
        self.assertIn('1.2', result.error_message)

    def test_timeout_from_settings_when_nothing_passed(self):
        transport = _Transport(exc=httpx.ReadTimeout('slow'))
        tool = HttpRequestTool(
            transport=transport.transport, timeout_ms=None,
        )
        with override_settings(AGENT_BUILDER_HTTP_TIMEOUT_MS=2500):
            result = tool.call({'url': URL})
        self.assertEqual(result.error_code, ERROR_TIMEOUT)
        self.assertIn('2.5', result.error_message)

    def test_runtime_timeout_wins_over_arguments(self):
        transport = _Transport(exc=httpx.ReadTimeout('slow'))
        tool = self._tool(transport)
        result = tool.call({'url': URL, 'timeout_ms': 5000}, timeout_ms=800)
        self.assertEqual(result.error_code, ERROR_TIMEOUT)
        self.assertIn('0.8', result.error_message)

    def test_network_error_returns_error(self):
        transport = _Transport(exc=httpx.ConnectError('refused'))
        tool = self._tool(transport)
        result = tool.call({'url': URL})
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, ERROR_NETWORK)
        self.assertIn('api.example.com', result.error_message)

    def test_http_status_error(self):
        transport = _Transport(response=httpx.Response(500, text='boom'))
        tool = self._tool(transport)
        result = tool.call({'url': URL})
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, ERROR_HTTP_STATUS)
        self.assertIn('500', result.error_message)
        self.assertNotIn('boom', result.error_message)

    def test_response_truncated_by_limit(self):
        transport = _Transport(response=httpx.Response(200, text='abcdefgh'))
        tool = self._tool(transport)
        with override_settings(AGENT_BUILDER_HTTP_MAX_RESPONSE_BYTES=5):
            result = tool.call({'url': URL})
        self.assertTrue(result.ok, result.error_message)
        self.assertEqual(result.output['body'], 'abcde')
        self.assertTrue(result.output['truncated'])

    def test_invalid_arguments(self):
        tool = self._tool()
        cases = [
            ({}, 'url'),
            ({'url': 123}, 'url'),
            ({'url': '   '}, 'url'),
            ({'url': URL, 'method': 'TRACE'}, 'method'),
            ({'url': URL, 'headers': {'X': 1}}, 'headers'),
            ({'url': URL, 'headers': {'X': 'a\r\nb'}}, 'headers'),
            ({'url': URL, 'body': 'a', 'json': {'b': 1}}, 'body'),
            ({'url': URL, 'unknown': 1}, 'unknown'),
            ({'url': URL, 'timeout_ms': 0}, 'timeout_ms'),
        ]
        for args, fragment in cases:
            with self.subTest(args=args):
                result = tool.call(args)
                self.assertFalse(result.ok)
                self.assertEqual(result.error_code, ERROR_INVALID_ARGUMENTS)
                self.assertIn(fragment, result.error_message)
        self.assertEqual(self._transport.requests, [])

    def test_spec_flags(self):
        tool = HttpRequestTool()
        self.assertEqual(tool.name, 'http_request')
        self.assertFalse(tool.idempotent)
        self.assertTrue(tool.dangerous)
        self.assertFalse(tool.requires_approval)
        spec = tool.spec()
        self.assertEqual(spec['name'], 'http_request')
        self.assertIn('url', spec['input_schema']['properties'])
