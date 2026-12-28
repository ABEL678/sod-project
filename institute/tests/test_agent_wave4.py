"""Волна 4 change ``institute-agent-skills``: инструменты, промпты, покрытие, наблюдаемость.

Покрывает:
- 4.2: минимальные allowlist-наборы инструментов по должностям (только реальные
  адаптеры agent_builder), fail-closed для неизвестных/лишних имён, сужение
  allowlist инструментами шагов навыков (пересечение, не расширение), аудит
  выдачи инструментов без секретов;
- 4.1: осмысленные draft-промпты 5 функций + 53 профиля «дисциплина × стадия»
  (258 навыков сохранены, без авто-аттестации);
- 4.3: панель покрытия «должность × дисциплина × стадия × функция»;
- 4.4: панели запусков агентов должностей, трассировка без сырых данных, CSV,
  изоляция компании, read-only, фильтры.
"""

from __future__ import annotations

import csv
import io
import uuid
from datetime import timedelta
from decimal import Decimal

from django.db import connection
from django.test import SimpleTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from agent_builder.models import (
    AgentAuditLog, AgentRun, AgentRunEvent, AgentTraceSpan,
)
from institute.domain import agent_prompts_v2 as prompts
from institute.domain import agent_registry
from institute.domain import agent_run_policy as policy
from institute.domain import agent_skills as matrix
from institute.domain import agent_tools
from institute.domain.services import skill_coverage
from institute.domain.services.observability import position_runs as position_runs_service
from institute.tests.test_agent_position_runs import PositionRunBase
from institute.tests.ui_fixtures import make_user


