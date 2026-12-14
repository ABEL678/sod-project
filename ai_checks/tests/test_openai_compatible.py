"""T5 плана v2: OpenAI-совместимые адаптеры и ``net_guard`` (§2.7, §3.2 T5).

Сеть не используется: ``httpx.Client`` подменяется фейком, пишущим вызовы,
а DNS-резолв ``net_guard`` — функцией ``resolve_host_addresses`` (шов для
тестов). Проверяются: URL/заголовки/payload обоих адаптеров, Bearer-ключ,
``json_mode``, маппинг по ``index``, отсутствие ретраев на 401/403,
безопасные тексты ошибок, проверка размерности и все правила ``net_guard``
(схема, хост, userinfo/query/fragment, путь эндпоинта, непубличные адреса,
allowlist, DNS-проверка перед каждым вызовом).
"""

from __future__ import annotations

from unittest.mock import patch

import httpx
from django.test import SimpleTestCase, override_settings

import ai_checks.adapters.embedding_openai as embedding_openai
import ai_checks.adapters.llm_openai as llm_openai
from ai_checks.adapters import net_guard
from ai_checks.adapters.embedding_openai import OpenAICompatibleEmbedding
from ai_checks.adapters.llm_openai import OpenAICompatibleProvider
from ai_checks.adapters.net_guard import (
    UnsafeURL,
    ensure_url_allowed,
    validate_base_url,
)

PUBLIC_IP = '93.184.216.34'
BASE_URL = 'https://api.example.com/v1'
LLM_KEY = 'sk-client-llm-Secret123'
EMBED_KEY = 'sk-client-emb-Secret456'


class FakeResponse:
    """Ответ httpx: данные, статус и ``raise_for_status`` как у настоящего."""

    def __init__(self, data, status_code: int = 200) -> None:
        self._data = data
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            request = httpx.Request('POST', BASE_URL)
            raise httpx.HTTPStatusError(
                f'HTTP {self.status_code}',
                request=request,
                response=httpx.Response(self.status_code, request=request),
            )

    def json(self):
        return self._data


class FakeChatClient:
    """Фейковый ``httpx.Client`` для /chat/completions."""

    posts: list[dict] = []
    init_kwargs: dict = {}
    status_code = 200

    def __init__(self, *args, **kwargs) -> None:
        FakeChatClient.init_kwargs = kwargs

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def post(self, url, headers=None, json=None, data=None):
        FakeChatClient.posts.append({
            'url': url,
            'headers': headers or {},
            'json': json,
            'data': data,
        })
        return FakeResponse(
            {
                'choices': [{'message': {'content': 'Ответ провайдера'}}],
                'model': (json or {}).get('model', 'provider-model'),
                'usage': {'prompt_tokens': 5, 'completion_tokens': 9},
                'id': 'chat-42',
            },
            status_code=FakeChatClient.status_code,
        )


class FakeEmbedClient:
    """Фейковый ``httpx.Client`` для /embeddings (строки идут в обратном порядке)."""

    posts: list[dict] = []
    init_kwargs: dict = {}
    status_code = 200
    vector: list[float] = [0.1, 0.2, 0.3, 0.4]

    def __init__(self, *args, **kwargs) -> None:
        FakeEmbedClient.init_kwargs = kwargs

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def post(self, url, headers=None, json=None):
        FakeEmbedClient.posts.append({
            'url': url,
            'headers': headers or {},
            'json': json,
        })
        texts = (json or {}).get('input', [])
        rows = [
            {'index': index, 'embedding': list(FakeEmbedClient.vector)}
            for index in range(len(texts))
        ]
        # Порядок строк намеренно обратный: адаптер обязан мапить по index.
        return FakeResponse({'data': list(reversed(rows))},
                            status_code=FakeEmbedClient.status_code)


