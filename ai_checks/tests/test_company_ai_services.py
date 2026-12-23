"""T6 плана v2: компания и пространство эмбеддингов в сервисах ИИ.

Покрывает §2.8/§3.2 T6 — четыре точки создания сервисов в
``ai_checks/domain/services.py``:

- ``index_document``: компания документа (company/project/global) уходит в
  фабрику эмбеддингов, чанки получают ``embedding_space`` сервиса;
- ``index_project_document``: компания — владелец проекта версии
  (``document__project__company`` в ``select_related``), чанки — ``space``;
- ``rag_answer``: ``company_id`` определяется **до** фабрики эмбеддингов,
  фабрика и LLM-фабрика получают компанию, оба поиска — фильтр
  ``embedding_space`` (только если он непустой);
- ``generate_gip_report``: LLM-фабрика получает ``company=project.company``.

Сети нет: фабрики подменяются шпионами, LLM — моки/заглушки. Пространство
проверяется на моках с явным свойством ``space`` и без него
(совместимость DI-моков: пусто → поле/фильтр не задаётся).
"""

from __future__ import annotations

from io import BytesIO
from unittest import mock

from cryptography.fernet import Fernet
from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from reportlab.pdfgen import canvas as rl_canvas

from ai_checks.adapters.llm_http import StubLLMProvider
from ai_checks.adapters.llm_openai import OpenAICompatibleProvider
from ai_checks.domain.ai_settings import save_company_ai_settings
from ai_checks.domain.models import (
    CompanyAISettings,
    InternalChunk,
    InternalDocument,
    LLMCallLog,
    ProjectDocumentChunk,
)
from ai_checks.domain.services import (
    generate_gip_report,
    index_document,
    index_project_document,
    rag_answer,
)
from ai_checks.ports.llm import LLMResponse
from ai_checks.tests.base import MediaIsolationMixin
from ai_checks.tests.mocks import (
    MockEmbeddingService,
    MockLLMProvider,
    MockProjectVectorBackend,
    MockVectorBackend,
)
from ai_checks.tests.pdfgen import cyr_font
from storage.domain.models import (
    Company,
    Document,
    DocumentVersion,
    Project,
    Section,
)

TEST_AI_SECRET_KEY = Fernet.generate_key().decode()
EMBEDDING_SPACE = 'openai-embeddings:test-embed:1024'
QUESTION = 'Какие минимальные габариты лифтовой шахты?'


def make_pdf(text: str) -> bytes:
    """Одностраничный PDF с переносимым текстом (reportlab, кириллица)."""
    font = cyr_font()
    buffer = BytesIO()
    canvas = rl_canvas.Canvas(buffer, pagesize=(595, 842))
    canvas.setFont(font, 9)
    canvas.drawString(50, 780, text)
    canvas.showPage()
    canvas.save()
    return buffer.getvalue()


class SpacedEmbeddingService(MockEmbeddingService):
    """Мок эмбеддингов с пространством (R1, план v2 §2.3)."""

    def __init__(
        self,
        dim: int = 1024,
        space: str = EMBEDDING_SPACE,
        model_version: str = 'mock-embedding@1',
    ) -> None:
        super().__init__(dim=dim, model_version=model_version)
        self._space = space

    @property
    def space(self) -> str:
        return self._space


class EmbeddingFactorySpy:
    """Шпион фабрики ``get_embedding_service(company=None)``.

    Запоминает аргумент ``company`` каждого вызова и отдаёт готовый сервис:
    проверяется и протаскивание компании, и порядок её определения.
    """

    def __init__(self, service) -> None:
        self.service = service
        self.calls: list = []

    def __call__(self, company=None):
        self.calls.append(company)
        return self.service


class LLMFactorySpy:
    """Шпион фабрики ``get_llm_provider(model=None, company=None)``."""

    def __init__(self, provider) -> None:
        self.provider = provider
        self.calls: list[dict] = []

    def __call__(self, model=None, company=None):
        self.calls.append({'model': model, 'company': company})
        return self.provider