class AgentToolsPolicyTests(SimpleTestCase):
    """4.2: минимальные allowlist-наборы инструментов (fail-closed)."""

    def test_tools_match_real_agent_builder_adapters(self):
        from agent_builder.adapters.tools.registry import BUILTIN_TOOL_NAMES

        self.assertEqual(
            agent_tools.RUNTIME_ADAPTER_TOOLS, set(BUILTIN_TOOL_NAMES),
        )
        self.assertEqual(
            set(agent_tools.GRANTED_TOOL_NAMES),
            {'calculator', 'search_project_documents'},
        )
        self.assertNotIn('http_request', agent_tools.GRANTED_TOOL_NAMES)

    def test_all_positions_have_minimal_allowlist(self):
        self.assertEqual(set(agent_tools.POSITION_TOOLS), set(matrix.POSITION_CODES))
        for code in matrix.POSITION_CODES:
            tools = agent_tools.POSITION_TOOLS[code]
            self.assertNotIn('http_request', tools)
            self.assertFalse(set(tools) & agent_tools.ABSENT_ADAPTER_NAMES)
            if agent_tools.position_functions(code):
                self.assertIn('search_project_documents', tools)
            else:
                self.assertEqual(tools, (), msg=code)

    def test_calculator_only_for_calculators_and_estimators(self):
        with_calc = {
            code for code, tools in agent_tools.POSITION_TOOLS.items()
            if 'calculator' in tools
        }
        self.assertEqual(with_calc, {'calculator', 'cost-engineer'})
        self.assertIn('calculation', agent_tools.position_functions('calculator'))
        self.assertIn('development', agent_tools.position_functions('cost-engineer'))
        # Чертёжник, нормоконтроль, проверяющий — только чтение проекта.
        for code in ('drafter', 'normcontrol', 'reviewer'):
            self.assertEqual(
                agent_tools.POSITION_TOOLS[code], ('search_project_documents',),
            )

    def test_positions_without_skills_are_fail_closed(self):
        for code in (
            'brigade-dispatcher', 'limit-control', 'external-expertise',
            'independent-verifier',
        ):
            self.assertEqual(agent_tools.effective_tools(code, [])[0], ())
            allowed, ignored = agent_tools.effective_tools(
                code, ['search_project_documents', 'calculator', 'mcp-office.build'],
            )
            self.assertEqual(allowed, ())
            self.assertEqual(len(ignored), 3)

    def test_effective_tools_intersects_and_reports_ignored(self):
        allowed, ignored = agent_tools.effective_tools('calculator', [
            'calculator', 'search_project_documents', 'http_request',
            'mcp-cad-autocad.read', 'mcp-sod.read', '', 'calculator',
        ])
        self.assertEqual(allowed, ('calculator', 'search_project_documents'))
        reasons = {item['name']: item['reason'] for item in ignored}
        self.assertEqual(reasons['http_request'], 'external_network_not_granted')
        self.assertEqual(reasons['mcp-cad-autocad.read'], 'adapter_absent')
        self.assertEqual(reasons['mcp-sod.read'], 'adapter_absent')
        # Список должности сужает: у Чертёжника calculator отбрасывается.
        allowed, ignored = agent_tools.effective_tools(
            'drafter', ['calculator', 'search_project_documents'],
        )
        self.assertEqual(allowed, ('search_project_documents',))
        self.assertEqual(
            ignored[0]['reason'], 'not_in_position_minimal_allowlist',
        )

    def test_unknown_tool_is_never_allowed(self):
        allowed, ignored = agent_tools.effective_tools(
            'architect', ['mcp-norms.search', 'made-up-tool'],
        )
        self.assertEqual(allowed, ())
        self.assertTrue(all(item['reason'] == 'adapter_absent' for item in ignored))

    def test_validator_rejects_unknown_and_foreign_tools(self):
        errors = agent_tools.validate_position_tools(
            'architect', ['mcp-office.build', 'calculator', 'http_request', ''],
        )
        self.assertEqual(len(errors), 4)
        self.assertEqual(
            agent_tools.validate_position_tools('architect', []), [],
        )
        self.assertEqual(
            agent_tools.validate_position_tools('architect', ['search_project_documents']),
            [],
        )

    def test_tools_audit_payload_has_no_secrets(self):
        payload = agent_tools.tools_audit_payload(
            'calculator', ['calculator', 'http_request', 'mcp-calc-lira.read'],
        )
        self.assertEqual(payload['allowed_tools'], ['calculator'])
        self.assertEqual(
            sorted(item['name'] for item in payload['ignored_tools']),
            ['http_request', 'mcp-calc-lira.read'],
        )
        self.assertEqual(payload['policy'], 'institute-v2-minimal-allowlist')

    def test_skill_step_tools_only_narrow_position_allowlist(self):
        base = ['calculator', 'search_project_documents']
        self.assertEqual(policy.narrow_by_skill_steps(base, ()), tuple(base))
        self.assertEqual(
            policy.narrow_by_skill_steps(base, ['calculator', 'http_request']),
            ('calculator',),
        )
        # Шаг не может расширить allowlist должности.
        self.assertEqual(
            policy.narrow_by_skill_steps(['search_project_documents'], ['calculator']),
            (),
        )
        allowed, ignored, declared = policy.effective_tools(
            'calculator', ['calculator', 'search_project_documents'],
            ['search_project_documents', 'http_request'],
        )
        self.assertEqual(allowed, ('search_project_documents',))
        self.assertEqual(declared, ('search_project_documents', 'http_request'))
        self.assertEqual(ignored, ())

    def test_policy_does_not_apply_position_model_to_nodes(self):
        """Модель должности и узла не применяется: модель — выбор компании."""
        graph = {'nodes': [
            {'id': 'llm_1', 'type': 'llm', 'data': {'system_prompt': 'Роль'}},
            {'id': 'llm_2', 'type': 'llm', 'data': {'model': 'Explicit-Model'}},
            {'id': 'start_1', 'type': 'start', 'data': {}},
        ], 'settings': {}}
        result = policy.apply_position_policy(
            graph, primary_model='GigaChat-4-708B-A41',
            fallback_model='GigaChat-2-Max',
        )
        nodes = {node['id']: node for node in result['graph']['nodes']}
        self.assertNotIn('model', nodes['llm_1']['data'])
        self.assertEqual(nodes['llm_2']['data']['model'], 'Explicit-Model')
        self.assertNotIn('model', nodes['start_1']['data'])
        # Исходный граф не изменён.
        self.assertNotIn('model', graph['nodes'][0]['data'])
        # Без primary — резервная модель должности.
        result = policy.apply_position_policy(
            graph, primary_model='', fallback_model='GigaChat-2-Max',
        )
        self.assertNotIn('model', result['graph']['nodes'][0]['data'])


