"""Тесты учёта компании при LLM-вызовах запуска (шаг 5.10)."""

from unittest.mock import Mock, patch

from agent_builder.adapters.llm import AIConfigError
from agent_builder.models import AgentRun
from agent_builder.services import execute_run
from agent_builder.tests.runtime_helpers import graph_workflow_llm
from agent_builder.tests.service_helpers import ServiceTestBase, fake_llm


class CompanyLLMTests(ServiceTestBase):
    def test_companies_a_and_b_get_their_own_company(self):
        graph = graph_workflow_llm()
        version_a = self.make_version(graph, company=self.company)
        version_b = self.make_version(graph, company=self.other_company)
        run_a = self.make_run(version_a)
        run_b = self.make_run(version_b)
        fake, calls = fake_llm(['ответ A', 'ответ B'])
        with patch('agent_builder.adapters.llm.call_llm', fake):
            result_a = execute_run(run_a.pk)
            result_b = execute_run(run_b.pk)
        self.assertEqual(result_a.status, 'succeeded')
        self.assertEqual(result_b.status, 'succeeded')
        self.assertEqual(result_a.output, {'result': 'ответ A'})
        self.assertEqual(result_b.output, {'result': 'ответ B'})
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]['company'].pk, self.company.pk)
        self.assertEqual(calls[1]['company'].pk, self.other_company.pk)
        self.assertEqual(calls[0]['model'], 'm-1')
        self.assertFalse(calls[0]['json_mode'])
        self.assertEqual(calls[0]['kwargs']['user'].pk, self.user.pk)
        self.assertEqual(
            calls[0]['kwargs']['correlation_id'], f'agent-run-{run_a.pk}',
        )

    def test_empty_node_model_passes_none_for_company_default(self):
        graph = graph_workflow_llm(llm_data={'model': '   '})
        version = self.make_version(graph)
        run = self.make_run(version)
        fake, calls = fake_llm(['ответ компании'])
        with patch('agent_builder.adapters.llm.call_llm', fake):
            result = execute_run(run.pk)
        self.assertEqual(result.status, 'succeeded')
        self.assertEqual(len(calls), 1)
        self.assertIsNone(calls[0]['model'])
        self.assertEqual(calls[0]['company'].pk, self.company.pk)

    def test_ai_config_error_fails_run_without_partial_answer(self):
        version = self.make_version(graph_workflow_llm())
        run = self.make_run(version)
        error = AIConfigError('У компании не задан ключ провайдера.')
        with patch('agent_builder.adapters.llm.call_llm', side_effect=error):
            result = execute_run(run.pk)
        self.assertEqual(result.status, 'failed')
        self.assertEqual(result.error_code, 'ai_config_error')
        self.assertIn('ключ', result.error_message)
        self.assertEqual(result.output, {})
        self.assertEqual(result.tokens_in, 0)
        self.assertEqual(result.tokens_out, 0)
        self.assertIsNotNone(result.finished_at)
        self.assertEqual(result.state['status'], 'failed')
        self.assertEqual(result.state['error_code'], 'ai_config_error')
        types = self.event_types(result)
        self.assertNotIn('token.usage', types)
        self.assertEqual(types[-1], 'run.finished')
        rows = self.event_rows(result)
        self.assertEqual(rows[-1]['payload']['status'], 'failed')
        self.assertEqual(rows[-1]['payload']['error_code'], 'ai_config_error')
        self.assertEqual(rows[-1]['payload']['total_tokens'], 0)

    def test_real_call_llm_uses_company_in_provider_factory(self):
        from ai_checks.domain.ai_settings import AIProviderConfigError

        version = self.make_version(graph_workflow_llm())
        run = self.make_run(version)
        factory = Mock(side_effect=AIProviderConfigError('нет ключа компании'))
        with patch('agent_builder.adapters.llm.get_llm_provider', factory):
            result = execute_run(run.pk)
        factory.assert_called_once_with(model='m-1', company=self.company)
        self.assertEqual(result.status, 'failed')
        self.assertEqual(result.error_code, 'ai_config_error')
        self.assertEqual(result.output, {})
        self.assertEqual(result.company_id, self.company.pk)

    def test_llm_success_goes_through_adapter_with_company(self):
        from agent_builder.adapters.llm import call_llm as real_call_llm

        provider = Mock()
        provider.name = 'fake-provider'
        provider.model = 'company-model'
        provider.complete.return_value = type('R', (), {
            'text': 'ответ', 'model': 'company-model',
            'prompt_tokens': 3, 'completion_tokens': 2, 'latency_ms': 1,
        })()
        version = self.make_version(graph_workflow_llm())
        run = self.make_run(version)
        factory = Mock(return_value=provider)
        with patch('agent_builder.adapters.llm.get_llm_provider', factory):
            with patch(
                'agent_builder.adapters.llm.call_llm',
                side_effect=lambda *a, **kw: real_call_llm(*a, **kw),
            ) as spy:
                result = execute_run(run.pk)
        factory.assert_called_once_with(model='m-1', company=self.company)
        self.assertEqual(spy.call_args.kwargs['company'].pk, self.company.pk)
        provider.complete.assert_called_once()
        self.assertEqual(result.status, 'succeeded')
        self.assertEqual(result.tokens_in, 3)
        self.assertEqual(result.tokens_out, 2)
        self.assertEqual(result.output, {'result': 'ответ'})