class CompanyFixturesMixin:
    """Общие фикстуры: пользователь, компания, проект, раздел, документ."""

    def _make_project(self, company, code: str, name: str) -> Project:
        project = Project.objects.create(
            company=company, code=code, name=name,
            status='active', created_by=self.user,
        )
        section = Section.objects.create(
            project=project, code='АР', name='Архитектура', order=1,
        )
        document = Document.objects.create(
            project=project, section=section,
            code=f'{code}-DOC', name=f'Источник {code}',
            doc_type='report', status='draft', created_by=self.user,
        )
        return project


# --- index_document ---------------------------------------------------------


@override_settings(AI_GIGACHAT_AUTH_KEY='')
class IndexDocumentCompanyTests(
    CompanyFixturesMixin, MediaIsolationMixin, TestCase,
):
    """index_document: компания документа → фабрика, space → чанки."""

    def setUp(self):
        self.user = User.objects.create_superuser(
            username='t6_index', email='t6i@example.com',
            password='TestPass123',
        )
        self.company_a = Company.objects.create(name='T6-Компания А')
        self.company_b = Company.objects.create(name='T6-Компания Б')
        self.project = self._make_project(
            self.company_a, 'T6-1', 'Проект T6',
        )
        self.source_document = Document.objects.get(
            project=self.project, code__endswith='-DOC',
        )
        pdf_bytes = make_pdf('Текст источника для индексации. ' * 20)
        self.version = DocumentVersion.objects.create(
            document=self.source_document,
            version_number=1,
            file=ContentFile(pdf_bytes, name='company_ai_index.pdf'),
            file_size=len(pdf_bytes),
            uploaded_by=self.user,
            reason_text='Тестовая причина (фикстура)',
        )
        self.service = SpacedEmbeddingService()

    def _internal(self, tenant_scope, company=None, project=None):
        return InternalDocument.objects.create(
            tenant_scope=tenant_scope,
            company=company,
            project=project,
            source_document=self.source_document,
            doc_type='internal_standard',
            title=f'Источник {tenant_scope}',
            created_by=self.user,
        )

    def _index(self, internal_doc, *, factory_patch=True):
        spy = EmbeddingFactorySpy(self.service)
        target = 'ai_checks.adapters.embedding_factory.get_embedding_service'
        if factory_patch:
            with mock.patch(target, new=spy):
                count = index_document(internal_doc, self.version.file.path)
            return count, spy
        count = index_document(internal_doc, self.version.file.path)
        return count, None

    def test_company_scope_document_passes_company_to_factory(self):
        internal = self._internal(
            InternalDocument.TenantScope.COMPANY, company=self.company_a,
        )
        count, spy = self._index(internal)

        self.assertGreater(count, 0)
        self.assertEqual(spy.calls, [self.company_a])
        spaces = set(
            internal.chunks.values_list('embedding_space', flat=True),
        )
        self.assertEqual(spaces, {EMBEDDING_SPACE})

    def test_project_scope_document_uses_project_company(self):
        internal = self._internal(
            InternalDocument.TenantScope.PROJECT,
            company=None,
            project=self.project,
        )
        count, spy = self._index(internal)

        self.assertGreater(count, 0)
        self.assertEqual(spy.calls, [self.project.company])
        self.assertEqual(spy.calls[0], self.company_a)
        self.assertEqual(
            set(internal.chunks.values_list('embedding_space', flat=True)),
            {EMBEDDING_SPACE},
        )

    def test_global_document_passes_none_as_company(self):
        internal = self._internal(InternalDocument.TenantScope.GLOBAL)
        count, spy = self._index(internal)

        self.assertGreater(count, 0)
        self.assertEqual(spy.calls, [None])
        self.assertEqual(
            set(internal.chunks.values_list('embedding_space', flat=True)),
            {EMBEDDING_SPACE},
        )

    def test_chunks_get_space_of_service_not_of_company(self):
        """Пространство — из сервиса (``service.space``), а не догадка."""
        self.service = SpacedEmbeddingService(
            space='gigachat-embeddings:Embeddings:1024',
        )
        internal = self._internal(
            InternalDocument.TenantScope.COMPANY, company=self.company_b,
        )
        self._index(internal)
        self.assertEqual(
            set(internal.chunks.values_list('embedding_space', flat=True)),
            {'gigachat-embeddings:Embeddings:1024'},
        )

    def test_di_service_without_space_leaves_field_empty(self):
        """Совместимость DI-моков: нет ``space`` → пустое поле, не падение."""
        internal = self._internal(
            InternalDocument.TenantScope.COMPANY, company=self.company_a,
        )
        count = index_document(
            internal, self.version.file.path,
            embedding_service=MockEmbeddingService(dim=1024),
        )
        self.assertGreater(count, 0)
        self.assertEqual(
            set(internal.chunks.values_list('embedding_space', flat=True)),
            {''},
        )