class AgentPromptsWave4Tests(SimpleTestCase):
    """4.1: осмысленные черновики промптов, без авто-аттестации."""

    def test_function_base_prompts_are_meaningful_drafts(self):
        self.assertEqual(set(prompts.FUNCTION_BASE_PROMPTS), set(matrix.FUNCTIONS))
        for function, text in prompts.FUNCTION_BASE_PROMPTS.items():
            with self.subTest(function=function):
                self.assertIn('РОЛЬ', text)
                self.assertIn('ГРАНИЦЫ', text)
                self.assertIn('ЗАПРЕТ', text)
                self.assertIn('ФОРМАТ РЕЗУЛЬТАТА', text)
                self.assertIn('эскалируй', text)
                self.assertIn('не выдумывай', text.lower())
                rendered = text.format(
                    discipline='АР', discipline_title='Архитектурные решения',
                    stage='RD', stage_label='РД',
                )
                self.assertIn('Архитектурные решения', rendered)
                self.assertGreater(len(rendered), 500)

    def test_profiles_cover_all_37_disciplines_and_3_stages(self):
        self.assertEqual(
            set(prompts.DISCIPLINE_PROFILES), set(matrix.DISCIPLINE_CODES),
        )
        self.assertEqual(len(prompts.DISCIPLINE_PROFILES), 37)
        self.assertEqual(set(prompts.STAGE_CLARIFICATIONS), set(matrix.STAGES))
        pairs = {(spec.discipline, spec.stage) for spec in matrix.SKILLS}
        self.assertEqual(len(pairs), 53)

    def test_all_258_skills_have_substantive_draft_text(self):
        doc = agent_registry.build_registry_document()
        self.assertEqual(len(doc['skills']), 258)
        for entry in doc['skills']:
            spec = matrix.SKILL_BY_CODE[entry['code']]
            with self.subTest(code=entry['code']):
                text = entry['description']
                self.assertGreater(len(text), 700)
                self.assertIn(matrix.DISCIPLINE_BY_CODE[spec.discipline].title, text)
                self.assertIn(matrix.STAGE_LABELS[spec.stage], text)
                self.assertIn('типовые артефакты', text)
                self.assertIn('Критерии приёмки', text)
                self.assertIn('МЕТОД — ПОШАГОВО', text)
                self.assertIn('TODO: проверить', text)
                self.assertIn('черновик', text.lower())
                self.assertEqual(entry['status'], 'draft')
                self.assertEqual(entry['version'], 1)
                self.assertEqual(entry['eval_ref'], '')
                self.assertIn('человек', entry['owner'].lower())
                self.assertIn('eval_ref', entry['changelog'].lower())

    def test_registry_has_no_grants_and_counts_unchanged(self):
        doc = agent_registry.build_registry_document()
        self.assertEqual(doc['grants'], [])
        self.assertEqual(len(doc['positions']), 16)
        self.assertEqual(len(doc['skills']), 258)
        self.assertEqual(doc['meta']['skills_total'], 258)
        self.assertEqual(doc['meta']['prompts_status'], 'draft')
        self.assertEqual(doc['meta']['prompts_owner'], 'pending_human')
        self.assertEqual(doc['meta']['eval_ref'], 'pending_human')
        all_doc = agent_registry.build_registry_document(include_all_positions=True)
        self.assertEqual(len(all_doc['positions']), 28)
        self.assertEqual(
            agent_registry.validate_registry_document(all_doc).errors, (),
        )

    def test_registry_tools_per_position_and_validator(self):
        doc = agent_registry.build_registry_document()
        for entry in doc['positions']:
            self.assertEqual(
                entry['tools'],
                list(agent_tools.POSITION_TOOLS[entry['code']]),
            )
        calculator_entry = next(
            e for e in doc['positions'] if e['code'] == 'calculator'
        )
        self.assertEqual(
            calculator_entry['tools'], ['search_project_documents', 'calculator'],
        )
        # Валидатор: неизвестный инструмент — ошибка (fail-closed).
        broken = agent_registry.build_registry_document()
        broken['positions'][0]['tools'] = ['mcp-office.build']
        errors = agent_registry.validate_registry_document(broken).errors
        self.assertTrue(any('mcp-office.build' in message for message in errors))
        # Валидатор: инструмент вне минимального набора должности — ошибка.
        broken = agent_registry.build_registry_document()
        drafter = next(e for e in broken['positions'] if e['code'] == 'drafter')
        drafter['tools'] = ['calculator']
        errors = agent_registry.validate_registry_document(broken).errors
        self.assertTrue(any('calculator' in message for message in errors))

    def test_validator_rejects_approved_skill(self):
        doc = agent_registry.build_registry_document()
        doc['skills'][0]['status'] = 'approved'
        errors = agent_registry.validate_registry_document(doc).errors
        self.assertTrue(any('draft' in message for message in errors))

    def test_validator_rejects_invalid_skill_step_tools(self):
        doc = agent_registry.build_registry_document()
        entry = next(e for e in doc['skills'] if e['code'] == 'АР-RD-development')
        entry['steps'][0]['tools'] = ['calculator', 'http_request']
        errors = agent_registry.validate_registry_document(doc).errors
        joined = '\n'.join(errors)
        self.assertIn('calculator', joined)
        self.assertIn('http_request', joined)
        entry['steps'][0]['tools'] = ['search_project_documents']
        self.assertEqual(agent_registry.validate_registry_document(doc).errors, ())


