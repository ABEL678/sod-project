"""Страница редактора графа: блок «Навыки должности» и одна кнопка справки.

Проверяет: при привязке графа к должности (``AgentGraph.position``) шаблон
показывает справочный блок «Навыки должности» с кодами навыков матрицы v2,
применимостью и числом активных выдач (включая kept-должность через алиас
прод-кода); граф без должности — подсказку вместо блока; на странице ровно
одна кнопка «Как создать агента?»; название должности экранируется.
"""

from pathlib import Path

from django.test import override_settings
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from django.urls import reverse

from agent_builder.tests.api_helpers import APITestBase
from institute.domain.models import Position, Skill, SkillGrant

FIXTURE_MANIFEST = Path(__file__).resolve().parent / 'fixtures' / 'manifest.json'

# Матрица v2: должности-ведущему (rail-engineer) назначена разработка ПЖ (РД);
# функции «расчёт/чертёж/нормоконтроль/проверка» закреплены за ролевыми
# должностями calculator/drafter/normcontrol/reviewer — в блоке их быть не должно.
RAIL_SKILLS = ('ПЖ-RD-development',)
RAIL_OTHER_ROLE_SKILLS = (
    'ПЖ-RD-calculation',
    'ПЖ-RD-drawing',
    'ПЖ-RD-normcontrol',
    'ПЖ-RD-review',
)
ARCHITECT_SKILLS = (
    'АР-PP-development',
    'АР-PD-development',
    'АР-RD-development',
    'ЗС-PD-development',
)


def make_position(code, title):
    return Position.objects.create(
        code=code, title=title, department='Институт',
        primary_model='GigaChat-4-708B-A41',
    )