class PublicDNSTestCase(SimpleTestCase):
    """База: DNS-резолв всегда даёт публичный адрес (сеть не используется)."""

    def setUp(self):
        super().setUp()
        dns = patch.object(
            net_guard, 'resolve_host_addresses', return_value=(PUBLIC_IP,),
        )
        dns.start()
        self.addCleanup(dns.stop)


# --- net_guard --------------------------------------------------------------


class NetGuardSyntaxTests(SimpleTestCase):
    """Схема, хост, userinfo/query/fragment, путь эндпоинта, allowlist."""

    def _validate(self, url, addresses=(PUBLIC_IP,), **kwargs):
        with patch.object(net_guard, 'resolve_host_addresses',
                          return_value=tuple(addresses)):
            return validate_base_url(url, **kwargs)

    def test_https_public_base_url_is_allowed_and_normalized(self):
        self.assertEqual(
            self._validate('https://api.example.com/v1/'),
            'https://api.example.com/v1',
        )
        self.assertEqual(
            self._validate('  https://api.example.com/v1  '),
            'https://api.example.com/v1',
        )

    def test_http_is_rejected(self):
        with self.assertRaises(UnsafeURL) as ctx:
            self._validate('http://api.example.com/v1')
        self.assertIn('https', str(ctx.exception))

    def test_url_without_scheme_is_rejected(self):
        for url in ('api.example.com/v1', '', '   '):
            with self.subTest(url=url):
                with self.assertRaises(UnsafeURL):
                    self._validate(url)

    def test_other_schemes_are_rejected(self):
        for url in ('ftp://api.example.com/v1', 'file:///etc/passwd'):
            with self.subTest(url=url):
                with self.assertRaises(UnsafeURL):
                    self._validate(url)

    def test_missing_host_is_rejected(self):
        with self.assertRaises(UnsafeURL) as ctx:
            self._validate('https:///v1')
        self.assertIn('хост', str(ctx.exception))

    def test_userinfo_is_rejected(self):
        for url in ('https://user:pass@api.example.com/v1',
                    'https://user@api.example.com/v1',
                    'https://@api.example.com/v1'):
            with self.subTest(url=url):
                with self.assertRaises(UnsafeURL) as ctx:
                    self._validate(url)
                self.assertIn('userinfo', str(ctx.exception))

    def test_query_is_rejected(self):
        with self.assertRaises(UnsafeURL) as ctx:
            self._validate('https://api.example.com/v1?token=abc')
        self.assertIn('query', str(ctx.exception))

    def test_fragment_is_rejected(self):
        with self.assertRaises(UnsafeURL) as ctx:
            self._validate('https://api.example.com/v1#frag')
        self.assertIn('fragment', str(ctx.exception))

    def test_endpoint_paths_are_rejected(self):
        for url in ('https://api.example.com/v1/chat/completions',
                    'https://api.example.com/v1/embeddings',
                    'https://api.example.com/v1/chat/completions/'):
            with self.subTest(url=url):
                with self.assertRaises(UnsafeURL) as ctx:
                    self._validate(url)
                self.assertIn('https://host/v1', str(ctx.exception))

    def test_whitespace_inside_url_is_rejected(self):
        with self.assertRaises(UnsafeURL):
            self._validate('https://api.example.com/v 1')

    def test_resolve_false_skips_dns(self):
        with patch.object(net_guard, 'resolve_host_addresses') as resolve:
            self.assertEqual(
                validate_base_url('https://api.example.com/v1',
                                  resolve=False),
                'https://api.example.com/v1',
            )
        resolve.assert_not_called()

    def test_allowlist_empty_means_no_restriction(self):
        with override_settings(AI_COMPANY_AI_ALLOWED_HOSTS=''):
            self._validate('https://any.example.com/v1')

    def test_allowlist_allows_listed_host_only(self):
        with override_settings(
            AI_COMPANY_AI_ALLOWED_HOSTS='api.example.com, llm.client.ru',
        ):
            self.assertEqual(
                self._validate('https://api.example.com/v1'),
                'https://api.example.com/v1',
            )
            with self.assertRaises(UnsafeURL) as ctx:
                self._validate('https://other.example.com/v1')
            self.assertIn('AI_COMPANY_AI_ALLOWED_HOSTS', str(ctx.exception))


