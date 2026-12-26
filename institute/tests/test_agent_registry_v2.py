"""Реестр института v2: генератор, валидатор, seed-совместимость и адаптер выдачи.

Волна 1 (`institute-agent-skills`): документ реестра v2 (должности + 258 навыков
матрицы, выдачи пусты), его валидация инвариантами И1–И8, dry-run импорт через
`institute_seed`, чтение активных выдач адаптером. Все коды в БД-тестах —
тестовые фикстуры; прод-реестр не затрагивается.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import yaml
from django.conf import settings
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from institute.domain import agent_registry, agent_skills as matrix
from institute.domain.models import SkillGrant
from institute.domain.services import agent_skills as adapter
from institute.domain.services import registry
from institute.domain.services.seed import import_seed


DEMO_RD_SECTIONS = ('АР', 'КР', 'ОВ', 'ВК', 'COMMON')
#: Проект ПП с ТХ: разделы ПП-пресета + подразделы ИОС + ТХ.
PP_WITH_TX_SECTIONS = (
    'ПЗ', 'ПЗУ', 'АР', 'КР',
    'ИОС1', 'ИОС2', 'ИОС3', 'ИОС4', 'ИОС5', 'ИОС6', 'ТХ',
)


class _FakeSections:
    """Мини-менеджер разделов проекта для адаптера (без БД)."""

    def __init__(self, rows):
        self.rows = list(rows)

    def filter(self, **kwargs):
        return _FakeSections([
            row for row in self.rows
            if all(getattr(row, key, None) == value for key, value in kwargs.items())
        ])

    def __iter__(self):
        return iter(self.rows)


class RegistryDocumentTests(SimpleTestCase):
    def test_default_document_counts_and_validity(self):
        doc = agent_registry.build_registry_document()
        validation = agent_registry.validate_registry_document(doc)
        self.assertEqual(validation.errors, ())
        self.assertEqual(validation.positions, 16)
        self.assertEqual(validation.skills, 258)
        self.assertEqual(validation.grants, 0)
        self.assertEqual(validation.policy_pending, 0)
        self.assertEqual(validation.warnings, ())
        self.assertEqual(doc['version'], 2)
        self.assertEqual(doc['grants'], [])
        self.assertEqual(len(doc['positions']), 16)
        self.assertEqual(len(doc['skills']), 258)
        origins = {}
        for entry in doc['positions']:
            spec = matrix.POSITION_BY_CODE[entry['code']]
            origins[spec.origin] = origins.get(spec.origin, 0) + 1
        self.assertEqual(origins, {
            'new': 12, 'merged': 3, 'renamed': 1,
        })
        from institute.domain import agent_tools

        for entry in doc['positions']:
            self.assertEqual(
                entry['tools'],
                list(agent_tools.POSITION_TOOLS[entry['code']]),
            )
            self.assertEqual(entry['propose_artifacts'], [])
            self.assertEqual(
                entry['primary_model'], agent_registry.PROPOSAL_PRIMARY_MODEL,
            )
            self.assertEqual(
                entry['fallback_model'], agent_registry.PROPOSAL_FALLBACK_MODEL,
            )
            self.assertEqual(
                entry['task_cost_limit'], agent_registry.PROPOSAL_TASK_COST_LIMIT,
            )
            self.assertEqual(
                entry['task_time_limit_seconds'],
                agent_registry.PROPOSAL_TASK_TIME_LIMIT_SECONDS,
            )
            self.assertEqual(
                entry['parallel_tasks'], agent_registry.PROPOSAL_PARALLEL_TASKS,
            )
            self.assertIn('проект', entry['notes'].lower())
            self.assertNotIn(agent_registry.POLICY_PENDING_MODEL, str(entry))
        self.assertEqual(doc['meta']['policy_status'], 'proposal')
        self.assertEqual(doc['meta']['policy_pending_positions'], 0)
        # Решение владельца (26.12.2026): приоритет — GigaChat-4-708B-A41,
        # резерв — прежняя GigaChat-2-Max.
        self.assertEqual(agent_registry.PROPOSAL_PRIMARY_MODEL, 'GigaChat-4-708B-A41')
        self.assertEqual(agent_registry.PROPOSAL_FALLBACK_MODEL, 'GigaChat-2-Max')
        self.assertEqual(
            doc['meta']['policy_proposal']['primary_model'], 'GigaChat-4-708B-A41',
        )
        self.assertEqual(
            doc['meta']['policy_proposal']['fallback_model'], 'GigaChat-2-Max',
        )

    def test_policy_models_admitted_by_catalogs_and_registry(self):
        # Новые имена моделей не отсекаются UI-allowlist и реестром маршрутов.
        available = {code for code, _label in settings.AI_AVAILABLE_MODELS}
        self.assertIn('GigaChat-4-708B-A41', available)
        self.assertIn('GigaChat-2-Max', available)
        registry = [
            (entry['provider'], entry['model'])
            for entry in settings.AI_LLM_ROUTING_REGISTRY
        ]
        self.assertIn(('gigachat', 'GigaChat-4-708B-A41'), registry)
        self.assertIn(('openai_compatible', 'GigaChat-4-708B-A41'), registry)
        self.assertIn(('gigachat', 'GigaChat-2-Max'), registry)

    def test_all_skills_are_drafts_with_base_prompt(self):
        doc = agent_registry.build_registry_document()
        for entry in doc['skills']:
            self.assertEqual(entry['version'], 1)
            self.assertEqual(entry['status'], 'draft')
            self.assertEqual(entry['eval_ref'], '')
            self.assertIn(entry['code'], matrix.SKILL_BY_CODE)
            self.assertTrue(entry['owner'].strip())
            self.assertIn('черновик', entry['steps'][0]['description'].lower())
            self.assertIn('владельца-человека', entry['steps'][0]['description'].lower())
            self.assertEqual(
                entry['steps'][0]['prompt_ref'], f"{entry['code']}/s1-v1",
            )
            self.assertEqual(entry['steps'][0]['kind'], 'llm')
            self.assertEqual(
                entry['applicability'],
                matrix.SKILL_BY_CODE[entry['code']].applicability,
            )
        for function in matrix.FUNCTIONS:
            self.assertTrue(
                agent_registry.FUNCTION_BASE_PROMPTS[function].strip(),
            )

    def test_include_all_positions(self):
        doc = agent_registry.build_registry_document(include_all_positions=True)
        self.assertEqual(len(doc['positions']), 28)
        validation = agent_registry.validate_registry_document(doc)
        self.assertEqual(validation.errors, ())
        self.assertEqual(validation.policy_pending, 0)

    def test_validator_still_detects_legacy_policy_stub(self):
        # Сентинел старой заглушки остаётся под контролем: вернули
        # policy-pending — валидатор считает должность и предупреждает.
        doc = agent_registry.build_registry_document()
        doc['positions'][0]['primary_model'] = agent_registry.POLICY_PENDING_MODEL
        validation = agent_registry.validate_registry_document(doc)
        self.assertEqual(validation.errors, ())
        self.assertEqual(validation.policy_pending, 1)
        self.assertEqual(len(validation.warnings), 1)

    def test_document_is_deterministic(self):
        self.assertEqual(
            agent_registry.build_registry_document(),
            agent_registry.build_registry_document(),
        )

    def test_yaml_round_trip(self):
        doc = agent_registry.build_registry_document()
        text = yaml.safe_dump(
            doc, allow_unicode=True, sort_keys=False,
            default_flow_style=False, width=1000,
        )
        self.assertEqual(yaml.safe_load(text), doc)

    def test_validator_rejects_missing_skill(self):
        doc = agent_registry.build_registry_document()
        doc['skills'].pop()
        validation = agent_registry.validate_registry_document(doc)
        self.assertFalse(validation.ok)
        self.assertTrue(any('Нет навыков матрицы v2' in e for e in validation.errors))

    def test_validator_rejects_grants(self):
        doc = agent_registry.build_registry_document()
        doc['grants'] = [{'position': 'architect', 'skill': 'АР-RD-development',
                          'version': 1, 'status': 'active'}]
        validation = agent_registry.validate_registry_document(doc)
        self.assertFalse(validation.ok)
        self.assertTrue(any('grants должен быть пустым' in e for e in validation.errors))

    def test_validator_rejects_approved_skill(self):
        doc = agent_registry.build_registry_document()
        doc['skills'][0]['status'] = 'approved'
        validation = agent_registry.validate_registry_document(doc)
        self.assertFalse(validation.ok)
        self.assertTrue(any('статус должен быть draft' in e for e in validation.errors))

    def test_validator_rejects_unknown_skill_code(self):
        doc = agent_registry.build_registry_document()
        doc['skills'].append(dict(doc['skills'][0], code='ИНЖЕНЕР-ЛИНЕЙНЫХ-ОБЪЕКТОВ-RD-development'))
        validation = agent_registry.validate_registry_document(doc)
        self.assertFalse(validation.ok)
        self.assertTrue(any('Навыки вне матрицы v2' in e for e in validation.errors))

    def test_validator_rejects_duplicate_position(self):
        doc = agent_registry.build_registry_document()
        doc['positions'].append(dict(doc['positions'][0]))
        validation = agent_registry.validate_registry_document(doc)
        self.assertFalse(validation.ok)
        self.assertTrue(any('повтор кода' in e for e in validation.errors))

    def test_validator_rejects_invalid_position_policy(self):
        doc = agent_registry.build_registry_document()
        doc['positions'][0].pop('task_cost_limit')
        doc['positions'][0]['primary_model'] = ''
        validation = agent_registry.validate_registry_document(doc)
        self.assertFalse(validation.ok)
        joined = '\n'.join(validation.errors)
        self.assertIn('cost_limit_missing', joined)
        self.assertIn('model_missing', joined)

    def test_validator_rejects_unknown_top_level_key(self):
        doc = agent_registry.build_registry_document()
        doc['unexpected'] = 1
        validation = agent_registry.validate_registry_document(doc)
        self.assertFalse(validation.ok)

    def test_committed_yaml_matches_generator(self):
        path = Path(settings.BASE_DIR) / 'institute' / 'data' / 'agent_registry_v2.yaml'
        self.assertTrue(path.exists())
        loaded = yaml.safe_load(path.read_text(encoding='utf-8'))
        self.assertEqual(loaded, agent_registry.build_registry_document())
        for entry in loaded['positions']:
            self.assertEqual(entry['primary_model'], 'GigaChat-4-708B-A41')
            self.assertEqual(entry['fallback_model'], 'GigaChat-2-Max')
        self.assertEqual(loaded['meta']['policy_status'], 'proposal')
        validation = agent_registry.validate_registry_document(loaded)
        self.assertEqual(validation.errors, ())
        self.assertEqual(validation.skills, 258)
        self.assertEqual(validation.positions, 16)


class RegistrySeedCompatibilityTests(TestCase):
    def test_registry_v2_imports_dry_run_and_rolls_back(self):
        doc = agent_registry.build_registry_document()
        result = import_seed(doc, dry_run=True)
        self.assertEqual(result.positions_created, 16)
        self.assertEqual(result.positions_skipped, 0)
        self.assertEqual(result.skills_created, 258)
        self.assertEqual(result.skills_skipped, 0)
        self.assertEqual(result.grants_created, 0)
        self.assertEqual(result.grants_skipped, 0)
        from institute.domain.models import Position, Skill, SkillGrant
        self.assertEqual(Position.objects.count(), 0)
        self.assertEqual(Skill.objects.count(), 0)
        self.assertEqual(SkillGrant.objects.count(), 0)

    def test_registry_v2_is_idempotent_in_transaction(self):
        doc = agent_registry.build_registry_document()
        first = import_seed(doc)
        second = import_seed(doc)
        self.assertEqual(first.positions_created, 16)
        self.assertEqual(first.skills_created, 258)
        self.assertEqual(second.positions_created, 0)
        self.assertEqual(second.skills_created, 0)
        self.assertEqual(second.positions_skipped, 16)
        self.assertEqual(second.skills_skipped, 258)
        self.assertEqual(second.grants_created, 0)


class AvailableSkillsAdapterDbTests(TestCase):
    """Адаптер: активная аттестованная выдача открывает навык, прочие — нет."""

    @classmethod
    def _make_approved(cls, code, title):
        skill = registry.create_skill_version(
            code=code,
            title=title,
            owner='Тестовый Владелец (фикстура)',
            steps=[{
                'step_id': 's1', 'kind': 'llm',
                'prompt_ref': f'{code}/s1-v1',
            }],
        )
        return registry.approve_skill(skill, eval_ref='eval-agent-skills-fixture.v1')

    @classmethod
    def setUpTestData(cls):
        cls.position = registry.create_position(
            code='architect',
            title='Архитектор (тестовая фикстура; код — канонический v2)',
            department='TEST-DEPT',
            primary_model='test-model-primary',
            task_cost_limit=Decimal('100.00'),
            task_time_limit_seconds=3600,
            parallel_tasks=1,
        )
        cls.active_skill = cls._make_approved('АР-RD-development', 'Разработка — АР (РД)')
        SkillGrant.objects.create(
            position=cls.position,
            skill=cls.active_skill,
            status='active',
            granted_by='Тестовый Руководитель (фикстура)',
            attested_at=timezone.now(),
            attested_by='Тестовый Аттестатор (фикстура)',
            attestation_ref='attestation://agent-skills-fixture/v1',
            eval_ref='eval-agent-skills-fixture.v1',
        )
        # Черновая версия и pending-выдача доступа не дают.
        cls.pending_skill = cls._make_approved('АР-RD-review', 'Проверка — АР (РД)')
        registry.issue_grant(
            position=cls.position, skill=cls.pending_skill,
            granted_by='Тестовый Руководитель (фикстура)', status='pending',
        )
        # Активная выдача на навык, не назначенный должности матрицей.
        cls.foreign_skill = cls._make_approved(
            'КР-RD-development', 'Разработка — КР (РД)',
        )
        SkillGrant.objects.create(
            position=cls.position,
            skill=cls.foreign_skill,
            status='active',
            granted_by='Тестовый Руководитель (фикстура)',
            attested_at=timezone.now(),
            attested_by='Тестовый Аттестатор (фикстура)',
            attestation_ref='attestation://agent-skills-fixture/v2',
            eval_ref='eval-agent-skills-fixture.v1',
        )

    @staticmethod
    def _project(stage, codes):
        return SimpleNamespace(
            stage=stage,
            sections=_FakeSections([
                SimpleNamespace(pk=i + 1, code=code, canonical_mark=None,
                                parent_code=None, state='active')
                for i, code in enumerate(codes)
            ]),
        )

    def test_granted_skill_codes_only_active(self):
        codes = adapter.granted_skill_codes(self.position)
        self.assertEqual(
            codes, {'АР-RD-development', 'КР-RD-development'},
        )
        self.assertNotIn('АР-RD-review', codes)

    def test_resolve_available_skills_filters_by_matrix_and_grants(self):
        project = self._project('RD', list(DEMO_RD_SECTIONS))
        matches = adapter.resolve_available_skills(project, self.position)
        self.assertEqual([m.code for m in matches], ['АР-RD-development'])
        # Без фильтра по выдачам матрица даёт должности только её навыки.
        preview = adapter.resolve_available_skills(
            project, self.position, require_grant=False,
        )
        self.assertEqual([m.code for m in preview], ['АР-RD-development'])
        # На ПП у должности нет выданных навыков — допуск закрыт.
        pp = self._project('PP', list(PP_WITH_TX_SECTIONS))
        self.assertEqual(adapter.resolve_available_skills(pp, self.position), ())
        self.assertEqual(
            [m.code for m in adapter.resolve_available_skills(
                pp, self.position, require_grant=False,
            )],
            ['АР-PP-development'],
        )
