"""Шаг 4.3: инструмент search_project_documents через RAG СОД (rag_answer).

Успешный путь — реальный ``ai_checks.domain.services.rag_answer`` с
замоканными эмбеддингами/векторным бэкендом/LLM (без сети) и реальными
записями InternalDocument/InternalChunk. Недоступность сервиса —
явная ошибка ``tool_unavailable``.
"""

from __future__ import annotations

from unittest import mock

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase

from ai_checks.domain.ai_settings import AIProviderConfigError
from ai_checks.domain.models import InternalChunk, InternalDocument
from ai_checks.ports.llm import LLMResponse
from ai_checks.tests.mocks import (
    MockEmbeddingService,
    MockLLMProvider,
    MockVectorBackend,
)
from agent_builder.adapters.tools import search_project_documents as search_module
from agent_builder.adapters.tools.search_project_documents import (
    DEFAULT_LIMIT,
    SearchProjectDocumentsTool,
)
from agent_builder.ports.tool import (
    ERROR_INVALID_ARGUMENTS,
    ERROR_TOOL_ERROR,
    ERROR_TOOL_UNAVAILABLE,
)
from storage.domain.models import Company, Document, Project, Section

DIM = 1024
QUESTION = 'Какие минимальные габариты лифтовой шахты?'
CHUNK_TEXT = 'Минимальные габариты лифтовой шахты — по СП 113.13330.'


class _EmptyProjectBackend:
    """Пустой бэкенд проектных чанков (в тесте ищем только по базе знаний)."""

    def __init__(self):
        self.calls = []

    def search(self, vector, filters, top_k):
        self.calls.append({'filters': dict(filters or {}), 'top_k': top_k})
        return []


class SearchProjectDocumentsSuccessTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser(
            username='ab_search_user', email='ab@example.com',
            password='TestPass123',
        )
        self.company = Company.objects.create(name='Компания А')
        self.project = Project.objects.create(
            company=self.company, code='A-1', name='Проект А',
            status='active', created_by=self.user,
        )
        section = Section.objects.create(
            project=self.project, code='АР', name='Архитектура', order=1,
        )
        document = Document.objects.create(
            project=self.project, section=section, code='A-1-DOC',
            name='Источник A-1', doc_type='report', status='draft',
            created_by=self.user,
        )
        internal = InternalDocument.objects.create(
            tenant_scope='company', company=self.company, project=None,
            source_document=document, doc_type='internal_standard',
            title='СП по лифтам', is_active=True, created_by=self.user,
        )
        self.embedding = MockEmbeddingService(dim=DIM)
        self.chunk = InternalChunk.objects.create(
            document=internal, seq=0, text=CHUNK_TEXT,
            embedding=self.embedding.embed_texts([CHUNK_TEXT])[0],
        )
        self.vector_backend = MockVectorBackend()
        self.project_backend = _EmptyProjectBackend()
        self.answer_text = 'Габариты шахты описаны в источнике [1].'
        self.llm = MockLLMProvider(
            responses=[LLMResponse(text=self.answer_text)],
        )
        self.tool = SearchProjectDocumentsTool(
            project_id=self.project.pk,
            company_id=self.company.pk,
            user=self.user,
            embedding_service=self.embedding,
            vector_backend=self.vector_backend,
            project_backend=self.project_backend,
            llm_provider=self.llm,
        )

    def test_successful_search_returns_rag_sources(self):
        result = self.tool.call({'query': QUESTION})
        self.assertTrue(result.ok, result.error_message)
        self.assertIsNone(result.error_code)
        self.assertEqual(result.attempts, 1)
        output = result.output
        self.assertEqual(output['answer'], self.answer_text)
        self.assertEqual(len(output['sources']), 1)
        source = output['sources'][0]
        self.assertEqual(source['chunk_id'], self.chunk.pk)
        self.assertEqual(source['document_title'], 'СП по лифтам')
        self.assertEqual(source['text'], CHUNK_TEXT)
        self.assertEqual(source['type'], 'standard')
        self.assertEqual(source['tenant_scope'], 'company')
        self.assertGreater(source['score'], 0)
        # Контекст company/project дошёл до векторного поиска.
        self.assertEqual(
            self.vector_backend.calls[0]['filters'],
            {
                'company_id': self.company.pk,
                'project_id': self.project.pk,
            },
        )
        self.assertEqual(self.vector_backend.calls[0]['top_k'], DEFAULT_LIMIT)
        self.assertEqual(self.embedding.calls[-1], [QUESTION])

    def test_limit_maps_to_top_k(self):
        result = self.tool.call({'query': QUESTION, 'limit': 7})
        self.assertTrue(result.ok, result.error_message)
        self.assertEqual(self.vector_backend.calls[0]['top_k'], 7)

    def test_empty_search_returns_empty_answer_not_error(self):
        from ai_checks.domain.services import RAG_NO_INFO_ANSWER

        tool = SearchProjectDocumentsTool(
            project_id=self.project.pk,
            company_id=self.company.pk,
            user=self.user,
            embedding_service=self.embedding,
            vector_backend=_EmptyProjectBackend(),
            project_backend=_EmptyProjectBackend(),
            llm_provider=self.llm,
        )
        result = tool.call({'query': 'несуществующий термин'})
        self.assertTrue(result.ok, result.error_message)
        self.assertEqual(result.output['sources'], [])
        self.assertEqual(result.output['answer'], RAG_NO_INFO_ANSWER)

    def test_invalid_arguments(self):
        cases = [
            {},
            {'query': 1},
            {'query': '   '},
            {'query': 'x', 'limit': 0},
            {'query': 'x', 'limit': 21},
            {'query': 'x', 'limit': '3'},
            {'query': 'x', 'company_id': 999},
            {'query': 'x', 'project_id': 999},
            {'query': 'x', 'extra': 1},
        ]
        for arguments in cases:
            with self.subTest(arguments=arguments):
                result = self.tool.call(arguments)
                self.assertFalse(result.ok)
                self.assertEqual(result.error_code, ERROR_INVALID_ARGUMENTS)
        self.assertEqual(self.vector_backend.calls, [])
        self.assertEqual(self.llm.calls, [])

    def test_tool_declaration(self):
        tool = SearchProjectDocumentsTool()
        self.assertEqual(tool.name, 'search_project_documents')
        self.assertTrue(tool.idempotent)
        self.assertFalse(tool.dangerous)
        self.assertFalse(tool.requires_approval)
        spec = tool.spec()
        self.assertEqual(
            sorted(spec['input_schema']['properties']), ['limit', 'query'],
        )
        self.assertEqual(spec['input_schema']['required'], ['query'])