# --- index_project_document ------------------------------------------------


@override_settings(AI_GIGACHAT_AUTH_KEY='')
class IndexProjectDocumentCompanyTests(
    CompanyFixturesMixin, MediaIsolationMixin, TestCase,
):
    """index_project_document: компания — владельца проекта версии."""

    def setUp(self):
        self.user = User.objects.create_superuser(
            username='t6_project', email='t6p@example.com',
            password='TestPass123',
        )
        self.company = Company.objects.create(name='T6-Проект-Компания')
        self.project = self._make_project(self.company, 'T6P', 'Проект T6P')
        self.document = Document.objects.get(
            project=self.project, code__endswith='-DOC',
        )
        pdf_bytes = make_pdf('Текст версии проекта для индексации. ' * 20)
        self.version = DocumentVersion.objects.create(
            document=self.document,
            version_number=1,
            file=ContentFile(pdf_bytes, name='company_ai_project.pdf'),
            file_size=len(pdf_bytes),
            uploaded_by=self.user,
            reason_text='Тестовая причина (фикстура)',
        )
        self.service = SpacedEmbeddingService()

    def _index(self):
        spy = EmbeddingFactorySpy(self.service)
        with mock.patch(
            'ai_checks.adapters.embedding_factory.get_embedding_service',
            new=spy,
        ):
            count = index_project_document(self.version.pk)
        return count, spy

    def test_factory_receives_project_company(self):
        count, spy = self._index()

        self.assertGreater(count, 0)
        self.assertEqual(spy.calls, [self.company])

    def test_chunks_get_embedding_space(self):
        self._index()
        chunks = ProjectDocumentChunk.objects.filter(
            version=self.version,
        )
        self.assertGreater(chunks.count(), 0)
        self.assertEqual(
            set(chunks.values_list('embedding_space', flat=True)),
            {EMBEDDING_SPACE},
        )

    def test_company_comes_from_select_related_chain(self):
        """Компания — из join-цепочки ``document__project__company``.

        Если бы цепочка не была в ``select_related``, обращение к
        ``version.document.project.company`` дало бы отдельный SELECT
        ``FROM "storage_company"`` — тест ловит это до его появления.
        """
        with CaptureQueriesContext(connection) as captured:
            count, spy = self._index()
        self.assertGreater(count, 0)
        self.assertEqual(spy.calls, [self.company])
        company_selects = [
            query for query in captured.captured_queries
            if 'FROM "storage_company"' in query['sql']
        ]
        self.assertEqual(company_selects, [])

    def test_di_service_without_space_leaves_field_empty(self):
        count = index_project_document(
            self.version.pk, MockEmbeddingService(dim=1024),
        )
        self.assertGreater(count, 0)
        self.assertEqual(
            set(
                ProjectDocumentChunk.objects.filter(
                    version=self.version,
                ).values_list('embedding_space', flat=True),
            ),
            {''},
        )


# --- rag_answer -------------------------------------------------------------


