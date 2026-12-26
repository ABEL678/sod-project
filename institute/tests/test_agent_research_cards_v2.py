"""Интеграция исследовательских карточек (258) в draft-навыки реестра v2.

Волна 4, часть B: ``institute/data/research_v2/cards/*.yaml`` — read-only
источник; ``institute.domain.agent_prompts_v2.build_skill_description`` и
генератор реестра ``agent_registry.build_skill_entry`` наполняют промпты
навыков реальным содержанием карточек. Проверяется:

* паритет 258/258 кодов с матрицей ``agent_skills.SKILL_CODES`` (без дублей
  и лишних), совпадение discipline/stage/function/positions/applicability;
* каждый промпт непустой и содержит ключевые блоки (роль, границы, входы/
  выходы, метод, чек-лист, критерии, цитирование, воздержание, инструменты);
* содержание карточки реально попало в промпт (purpose, method, checklist,
  acceptance, citation, abstention, norms);
* TODO-пункты норм НЕ подаются как подтверждённые (только «ориентир, НЕ
  подтверждён», «TODO: проверить»), метаданные research это фиксируют;
* нет авто-аттестации/выдач: все навыки draft, grants [], eval_ref пуст,
  owner — «ожидает человека»; политика модели/статус proposal сохранены;
* инструменты — только реальный allowlist политики; прочие заявленные —
  «нужен адаптер», в шаги/allowlist не добавляются;
* YAML реестра перегенерирован и совпадает с генератором; 16/258/0/0;
* копии исследования в репозитории не переписаны (MANIFEST.sha256).
"""

from __future__ import annotations

import hashlib
import unicodedata
from pathlib import Path

import yaml
from django.conf import settings
from django.test import SimpleTestCase

from institute.domain import agent_prompts_v2 as prompts
from institute.domain import agent_registry
from institute.domain import agent_skills as matrix
from institute.domain import agent_tools
from institute.domain import research_cards_v2 as research

REGISTRY_PATH = Path(settings.BASE_DIR) / 'institute' / 'data' / 'agent_registry_v2.yaml'
POLICY_TOOLS = {'search_project_documents', 'calculator'}

_DOC = None


def registry_doc():
    global _DOC
    if _DOC is None:
        _DOC = agent_registry.build_registry_document()
    return _DOC


def skills_by_code():
    return {entry['code']: entry for entry in registry_doc()['skills']}


class ResearchCardsParityTests(SimpleTestCase):
    def test_258_cards_match_canonical_skill_codes(self):
        cards = research.load_cards()
        self.assertEqual(len(cards), 258)
        self.assertEqual(set(cards), set(matrix.SKILL_CODES))
        self.assertEqual(len(set(cards)), len(matrix.SKILL_CODES))
        self.assertEqual(research.cards_parity_issues(matrix.SKILL_CODES), [])

    def test_card_fields_match_matrix(self):
        for code, card in research.load_cards().items():
            spec = matrix.SKILL_BY_CODE[code]
            with self.subTest(code=code):
                self.assertEqual(card['code'], code)
                self.assertEqual(card['discipline'], spec.discipline)
                self.assertEqual(card['stage'], spec.stage)
                self.assertEqual(card['function'], spec.function)
                self.assertEqual(card['applicability'], spec.applicability)
                self.assertEqual(list(card['position_codes']), list(spec.positions))
                self.assertEqual(card['readiness'], 'draft')
                self.assertTrue(card['needs_owner_review'])

    def test_research_sources_copied_into_repo_verbatim(self):
        root = research.RESEARCH_DIR
        for name in ('SOURCES.md', 'GAPS.md', 'REPORT.md', 'INDEX.md'):
            self.assertTrue((root / name).is_file(), name)
        manifest = root / 'MANIFEST.sha256'
        lines = [
            line.strip() for line in manifest.read_text(encoding='utf-8').splitlines()
            if line.strip()
        ]
        self.assertEqual(len(lines), 262)
        for line in lines:
            digest, rel = line.split('  ', 1)
            path = root / rel
            self.assertTrue(path.is_file(), rel)
            # Хеш — по нормализованным переводам строк: git может выдать
            # рабочую копию с CRLF (core.autocrlf), содержимое при этом то же.
            payload = path.read_bytes().replace(b'\r\n', b'\n')
            actual = hashlib.sha256(payload).hexdigest()
            self.assertEqual(actual, digest, f'файл изменён: {rel}')
            if rel.startswith('cards/'):
                self.assertEqual(
                    unicodedata.normalize('NFC', f'{Path(rel).stem}.yaml'),
                    unicodedata.normalize('NFC', path.name),
                )


