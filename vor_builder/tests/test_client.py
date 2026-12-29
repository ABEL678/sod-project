"""Тесты сервиса-клиента СОД к REST API Вор-билдера (vor_builder.adapters.client)."""

from __future__ import annotations

from unittest import mock

import httpx
from django.test import SimpleTestCase, override_settings

from vor_builder.adapters import client
from vor_builder.errors import (
    VorBuilderConfigError,
    VorBuilderError,
    VorBuilderTimeoutError,
)

SETTINGS = dict(
    VOR_BUILDER_API_URL='https://vor.example.test',
    VOR_BUILDER_API_TOKEN='secret-token',
    VOR_BUILDER_UI_URL='https://vor.example.test/',
    VOR_BUILDER_TIMEOUT=30,
)


def _response(status_code: int, payload=None) -> httpx.Response:
    request = httpx.Request('POST', 'https://vor.example.test/api/v1/generations')
    if payload is not None:
        return httpx.Response(status_code, json=payload, request=request)
    return httpx.Response(status_code, request=request)


@override_settings(**SETTINGS)
class CallVorGenerationsTests(SimpleTestCase):
    """POST /api/v1/generations — успех, ошибки, таймаут."""

    def test_ui_url_is_read_from_settings(self):
        self.assertEqual(client.ui_url(), 'https://vor.example.test/')

    def test_success_json_returns_payload(self):
        payload = {
            'spec_id': 5,
            'vor_id': 7,
            'metrics': {'work_items_count': 3},
            'validation_errors': [],
            'output_reference': 'data/output/ВОР-ВК.xlsx',
            'status': 'ok',
        }
        with mock.patch.object(
            client.httpx, 'post', return_value=_response(201, payload)
        ) as post:
            result = client.call_vor_generations(
                discipline='ВК', spec_path='spec.xlsx', generator_type='template'
            )
        self.assertEqual(result, payload)
        _, kwargs = post.call_args
        self.assertEqual(
            kwargs['headers'], {'Authorization': 'Bearer secret-token'}
        )
        self.assertEqual(kwargs['json']['discipline'], 'ВК')
        self.assertEqual(kwargs['json']['spec_path'], 'spec.xlsx')
        self.assertEqual(kwargs['timeout'], 30)

    def test_success_multipart_bytes(self):
        payload = {
            'spec_id': 1,
            'vor_id': 2,
            'metrics': {},
            'validation_errors': [],
            'output_reference': '',
            'status': 'ok',
        }
        with mock.patch.object(
            client.httpx, 'post', return_value=_response(201, payload)
        ) as post:
            result = client.call_vor_generations(
                discipline='ВК',
                spec_bytes=b'xlsx-bytes',
                spec_filename='СО.xlsx',
            )
        self.assertEqual(result['status'], 'ok')
        _, kwargs = post.call_args
        self.assertIn('files', kwargs)
        self.assertIn('spec', kwargs['files'])
        self.assertNotIn('json', kwargs)

    def test_5xx_raises_error_with_detail(self):
        with mock.patch.object(
            client.httpx,
            'post',
            return_value=_response(502, {'detail': 'bad gateway'}),
        ):
            with self.assertRaises(VorBuilderError) as ctx:
                client.call_vor_generations(
                    discipline='ВК', spec_path='spec.xlsx'
                )
        self.assertIn('502', str(ctx.exception))
        self.assertNotIn('secret-token', str(ctx.exception))

    def test_400_raises_error(self):
        with mock.patch.object(
            client.httpx,
            'post',
            return_value=_response(400, {'detail': 'файл не найден'}),
        ):
            with self.assertRaises(VorBuilderError) as ctx:
                client.call_vor_generations(
                    discipline='ВК', spec_path='spec.xlsx'
                )
        self.assertIn('файл не найден', str(ctx.exception))

    def test_401_raises_error(self):
        with mock.patch.object(
            client.httpx, 'post', return_value=_response(401)
        ):
            with self.assertRaises(VorBuilderError):
                client.call_vor_generations(
                    discipline='ВК', spec_path='spec.xlsx'
                )

    def test_timeout_raises_timeout_error(self):
        with mock.patch.object(
            client.httpx, 'post', side_effect=httpx.ReadTimeout('timeout')
        ):
            with self.assertRaises(VorBuilderTimeoutError):
                client.call_vor_generations(
                    discipline='ВК', spec_path='spec.xlsx'
                )

    def test_network_error_raises_timeout_error(self):
        with mock.patch.object(
            client.httpx, 'post', side_effect=httpx.ConnectError('refused')
        ):
            with self.assertRaises(VorBuilderTimeoutError):
                client.call_vor_generations(
                    discipline='ВК', spec_path='spec.xlsx'
                )

    def test_missing_url_is_config_error(self):
        with override_settings(VOR_BUILDER_API_URL=''):
            with self.assertRaises(VorBuilderConfigError):
                client.call_vor_generations(
                    discipline='ВК', spec_path='spec.xlsx'
                )

    def test_missing_token_is_config_error(self):
        with override_settings(VOR_BUILDER_API_TOKEN=''):
            with self.assertRaises(VorBuilderConfigError):
                client.call_vor_generations(
                    discipline='ВК', spec_path='spec.xlsx'
                )


@override_settings(**SETTINGS)
class CheckHealthTests(SimpleTestCase):
    """GET /api/v1/health — булев статус, без исключений."""

    def test_health_ok(self):
        with mock.patch.object(
            client.httpx, 'get', return_value=_response(200, {'status': 'ok'})
        ):
            self.assertTrue(client.check_health())

    def test_health_unauthorized(self):
        with mock.patch.object(
            client.httpx, 'get', return_value=_response(401)
        ):
            self.assertFalse(client.check_health())

    def test_health_network_error(self):
        with mock.patch.object(
            client.httpx, 'get', side_effect=httpx.ConnectError('x')
        ):
            self.assertFalse(client.check_health())

    def test_health_unconfigured(self):
        with override_settings(VOR_BUILDER_API_URL=''):
            self.assertFalse(client.check_health())

    def test_health_bad_payload(self):
        with mock.patch.object(
            client.httpx, 'get', return_value=_response(200, {'status': 'no'})
        ):
            self.assertFalse(client.check_health())