@override_settings(AI_GIGACHAT_AUTH_KEY='')
class RagAnswerCompanySpaceTests(CompanyFixturesMixin, TestCase):
    """rag_answer: порядок определения компании, фильтр пространства."""

    def setUp(self):
        self.user = User.objects.create_superuser(
            username='t6_rag', email='t6r@example.com',
            password='TestPass123',
        )
        self.company = Company.objects.create(name='T6-RAG-Компания')
        self.project = self._make_project(self.company, 'T6R', 'Проект T6R')
        self.service = SpacedEmbeddingService()
        self.vector_backend = MockVectorBackend()
        self.project_backend = MockProjectVectorBackend()
        self.llm = MockLLMProvider()

    def _chunk(self, text=QUESTION):
        internal = InternalDocument.objects.create(
            tenant_scope=InternalDocument.TenantScope.COMPANY,
            company=self.company,
            project=None,
            source_document=self._source_document(),
            doc_type='internal_standard',
            title='Источник RAG',
            created_by=self.user,
        )
        return InternalChunk.objects.create(
            document=internal,
            seq=0,
            text=text,
            embedding=self.service.embed_texts([text])[0],
        )

    def _source_document(self):
        return Document.objects.get(
            project=self.project, code__endswith='-DOC',
        )

    def _rag(self, **overrides):
        params = {
            'company_id': self.company.pk,
            'project_id': self.project.pk,
            'embedding_service': self.service,
            'vector_backend': self.vector_backend,
            'project_backend': self.project_backend,
            'llm_provider': self.llm,
        }
        params.update(overrides)
        return rag_answer(QUESTION, **params)

    def test_company_determined_before_embedding_factory(self):
        """Без явного company_id фабрика уже получает компанию проекта.

        Порядок — суть шага: если бы company_id определялся после фабрики,
        шпион увидел бы ``None``.
        """
        spy = EmbeddingFactorySpy(self.service)
        with mock.patch(
            'ai_checks.adapters.embedding_factory.get_embedding_service',
            new=spy,
        ):
            self._rag(company_id=None, embedding_service=None)

        self.assertEqual(spy.calls, [self.company.pk])

    def test_explicit_company_id_goes_to_factory(self):
        spy = EmbeddingFactorySpy(self.service)
        with mock.patch(
            'ai_checks.adapters.embedding_factory.get_embedding_service',
            new=spy,
        ):
            self._rag(embedding_service=None)

        self.assertEqual(spy.calls, [self.company.pk])

    def test_no_project_and_no_company_passes_none(self):
        spy = EmbeddingFactorySpy(self.service)
        with mock.patch(
            'ai_checks.adapters.embedding_factory.get_embedding_service',
            new=spy,
        ):
            self._rag(
                company_id=None, project_id=None, embedding_service=None,
            )

        self.assertEqual(spy.calls, [None])
        self.assertEqual(
            self.vector_backend.calls[0]['filters'],
            {
                'company_id': None,
                'project_id': None,
                'embedding_space': EMBEDDING_SPACE,
            },
        )

    def test_both_searches_get_embedding_space(self):
        self._rag()

        project_filters = self.project_backend.calls[0]['filters']
        self.assertEqual(project_filters['embedding_space'], EMBEDDING_SPACE)
        self.assertEqual(project_filters['project_id'], self.project.pk)
        internal_filters = self.vector_backend.calls[0]['filters']
        self.assertEqual(
            internal_filters['embedding_space'], EMBEDDING_SPACE,
        )
        self.assertEqual(internal_filters['company_id'], self.company.pk)
        self.assertEqual(internal_filters['project_id'], self.project.pk)

    def test_empty_space_adds_no_filter(self):
        """DI-мок без ``space``: фильтр не добавляется (совместимость)."""
        self.service = MockEmbeddingService(dim=1024)
        self._rag()

        self.assertNotIn(
            'embedding_space', self.project_backend.calls[0]['filters'],
        )
        self.assertNotIn(
            'embedding_space', self.vector_backend.calls[0]['filters'],
        )
        self.assertEqual(
            self.vector_backend.calls[0]['filters'],
            {'company_id': self.company.pk, 'project_id': self.project.pk},
        )

    def test_llm_factory_receives_company_and_model(self):
        self._chunk()
        spy = LLMFactorySpy(self.llm)
        with mock.patch(
            'ai_checks.adapters.llm_http.get_llm_provider', new=spy,
        ):
            self._rag(llm_provider=None, model='GigaChat-2-Max')

        self.assertEqual(
            spy.calls,
            [{'model': 'GigaChat-2-Max', 'company': self.company.pk}],
        )

    @override_settings(
        AI_SECRET_KEY=TEST_AI_SECRET_KEY,
        # S-33: openai_compatible допускается только явной записью реестра;
        # здесь endpoint компании — РФ/локальный контур (residency='local').
        AI_LLM_ROUTING_REGISTRY=[
            {'provider': 'openai_compatible', 'model': 'company-llm',
             'residency': 'local', 'data_classes': ['green', 'yellow', 'red']},
        ],
    )
    def test_selected_model_does_not_break_openai_provider(self):
        """UI-модель (``_selected_model``) не ломает провайдера компании.

        Через настоящую LLM-фабрику: компания настроена на
        ``openai_compatible``; аргумент ``model`` из UI (allowlist GigaChat)
        фабрика игнорирует — вызов уходит с моделью компании (R10). S-33:
        маршрут выбирает фактическую модель компании (реестр — явная
        локальная запись openai_compatible), в вызов и журнал идёт routed-модель.
        """
        save_company_ai_settings(
            self.company,
            data={
                'llm_use_system': False,
                'llm_provider': 'openai_compatible',
                'llm_model': 'company-llm',
                'llm_base_url': 'https://api.example.com/v1',
                'llm_api_key': 'sk-company-test-key',
            },
            actor=self.user,
        )
        self.assertTrue(
            CompanyAISettings.objects.filter(
                company=self.company,
            ).exists(),
        )
        self._chunk()
        captured: dict = {}

        def fake_complete(provider_self, messages, *, model=None,
                          json_mode=False):
            captured['provider_model'] = provider_self.model
            captured['model_arg'] = model
            return LLMResponse(
                text='Ответ модели компании',
                model=provider_self.model,
                prompt_tokens=1,
                completion_tokens=1,
                latency_ms=1,
            )

        with mock.patch.object(
            OpenAICompatibleProvider, 'complete', fake_complete,
        ):
            result = self._rag(
                llm_provider=None, model='GigaChat-3-Pro',
            )

        self.assertEqual(result['answer'], 'Ответ модели компании')
        self.assertEqual(captured['model_arg'], 'company-llm')
        self.assertEqual(captured['provider_model'], 'company-llm')
        log = LLMCallLog.objects.filter(
            purpose=LLMCallLog.Purpose.RAG_ANSWER,
        ).latest('pk')
        self.assertEqual(log.provider, 'openai-compatible')
        self.assertEqual(log.model, 'company-llm')


