"""Волна 3 institute-agent-skills: запуск графа с привязкой к должности.

Проверяет: подстановку фактических текстов навыков (Skill/SkillStep) в
системный промпт LLM-узла, наследование лимита стоимости должности,
allowlist инструментов (пусто — fail-closed), отказ без доступных навыков
(failed с кодом, не 500), аудит (``position.context`` + ``AgentAuditLog``),
отмену, HITL и регресс графов без должности.
"""

from decimal import Decimal
from unittest.mock import patch

from django.utils import timezone

from agent_builder.models import AgentAuditLog, AgentRun
from agent_builder.services import cancel_run, execute_run, resume_run
from agent_builder.tests.graph_helpers import valid_settings
from agent_builder.tests.runtime_helpers import (
    graph_human,
    graph_tool,
    graph_workflow_llm,
)
from agent_builder.tests.service_helpers import (
    FakeTool,
    ServiceTestBase,
    fake_llm,
    registry_with,
)
from institute.domain.models import Position, Skill, SkillGrant, SkillStep
from storage.domain.models import Project, Section

SKILL_CODE = 'АР-RD-development'
PROMPT_TEXT = 'ФАКТИЧЕСКИЙ ТЕКСТ ПРОМПТА НАВЫКА: разработай решение раздела АР.'
STEP_TEXT = 'Шаг факт: зафиксируй допущения и проверь исходные данные.'


class PositionRunBase(ServiceTestBase):
    def setUp(self):
        super().setUp()
        self.project = Project.objects.create(
            company=self.company, code='P-1', name='Проект АР (фикстура)',
            status='active', created_by=self.user, stage='RD',
        )
        Section.objects.create(
            project=self.project, code='АР', name='Архитектурные решения',
            order=1, folder_template='',
        )
        self.position = Position.objects.create(
            code='architect', title='Главный архитектор',
            department='Архитектурный отдел', primary_model='GigaChat-4-708B-A41',
            fallback_model='GigaChat-2-Max', tools=[],
            task_cost_limit=Decimal('150.00'), task_time_limit_seconds=1800,
            parallel_tasks=3,
        )
        self.skill = self._approved_skill(SKILL_CODE)
        self.grant = SkillGrant.objects.create(
            position=self.position, skill=self.skill, status='active',
            granted_by='Тестовый руководитель (фикстура)',
            attested_at=timezone.now(),
            attested_by='Тестовый аттестатор (фикстура)',
            attestation_ref='attestation://position-run-fixture/v1',
            eval_ref='eval-position-run-fixture.v1',
        )

    @staticmethod
    def _approved_skill(code, step_tools=()):
        skill = Skill.objects.create(
            code=code, version=1, title='Разработка — АР (РД)', status='draft',
            owner='Тестовый владелец (фикстура)', description=PROMPT_TEXT,
        )
        SkillStep.objects.create(
            skill=skill, step_id='s1', order=0, kind='llm',
            prompt_ref=f'{code}/s1-v1', description=STEP_TEXT,
            tools=list(step_tools),
        )
        skill.status = 'approved'
        skill.eval_ref = 'eval-position-run-fixture.v1'
        skill.save()
        return skill

    def bound_version(self, graph, *, position=None):
        version = self.make_version(graph, project=self.project)
        version.graph.position = position or self.position
        version.graph.save(update_fields=['position'])
        return version

    def bound_run(self, graph, *, input=None, position=None):
        version = self.bound_version(graph, position=position)
        return version.graph, self.make_run(
            version, project=self.project,
            input=input if input is not None else {'query': 'Проверь раздел АР'},
        )


