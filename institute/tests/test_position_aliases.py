"""Слой алиасов kept-должностей: прод-код ↔ канонический slug v2 (волна 5).

12 kept-должностей прода остаются с прод-кодами (``АР-АРХ-01``, ``ВК-ИНЖ-01``,
…), а матрица/каталог/рантайм адресуют slug-и v2 (``architect``,
``vk-engineer``, …). Тесты: чистый маппинг, эквивалентность резолвера и
политики инструментов для обеих форм кода, а также БД-сценарий «как в проде»
(12 kept прод-кодов + 16 канонических должностей): каталог 28/28, карточка с
выдачей, покрытие с активной выдачей, резолв/запуск без ``position_unknown``,
авто-привязка графа из шаблона ``institute:architect`` к прод-должности.
"""

from __future__ import annotations

from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from agent_builder.models import AgentGraph, AgentRun
from agent_builder.tests.graph_helpers import valid_settings
from agent_builder.tests.runtime_helpers import graph_workflow_llm
from institute.domain import agent_skills as matrix
from institute.domain import agent_tools
from institute.domain.models import Position, SkillGrant
from institute.domain.position_aliases import (
    CANONICAL_BY_PROD_CODE,
    PROD_CODE_BY_CANONICAL,
    canonical_position_code,
    find_position,
    is_kept_alias,
    position_code_variants,
    prod_position_code,
)
from institute.domain.services import agent_catalog, registry, skill_coverage
from institute.domain.services import agent_position_runs as runs_service
from institute.tests import db_helpers
from institute.tests.ui_fixtures import make_superuser, make_user
from storage.domain.models import Company, Project, Section

KEPT_PAIRS = (
    ('assistant-gip', 'GIP-ASIST-01'),
    ('brigade-dispatcher', 'GIP-DISP-01'),
    ('architect', 'АР-АРХ-01'),
    ('independent-verifier', 'ВЕРИФ-01'),
    ('vk-engineer', 'ВК-ИНЖ-01'),
    ('genplan-engineer', 'ГП-ИНЖ-01'),
    ('limit-control', 'КВОТ-01'),
    ('normcontrol', 'НКОНТР-01'),
    ('ov-engineer', 'ОВ-ИНЖ-02'),
    ('ss-engineer', 'СС-ИНЖ-01'),
    ('external-expertise', 'ЭКСП-01'),
    ('eom-engineer', 'ЭОМ-ИНЖ-01'),
)
NON_KEPT_CODES = (
    'drafter', 'calculator', 'reviewer', 'structural-engineer',
    'technologist', 'automation-engineer', 'spa-engineer', 'pos-engineer',
    'oos-engineer', 'pb-engineer', 'tbe-engineer', 'odi-engineer',
    'cost-engineer', 'gs-engineer', 'road-engineer', 'rail-engineer',
)


class PositionAliasesUnitTests(SimpleTestCase):
    def test_mapping_has_exactly_12_kept_pairs(self):
        self.assertEqual(len(PROD_CODE_BY_CANONICAL), 12)
        self.assertEqual(len(CANONICAL_BY_PROD_CODE), 12)
        self.assertEqual(dict(KEPT_PAIRS), PROD_CODE_BY_CANONICAL)
        for canonical, prod in KEPT_PAIRS:
            self.assertIn(canonical, matrix.POSITION_BY_CODE)
            self.assertNotEqual(canonical, prod)

    def test_canonical_and_back(self):
        for canonical, prod in KEPT_PAIRS:
            with self.subTest(canonical=canonical):
                self.assertEqual(canonical_position_code(canonical), canonical)
                self.assertEqual(canonical_position_code(prod), canonical)
                self.assertEqual(prod_position_code(canonical), prod)
                self.assertEqual(prod_position_code(prod), prod)
                self.assertTrue(is_kept_alias(canonical))
                self.assertTrue(is_kept_alias(prod))

    def test_unknown_and_non_kept_codes_untouched(self):
        for code in ('technologist', 'drafter', 'КР-РАСЧ-01', '', None, 'нет-такого'):
            with self.subTest(code=code):
                self.assertEqual(canonical_position_code(code), code or '')
                self.assertFalse(is_kept_alias(code))
                self.assertEqual(prod_position_code(code), '')

    def test_variants_contain_both_forms(self):
        self.assertEqual(position_code_variants('architect'), ('architect', 'АР-АРХ-01'))
        self.assertEqual(position_code_variants('АР-АРХ-01'), ('АР-АРХ-01', 'architect'))
        self.assertEqual(position_code_variants('technologist'), ('technologist',))
        self.assertEqual(position_code_variants(''), ())

    def test_resolve_skills_accepts_both_codes(self):
        refs = (matrix.SectionRef(code='АР'),)
        canonical = matrix.resolve_skills('architect', 'RD', refs)
        prod = matrix.resolve_skills('АР-АРХ-01', 'RD', refs)
        self.assertTrue(canonical)
        self.assertEqual(
            [item.code for item in canonical], [item.code for item in prod],
        )
        self.assertIn('АР-RD-development', [item.code for item in prod])
        self.assertEqual(matrix.resolve_skills('НЕИЗВЕСТНО', 'RD', refs), ())

    def test_tools_policy_accepts_both_codes(self):
        for canonical, prod in (('architect', 'АР-АРХ-01'), ('normcontrol', 'НКОНТР-01')):
            with self.subTest(canonical=canonical):
                self.assertEqual(
                    agent_tools.position_functions(canonical),
                    agent_tools.position_functions(prod),
                )
                self.assertEqual(
                    agent_tools.effective_tools(canonical, ['search_project_documents']),
                    agent_tools.effective_tools(prod, ['search_project_documents']),
                )
                self.assertEqual(
                    agent_tools.effective_tools(prod, ['search_project_documents'])[0],
                    ('search_project_documents',),
                )