class SkillPromptsContentTests(SimpleTestCase):
    REQUIRED_BLOCKS = (
        'РОЛЬ.', 'ГРАНИЦЫ', 'ВХОДЫ (inputs)', 'ВЫХОДЫ — типовые артефакты раздела',
        'МЕТОД — ПОШАГОВО (method)', 'ЧЕК-ЛИСТ ПРОВЕРКИ (checklist)',
        'Критерии приёмки (acceptance_criteria)',
        'ПРАВИЛА ЦИТИРОВАНИЯ (citation_rules)',
        'ПРАВИЛА ВОЗДЕРЖАНИЯ (abstention_rules)',
        'ИНСТРУМЕНТЫ (tools)', 'ГРАНИЦЫ ПОЛНОМОЧИЙ (И6)',
    )

    def test_every_skill_prompt_is_non_empty_with_key_blocks(self):
        skills = skills_by_code()
        self.assertEqual(len(skills), 258)
        for code, entry in skills.items():
            with self.subTest(code=code):
                text = entry['description']
                self.assertGreater(len(text), 1500)
                for block in self.REQUIRED_BLOCKS:
                    self.assertIn(block, text)
                for token in (
                    'недостаточно данных', 'эскалируй', 'не выдумывай',
                    'needs_owner_review', 'draft', 'TODO: проверить',
                ):
                    self.assertIn(token, text, f'{code}: нет {token!r}')
                self.assertIn('Не подавай их как норму', text)

    def test_prompt_contains_card_content(self):
        cards = research.load_cards()
        skills = skills_by_code()
        for code, card in cards.items():
            entry = skills[code]
            with self.subTest(code=code):
                text = entry['description']
                self.assertIn(str(card['purpose']).strip(), text)
                self.assertIn(str(card['scope_boundaries']).strip(), text)
                for item in card['inputs']:
                    self.assertIn(str(item).strip(), text)
                for item in card['outputs']:
                    self.assertIn(str(item).strip(), text)
                for item in card['method']:
                    self.assertIn(str(item).strip(), text)
                for item in card['checklist']:
                    self.assertIn(str(item).strip(), text)
                for item in card['acceptance_criteria']:
                    self.assertIn(str(item).strip(), text)
                for item in card['citation_rules']:
                    self.assertIn(str(item).strip(), text)
                for item in card['abstention_rules']:
                    self.assertIn(str(item).strip(), text)
                self.assertEqual(entry['inputs'], list(card['inputs']))
                self.assertEqual(entry['outputs'], list(card['outputs']))
                self.assertEqual(
                    entry['acceptance_criteria'], list(card['acceptance_criteria']),
                )
                self.assertEqual(
                    entry['citation_rules']['rules'], list(card['citation_rules']),
                )
                self.assertEqual(
                    entry['abstention_rules']['rules'], list(card['abstention_rules']),
                )
                self.assertEqual(entry['citation_rules']['mode'], 'verbatim')
                self.assertEqual(
                    entry['abstention_rules']['default'], 'insufficient_data',
                )

    def test_todo_norms_are_not_presented_as_confirmed(self):
        cards = research.load_cards()
        skills = skills_by_code()
        for code, card in cards.items():
            entry = skills[code]
            with self.subTest(code=code):
                text = entry['description']
                norms = card.get('norms') or []
                self.assertEqual(entry['research']['norms_total'], len(norms))
                self.assertEqual(
                    entry['research']['norms_unverified_todo'], len(norms),
                )
                self.assertEqual(
                    entry['research']['norms_status'],
                    'unverified_landmarks_todo',
                )
                # Каждая строка нормы в промпте — «ориентир, НЕ подтверждён»
                # и несёт TODO: проверить.
                norm_lines = [
                    line for line in text.splitlines()
                    if line.startswith('- [ориентир') and 'источник в карточке' in line
                ]
                self.assertEqual(len(norm_lines), len(norms))
                for line in norm_lines:
                    self.assertIn('НЕ подтверждён', line)
                    self.assertIn('TODO: проверить', line)
                for norm in norms:
                    self.assertIn(str(norm['document']).strip(), text)
                for phrase in (
                    'НЕ подтверждённые нормы', 'Не подавай их как норму',
                    'не выдумывай номера СП/ГОСТ',
                ):
                    self.assertIn(phrase, text)
                for forbidden in (
                    'подтверждённая норма', 'является подтверждённой',
                    'подтверждено владельцем',
                ):
                    self.assertNotIn(forbidden, text.lower())

    def test_tools_only_real_policy_allowlist(self):
        cards = research.load_cards()
        skills = skills_by_code()
        requested_all = set()
        for code, card in cards.items():
            entry = skills[code]
            with self.subTest(code=code):
                requested = list(card.get('tools') or [])
                requested_all.update(requested)
                self.assertTrue(set(requested) <= POLICY_TOOLS)
                self.assertEqual(entry['research']['tools_requested'], requested)
                allowed = entry['research']['tools_allowed_by_policy']
                self.assertTrue(set(allowed) <= POLICY_TOOLS)
                for name in allowed:
                    self.assertTrue(
                        any(
                            name in agent_tools.POSITION_TOOLS.get(position, ())
                            for position in entry['positions']
                        ),
                        f'{code}: {name} не в allowlist должности',
                    )
                adapter = entry['research']['tools_adapter_needed']
                self.assertEqual(
                    sorted(allowed + adapter), sorted(requested),
                )
                text = entry['description']
                if adapter:
                    self.assertIn('нужен адаптер', text)
                # Шаги не расширяют allowlist должности: tools шага пусты.
                self.assertEqual(entry['steps'][0]['tools'], [])
                for name in ('http_request', 'mcp-cad-autocad.read', 'mcp-office.build'):
                    self.assertNotIn(name, allowed)
        self.assertEqual(requested_all, POLICY_TOOLS)


