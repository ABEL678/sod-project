"""Редактор графа должности: блок запуска с карточки должности и подсказки.

Проверяет:
- для графа должности над React-островом есть заметный блок с пояснением,
  ссылкой на фактическую форму запуска должности (канонический slug с учётом
  алиасов kept-должностей) и отключением общей кнопки «Запустить» (host-side JS);
- для графа без должности блок не показывается;
- подсказки «Как собрать граф», расшифровки ошибок и script-подсказки подключены;
- навигация «ИИ-агенты» содержит title и блок «Что означают вкладки»;
- краткие подсказки на карточке должности, форме запуска, Навыках и Выдачах;
- расшифровка project_required на странице трассы запуска.
"""

from pathlib import Path

from django.test import override_settings
from django.urls import reverse

from agent_builder.models import AgentRun
from agent_builder.tests.api_helpers import APITestBase
from institute.domain.models import Position

FIXTURE_MANIFEST = Path(__file__).resolve().parent / 'fixtures' / 'manifest.json'
HINTS_JS = Path(__file__).resolve().parents[2] / 'static' / 'js' / 'agent_builder_editor_hints.js'


def make_position(code, title):
    return Position.objects.create(
        code=code, title=title, department='Институт',
        primary_model='GigaChat-4-708B-A41',
    )


@override_settings(
    AGENT_BUILDER_VITE_MANIFEST=str(FIXTURE_MANIFEST),
    AI_CHECKS_ENABLED=True,
)
class EditorPositionRunHintTests(APITestBase):
    """Подсказки редактора и навигации; ИИ-контур включён, как в рабочем режиме.

    В CI флаг AI_CHECKS_ENABLED=False, поэтому вкладки/подсказки института
    проверяются с явным True; гейт 404 при False покрыт test_s20_flag.
    """
    def bound_graph(self, position):
        graph = self.make_graph(name='Агент должности')
        graph.position = position
        graph.save(update_fields=['position'])
        return graph

    def get_html(self, graph):
        response = self.client.get(reverse('agent_builder:editor', args=[graph.pk]))
        self.assertEqual(response.status_code, 200)
        return response.content.decode('utf-8')

    def test_position_graph_shows_block_with_launch_link(self):
        position = make_position('rail-engineer', 'Инженер железнодорожных путей')
        html = self.get_html(self.bound_graph(position))
        self.assertIn('data-role="position-run-hint"', html)
        self.assertIn('Это граф должности «Инженер железнодорожных путей».', html)
        self.assertIn('Запустить агента должности', html)
        self.assertIn('project_required', html)
        self.assertIn(
            'href="/institute/agents/rail-engineer/run/"', html,
        )
        self.assertIn('data-role="position-run-link"', html)
        # блок расположен до React-острова (над ним)
        self.assertLess(
            html.index('data-role="position-run-hint"'), html.index('id="agent-builder-root"'),
        )

    def test_kept_position_alias_uses_canonical_slug_for_launch_link(self):
        position = make_position('АР-АРХ-01', 'Архитектор')
        html = self.get_html(self.bound_graph(position))
        self.assertIn('data-role="position-run-hint"', html)
        self.assertIn('data-position-code="АР-АРХ-01"', html)
        self.assertIn('href="/institute/agents/architect/run/"', html)
        self.assertNotIn('/institute/agents/АР-АРХ-01/run/', html)

    def test_position_not_in_matrix_shows_block_without_link(self):
        position = make_position('unknown-position', 'Неизвестная должность')
        html = self.get_html(self.bound_graph(position))
        self.assertIn('data-role="position-run-hint"', html)
        self.assertNotIn('data-role="position-run-link"', html)

    def test_position_title_is_escaped_in_hint_block(self):
        position = make_position('rail-engineer', '<script>alert(1)</script>')
        html = self.get_html(self.bound_graph(position))
        self.assertNotIn('<script>alert(1)</script>', html)
        self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt;', html)

    def test_graph_without_position_has_no_position_run_block(self):
        html = self.get_html(self.make_graph(name='Обычный граф'))
        self.assertNotIn('data-role="position-run-hint"', html)
        self.assertNotIn('data-role="position-run-link"', html)
        self.assertNotIn('data-position-launch-url', html)

    def test_editor_howto_and_hints_script_are_present(self):
        html = self.get_html(self.make_graph(name='Обычный граф'))
        self.assertIn('data-role="editor-howto"', html)
        self.assertIn('Как собрать граф — подсказка', html)
        self.assertIn('Навыки должности', html)
        self.assertIn('НЕ узлы графа', html)
        self.assertIn('Импорт JSON', html)
        self.assertIn('Воспроизвести запуск', html)
        self.assertIn('js/agent_builder_editor_hints.js', html)

    def test_host_script_defines_disabled_title_and_error_hints(self):
        source = HINTS_JS.read_text(encoding='utf-8')
        self.assertIn('data-role="position-run-hint"', source)
        self.assertIn('Граф должности запускается из карточки должности', source)
        self.assertIn('MutationObserver', source)
        self.assertIn('#agent-builder-root', source)
        for code in (
            'project_required', 'no_available_skills', 'position_unknown',
            'cost_unknown', 'tool_not_allowed',
        ):
            self.assertIn(code, source)
        self.assertIn(
            'Для запуска агента должности нужен проект — откройте карточку должности '
            'и нажмите «Запустить агента должности»', source,
        )
        for label in (
            'Отменить', 'Повторить', 'Сохранить', 'Шаблоны', 'Импорт JSON',
            'Экспорт JSON', 'Удалить выделенное', 'Запустить',
            'Завершённые запуски', 'Воспроизвести запуск',
        ):
            self.assertIn(label, source)
        for key in ('start', 'llm', 'tool', 'router', 'memory', 'guardrail', 'human-in-the-loop', 'end'):
            self.assertIn("'" + key + "'", source)
        self.assertIn('JSON-объект, например', source)

    def test_nav_has_titles_and_tab_explanations(self):
        html = self.get_html(self.make_graph())
        self.assertIn('data-role="agent-builder-nav-hints"', html)
        self.assertIn('Что означают вкладки', html)
        for title in (
            'Сценарии работы ИИ: список графов, создание нового и редактор',
            'История запусков: статус, время, токены и ошибки',
            '258+ навыков: описание, метод, чек-лист, нормативные ориентиры',
            'Покрытие навыков и запуски агентов должностей',
        ):
            self.assertIn(title, html)
        for label in ('Графы агентов', 'Запуски', 'Агенты института',
                      'Выдачи навыков', 'Навыки', 'Находки', 'Наблюдаемость'):
            self.assertIn(label, html)