@override_settings(AI_CHECKS_ENABLED=True)
class PositionAliasesRegistryTests(TestCase):
    """Сценарий «как в проде»: 12 kept прод-кодов + 16 канонических должностей.

    Флаг ИИ-контура включается явно (как в других UI-тестах института):
    в CI он по умолчанию False, а гейт 404 проверяется отдельно в test_s20_flag.
    """

    @classmethod
    def setUpTestData(cls):
        cls.company = Company.objects.create(name='Компания алиасов (фикстура)')
        cls.user = make_user('alias-user', cls.company, 'viewer')
        cls.admin = make_user('alias-admin', cls.company, 'admin')
        cls.root = make_superuser('alias-root')
        cls.positions = {}
        for spec in matrix.POSITIONS:
            code = PROD_CODE_BY_CANONICAL.get(spec.code, spec.code)
            cls.positions[spec.code] = db_helpers.make_position(
                code=code, title=spec.title,
                department=f'Отдел {spec.code}',
            )
        cls.prod_architect = cls.positions['architect']
        cls.prod_vk = cls.positions['vk-engineer']
        # Волна 5: страница выдач читает только должности своей компании
        # (PositionEmployment, S-35).
        from institute.domain.attestation_models import PositionEmployment

        for position in (cls.prod_architect, cls.prod_vk):
            PositionEmployment.objects.create(
                position=position, company=cls.company, owner_user=cls.user,
                hired_by=cls.user, hired_by_label='Фикстура алиасов',
            )
        cls.skill = db_helpers.make_approved_skill(
            code='АР-RD-development', title='Разработка — АР (РД)',
        )
        cls.skill_vk = db_helpers.make_approved_skill(
            code='ВК-RD-development', title='Разработка — ВК (РД)',
        )
        cls.grant = db_helpers.make_grant(
            cls.prod_architect, cls.skill, granted_by='Выдал (фикстура)',
        )
        registry.attest_grant(
            cls.grant, attested_by='Аттестовал (фикстура)',
            attestation_ref='attestation://aliases/v1', eval_ref=cls.skill.eval_ref,
        )
        cls.grant_vk = db_helpers.make_grant(
            cls.prod_vk, cls.skill_vk, granted_by='Выдал (фикстура)',
        )
        registry.attest_grant(
            cls.grant_vk, attested_by='Аттестовал (фикстура)',
            attestation_ref='attestation://aliases/v2', eval_ref=cls.skill_vk.eval_ref,
        )
        cls.project = Project.objects.create(
            company=cls.company, code='ALIAS-RD', name='Проект РД (алиасы)',
            status='active', created_by=cls.user, stage='RD',
        )
        Section.objects.create(
            project=cls.project, code='АР', name='Архитектурные решения',
            order=1, folder_template='',
        )
        Section.objects.create(
            project=cls.project, code='ВК', name='Водоснабжение и канализация',
            order=2, folder_template='',
        )
        cls.graph = AgentGraph.objects.create(
            company=cls.company, name='Агент архитектора (прод-код)',
            mode='workflow', created_by=cls.user, project=cls.project,
            position=cls.prod_architect,
        )
        from agent_builder.models import AgentGraphVersion

        AgentGraphVersion.objects.create(
            graph=cls.graph, version=1,
            graph_json=graph_workflow_llm(
                prompt='Поручение: {{ query }}', settings=valid_settings(),
            ),
            created_by=cls.user,
        )

    def test_find_position_both_forms(self):
        self.assertEqual(find_position('architect').pk, self.prod_architect.pk)
        self.assertEqual(find_position('АР-АРХ-01').pk, self.prod_architect.pk)
        self.assertIsNone(find_position('нет-такой-должности'))
        self.assertIsNone(find_position(''))

    def test_catalog_shows_all_28_positions_in_registry(self):
        catalog = agent_catalog.build_catalog()
        self.assertEqual(catalog['total'], 28)
        self.assertEqual(catalog['registry_count'], 28)
        self.assertTrue(all(row['in_registry'] for row in catalog['rows']))
        row = next(item for item in catalog['rows'] if item['code'] == 'architect')
        self.assertEqual(row['department'], 'Отдел architect')
        self.assertTrue(row['in_registry'])

    def test_catalog_detail_for_kept_position_finds_prod_grants(self):
        detail = agent_catalog.build_detail('architect')
        self.assertIsNotNone(detail)
        self.assertTrue(detail['position']['in_registry'])
        self.assertEqual(detail['position_pk'], self.prod_architect.pk)
        self.assertEqual(detail['policy']['source'], 'registry')
        self.assertEqual(len(detail['active_grants']), 1)
        self.assertEqual(detail['active_grants'][0]['skill_code'], 'АР-RD-development')
        skill_row = next(
            item for item in detail['skills'] if item['code'] == 'АР-RD-development'
        )
        self.assertTrue(skill_row['in_registry'])
        self.assertEqual(skill_row['status'], 'approved')
        self.assertEqual(skill_row['version'], 1)

    def test_coverage_for_kept_position_uses_alias(self):
        data = skill_coverage.build_coverage({'position': 'architect'})
        self.assertTrue(data['rows'])
        row = next(
            item for item in data['rows']
            if item['skill_code'] == 'АР-RD-development'
        )
        self.assertEqual(row['status'], 'active')
        self.assertTrue(row['position_in_registry'])
        self.assertIsNotNone(row['active_grant'])
        self.assertEqual(row['active_grant']['pk'], self.grant.pk)
        # Фильтр по прод-коду должности даёт то же.
        by_prod = skill_coverage.build_coverage({'position': 'АР-АРХ-01'})
        self.assertEqual(by_prod['filters']['position'], 'architect')
        self.assertEqual(len(by_prod['rows']), len(data['rows']))

    def test_resolve_context_for_kept_prod_position_does_not_raise_unknown(self):
        context = runs_service.resolve_position_run_context(
            self.prod_architect, self.project,
        )
        self.assertEqual(context['position_code'], 'architect')
        self.assertEqual(context['position_title'], 'Архитектор')
        codes = [entry['code'] for entry in context['skills']]
        self.assertIn('АР-RD-development', codes)
        self.assertNotIn('ВК-RD-development', codes)

        vk_context = runs_service.resolve_position_run_context(
            self.prod_vk, self.project,
        )
        self.assertEqual(vk_context['position_code'], 'vk-engineer')
        self.assertIn('ВК-RD-development', [e['code'] for e in vk_context['skills']])

    def test_launch_by_canonical_slug_for_kept_position_creates_run(self):
        run = runs_service.launch_position_run(
            'architect', self.project.pk, user=self.user,
            input={'query': 'проверка запуска'}, idempotency_key='alias-key-1',
        )
        self.assertIsInstance(run, AgentRun)
        self.assertEqual(run.graph_version.graph_id, self.graph.pk)
        # Повтор с прод-кодом находит ту же привязанную должность (идемпотентность).
        again = runs_service.launch_position_run(
            'АР-АРХ-01', self.project.pk, user=self.user,
            input={'query': 'проверка запуска'}, idempotency_key='alias-key-1',
        )
        self.assertEqual(again.pk, run.pk)

    def test_bind_institute_template_binds_to_kept_prod_position(self):
        from agent_builder.services import graphs
        from agent_builder.services.templates import builtin_templates

        template = next(
            item for item in builtin_templates() if item['id'] == 'institute:architect'
        )
        graph, _version = graphs.create_graph(
            self.company, name='Из шаблона architect (фикстура)',
            graph_json=template['graph_json'], mode=template['mode'],
            user=self.user,
        )
        graph.refresh_from_db()
        self.assertEqual(graph.position_id, self.prod_architect.pk)
        self.assertEqual(graph.position.code, 'АР-АРХ-01')

    def test_launch_view_for_kept_position_is_available(self):
        self.client.force_login(self.user)
        html = self.client.get(
            reverse('institute:agent_detail', args=['architect']),
        ).content.decode('utf-8')
        self.assertIn('data-role="agent-detail-launch"', html)
        self.assertIn('data-role="agent-detail-bound-graph"', html)
        self.assertIn('data-role="agent-grant-row"', html)
        # Каталог: все 28 должностей в реестре.
        html = self.client.get(reverse('institute:agent_catalog')).content.decode('utf-8')
        self.assertEqual(html.count('нет в Position'), 0)

    def test_grants_page_filter_by_canonical_finds_prod_position(self):
        self.client.force_login(self.user)
        html = self.client.get(
            reverse('institute:skill_grant_list'), {'position': 'architect'},
        ).content.decode('utf-8')
        self.assertIn('data-role="grant-row"', html)
        self.assertIn('АР-АРХ-01', html)
        self.assertNotIn('ВК-ИНЖ-01', html)
        # Должность в реестре — с прод-кодом (не переименовывалась).
        self.assertTrue(Position.objects.filter(code='АР-АРХ-01').exists())
        self.assertFalse(Position.objects.filter(code='architect').exists())
        self.assertTrue(SkillGrant.objects.filter(pk=self.grant.pk).exists())