class DraftStatusAndRegistryFileTests(SimpleTestCase):
    def test_no_auto_attestation_or_grants(self):
        doc = registry_doc()
        self.assertEqual(doc['grants'], [])
        for entry in doc['skills']:
            with self.subTest(code=entry['code']):
                self.assertEqual(entry['status'], 'draft')
                self.assertEqual(entry['version'], 1)
                self.assertEqual(entry['eval_ref'], '')
                self.assertIn('Ожидает владельца-человека', entry['owner'])
                self.assertIn('Ожидает владельца-человека', entry['description'])
                self.assertIn('eval_ref не задан', entry['description'])
                self.assertIn('не выдан', entry['description'])
                self.assertTrue(entry['research']['needs_owner_review'])
                self.assertEqual(entry['research']['readiness'], 'draft')
                self.assertTrue(entry['research']['card'].startswith(
                    'institute/data/research_v2/cards/',
                ))

    def test_policy_and_model_priority_preserved(self):
        doc = registry_doc()
        self.assertEqual(doc['meta']['policy_status'], 'proposal')
        self.assertEqual(doc['meta']['policy_pending_positions'], 0)
        self.assertEqual(agent_registry.PROPOSAL_PRIMARY_MODEL, 'GigaChat-4-708B-A41')
        self.assertEqual(agent_registry.PROPOSAL_FALLBACK_MODEL, 'GigaChat-2-Max')
        for entry in doc['positions']:
            self.assertEqual(entry['primary_model'], 'GigaChat-4-708B-A41')
            self.assertEqual(entry['fallback_model'], 'GigaChat-2-Max')
            self.assertEqual(entry['propose_artifacts'], [])
        self.assertEqual(doc['meta']['prompts_status'], 'draft')
        self.assertEqual(doc['meta']['prompts_source_cards'], 258)
        self.assertEqual(
            doc['meta']['prompts_norms_status'], 'unverified_landmarks_todo',
        )

    def test_yaml_regenerated_matches_generator_and_valid(self):
        doc = yaml.safe_load(REGISTRY_PATH.read_text(encoding='utf-8'))
        self.assertEqual(doc, registry_doc())
        validation = agent_registry.validate_registry_document(doc)
        self.assertEqual(validation.errors, ())
        self.assertEqual(validation.warnings, ())
        self.assertEqual(validation.positions, 16)
        self.assertEqual(validation.skills, 258)
        self.assertEqual(validation.grants, 0)
        self.assertEqual(validation.policy_pending, 0)

    def test_render_norms_never_marks_todo_as_confirmed(self):
        rendered = prompts.render_norms([{
            'document': 'СП X', 'section': None, 'point': 'TODO: проверить пункт',
            'verification_status': 'реквизиты/редакция требуют проверки перед применением',
            'source_id': 'S1',
        }])
        self.assertIn('ориентир, НЕ подтверждён', rendered)
        self.assertIn('TODO: проверить', rendered)
        self.assertNotIn('подтверждённая норма', rendered.lower())

    def test_render_tools_marks_adapter_needed(self):
        text = prompts.render_tools(['calculator', 'mcp-norms.search'], ('search_project_documents',))
        self.assertIn('нужен адаптер', text)
        self.assertIn('calculator', text)
        self.assertIn('mcp-norms.search', text)