@override_settings(AGENT_BUILDER_VITE_MANIFEST=str(FIXTURE_MANIFEST), AI_CHECKS_ENABLED=True)
class InstituteHintsTests(APITestBase):
    def test_position_card_has_hints_and_launch_title(self):
        html = self.client.get('/institute/agents/architect/').content.decode('utf-8')
        self.assertIn('data-role="agent-detail-hint"', html)
        self.assertIn('Как читать карточку', html)
        self.assertIn('Навыки', html)
        self.assertIn('Профиль', html)

    def test_launch_form_has_hints(self):
        html = self.client.get('/institute/agents/architect/run/').content.decode('utf-8')
        self.assertIn('data-role="agent-run-hint"', html)
        self.assertIn('Что выбрать', html)
        self.assertIn('Без проекта запуск агента должности отклоняется', html)
        self.assertIn('placeholder="Опишите простыми словами', html)

    def test_skills_page_has_hints(self):
        html = self.client.get(reverse('institute:skill_list')).content.decode('utf-8')
        self.assertIn('data-role="skill-list-hint"', html)
        self.assertIn('Что такое навык и как работают фильтры', html)

    def test_grants_page_has_status_hints(self):
        html = self.client.get(reverse('institute:skill_grant_list')).content.decode('utf-8')
        self.assertIn('data-role="grant-list-hint"', html)
        self.assertIn('Что означают статусы и какие действия доступны', html)
        self.assertIn('pending — ожидает аттестации', html)


@override_settings(AGENT_BUILDER_VITE_MANIFEST=str(FIXTURE_MANIFEST))
class RunDetailErrorHintTests(APITestBase):
    def test_project_required_has_human_explanation(self):
        graph = self.make_graph(name='Агент должности')
        run = self.make_run(
            graph, status=AgentRun.Status.FAILED,
            error_code='project_required',
            error_message='Запуск агента должности требует проект: проект не задан.',
        )
        html = self.client.get(
            reverse('agent_builder:run-detail', args=[run.pk]),
        ).content.decode('utf-8')
        self.assertIn('data-role="run-error-hint"', html)
        self.assertIn('data-error-code="project_required"', html)
        self.assertIn('для запуска агента должности нужен проект', html)

    def test_tool_not_allowed_has_human_explanation(self):
        run = self.make_run(
            status=AgentRun.Status.FAILED, error_code='tool_not_allowed',
            error_message='Инструмент не разрешён.',
        )
        html = self.client.get(
            reverse('agent_builder:run-detail', args=[run.pk]),
        ).content.decode('utf-8')
        self.assertIn('data-error-code="tool_not_allowed"', html)
        self.assertIn('инструмент не разрешён политикой должности', html)

    def test_project_required_on_position_graph_links_to_launch_form(self):
        position = make_position('АР-АРХ-01', 'Архитектор')
        graph = self.make_graph(name='Агент должности')
        graph.position = position
        graph.save(update_fields=['position'])
        run = self.make_run(
            graph, status=AgentRun.Status.FAILED,
            error_code='project_required',
            error_message='Запуск агента должности требует проект: проект не задан.',
        )
        html = self.client.get(
            reverse('agent_builder:run-detail', args=[run.pk]),
        ).content.decode('utf-8')
        self.assertIn('href="/institute/agents/architect/run/"', html)
        self.assertIn('data-role="run-error-position-launch"', html)