# --- generate_gip_report ----------------------------------------------------


@override_settings(AI_GIGACHAT_AUTH_KEY='')
class GenerateGipReportCompanyTests(CompanyFixturesMixin, TestCase):
    """generate_gip_report: LLM-фабрика получает компанию проекта."""

    def setUp(self):
        self.user = User.objects.create_superuser(
            username='t6_report', email='t6rep@example.com',
            password='TestPass123',
        )
        self.company = Company.objects.create(name='T6-Отчёт-Компания')
        self.project = self._make_project(self.company, 'T6G', 'Проект T6G')

    def _report(self, **overrides):
        today = timezone.localdate()
        params = {
            'project': self.project,
            'period_start': today,
            'period_end': today,
            'user': self.user,
        }
        params.update(overrides)
        return generate_gip_report(**params).report

    def test_llm_factory_receives_project_company(self):
        spy = LLMFactorySpy(StubLLMProvider())
        with mock.patch(
            'ai_checks.adapters.llm_http.get_llm_provider', new=spy,
        ):
            report = self._report(llm_provider=None, model='GigaChat-2-Max')

        self.assertEqual(
            spy.calls, [{'model': 'GigaChat-2-Max', 'company': self.company}],
        )
        self.assertEqual(spy.calls[0]['company'], self.project.company)
        self.assertIsNotNone(report.pk)

    def test_explicit_llm_provider_skips_factory(self):
        spy = LLMFactorySpy(StubLLMProvider())
        with mock.patch(
            'ai_checks.adapters.llm_http.get_llm_provider', new=spy,
        ):
            self._report(llm_provider=MockLLMProvider())

        self.assertEqual(spy.calls, [])