class PositionPromptAuditTests(PositionRunBase):
    def test_bound_run_injects_skill_texts_and_audits(self):
        graph, run = self.bound_run(graph_workflow_llm(
            prompt='Поручение: {{ query }}',
            llm_data={'system_prompt': 'Ты — ИИ-агент должности.'},
            settings=valid_settings(),
        ))
        fake, calls = fake_llm(['Ответ по навыку'])
        with patch('agent_builder.adapters.llm.call_llm', fake):
            result = execute_run(run.pk)
        self.assertEqual(result.status, 'succeeded')
        system = calls[0]['messages'][0]
        self.assertEqual(system['role'], 'system')
        self.assertIn('Ты — ИИ-агент должности.', system['content'])
        self.assertIn('НАВЫКИ ДОЛЖНОСТИ', system['content'])
        self.assertIn(PROMPT_TEXT, system['content'])
        self.assertIn(f'{SKILL_CODE}/s1-v1', system['content'])
        self.assertIn(STEP_TEXT, system['content'])
        rows = self.event_rows(result)
        self.assertEqual([r['seq'] for r in rows], list(range(1, len(rows) + 1)))
        context = [r for r in rows if r['type'] == 'position.context']
        self.assertEqual(len(context), 1)
        payload = context[0]['payload']
        self.assertEqual(payload['position_code'], 'architect')
        self.assertEqual(payload['stage'], 'RD')
        self.assertEqual(payload['disciplines'], ['АР'])
        self.assertEqual(payload['section_codes'], ['АР'])
        self.assertEqual(payload['skill_codes'], [SKILL_CODE])
        self.assertEqual(payload['granted_skill_codes'], [SKILL_CODE])
        self.assertEqual(payload['grants'][0]['grant_id'], self.grant.pk)
        self.assertEqual(payload['tools_allowlist'], [])
        self.assertEqual(payload['limits']['max_cost'], '150.00')
        audit = AgentAuditLog.objects.get(action='position.run_started', run=result)
        self.assertEqual(audit.details['position_code'], 'architect')
        self.assertEqual(audit.details['skill_codes'], [SKILL_CODE])
        self.assertEqual(audit.company_id, self.company.pk)

    def test_unbound_graph_regression(self):
        version = self.make_version(graph_workflow_llm(
            llm_data={'system_prompt': 'Обычная роль.'}, settings=valid_settings(),
        ))
        run = self.make_run(version, input={'query': 'привет'})
        fake, calls = fake_llm(['Ответ'])
        with patch('agent_builder.adapters.llm.call_llm', fake):
            result = execute_run(run.pk)
        self.assertEqual(result.status, 'succeeded')
        self.assertEqual(calls[0]['messages'][0]['content'], 'Обычная роль.')
        self.assertNotIn('position.context', self.event_types(result))
        self.assertFalse(
            AgentAuditLog.objects.filter(run=result, action__startswith='position.').exists()
        )

    def test_position_cost_limit_inherited_at_runtime(self):
        self.position.task_cost_limit = Decimal('0.01')
        self.position.save(update_fields=['task_cost_limit'])
        graph, run = self.bound_run(graph_workflow_llm(settings=valid_settings()))
        fake, _ = fake_llm(['Ответ'], cost='1.000000')
        with patch('agent_builder.adapters.llm.call_llm', fake):
            result = execute_run(run.pk)
        self.assertEqual(result.status, 'budget_exceeded')
        finished = [r for r in self.event_rows(result) if r['type'] == 'run.finished']
        self.assertEqual(finished[-1]['payload'].get('limit'), 'max_cost')

    def test_no_available_skills_fails_with_diagnostic(self):
        self.grant.delete()
        graph, run = self.bound_run(graph_workflow_llm(settings=valid_settings()))
        fake, calls = fake_llm(['не должен вызываться'])
        with patch('agent_builder.adapters.llm.call_llm', fake):
            result = execute_run(run.pk)
        self.assertEqual(result.status, 'failed')
        self.assertEqual(result.error_code, 'no_available_skills')
        self.assertIn('нет ни одного доступного навыка', result.error_message)
        self.assertIn(SKILL_CODE, result.error_message)
        self.assertEqual(calls, [])

    def test_project_required_for_bound_graph(self):
        version = self.bound_version(graph_workflow_llm(settings=valid_settings()))
        run = self.make_run(version, input={'query': 'x'})
        result = execute_run(run.pk)
        self.assertEqual(result.status, 'failed')
        self.assertEqual(result.error_code, 'project_required')


