"""S-33 MAJOR-1: RAG-ответ и отчёт ГИПа идут через routed-слой S-33.

Production-путь (llm_provider не передан) обязан пройти маршрут:
- РФ-only/реестр/класс данных проекта (дефолт red) — отказ ``RouteDenied``
  обрабатывается понятным отказом/manual, провайдер не вызывается, журнал
  LLMCallLog не пишется;
- разрешённый маршрут передаёт в фабрику и в вызов routed-модель, журнал и
  лимиты S-01/S-02 сохраняются (тот же complete_and_log внутри routed-слоя);
- компания с ``openai_compatible`` без явной записи модели в реестре
  заблокирована (РФ-only), даже если UI передал «обычную» модель GigaChat:
  провайдер в реестре есть (для явных моделей Cloud.ru), поэтому отказ
  приходит по коду ``model_not_registered``.
"""

from __future__ import annotations

from unittest import mock

from cryptography.fernet import Fernet
from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.utils import timezone

from ai_checks.domain.ai_settings import save_company_ai_settings
from ai_checks.domain.models import (
    InternalChunk,
    InternalDocument,
    LLMCallLog,
    RagQuery,
)
from ai_checks.domain.services import generate_gip_report, rag_answer
from ai_checks.ports.llm import LLMResponse
from ai_checks.tests.mocks import (
    MockEmbeddingService,
    MockLLMProvider,
    MockVectorBackend,
)
from storage.domain.models import Company, Document, Project, Section

TEST_AI_SECRET_KEY = Fernet.generate_key().decode()
QUESTION = 'Минимальные габариты лифтовой шахты'
GIGACHAT_REGISTRY = [
    {'provider': 'gigachat', 'model': 'GigaChat-2', 'residency': 'rf',
     'data_classes': ['green', 'yellow', 'red']},
    {'provider': 'gigachat', 'model': 'GigaChat-2-Max', 'residency': 'rf',
     'data_classes': ['green', 'yellow', 'red']},
]


class _FactorySpy:
    """Шпион фабрики LLM-провайдера (kwargs model/company)."""

    def __init__(self, provider):
        self.provider = provider
        self.calls: list[dict] = []

    def __call__(self, model=None, company=None):
        self.calls.append({'model': model, 'company': company})
        return self.provider


def _response(text, model):
    return LLMResponse(
        text=text, model=model, prompt_tokens=5, completion_tokens=3, latency_ms=1,
    )


class RagPlainRoutingTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser(
            username='plain_rag_user', email='plain-rag@example.com',
            password='TestPass123',
        )
        self.company = Company.objects.create(name='Plain RAG Company')
        self.project = Project.objects.create(
            company=self.company, code='PLAIN-RAG-1', name='Проект plain RAG',
            status='active', created_by=self.user,
        )
        self.section = Section.objects.create(
            project=self.project, code='АР', name='Архитектура', order=1,
        )
        self.document = Document.objects.create(
            project=self.project, section=self.section,
            code='PLAIN-RAG-DOC', name='Источник plain RAG',
            doc_type='report', status='draft', created_by=self.user,
        )
        self.embedding = MockEmbeddingService(dim=1024)
        self.backend = MockVectorBackend()
        internal = InternalDocument.objects.create(
            tenant_scope=InternalDocument.TenantScope.COMPANY,
            company=self.company, project=None,
            source_document=self.document, doc_type='internal_standard',
            title='СП по лифтам', is_active=True, created_by=self.user,
        )
        InternalChunk.objects.create(
            document=internal, seq=0, text=QUESTION,
            embedding=self.embedding.embed_texts([QUESTION])[0],
        )

    def _rag(self, **overrides):
        params = dict(
            company_id=self.company.pk,
            project_id=self.project.pk,
            embedding_service=self.embedding,
            vector_backend=self.backend,
        )
        params.update(overrides)
        return rag_answer(QUESTION, **params)

    @override_settings(AI_LLM_ROUTING_REGISTRY=GIGACHAT_REGISTRY)
    def test_production_path_routes_and_calls_factory_with_routed_model(self):
        llm = MockLLMProvider(
            responses=[_response('Краткий ответ без чисел', 'GigaChat-2')],
        )
        spy = _FactorySpy(llm)
        with mock.patch('ai_checks.adapters.llm_http.get_llm_provider', new=spy):
            result = self._rag(model='GigaChat-2')
        self.assertEqual(
            spy.calls, [{'model': 'GigaChat-2', 'company': self.company.pk}],
        )
        self.assertEqual(llm.calls[0]['model'], 'GigaChat-2')
        self.assertEqual(result['answer'], 'Краткий ответ без чисел')
        log = LLMCallLog.objects.get(purpose=LLMCallLog.Purpose.RAG_ANSWER)
        self.assertEqual(log.status, LLMCallLog.Status.OK)
        self.assertEqual(log.model, 'GigaChat-2')
        self.assertEqual(log.company_id, self.company.pk)
        self.assertTrue(
            RagQuery.objects.filter(project=self.project, llm_call=log).exists(),
        )

    @override_settings(AI_LLM_ROUTING_REGISTRY=GIGACHAT_REGISTRY)
    def test_unregistered_model_denied_before_provider_and_journal(self):
        spy = _FactorySpy(_response('не должно уйти', 'X'))
        with mock.patch('ai_checks.adapters.llm_http.get_llm_provider', new=spy):
            result = self._rag(model='GigaChat-External-Unknown')
        self.assertEqual(spy.calls, [])
        self.assertIn('маршрут LLM не разрешён', result['answer'])
        self.assertIn('model_not_registered', result['answer'])
        self.assertIn('ручная проверка', result['answer'])
        self.assertFalse(
            LLMCallLog.objects.filter(purpose=LLMCallLog.Purpose.RAG_ANSWER).exists(),
        )
        query = RagQuery.objects.get(project=self.project)
        self.assertIsNone(query.llm_call_id)
        self.assertEqual(query.model, '')
        # источники и запись истории сохранены
        self.assertTrue(result['sources'])

    @override_settings(
        AI_LLM_ROUTING_REGISTRY=GIGACHAT_REGISTRY,
    )
    def test_foreign_residency_entry_denied_for_red_project(self):
        registry = [
            {'provider': 'gigachat', 'model': 'foreign-model', 'residency': 'foreign',
             'data_classes': ['green', 'yellow', 'red']},
        ]
        spy = _FactorySpy(_response('не должно уйти', 'foreign-model'))
        with override_settings(AI_LLM_ROUTING_REGISTRY=registry), mock.patch(
            'ai_checks.adapters.llm_http.get_llm_provider', new=spy,
        ):
            result = self._rag(model='foreign-model')
        self.assertEqual(spy.calls, [])
        self.assertIn('residency_not_allowed', result['answer'])
        self.assertFalse(
            LLMCallLog.objects.filter(purpose=LLMCallLog.Purpose.RAG_ANSWER).exists(),
        )

    @override_settings(AI_SECRET_KEY=TEST_AI_SECRET_KEY)
    def test_openai_compatible_company_denied_by_default_rf_only(self):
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
        spy = _FactorySpy(_response('не должно уйти', 'company-llm'))
        with mock.patch('ai_checks.adapters.llm_http.get_llm_provider', new=spy):
            result = self._rag()
        self.assertEqual(spy.calls, [])
        # Провайдер openai_compatible в реестре есть (явные модели Cloud.ru),
        # но модель компании company-llm не зарегистрирована — отказ по модели.
        self.assertIn('model_not_registered', result['answer'])
        self.assertFalse(
            LLMCallLog.objects.filter(purpose=LLMCallLog.Purpose.RAG_ANSWER).exists(),
        )


class ReportPlainRoutingTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser(
            username='plain_report_user', email='plain-rep@example.com',
            password='TestPass123',
        )
        self.company = Company.objects.create(name='Plain Report Company')
        self.project = Project.objects.create(
            company=self.company, code='PLAIN-REP-1', name='Проект plain отчёт',
            status='active', created_by=self.user,
        )

    def _report(self, **overrides):
        today = timezone.localdate()
        params = {
            'project': self.project,
            'period_start': today,
            'period_end': today,
            'user': self.user,
        }
        params.update(overrides)
        return generate_gip_report(**params)

    @override_settings(AI_LLM_ROUTING_REGISTRY=GIGACHAT_REGISTRY)
    def test_production_path_routes_and_calls_factory_with_project_company(self):
        llm = MockLLMProvider(
            responses=[_response('Краткое резюме', 'GigaChat-2-Max')],
        )
        spy = _FactorySpy(llm)
        with mock.patch('ai_checks.adapters.llm_http.get_llm_provider', new=spy):
            result = self._report(model='GigaChat-2-Max')
        self.assertEqual(
            spy.calls, [{'model': 'GigaChat-2-Max', 'company': self.company}],
        )
        report = result.report
        self.assertIsNotNone(report.pk)
        self.assertIsNotNone(report.llm_call_id)
        self.assertEqual(report.llm_call.purpose, LLMCallLog.Purpose.GIP_REPORT)
        self.assertEqual(report.llm_call.status, LLMCallLog.Status.OK)
        self.assertEqual(report.llm_call.model, 'GigaChat-2-Max')
        self.assertEqual(result.summary_text, 'Краткое резюме')
        self.assertNotIn('summary', report.payload)

    @override_settings(AI_LLM_ROUTING_REGISTRY=GIGACHAT_REGISTRY)
    def test_unregistered_model_denied_before_provider_report_still_saved(self):
        spy = _FactorySpy(_response('не должно уйти', 'X'))
        with mock.patch('ai_checks.adapters.llm_http.get_llm_provider', new=spy):
            result = self._report(model='GigaChat-External-Unknown')
        self.assertEqual(spy.calls, [])
        report = result.report
        self.assertIsNotNone(report.pk)
        self.assertIsNone(report.llm_call_id)
        self.assertIn('маршрут LLM не разрешён', result.summary_text)
        self.assertIn('model_not_registered', result.summary_text)
        self.assertIn('ручная проверка', result.summary_text)
        self.assertNotIn('summary', report.payload)
        self.assertIn('total_issues', report.payload)
        self.assertFalse(
            LLMCallLog.objects.filter(purpose=LLMCallLog.Purpose.GIP_REPORT).exists(),
        )