class NetGuardAddressTests(SimpleTestCase):
    """DNS-резолв и запрет непубличных адресов."""

    def _validate(self, url, addresses):
        with patch.object(net_guard, 'resolve_host_addresses',
                          return_value=tuple(addresses)):
            return validate_base_url(url)

    def test_public_address_is_allowed(self):
        self.assertEqual(
            self._validate('https://api.example.com/v1', (PUBLIC_IP,)),
            'https://api.example.com/v1',
        )

    def test_non_public_addresses_are_rejected(self):
        cases = (
            ('loopback-v4', 'https://localhost/v1', ('127.0.0.1',)),
            ('loopback-v4-literal', 'https://127.0.0.1/v1', ('127.0.0.1',)),
            ('rfc1918-10', 'https://llm.internal.corp/v1', ('10.0.0.5',)),
            ('rfc1918-172', 'https://llm.internal.corp/v1', ('172.16.7.9',)),
            ('rfc1918-192', 'https://llm.internal.corp/v1', ('192.168.1.7',)),
            ('link-local-metadata', 'https://metadata.example.com/v1',
             ('169.254.169.254',)),
            ('link-local-v6', 'https://metadata.example.com/v1',
             ('fe80::1',)),
            ('loopback-v6', 'https://localhost/v1', ('::1',)),
            ('multicast', 'https://api.example.com/v1', ('224.0.0.1',)),
            ('multicast-v6', 'https://api.example.com/v1', ('ff02::1',)),
            ('reserved', 'https://api.example.com/v1', ('240.0.0.1',)),
            ('ipv4-mapped-private', 'https://api.example.com/v1',
             ('::ffff:10.0.0.9',)),
            ('unspecified', 'https://api.example.com/v1', ('0.0.0.0',)),
        )
        for name, url, addresses in cases:
            with self.subTest(case=name):
                with self.assertRaises(UnsafeURL) as ctx:
                    self._validate(url, addresses)
                self.assertIn('непубличный адрес', str(ctx.exception))

    def test_any_non_public_address_refuses_the_host(self):
        with self.assertRaises(UnsafeURL):
            self._validate('https://api.example.com/v1',
                           (PUBLIC_IP, '10.0.0.5'))

    def test_empty_dns_answer_is_rejected(self):
        with self.assertRaises(UnsafeURL) as ctx:
            self._validate('https://api.example.com/v1', ())
        self.assertIn('не имеет адресов', str(ctx.exception))

    def test_dns_failure_is_rejected(self):
        with patch.object(net_guard, 'resolve_host_addresses',
                          side_effect=net_guard.socket.gaierror('нет такого')):
            with self.assertRaises(UnsafeURL) as ctx:
                validate_base_url('https://api.example.com/v1')
        self.assertIn('не разрешается в DNS', str(ctx.exception))

    def test_garbage_address_is_rejected(self):
        with self.assertRaises(UnsafeURL) as ctx:
            self._validate('https://api.example.com/v1', ('not-an-ip',))
        self.assertIn('некорректный адрес', str(ctx.exception))

    def test_ensure_url_allowed_resolves_and_refuses(self):
        with patch.object(net_guard, 'resolve_host_addresses',
                          return_value=('10.0.0.5',)):
            with self.assertRaises(UnsafeURL):
                ensure_url_allowed('https://api.example.com/v1')

    def test_private_literal_ip_without_dns_is_still_rejected(self):
        with patch.object(net_guard, 'resolve_host_addresses',
                          return_value=('169.254.169.254',)):
            with self.assertRaises(UnsafeURL):
                ensure_url_allowed('https://169.254.169.254/latest')


# --- OpenAI-совместимый LLM -------------------------------------------------