class PositionToolsTests(PositionRunBase):
    def _tool_run(self, tools, tool_name='calc'):
        self.position.tools = list(tools)
        self.position.save(update_fields=['tools'])
        graph, run = self.bound_run(
            graph_tool(tool_name, settings=valid_settings()),
        )
        self.tool = FakeTool()
        return run

    def test_empty_allowlist_denies_tool(self):
        run = self._tool_run([])
        with patch('agent_builder.services.execution.build_default_tools',
                   return_value=registry_with(self.tool)):
            result = execute_run(run.pk)
        self.assertEqual(result.status, 'succeeded')
        self.assertEqual(self.tool.calls, [])
        tool_results = result.state.get('tool_results') or []
        self.assertTrue(tool_results)
        self.assertEqual(tool_results[0]['error_code'], 'tool_not_allowed')
        denied = AgentAuditLog.objects.filter(
            run=result, action='position.tool_denied',
        )
        self.assertEqual(denied.count(), 1)
        self.assertEqual(denied.first().details['tool_name'], 'calc')

    def test_allowlisted_tool_is_called(self):
        # Волна 4: allowlist должности дополнительно сужается минимальным
        # набором должности (архитектору разрешён только поиск по проекту).
        run = self._tool_run(['search_project_documents'], 'search_project_documents')
        self.tool.name = 'search_project_documents'
        with patch('agent_builder.services.execution.build_default_tools',
                   return_value=registry_with(self.tool)):
            result = execute_run(run.pk)
        self.assertEqual(result.status, 'succeeded')
        self.assertEqual(len(self.tool.calls), 1)
        tool_results = result.state.get('tool_results') or []
        self.assertTrue(tool_results[0]['ok'])
        self.assertFalse(
            AgentAuditLog.objects.filter(run=result, action='position.tool_denied').exists()
        )

    def test_declared_tool_outside_minimal_allowlist_is_denied(self):
        # Волна 4: имя, объявленное в Position.tools, но не входящее в
        # минимальный allowlist должности, не выдаётся (fail-closed).
        run = self._tool_run(['calc'])
        with patch('agent_builder.services.execution.build_default_tools',
                   return_value=registry_with(self.tool)):
            result = execute_run(run.pk)
        self.assertEqual(result.status, 'succeeded')
        self.assertEqual(self.tool.calls, [])
        tool_results = result.state.get('tool_results') or []
        self.assertTrue(tool_results)
        self.assertEqual(tool_results[0]['error_code'], 'tool_not_allowed')
        granted = AgentAuditLog.objects.get(
            run=result, action='position.tools_granted',
        )
        self.assertEqual(granted.details['allowed_tools'], [])
        self.assertEqual(
            granted.details['ignored_tools'][0]['name'], 'calc',
        )
        # «calc» — не адаптер рантайма, поэтому причина adapter_absent (fail-closed)
        self.assertEqual(
            granted.details['ignored_tools'][0]['reason'], 'adapter_absent',
        )