@override_settings(AGENT_BUILDER_VITE_MANIFEST=str(FIXTURE_MANIFEST))
class EditorPositionSkillsTests(APITestBase):
    def bound_graph(self, position):
        graph = self.make_graph(name='Агент должности')
        graph.position = position
        graph.save(update_fields=['position'])
        return graph

    def get_html(self, graph):
        response = self.client.get(reverse('agent_builder:editor', args=[graph.pk]))
        self.assertEqual(response.status_code, 200)
        return response.content.decode('utf-8')

    def test_rail_engineer_shows_all_matrix_skills_and_note(self):
        position = make_position('rail-engineer', 'Инженер железнодорожных путей')
        graph = self.bound_graph(position)
        with CaptureQueriesContext(connection) as queries:
            html = self.get_html(graph)
        grant_queries = [
            q['sql'] for q in queries.captured_queries
            if 'institute_skillgrant' in q['sql'].lower()
        ]
        self.assertEqual(len(grant_queries), 1)
        self.assertIn('data-role="position-skills"', html)
        self.assertIn('Навыки должности', html)
        self.assertIn('Инженер железнодорожных путей', html)
        self.assertIn('(rail-engineer)', html)
        self.assertIn('data-role="position-skills-note"', html)
        self.assertIn('Навыки не являются узлами графа', html)
        self.assertIn('рантайм подгружает применимые активные', html)
        for code in RAIL_SKILLS:
            self.assertIn(f'data-skill-code="{code}"', html)
        self.assertEqual(html.count('data-role="position-skill-row"'), len(RAIL_SKILLS))
        for code in RAIL_OTHER_ROLE_SKILLS:
            self.assertNotIn(f'data-skill-code="{code}"', html)
        self.assertIn('data-role="position-skills-count">1<', html)
        self.assertIn('Разработка — ПЖ (РД)', html)
        self.assertIn('Железнодорожные пути', html)
        # навыки чужих должностей в блок не попадают
        self.assertNotIn('АР-PP-development', html)

    def test_kept_position_alias_resolves_architect_skills(self):
        prod_position = make_position('АР-АРХ-01', 'Архитектор')
        html = self.get_html(self.bound_graph(prod_position))
        self.assertIn('data-role="position-skills"', html)
        self.assertIn('(АР-АРХ-01)', html)
        for code in ARCHITECT_SKILLS:
            self.assertIn(f'data-skill-code="{code}"', html)
        self.assertEqual(
            html.count('data-role="position-skill-row"'), len(ARCHITECT_SKILLS),
        )
        canonical = make_position('architect', 'Архитектор (канон)')
        html_canonical = self.get_html(self.bound_graph(canonical))
        for code in ARCHITECT_SKILLS:
            self.assertIn(f'data-skill-code="{code}"', html_canonical)

    def test_position_without_matrix_skills_shows_empty_message(self):
        position = make_position('unknown-position', 'Неизвестная должность')
        html = self.get_html(self.bound_graph(position))
        self.assertIn('data-role="position-skills"', html)
        self.assertEqual(html.count('data-role="position-skill-row"'), 0)
        self.assertIn('в матрице навыков пока нет навыков', html)

    def test_graph_without_position_hides_block_and_shows_hint(self):
        html = self.get_html(self.make_graph(name='Обычный граф'))
        self.assertNotIn('data-role="position-skills"', html)
        # блок «Навыки должности» (таблица/пояснение) скрыт; общая подсказка
        # «Как собрать граф» может упоминать «Навыки должности» как понятие
        self.assertNotIn('data-role="position-skills-note"', html)
        self.assertIn('data-role="position-skills-empty"', html)

    def test_active_grants_counted_per_skill_without_n_plus_one(self):
        position = make_position('rail-engineer', 'Инженер железнодорожных путей')
        skill = Skill.objects.create(
            code='ПЖ-RD-development', version=1,
            title='Разработка — ПЖ (РД)', owner='Владелец (фикстура)',
        )
        SkillGrant.objects.create(
            position=position, skill=skill, status='active', granted_by='Тест',
            attested_at=timezone.now(), attested_by='Аттестатор',
            attestation_ref='attestation://fixture/v1', eval_ref='eval-fixture.v1',
        )
        html = self.get_html(self.bound_graph(position))
        self.assertIn('data-role="position-skills"', html)
        row = html.split('data-skill-code="ПЖ-RD-development"', 1)[1]
        row = row.split('</tr>', 1)[0]
        self.assertIn('<td>1</td>', row)
        self.assertIn('Активных выдач', html)

    def test_long_list_is_rendered_in_scrollable_table(self):
        position = make_position('reviewer', 'Проверяющий')
        html = self.get_html(self.bound_graph(position))
        self.assertIn('data-role="position-skills"', html)
        self.assertIn('overflow-auto', html)
        self.assertIn('max-height: 24rem', html)
        self.assertEqual(html.count('data-role="position-skill-row"'), 53)
        self.assertIn('data-skill-code="ПЖ-RD-review"', html)

    def test_position_title_is_escaped(self):
        position = make_position('rail-engineer', '<script>alert(1)</script>')
        html = self.get_html(self.bound_graph(position))
        self.assertNotIn('<script>alert(1)</script>', html)
        self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt;', html)

    def test_exactly_one_help_link_button_on_editor_page(self):
        html = self.get_html(self.make_graph())
        self.assertEqual(html.count('data-role="agent-builder-help-link"'), 1)
        self.assertEqual(html.count('Как создать агента?'), 1)
        self.assertIn('href="/help/ai-agents/"', html)

    def test_position_skills_rows_link_to_skill_cards(self):
        position = make_position('rail-engineer', 'Инженер железнодорожных путей')
        html = self.get_html(self.bound_graph(position))
        detail_url = reverse(
            'institute:skill_detail', kwargs={'code': 'ПЖ-RD-development'},
        )
        self.assertIn(f'href="{detail_url}"', html)
        self.assertIn('data-role="position-skill-link"', html)
        self.assertIn(
            f'href="{reverse("institute:skill_list")}" '
            'data-role="position-skills-all-link"',
            html,
        )
        self.assertIn('Все навыки (258)', html)
        self.assertIn('у этой должности — 1 навык', html)
        self.assertIn(
            'остальные навыки дисциплины/функций закреплены за другими должностями',
            html,
        )