class OpenAICompatibleProviderTests(PublicDNSTestCase):
    def setUp(self):
        super().setUp()
        FakeChatClient.posts = []
        FakeChatClient.init_kwargs = {}
        FakeChatClient.status_code = 200
        pause = patch.object(llm_openai, 'RETRY_PAUSE_SECONDS', 0)
        pause.start()
        self.addCleanup(pause.stop)

    def _provider(self, **kwargs):
        options = dict(
            api_key=LLM_KEY, model='client-llm', base_url=BASE_URL,
            timeout=12.0, verify_ssl=True, retries=2,
        )
        options.update(kwargs)
        return OpenAICompatibleProvider(**options)

    def _complete(self, provider=None, **kwargs):
        provider = provider or self._provider()
        with patch.object(llm_openai.httpx, 'Client', FakeChatClient):
            return provider.complete(
                [{'role': 'user', 'content': 'Привет'}], **kwargs,
            )

    def test_request_url_headers_and_payload(self):
        result = self._complete()

        self.assertEqual(len(FakeChatClient.posts), 1)
        post = FakeChatClient.posts[0]
        self.assertEqual(post['url'], f'{BASE_URL}/chat/completions')
        self.assertEqual(post['headers']['Authorization'],
                         f'Bearer {LLM_KEY}')
        self.assertEqual(post['headers']['Content-Type'],
                         'application/json')
        self.assertEqual(post['json'], {
            'model': 'client-llm',
            'messages': [{'role': 'user', 'content': 'Привет'}],
        })
        self.assertNotIn('response_format', post['json'])

        self.assertEqual(result.text, 'Ответ провайдера')
        self.assertEqual(result.model, 'client-llm')
        self.assertEqual(result.prompt_tokens, 5)
        self.assertEqual(result.completion_tokens, 9)
        self.assertEqual(result.raw['id'], 'chat-42')

    def test_json_mode_adds_response_format(self):
        self._complete(json_mode=True)
        payload = FakeChatClient.posts[0]['json']
        self.assertEqual(payload['response_format'],
                         {'type': 'json_object'})

    def test_client_disables_redirects(self):
        self._complete()
        self.assertIs(FakeChatClient.init_kwargs['follow_redirects'], False)
        self.assertEqual(FakeChatClient.init_kwargs['timeout'], 12.0)
        self.assertIs(FakeChatClient.init_kwargs['verify'], True)

    def test_model_argument_is_ignored(self):
        """R10: модель — только из конфигурации компании."""
        self._complete(model='GigaChat-3-Pro')
        self.assertEqual(FakeChatClient.posts[0]['json']['model'],
                         'client-llm')

    def test_missing_api_key_raises_without_leaking(self):
        with self.assertRaises(RuntimeError) as ctx:
            self._provider(api_key='   ')
        self.assertIn('API-ключ', str(ctx.exception))
        self.assertEqual(FakeChatClient.posts, [])

    def test_missing_model_raises(self):
        with self.assertRaises(RuntimeError) as ctx:
            self._provider(model='')
        self.assertIn('модель', str(ctx.exception))

    def test_unsafe_base_url_is_rejected_before_any_request(self):
        for url in ('http://api.example.com/v1',
                    'https://api.example.com/v1/chat/completions',
                    'https://user:pass@api.example.com/v1'):
            with self.subTest(url=url):
                with self.assertRaises(UnsafeURL):
                    self._provider(base_url=url)
        self.assertEqual(FakeChatClient.posts, [])

    def test_401_raises_without_retries(self):
        FakeChatClient.status_code = 401
        with self.assertRaises(RuntimeError) as ctx:
            self._complete()
        self.assertEqual(len(FakeChatClient.posts), 1)
        message = str(ctx.exception)
        self.assertIn('401', message)
        self.assertNotIn(LLM_KEY, message)

    def test_403_raises_without_retries(self):
        FakeChatClient.status_code = 403
        with self.assertRaises(RuntimeError) as ctx:
            self._complete()
        self.assertEqual(len(FakeChatClient.posts), 1)
        self.assertIn('403', str(ctx.exception))

    def test_server_error_retries_then_raises_safe_message(self):
        FakeChatClient.status_code = 500
        with self.assertRaises(RuntimeError) as ctx:
            self._complete()
        self.assertEqual(len(FakeChatClient.posts), 2)
        self.assertNotIn(LLM_KEY, str(ctx.exception))

    def test_private_address_at_call_time_blocks_request(self):
        provider = self._provider()
        with patch.object(net_guard, 'resolve_host_addresses',
                          return_value=('10.0.0.7',)), \
                patch.object(llm_openai.httpx, 'Client', FakeChatClient):
            with self.assertRaises(UnsafeURL):
                provider.complete([{'role': 'user', 'content': 'a'}])
        self.assertEqual(FakeChatClient.posts, [])

    def test_broken_response_payload_raises_safe_message(self):
        provider = self._provider()

        class BrokenClient(FakeChatClient):
            def post(self, url, headers=None, json=None, data=None):
                return FakeResponse({'unexpected': True})

        with patch.object(llm_openai.httpx, 'Client', BrokenClient):
            with self.assertRaises(RuntimeError) as ctx:
                provider.complete([{'role': 'user', 'content': 'a'}])
        message = str(ctx.exception)
        self.assertNotIn(LLM_KEY, message)
        self.assertNotIn('unexpected', message)