class SkillStepToolsApprovalTests(PositionRunBase):
    def test_approve_skill_rejects_invalid_step_tools(self):
        from django.core.exceptions import ValidationError
        from institute.domain.models import Skill, SkillStep
        from institute.domain.services import registry as registry_services

        skill = Skill.objects.create(
            code='АР-PD-development', version=1, title='Разработка — АР (ПД)',
            status='draft', owner='Тестовый владелец (фикстура)',
            description='Черновик навыка.',
        )
        SkillStep.objects.create(
            skill=skill, step_id='s1', order=0, kind='llm',
            prompt_ref='АР-PD-development/s1-v1', tools=['calculator'],
        )
        with self.assertRaises(ValidationError):
            registry_services.approve_skill(skill, eval_ref='eval-fixture.v1')
        skill.refresh_from_db()
        self.assertEqual(skill.status, 'draft')


@override_settings(AI_CHECKS_ENABLED=True)
class CoveragePanelTests(PositionRunBase):
    """4.3: панель покрытия и сервис."""

    def test_coverage_statuses_reflect_registry_and_active_grant(self):
        data = skill_coverage.build_coverage()
        self.assertEqual(data['counts']['skills_total'], 258)
        self.assertEqual(data['counts']['pairs_total'], data['counts']['rows'])
        active = [row for row in data['rows'] if row['status'] == 'active']
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0]['position_code'], 'architect')
        self.assertEqual(active[0]['skill_code'], 'АР-RD-development')
        self.assertEqual(active[0]['active_grant']['pk'], self.grant_id(active[0]))
        self.assertIn('АР-PD-development', data['missing_codes'])
        self.assertTrue(data['missing_preview_truncated'])
        self.assertEqual(
            data['counts']['by_status']['missing'],
            data['counts']['pairs_total'] - 1,
        )
        self.assertEqual(data['counts']['missing_skill_codes'], 257)
        self.assertEqual(data['counts']['by_status']['approved'], 0)
        self.assertEqual(data['counts']['not_attested_rows'],
                         data['counts']['pairs_total'] - 1)

    def grant_id(self, row):
        return row['active_grant']['pk']

    def test_coverage_filters_position_discipline_stage_function_status(self):
        data = skill_coverage.build_coverage({'position': 'architect'})
        self.assertTrue(data['rows'])
        self.assertTrue(all(row['position_code'] == 'architect' for row in data['rows']))
        data = skill_coverage.build_coverage({
            'discipline': 'АР', 'stage': 'RD', 'function': 'development',
            'position': 'architect',
        })
        self.assertEqual([row['skill_code'] for row in data['rows']],
                         ['АР-RD-development'])
        self.assertEqual(data['rows'][0]['status'], 'active')
        data = skill_coverage.build_coverage({'status': 'not_attested'})
        self.assertTrue(all(row['status'] != 'active' for row in data['rows']))
        self.assertEqual(
            len(data['rows']), data['counts']['pairs_total'] - 1,
        )
        data = skill_coverage.build_coverage({'position': 'unknown-code'})
        self.assertEqual(data['filters']['position'], '')
        data = skill_coverage.build_coverage({'status': 'bogus'})
        self.assertEqual(data['filters']['status'], '')

    def test_coverage_ui_read_only_and_rights(self):
        url = reverse('institute:skill_coverage')
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.user)
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn('Покрытие навыков', html)
        self.assertIn('АР-RD-development', html)
        self.assertIn('активная выдача', html)
        self.assertIn('Аттестация, выдача и переаттестация — только человеком', html)
        self.assertNotIn('Владения навыками (SkillGrant)', html)
        self.assertEqual(self.client.post(url).status_code, 405)
        # Отфильтрованная выдача.
        resp = self.client.get(url, {'position': 'architect', 'stage': 'RD'})
        self.assertContains(resp, 'АР-RD-development')
        self.assertNotIn('ПЗ-PP-development', resp.content.decode())

    def test_coverage_ui_admin_sees_human_attestation_links(self):
        self.admin.is_staff = True
        self.admin.save(update_fields=['is_staff'])
        self.client.force_login(self.admin)
        resp = self.client.get(reverse('institute:skill_coverage'))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        # волна 5: управление выдачами/аттестацией — нативные страницы института
        self.assertIn('Выдачи навыков', html)
        self.assertIn(reverse('institute:skill_grant_list'), html)
        self.assertIn(reverse('institute:skill_list'), html)
        self.assertNotIn('/admin/institute/', html)

    def test_coverage_ui_no_company_403(self):
        user = make_user(f'w4-nocompany-{uuid.uuid4().hex[:8]}', None, None)
        self.client.force_login(user)
        self.assertEqual(
            self.client.get(reverse('institute:skill_coverage')).status_code, 403,
        )


