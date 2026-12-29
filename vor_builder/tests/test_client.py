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

    def test_llm_config_fields_passed_in_json(self):
        """llm_* поля компании передаются в JSON-запросе."""
        payload = {'spec_id': 1, 'vor_id': 2, 'status': 'ok'}
        with mock.patch.object(
            client.httpx, 'post', return_value=_response(201, payload)
        ) as post:
            client.call_vor_generations(
                discipline='ВК',
                spec_path='spec.xlsx',
                generator_type='hybrid',
                llm_config={
                    'provider': 'openai_compatible',
                    'base_url': 'https://foundation-models.api.cloud.ru/v1',
                    'model': 'GigaChat/GigaChat-4-708B-A41',
                    'api_key': 'sk-company-secret',
                },
            )
        _, kwargs = post.call_args
        body = kwargs['json']
        self.assertEqual(body['generator_type'], 'hybrid')
        self.assertEqual(body['llm_provider'], 'openai_compatible')
        self.assertEqual(
            body['llm_base_url'], 'https://foundation-models.api.cloud.ru/v1'
        )
        self.assertEqual(body['llm_model'], 'GigaChat/GigaChat-4-708B-A41')
        self.assertEqual(body['llm_api_key'], 'sk-company-secret')

    def test_llm_config_fields_passed_in_multipart(self):
        """llm_* поля компании передаются в multipart-форме."""
        payload = {'spec_id': 1, 'vor_id': 2, 'status': 'ok'}
        with mock.patch.object(
            client.httpx, 'post', return_value=_response(201, payload)
        ) as post:
            client.call_vor_generations(
                discipline='ВК',
                spec_bytes=b'xlsx-bytes',
                spec_filename='СО.xlsx',
                generator_type='hybrid',
                llm_config={
                    'provider': 'openai_compatible',
                    'base_url': 'https://foundation-models.api.cloud.ru/v1',
                    'model': 'GigaChat/GigaChat-4-708B-A41',
                    'api_key': 'sk-company-secret',
                },
            )
        _, kwargs = post.call_args
        data = kwargs['data']
        self.assertEqual(data['llm_base_url'], 'https://foundation-models.api.cloud.ru/v1')
        self.assertEqual(data['llm_model'], 'GigaChat/GigaChat-4-708B-A41')
        self.assertEqual(data['llm_api_key'], 'sk-company-secret')

    def test_no_llm_config_no_llm_fields(self):
        """Без llm_config поля llm_* в запросе отсутствуют."""
        payload = {'spec_id': 1, 'vor_id': 2, 'status': 'ok'}
        with mock.patch.object(
            client.httpx, 'post', return_value=_response(201, payload)
        ) as post:
            client.call_vor_generations(
                discipline='ВК', spec_path='spec.xlsx', generator_type='template'
            )
        _, kwargs = post.call_args
        self.assertNotIn('llm_base_url', kwargs['json'])
        self.assertNotIn('llm_api_key', kwargs['json'])

    def test_error_does_not_leak_llm_key(self):
        """Ошибка ответа не содержит ключ LLM компании."""
        with mock.patch.object(
            client.httpx,
            'post',
            return_value=_response(400, {'detail': 'ошибка'}),
        ):
            with self.assertRaises(VorBuilderError) as ctx:
                client.call_vor_generations(
                    discipline='ВК',
                    spec_path='spec.xlsx',
                    llm_config={
                        'provider': 'openai_compatible',
                        'base_url': 'https://foundation-models.api.cloud.ru/v1',
                        'model': 'm',
                        'api_key': 'sk-company-secret',
                    },
                )
        self.assertNotIn('sk-company-secret', str(ctx.exception))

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

    def test_download_vor_file_success(self):
        """download_vor_file возвращает байты xlsx и передаёт токен."""
        request = httpx.Request(
            'GET', 'https://vor.example.test/api/v1/generations/7/file'
        )
        with mock.patch.object(
            client.httpx,
            'get',
            return_value=httpx.Response(200, content=b'xlsx-bytes', request=request),
        ) as get:
            content = client.download_vor_file(7)
        self.assertEqual(content, b'xlsx-bytes')
        url = get.call_args.args[0]
        self.assertTrue(url.endswith('/api/v1/generations/7/file'))
        _, kwargs = get.call_args
        self.assertEqual(
            kwargs['headers'], {'Authorization': 'Bearer secret-token'}
        )
        self.assertEqual(kwargs['timeout'], 30)

    def test_download_vor_file_404_raises(self):
        with mock.patch.object(
            client.httpx,
            'get',
            return_value=_response(404, {'detail': 'файл ВОР не найден'}),
        ):
            with self.assertRaises(VorBuilderError) as ctx:
                client.download_vor_file(7)
        self.assertIn('файл ВОР не найден', str(ctx.exception))
        self.assertNotIn('secret-token', str(ctx.exception))

    def test_download_vor_file_empty_body_raises(self):
        request = httpx.Request(
            'GET', 'https://vor.example.test/api/v1/generations/7/file'
        )
        with mock.patch.object(
            client.httpx,
            'get',
            return_value=httpx.Response(200, content=b'', request=request),
        ):
            with self.assertRaises(VorBuilderError):
                client.download_vor_file(7)

    def test_download_vor_file_timeout(self):
        with mock.patch.object(
            client.httpx, 'get', side_effect=httpx.ReadTimeout('timeout')
        ):
            with self.assertRaises(VorBuilderTimeoutError):
                client.download_vor_file(7)

    def test_download_vor_file_missing_url(self):
        with override_settings(VOR_BUILDER_API_URL=''):
            with self.assertRaises(VorBuilderConfigError):
                client.download_vor_file(7)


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