# --- OpenAI-совместимые эмбеддинги -----------------------------------------


class OpenAICompatibleEmbeddingTests(PublicDNSTestCase):
    def setUp(self):
        super().setUp()
        FakeEmbedClient.posts = []
        FakeEmbedClient.init_kwargs = {}
        FakeEmbedClient.status_code = 200
        FakeEmbedClient.vector = [0.1, 0.2, 0.3, 0.4]
        pause = patch.object(
            embedding_openai, 'RETRY_PAUSE_SECONDS', 0,
        )
        pause.start()
        self.addCleanup(pause.stop)

    def _embedding(self, **kwargs):
        options = dict(
            api_key=EMBED_KEY, base_url=BASE_URL, model='client-embed',
            dim=4, timeout=30.0, batch_size=8, verify_ssl=True,
        )
        options.update(kwargs)
        return OpenAICompatibleEmbedding(**options)

    def _embed(self, service, texts):
        with patch.object(embedding_openai.httpx, 'Client', FakeEmbedClient):
            return service.embed_texts(texts)

    def test_request_url_headers_and_payload(self):
        service = self._embedding()
        vectors = self._embed(service, ['текст 1', 'текст 2'])

        self.assertEqual(len(FakeEmbedClient.posts), 1)
        post = FakeEmbedClient.posts[0]
        self.assertEqual(post['url'], f'{BASE_URL}/embeddings')
        self.assertEqual(post['headers']['Authorization'],
                         f'Bearer {EMBED_KEY}')
        self.assertEqual(post['headers']['Content-Type'],
                         'application/json')
        self.assertEqual(post['json'], {
            'model': 'client-embed',
            'input': ['текст 1', 'текст 2'],
        })

    def test_vectors_are_mapped_by_index(self):
        class IndexedClient(FakeEmbedClient):
            """Строки data приходят в перепутанном порядке."""

            def post(self, url, headers=None, json=None):
                texts = (json or {}).get('input', [])
                rows = [
                    {'index': index, 'embedding': [float(index), 1.0]}
                    for index in range(len(texts))
                ]
                return FakeResponse({'data': list(reversed(rows))})

        service = self._embedding(dim=2)
        with patch.object(embedding_openai.httpx, 'Client', IndexedClient):
            vectors = service.embed_texts(['a', 'b', 'c'])

        self.assertEqual(vectors, [[0.0, 1.0], [1.0, 1.0], [2.0, 1.0]])

    def test_model_version_and_space(self):
        service = self._embedding(dim=1024)
        self.assertEqual(service.model_version, 'openai:client-embed:v1')
        self.assertEqual(service.dim, 1024)
        self.assertEqual(service.space, 'openai-embeddings:client-embed:1024')
        self.assertEqual(self._embedding(dim=4).space,
                         'openai-embeddings:client-embed:4')

    def test_dimension_mismatch_raises_with_reindex_hint(self):
        FakeEmbedClient.vector = [0.1, 0.2, 0.3]
        service = self._embedding(dim=1024)
        with self.assertRaises(RuntimeError) as ctx:
            self._embed(service, ['текст'])
        message = str(ctx.exception)
        self.assertIn('3', message)
        self.assertIn('1024', message)
        self.assertIn('несовместима', message)
        self.assertIn('переиндексация', message)

    def test_missing_api_key_raises_without_leaking(self):
        with self.assertRaises(RuntimeError) as ctx:
            self._embedding(api_key='')
        self.assertIn('fail-closed', str(ctx.exception))
        self.assertEqual(FakeEmbedClient.posts, [])

    def test_missing_model_raises(self):
        with self.assertRaises(RuntimeError) as ctx:
            self._embedding(model=' ')
        self.assertIn('модель', str(ctx.exception))

    def test_unsafe_base_url_is_rejected_before_any_request(self):
        for url in ('http://api.example.com/v1',
                    'https://api.example.com/v1/embeddings',
                    'https://api.example.com/v1?x=1'):
            with self.subTest(url=url):
                with self.assertRaises(UnsafeURL):
                    self._embedding(base_url=url)
        self.assertEqual(FakeEmbedClient.posts, [])

    def test_client_disables_redirects(self):
        service = self._embedding()
        self._embed(service, ['текст'])
        self.assertIs(FakeEmbedClient.init_kwargs['follow_redirects'], False)
        self.assertEqual(FakeEmbedClient.init_kwargs['timeout'], 30.0)

    def test_401_raises_without_retries(self):
        FakeEmbedClient.status_code = 401
        service = self._embedding()
        with self.assertRaises(RuntimeError) as ctx:
            self._embed(service, ['текст'])
        self.assertEqual(len(FakeEmbedClient.posts), 1)
        message = str(ctx.exception)
        self.assertIn('401', message)
        self.assertNotIn(EMBED_KEY, message)

    def test_batches_preserve_order_and_size(self):
        service = self._embedding(batch_size=2)
        vectors = self._embed(service, ['1', '2', '3', '4', '5'])

        self.assertEqual(len(FakeEmbedClient.posts), 3)
        sizes = [len(post['json']['input'])
                 for post in FakeEmbedClient.posts]
        self.assertEqual(sizes, [2, 2, 1])
        self.assertEqual(
            [text for post in FakeEmbedClient.posts
             for text in post['json']['input']],
            ['1', '2', '3', '4', '5'],
        )
        self.assertEqual(len(vectors), 5)

    def test_empty_texts_make_no_request(self):
        service = self._embedding()
        self.assertEqual(self._embed(service, []), [])
        self.assertEqual(FakeEmbedClient.posts, [])

    def test_private_address_at_call_time_blocks_request(self):
        service = self._embedding()
        with patch.object(net_guard, 'resolve_host_addresses',
                          return_value=('127.0.0.1',)), \
                patch.object(embedding_openai.httpx, 'Client',
                             FakeEmbedClient):
            with self.assertRaises(UnsafeURL):
                service.embed_texts(['текст'])
        self.assertEqual(FakeEmbedClient.posts, [])

    def test_broken_response_payload_raises_safe_message(self):
        class BrokenClient(FakeEmbedClient):
            def post(self, url, headers=None, json=None):
                return FakeResponse({'unexpected': True})

        service = self._embedding()
        with patch.object(embedding_openai.httpx, 'Client', BrokenClient):
            with self.assertRaises(RuntimeError) as ctx:
                service.embed_texts(['текст'])
        message = str(ctx.exception)
        self.assertNotIn(EMBED_KEY, message)
        self.assertNotIn('unexpected', message)