class _Wave4AgentRunsMixin:
    """Создание запуска должности с событием, спанами и аудитом."""

    def _make_position_run(self, *, company=None, graph_version=None, **overrides):
        company = company or self.company
        now = timezone.now()
        fields = {
            'company': company,
            'graph_version': graph_version or self.graph.versions.first(),
            'project': self.project_rd,
            'status': AgentRun.Status.SUCCEEDED,
            'created_by': self.user,
            'started_at': now - timedelta(seconds=5),
            'finished_at': now,
            'tokens_in': 120,
            'tokens_out': 80,
            'cost_estimate': None,
            'input': {'query': 'СЕКРЕТ-СЫРОЙ-ВВОД'},
            'output': {'text': 'СЕКРЕТ-СЫРОЙ-ОТВЕТ'},
        }
        fields.update(overrides)
        run = AgentRun.objects.create(**fields)
        AgentRunEvent.objects.create(
            run=run, seq=1, type='position.context', payload={
                'position_code': 'architect',
                'position_title': 'Главный архитектор',
                'stage': 'RD',
                'section_codes': ['АР'],
                'disciplines': ['АР'],
                'skills': [{
                    'code': 'АР-RD-development', 'title': 'Разработка — АР (РД)',
                    'function': 'development', 'discipline': 'АР',
                    'skill_version': 1, 'grant_id': self.grant.pk,
                    'prompt_refs': ['АР-RD-development/s1-v1'],
                }],
                'tools_allowlist': ['search_project_documents'],
                'tools_ignored': [{
                    'name': 'http_request', 'reason': 'external_network_not_granted',
                }],
                'limits': {'timeout_ms': 60000, 'max_cost': '150.00'},
                'raw_prompt': 'СЕКРЕТ-СЫРОЙ-ПРОМПТ',
            },
        )
        AgentTraceSpan.objects.create(
            run=run, kind='llm', node_id='llm_1', name='llm_1',
            model='GigaChat-4-708B-A41', duration_ms=120,
            tokens_in=120, tokens_out=80,
        )
        AgentTraceSpan.objects.create(
            run=run, kind='tool', node_id='llm_1',
            name='search_project_documents', duration_ms=15,
        )
        AgentAuditLog.objects.create(
            company=company, run=run, action='position.tools_granted',
            details={
                'allowed_tools': ['search_project_documents'],
                'ignored_tools': [{
                    'name': 'http_request', 'reason': 'external_network_not_granted',
                }],
            },
        )
        return run