class PositionSkillStepToolsTests(PositionRunBase):
    def test_skill_step_tools_narrow_real_calculator_allowlist(self):
        position = Position.objects.create(
            code='calculator', title='Инженер-расчётчик',
            department='Отдел (фикстура)',
            primary_model='GigaChat-4-708B-A41', fallback_model='GigaChat-2-Max',
            tools=['search_project_documents', 'calculator'],
            task_cost_limit=Decimal('150.00'), task_time_limit_seconds=1800,
            parallel_tasks=3,
        )
        skill = self._approved_skill('АР-RD-calculation', step_tools=['calculator'])
        SkillGrant.objects.create(
            position=position, skill=skill, status='active',
            granted_by='Тестовый руководитель (фикстура)', attested_at=timezone.now(),
            attested_by='Тестовый аттестатор (фикстура)',
            attestation_ref='attestation://position-run-fixture/v2',
            eval_ref='eval-position-run-fixture.v1',
        )
        graph, run = self.bound_run(
            graph_tool('search_project_documents', settings=valid_settings()),
            position=position,
        )
        tool = FakeTool()
        tool.name = 'search_project_documents'
        with patch('agent_builder.services.execution.build_default_tools',
                   return_value=registry_with(tool)):
            result = execute_run(run.pk)
        self.assertEqual(result.status, 'succeeded')
        self.assertEqual(tool.calls, [])
        tool_results = result.state.get('tool_results') or []
        self.assertTrue(tool_results)
        self.assertEqual(tool_results[0]['error_code'], 'tool_not_allowed')
        denied = AgentAuditLog.objects.filter(run=result, action='position.tool_denied')
        self.assertEqual(denied.count(), 1)
        self.assertEqual(denied.first().details['tool_name'], 'search_project_documents')
        context = [
            row for row in self.event_rows(result) if row['type'] == 'position.context'
        ][0]['payload']
        self.assertEqual(context['tools_allowlist'], ['calculator'])
        self.assertEqual(context['declared_step_tools'], ['calculator'])
        granted = AgentAuditLog.objects.get(run=result, action='position.tools_granted')
        self.assertEqual(granted.details['allowed_tools'], ['calculator'])

    def test_unknown_position_model_does_not_break_llm_node(self):
        self.position.primary_model = 'unknown-model-xyz'
        self.position.fallback_model = 'also-unknown-xyz'
        self.position.save(update_fields=['primary_model', 'fallback_model'])
        graph, run = self.bound_run(graph_workflow_llm(
            prompt='Поручение: {{ query }}',
            llm_data={'system_prompt': 'Ты — ИИ-агент должности.'},
            settings=valid_settings(),
        ))
        fake, calls = fake_llm(['Ответ по навыку'])
        with patch('agent_builder.adapters.llm.call_llm', fake):
            result = execute_run(run.pk)
        self.assertEqual(result.status, 'succeeded')
        self.assertEqual(len(calls), 1)
        # Неизвестная модель должности не подменяет модель узла и не ломает запуск.
        self.assertEqual(calls[0]['model'], 'm-1')
        self.assertNotEqual(calls[0]['model'], 'unknown-model-xyz')


class PositionLifecycleTests(PositionRunBase):
    def test_cancel_bound_run_prevents_execution(self):
        graph, run = self.bound_run(graph_workflow_llm(settings=valid_settings()))
        cancelled = cancel_run(run.pk, actor=self.user)
        self.assertEqual(cancelled.status, 'cancelled')
        fake, calls = fake_llm(['не должен вызываться'])
        with patch('agent_builder.adapters.llm.call_llm', fake):
            result = execute_run(run.pk)
        self.assertEqual(result.status, 'cancelled')
        self.assertEqual(calls, [])

    def test_hitl_bound_run_pauses_and_resumes(self):
        graph, run = self.bound_run(graph_human(settings=valid_settings()))
        fake, calls = fake_llm(['Черновик 1', 'Итог 2'])
        with patch('agent_builder.adapters.llm.call_llm', fake):
            paused = execute_run(run.pk)
        self.assertEqual(paused.status, 'paused_human')
        with patch('agent_builder.services.runs._enqueue_execute') as enqueue:
            with self.captureOnCommitCallbacks(execute=True):
                resume_run(run.pk, {'decision': 'approve', 'actor': 'tester'})
        enqueue.assert_called_once_with(run.pk)
        with patch('agent_builder.adapters.llm.call_llm', fake):
            result = execute_run(run.pk)
        self.assertEqual(result.status, 'succeeded')
        self.assertEqual(len(calls), 1)
        types = self.event_types(result)
        self.assertIn('human.requested', types)
        self.assertIn('human.decision', types)
        self.assertEqual(types.count('position.context'), 1)
        self.assertEqual(
            AgentAuditLog.objects.filter(run=result, action='position.run_started').count(), 1,
        )