class _FakeSearch:
    def __init__(self, result=None, exc=None):
        self.result = result if result is not None else {
            'answer': 'ok', 'sources': [],
        }
        self.exc = exc
        self.kwargs = []

    def __call__(self, **kwargs):
        self.kwargs.append(kwargs)
        if self.exc is not None:
            raise self.exc
        return self.result


class SearchProjectDocumentsFailureTests(SimpleTestCase):
    def test_search_fn_receives_context_kwargs(self):
        fake = _FakeSearch(result={
            'answer': 'ответ',
            'sources': [{'document_title': 'Д', 'text': 'Т', 'score': 0.5}],
            'query_id': 1,
        })
        tool = SearchProjectDocumentsTool(
            project_id=3, company_id=4, user='u', search_fn=fake,
        )
        result = tool.call({'query': '  лифты  ', 'limit': 2})
        self.assertTrue(result.ok, result.error_message)
        self.assertEqual(result.output, {
            'answer': 'ответ',
            'sources': [{'document_title': 'Д', 'text': 'Т', 'score': 0.5}],
        })
        self.assertEqual(fake.kwargs, [{
            'question': 'лифты',
            'project_id': 3,
            'company_id': 4,
            'user': 'u',
            'top_k': 2,
        }])

    def test_missing_service_import_is_tool_unavailable(self):
        tool = SearchProjectDocumentsTool()
        with mock.patch.object(
            search_module, '_load_default_search',
            side_effect=ImportError('No module named ai_checks'),
        ):
            result = tool.call({'query': QUESTION})
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, ERROR_TOOL_UNAVAILABLE)
        self.assertIn('недоступен', result.error_message)
        self.assertNotIn('ai_checks', result.error_message)

    def test_non_callable_service_is_tool_unavailable(self):
        tool = SearchProjectDocumentsTool()
        with mock.patch.object(
            search_module, '_load_default_search', return_value=None,
        ):
            result = tool.call({'query': QUESTION})
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, ERROR_TOOL_UNAVAILABLE)

    def test_not_implemented_search_is_tool_unavailable(self):
        fake = _FakeSearch(exc=NotImplementedError(
            'Векторный поиск доступен только на PostgreSQL',
        ))
        tool = SearchProjectDocumentsTool(search_fn=fake)
        result = tool.call({'query': QUESTION})
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, ERROR_TOOL_UNAVAILABLE)
        self.assertIn('NotImplementedError', result.error_message)

    def test_config_error_is_tool_unavailable(self):
        fake = _FakeSearch(exc=AIProviderConfigError('нет ключа'))
        tool = SearchProjectDocumentsTool(search_fn=fake)
        result = tool.call({'query': QUESTION})
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, ERROR_TOOL_UNAVAILABLE)

    def test_unexpected_error_is_tool_error(self):
        fake = _FakeSearch(exc=RuntimeError('boom'))
        tool = SearchProjectDocumentsTool(search_fn=fake)
        result = tool.call({'query': QUESTION})
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, ERROR_TOOL_ERROR)
        self.assertIn('RuntimeError', result.error_message)
        self.assertNotIn('boom', result.error_message)

    def test_unexpected_result_shape_is_tool_error(self):
        tool = SearchProjectDocumentsTool(search_fn=lambda **kw: 'not a dict')
        result = tool.call({'query': QUESTION})
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, ERROR_TOOL_ERROR)