@override_settings(AI_CHECKS_ENABLED=True)
class PositionRunsPanelTests(_Wave4AgentRunsMixin, PositionRunBase):
    """4.4: панели запусков должностей, трассировка, CSV, права."""

    def setUp(self):
        from institute.domain.models import SkillGrant

        self.grant = SkillGrant.objects.get(position=self.position, skill=self.skill)

    def test_anonymous_and_no_company(self):
        url = reverse('institute:position_runs')
        self.assertEqual(self.client.get(url).status_code, 302)
        user = make_user(f'w4-pr-nocompany-{uuid.uuid4().hex[:8]}', None, None)
        self.client.force_login(user)
        for target in (
            url,
            reverse('institute:position_runs_export'),
            reverse('institute:skill_coverage'),
        ):
            self.assertEqual(self.client.get(target).status_code, 403)

    @override_settings(AI_CHECKS_ENABLED=False)
    def test_flag_off_404(self):
        run = self._make_position_run()
        self.client.force_login(self.user)
        for target in (
            reverse('institute:position_runs'),
            reverse('institute:position_runs_export'),
            reverse('institute:position_run_detail', args=[run.pk]),
            reverse('institute:skill_coverage'),
        ):
            self.assertEqual(self.client.get(target).status_code, 404)

    def test_list_shows_costs_honestly_latency_tokens_and_chain(self):
        run = self._make_position_run()
        self.client.force_login(self.user)
        resp = self.client.get(reverse('institute:position_runs'))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn('Запуски агентов должностей', html)
        self.assertIn(f'#{run.pk}', html)
        self.assertIn('Главный архитектор', html)
        self.assertIn('АР-RD-development', html)
        self.assertIn('search_project_documents', html)
        self.assertIn('неизвестно', html)
        self.assertIn('цена неизвестна: 1 запусков', html)
        self.assertIn('120 / 80', html)
        self.assertIn('5000 мс', html)
        self.assertNotIn('СЕКРЕТ-СЫРОЙ', html)

    def test_list_filters_by_position_status_period(self):
        run = self._make_position_run()
        self.client.force_login(self.user)
        url = reverse('institute:position_runs')
        resp = self.client.get(url, {'position': 'architect'})
        self.assertContains(resp, f'#{run.pk}')
        resp = self.client.get(url, {'position': 'reviewer'})
        self.assertNotContains(resp, f'#{run.pk}')
        resp = self.client.get(url, {'status': 'failed'})
        self.assertNotContains(resp, f'#{run.pk}')
        resp = self.client.get(url, {'status': 'succeeded'})
        self.assertContains(resp, f'#{run.pk}')
        tomorrow = (timezone.localdate() + timedelta(days=1)).isoformat()
        resp = self.client.get(url, {'date_from': tomorrow})
        self.assertNotContains(resp, f'#{run.pk}')
        resp = self.client.get(url, {'period': '7d'})
        self.assertContains(resp, f'#{run.pk}')

    def test_cost_known_when_estimate_present(self):
        run = self._make_position_run(cost_estimate=Decimal('1.250000'))
        self.client.force_login(self.user)
        resp = self.client.get(reverse('institute:position_runs'))
        self.assertIn('1,250000', resp.content.decode())
        self.assertIn('известна', resp.content.decode())
        self.assertNotIn('цена неизвестна', resp.content.decode())

    def test_detail_trace_has_chain_and_no_raw_data(self):
        run = self._make_position_run()
        self.client.force_login(self.user)
        resp = self.client.get(
            reverse('institute:position_run_detail', args=[run.pk]),
        )
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn('должность → навык → промпт → инструмент', html)
        self.assertIn('АР-RD-development/s1-v1', html)
        self.assertIn('GigaChat-4-708B-A41', html)
        self.assertIn('position.tools_granted', html)
        self.assertIn('external_network_not_granted', html)
        for secret in ('СЕКРЕТ-СЫРОЙ-ВВОД', 'СЕКРЕТ-СЫРОЙ-ОТВЕТ',
                       'СЕКРЕТ-СЫРОЙ-ПРОМПТ'):
            self.assertNotIn(secret, html)

    def test_other_company_isolated_and_detail_404(self):
        run = self._make_position_run()
        self.client.force_login(self.other_user)
        resp = self.client.get(reverse('institute:position_runs'))
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn(f'#{run.pk}', resp.content.decode())
        self.assertEqual(
            self.client.get(
                reverse('institute:position_run_detail', args=[run.pk]),
            ).status_code,
            404,
        )
        export = self.client.get(reverse('institute:position_runs_export'))
        self.assertNotIn(f'{run.pk},', export.content.decode('utf-8-sig'))

    def test_csv_export(self):
        run = self._make_position_run()
        self.client.force_login(self.user)
        url = reverse('institute:position_runs_export')
        resp = self.client.get(url, {'position': 'architect'})
        self.assertEqual(resp.status_code, 200)
        self.assertIn('text/csv', resp['Content-Type'])
        self.assertIn('attachment', resp['Content-Disposition'])
        text = resp.content.decode('utf-8-sig')
        rows = list(csv.reader(io.StringIO(text)))
        self.assertEqual(rows[0], list(position_runs_service.CSV_COLUMNS))
        self.assertEqual(len(rows), 2)
        record = dict(zip(rows[0], rows[1]))
        self.assertEqual(record['run_id'], str(run.pk))
        self.assertEqual(record['position_code'], 'architect')
        self.assertEqual(record['status'], 'succeeded')
        self.assertEqual(record['cost_status'], 'unknown')
        self.assertEqual(record['cost_estimate'], '')
        self.assertEqual(record['skills'], 'АР-RD-development')
        self.assertEqual(record['prompt_refs'], 'АР-RD-development/s1-v1')
        self.assertEqual(record['tools_allowlist'], 'search_project_documents')
        self.assertEqual(record['llm_models'], 'GigaChat-4-708B-A41')
        self.assertEqual(record['latency_ms'], '5000')
        self.assertNotIn('СЕКРЕТ-СЫРОЙ', text)

    def test_get_only(self):
        self.client.force_login(self.user)
        self.assertEqual(
            self.client.post(reverse('institute:position_runs')).status_code, 405,
        )
        self.assertEqual(
            self.client.post(reverse('institute:position_runs_export')).status_code,
            405,
        )

    def test_runs_without_position_graph_are_not_shown(self):
        from agent_builder.models import AgentGraph, AgentGraphVersion

        plain = AgentGraph.objects.create(
            company=self.company, name='Общий граф (фикстура)',
            mode='workflow', created_by=self.user,
        )
        version = AgentGraphVersion.objects.create(
            graph=plain, version=1, graph_json={'nodes': [], 'edges': []},
            created_by=self.user,
        )
        run = self._make_position_run(graph_version=version)
        AgentRunEvent.objects.filter(run=run, type='position.context').delete()
        self.client.force_login(self.user)
        resp = self.client.get(reverse('institute:position_runs'))
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn(f'#{run.pk}', resp.content.decode())

    def test_history_stays_with_old_position_after_rebind_and_unbind(self):
        from institute.domain.models import Position

        run = self._make_position_run()
        reviewer = Position.objects.create(
            code='reviewer', title='Проверяющий', department='Отдел (фикстура)',
            primary_model='GigaChat-4-708B-A41', fallback_model='GigaChat-2-Max',
            tools=[], task_cost_limit=Decimal('150.00'),
            task_time_limit_seconds=1800, parallel_tasks=3,
        )
        self.graph.position = reviewer
        self.graph.save(update_fields=['position'])
        self.client.force_login(self.user)
        url = reverse('institute:position_runs')
        export_url = reverse('institute:position_runs_export')
        self.assertContains(self.client.get(url, {'position': 'architect'}), f'#{run.pk}')
        self.assertNotContains(self.client.get(url, {'position': 'reviewer'}), f'#{run.pk}')
        export = self.client.get(export_url, {'position': 'architect'})
        self.assertIn(f'{run.pk},', export.content.decode('utf-8-sig'))
        export = self.client.get(export_url, {'position': 'reviewer'})
        self.assertNotIn(f'{run.pk},', export.content.decode('utf-8-sig'))
        self.graph.position = None
        self.graph.save(update_fields=['position'])
        self.assertContains(self.client.get(url, {'position': 'architect'}), f'#{run.pk}')
        export = self.client.get(export_url, {'position': 'architect'})
        self.assertIn(f'{run.pk},', export.content.decode('utf-8-sig'))

    def test_legacy_run_without_context_falls_back_to_current_binding(self):
        run = self._make_position_run()
        AgentRunEvent.objects.filter(run=run, type='position.context').delete()
        self.client.force_login(self.user)
        resp = self.client.get(
            reverse('institute:position_runs'), {'position': 'architect'},
        )
        self.assertContains(resp, f'#{run.pk}')

    def test_csv_export_is_not_n_plus_one(self):
        runs = [self._make_position_run() for _ in range(3)]
        with CaptureQueriesContext(connection) as queries:
            csv_text = position_runs_service.export_position_runs_csv(
                AgentRun.objects.filter(company=self.company),
                {'position': 'architect'},
            )
        rows = list(csv.reader(io.StringIO(csv_text.lstrip('\ufeff'))))
        self.assertEqual(len(rows), 4)
        self.assertEqual({row[0] for row in rows[1:]}, {str(run.pk) for run in runs})
        self.assertLessEqual(len(queries), 4)
