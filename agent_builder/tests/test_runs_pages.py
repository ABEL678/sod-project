"""Тесты Django-страниц запусков и детальной трассы (волна 7, шаг 7.12).

Проверяют: маршруты ``/agent-builder/runs/`` и ``/agent-builder/runs/<id>/``,
наследование ``storage/base.html``, колонки списка, фильтры ``?status=`` и
``?graph=`` обычным GET и HTMX-запросом (частичный шаблон без оболочки),
безопасную обработку неизвестного статуса и чужого/несуществующего графа,
права чтения своей компании (своя — 200, чужая — 404, роль без чтения — 403,
без компании — 403, аноним — редирект на вход), детальную трассу (события по
seq, дерево спанов), отсутствие утечки сырых секретов и текстов LLM/входа/
выхода. Сеть и реальные LLM/инструменты не используются.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from agent_builder.models import AgentRun, AgentRunEvent, AgentTraceSpan
from agent_builder.tests.api_helpers import APITestBase
from storage.domain.models import UserProfile

SECRET_BEARER = 'sk-super-secret-bearer-12345'
SECRET_API_KEY = 'AKIA-secret-value-999'
SECRET_PASSWORD = 'hunter2-secret-pass'
SECRET_SPAN_KEY = 'raw-span-key-777'


class RunsPageTestBase(APITestBase):
    """Общие помощники страниц запусков."""

    def runs_url(self, **query):
        return self.url('runs', **query)

    def detail_url(self, run_id):
        return reverse('agent_builder:run-detail', args=[run_id])

    def make_event(self, run, seq, event_type='node.started', payload=None):
        return AgentRunEvent.objects.create(
            run=run, seq=seq, type=event_type, payload=payload or {},
        )

    def make_span(self, run, **kwargs):
        defaults = {
            'run': run,
            'kind': AgentTraceSpan.Kind.NODE,
            'name': 'узел',
            'status': AgentTraceSpan.Status.OK,
            'duration_ms': 10,
            'meta': {},
        }
        defaults.update(kwargs)
        return AgentTraceSpan.objects.create(**defaults)

    def make_finished_run(self, graph=None, *, status=AgentRun.Status.SUCCEEDED, **kwargs):
        now = timezone.now()
        defaults = {
            'started_at': now - timedelta(seconds=2),
            'finished_at': now - timedelta(seconds=0.5),
            'tokens_in': 12,
            'tokens_out': 7,
            'output': {},
        }
        defaults.update(kwargs)
        return self.make_run(graph, status=status, **defaults)


class RunsListPageTests(RunsPageTestBase):
    def test_routes(self):
        self.assertEqual(self.runs_url(), '/agent-builder/runs/')
        self.assertEqual(self.detail_url(7), '/agent-builder/runs/7/')

    def test_index_redirects_to_runs_list(self):
        response = self.client.get('/agent-builder/')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], '/agent-builder/graphs/')

    def test_list_extends_storage_base_and_has_htmx_filter_form(self):
        graph = self.make_graph(name='Граф заявок')
        self.make_finished_run(graph)
        response = self.client.get(self.runs_url())
        self.assertEqual(response.status_code, 200)
        html = response.content.decode('utf-8')
        names = [t.name for t in response.templates]
        self.assertIn('agent_builder/runs.html', names)
        self.assertIn('agent_builder/_runs_table.html', names)
        self.assertIn('storage/base.html', names)
        # Оболочка Bootstrap-СОД
        self.assertIn('class="skip-link"', html)
        self.assertIn('href="#main-content"', html)
        self.assertIn('bootstrap', html)
        self.assertIn('class="container-fluid py-3"', html)
        # Форма фильтров: обычный GET + HTMX-атрибуты
        self.assertIn('id="runs-filter"', html)
        self.assertIn('method="get"', html)
        self.assertIn('action="/agent-builder/runs/"', html)
        self.assertIn('hx-get="/agent-builder/runs/"', html)
        self.assertIn('hx-target="#runs-table"', html)
        self.assertIn('hx-swap="innerHTML"', html)
        self.assertIn('hx-push-url="true"', html)
        self.assertIn('id="runs-table"', html)
        self.assertIn('name="status"', html)
        self.assertIn('name="graph"', html)

    def test_list_shows_required_columns_for_run(self):
        graph = self.make_graph(name='Граф заявок')
        run = self.make_run(
            graph, status=AgentRun.Status.FAILED,
            started_at=timezone.now() - timedelta(milliseconds=1500),
            finished_at=timezone.now(),
            tokens_in=41, tokens_out=13,
            error_code='llm_error', error_message='Провайдер недоступен',
        )
        html = self.client.get(self.runs_url()).content.decode('utf-8')
        self.assertIn(f'data-run-id="{run.pk}"', html)
        self.assertIn('Ошибка', html)  # get_status_display для failed
        self.assertIn('Граф заявок', html)
        self.assertIn('v1', html)
        self.assertIn('41 / 13', html)
        self.assertIn('llm_error', html)
        self.assertIn('Провайдер недоступен', html)
        self.assertIn(' мс', html)
        self.assertIn(f'href="{self.detail_url(run.pk)}"', html)
        self.assertIn(f'data-role="run-trace-link"', html)
        # ссылка на редактор графа
        self.assertIn(f'href="/agent-builder/graphs/{graph.pk}/edit/"', html)

    def test_filter_by_status_normal_get(self):
        graph = self.make_graph()
        failed = self.make_run(graph, status=AgentRun.Status.FAILED)
        ok = self.make_run(graph, status=AgentRun.Status.SUCCEEDED)
        html = self.client.get(self.runs_url(status='failed')).content.decode('utf-8')
        self.assertIn(f'data-run-id="{failed.pk}"', html)
        self.assertNotIn(f'data-run-id="{ok.pk}"', html)
        html_ok = self.client.get(self.runs_url(status='succeeded')).content.decode('utf-8')
        self.assertIn(f'data-run-id="{ok.pk}"', html_ok)
        self.assertNotIn(f'data-run-id="{failed.pk}"', html_ok)

    def test_filter_by_graph_normal_get(self):
        first = self.make_graph(name='Первый граф')
        second = self.make_graph(name='Второй граф')
        run_first = self.make_run(first)
        run_second = self.make_run(second)
        html = self.client.get(self.runs_url(graph=str(first.pk))).content.decode('utf-8')
        self.assertIn(f'data-run-id="{run_first.pk}"', html)
        self.assertNotIn(f'data-run-id="{run_second.pk}"', html)

    def test_filters_combined(self):
        first = self.make_graph()
        second = self.make_graph(name='Другой')
        target = self.make_run(first, status=AgentRun.Status.FAILED)
        self.make_run(first, status=AgentRun.Status.SUCCEEDED)
        self.make_run(second, status=AgentRun.Status.FAILED)
        html = self.client.get(
            self.runs_url(status='failed', graph=str(first.pk)),
        ).content.decode('utf-8')
        self.assertIn(f'data-run-id="{target.pk}"', html)
        self.assertEqual(html.count('data-run-id="'), 1)

    def test_htmx_request_returns_only_table_fragment(self):
        graph = self.make_graph(name='Граф HTMX')
        failed = self.make_run(graph, status=AgentRun.Status.FAILED)
        ok = self.make_run(graph, status=AgentRun.Status.SUCCEEDED)
        response = self.client.get(self.runs_url(status='failed'), HTTP_HX_REQUEST='true')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'].split(';')[0], 'text/html')
        names = [t.name for t in response.templates]
        self.assertEqual(names, ['agent_builder/_runs_table.html'])
        html = response.content.decode('utf-8')
        self.assertIn('data-role="runs-table"', html)
        self.assertIn(f'data-run-id="{failed.pk}"', html)
        self.assertNotIn(f'data-run-id="{ok.pk}"', html)
        # оболочки страницы во фрагменте нет
        self.assertNotIn('<html', html)
        self.assertNotIn('class="skip-link"', html)
        self.assertNotIn('runs-filter', html)

    def test_htmx_request_by_graph_returns_partial(self):
        first = self.make_graph(name='Граф A')
        second = self.make_graph(name='Граф B')
        run_first = self.make_run(first)
        run_second = self.make_run(second)
        response = self.client.get(
            self.runs_url(graph=str(first.pk)), HTTP_HX_REQUEST='true',
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual([t.name for t in response.templates], ['agent_builder/_runs_table.html'])
        html = response.content.decode('utf-8')
        self.assertIn(f'data-run-id="{run_first.pk}"', html)
        self.assertNotIn(f'data-run-id="{run_second.pk}"', html)

    def test_htmx_header_other_value_returns_full_page(self):
        self.make_graph()
        response = self.client.get(self.runs_url(), HTTP_HX_REQUEST='false')
        names = [t.name for t in response.templates]
        self.assertIn('agent_builder/runs.html', names)

    def test_unknown_status_is_safe_empty_result_with_warning(self):
        run = self.make_run(self.make_graph(), status=AgentRun.Status.FAILED)
        for headers in ({}, {'HTTP_HX_REQUEST': 'true'}):
            response = self.client.get(self.runs_url(status='<script>bogus</script>'), **headers)
            self.assertEqual(response.status_code, 200)
            html = response.content.decode('utf-8')
            self.assertIn('data-role="runs-filter-error"', html)
            self.assertIn('data-role="runs-empty"', html)
            self.assertNotIn(f'data-run-id="{run.pk}"', html)
            self.assertNotIn('<script>bogus</script>', html)

    def test_foreign_graph_filter_returns_404_without_leaking_name(self):
        foreign = self.make_graph(
            company=self.other_company, name='Чужой секретный граф', user=self.other_admin,
        )
        response = self.client.get(self.runs_url(graph=str(foreign.pk)))
        self.assertEqual(response.status_code, 404)
        self.assertNotIn('Чужой секретный граф', response.content.decode('utf-8'))

    def test_foreign_graph_filter_htmx_returns_404(self):
        foreign = self.make_graph(
            company=self.other_company, name='Чужой секретный граф', user=self.other_admin,
        )
        response = self.client.get(
            self.runs_url(graph=str(foreign.pk)), HTTP_HX_REQUEST='true',
        )
        self.assertEqual(response.status_code, 404)
        self.assertNotIn('Чужой секретный граф', response.content.decode('utf-8'))

    def test_missing_or_non_numeric_graph_filter_returns_404(self):
        self.make_graph()
        for value in ('999999', 'abc', '-1', '1.5'):
            response = self.client.get(self.runs_url(graph=value))
            self.assertEqual(response.status_code, 404, value)

    def test_company_isolation_in_list(self):
        own = self.make_run(self.make_graph(name='Свой граф'))
        foreign_graph = self.make_graph(
            company=self.other_company, name='Чужой граф', user=self.other_admin,
        )
        foreign_run = self.make_run(foreign_graph)
        html = self.client.get(self.runs_url()).content.decode('utf-8')
        self.assertIn(f'data-run-id="{own.pk}"', html)
        self.assertNotIn(f'data-run-id="{foreign_run.pk}"', html)
        self.assertNotIn('Чужой граф', html)
        # другие фильтры (в т.ч. по чужому графу) чужих запусков не показывают
        self.assertEqual(self.client.get(self.runs_url(graph=str(foreign_graph.pk))).status_code, 404)
        # админ компании B видит только свой запуск
        self.client.force_login(self.other_admin)
        html_other = self.client.get(self.runs_url()).content.decode('utf-8')
        self.assertIn(f'data-run-id="{foreign_run.pk}"', html_other)
        self.assertNotIn(f'data-run-id="{own.pk}"', html_other)

    def test_graph_select_lists_only_own_company_graphs(self):
        own = self.make_graph(name='Свой граф')
        self.make_graph(company=self.other_company, name='Чужой граф', user=self.other_admin)
        html = self.client.get(self.runs_url()).content.decode('utf-8')
        self.assertIn(f'<option value="{own.pk}"', html)
        self.assertNotIn('Чужой граф', html)

    def test_graph_name_is_escaped(self):
        graph = self.make_graph(name='Граф <script>alert(1)</script> & "кавычки"')
        self.make_run(graph)
        html = self.client.get(self.runs_url()).content.decode('utf-8')
        self.assertNotIn('Граф <script>alert(1)</script>', html)
        self.assertIn('Граф &lt;script&gt;alert(1)&lt;/script&gt; &amp; &quot;кавычки&quot;', html)

    def test_run_with_deleted_graph_is_listed(self):
        graph = self.make_graph(name='Удаляемый граф')
        run = self.make_run(graph)
        graph.delete()
        run.refresh_from_db()
        self.assertIsNone(run.graph_version_id)
        response = self.client.get(self.runs_url())
        self.assertEqual(response.status_code, 200)
        html = response.content.decode('utf-8')
        self.assertIn(f'data-run-id="{run.pk}"', html)
        self.assertIn('граф удалён', html)

    def test_viewer_role_reads_list(self):
        run = self.make_run(self.make_graph())
        self.client.force_login(self.reader)
        response = self.client.get(self.runs_url())
        self.assertEqual(response.status_code, 200)
        self.assertIn(f'data-run-id="{run.pk}"', response.content.decode('utf-8'))

    def test_roles_without_read_access_get_403(self):
        for role in ('contractor', 'customer', 'group_leader', 'unknown'):
            user = self.make_user(f'noaccess_{role}', self.company, role)
            self.client.force_login(user)
            self.assertEqual(self.client.get(self.runs_url()).status_code, 403, role)

    def test_user_without_company_gets_403(self):
        user = self.make_user('homeless_list', self.company, 'admin')
        profile = UserProfile.objects.get(user=user)
        profile.company = None
        profile.save(update_fields=['company'])
        self.client.force_login(user)
        self.assertEqual(self.client.get(self.runs_url()).status_code, 403)

    def test_anonymous_redirects_to_login(self):
        self.client.logout()
        response = self.client.get(self.runs_url())
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response['Location'].startswith('/login/?next='))
        self.assertIn('/agent-builder/runs/', response['Location'])

    def test_post_is_not_allowed(self):
        self.assertEqual(self.client.post(self.runs_url()).status_code, 405)

    def test_list_shows_error_and_empty_state_for_no_runs(self):
        response = self.client.get(self.runs_url())
        self.assertEqual(response.status_code, 200)
        self.assertIn('data-role="runs-empty"', response.content.decode('utf-8'))


class RunDetailPageTests(RunsPageTestBase):
    def test_detail_extends_base_and_shows_summary_error(self):
        graph = self.make_graph(name='Граф трассы')
        now = timezone.now()
        run = self.make_run(
            graph, status=AgentRun.Status.FAILED,
            started_at=now - timedelta(seconds=3), finished_at=now - timedelta(seconds=1),
            tokens_in=12, tokens_out=7,
            cost_estimate=Decimal('0.001250'),
            error_code='llm_error', error_message='Провайдер вернул ошибку',
        )
        response = self.client.get(self.detail_url(run.pk))
        self.assertEqual(response.status_code, 200)
        names = [t.name for t in response.templates]
        self.assertIn('agent_builder/run_detail.html', names)
        self.assertIn('storage/base.html', names)
        html = response.content.decode('utf-8')
        self.assertIn('class="skip-link"', html)
        self.assertIn(f'Запуск #{run.pk}', html)
        self.assertIn('Ошибка', html)
        self.assertIn('llm_error', html)
        self.assertIn('Провайдер вернул ошибку', html)
        self.assertIn('12 / 7', html)
        self.assertIn('2000 мс', html)
        # Decimal в русской локали шаблонов: десятичная запятая
        self.assertIn('0,00125', html)
        self.assertIn('Граф трассы', html)
        self.assertIn('версия 1', html)
        self.assertIn(f'href="/agent-builder/graphs/{graph.pk}/edit/"', html)
        self.assertIn('href="/agent-builder/runs/"', html)

    def test_cost_missing_shows_no_price_marker_not_zero(self):
        run = self.make_finished_run(cost_estimate=None)
        html = self.client.get(self.detail_url(run.pk)).content.decode('utf-8')
        self.assertIn('цена не задана', html)
        self.assertNotIn('>0.00<', html)

    def test_events_are_ordered_by_seq(self):
        run = self.make_finished_run()
        self.make_event(run, 3, 'run.finished', {'status': 'succeeded'})
        self.make_event(run, 1, 'run.started', {})
        self.make_event(run, 2, 'node.started', {'node_id': 'n1'})
        html = self.client.get(self.detail_url(run.pk)).content.decode('utf-8')
        pos1 = html.index('data-event-seq="1"')
        pos2 = html.index('data-event-seq="2"')
        pos3 = html.index('data-event-seq="3"')
        self.assertLess(pos1, pos2)
        self.assertLess(pos2, pos3)
        self.assertIn('run.started', html)
        self.assertIn('node.started', html)
        self.assertIn('run.finished', html)
        self.assertIn('&quot;node_id&quot;: &quot;n1&quot;', html)

    def test_spans_render_tree_with_duration_tokens_status_model(self):
        run = self.make_finished_run()
        root = self.make_span(run, name='start_1', node_id='start_1', kind='node', duration_ms=50)
        child = self.make_span(
            run, parent=root, name='LLM вызов', node_id='llm_1', kind='llm',
            status='ok', duration_ms=120, model='gpt-test', tokens_in=30, tokens_out=12,
        )
        grandchild = self.make_span(
            run, parent=child, name='tool_search', node_id='tool_1', kind='tool',
            status='error', duration_ms=5,
        )
        other = self.make_span(run, name='end_1', node_id='end_1', kind='node', duration_ms=1)
        html = self.client.get(self.detail_url(run.pk)).content.decode('utf-8')
        p_root = html.index(f'data-span-id="{root.pk}"')
        p_child = html.index(f'data-span-id="{child.pk}"')
        p_grand = html.index(f'data-span-id="{grandchild.pk}"')
        p_other = html.index(f'data-span-id="{other.pk}"')
        self.assertLess(p_root, p_child)
        self.assertLess(p_child, p_grand)
        self.assertLess(p_grand, p_other)
        self.assertIn(f'data-span-id="{root.pk}" data-parent-id="" data-depth="0"', html)
        self.assertIn(f'data-span-id="{child.pk}" data-parent-id="{root.pk}" data-depth="1"', html)
        self.assertIn(f'data-span-id="{grandchild.pk}" data-parent-id="{child.pk}" data-depth="2"', html)
        self.assertIn('LLM вызов', html)
        self.assertIn('gpt-test', html)
        self.assertIn('30 / 12', html)
        self.assertIn('120 мс', html)
        self.assertIn('50 мс', html)
        self.assertIn(f'padding-left: 40px', html)
        self.assertIn('tool_search', html)

    def test_orphan_span_is_rendered_as_root(self):
        run = self.make_finished_run()
        span = self.make_span(run, name='осиротевший', parent=None)
        html = self.client.get(self.detail_url(run.pk)).content.decode('utf-8')
        self.assertIn(f'data-span-id="{span.pk}" data-parent-id="" data-depth="0"', html)

    def test_secrets_are_masked_in_event_payload_and_span_meta(self):
        run = self.make_finished_run()
        self.make_event(run, 1, 'tool.called', {
            'headers': {'Authorization': f'Bearer {SECRET_BEARER}'},
            'api_key': SECRET_API_KEY,
            'query': 'видимый запрос',
        })
        self.make_span(run, name='tool_search', kind='tool', meta={
            'arguments': {'password': SECRET_PASSWORD, 'query': 'видимый аргумент'},
            'api_key': SECRET_SPAN_KEY,
        })
        html = self.client.get(self.detail_url(run.pk)).content.decode('utf-8')
        for secret in (SECRET_BEARER, SECRET_API_KEY, SECRET_PASSWORD, SECRET_SPAN_KEY):
            self.assertNotIn(secret, html)
        self.assertIn('***', html)
        self.assertIn('видимый запрос', html)
        self.assertIn('видимый аргумент', html)

    def test_raw_input_output_and_checkpoint_are_not_rendered(self):
        run = self.make_finished_run(
            input={'prompt': 'СЫРОЙ ПРОМПТ LLM 42'},
            output={'answer': 'СЫРОЙ ОТВЕТ LLM 42'},
            state={'messages': [{'content': 'СЫРОЕ СООБЩЕНИЕ 42'}]},
        )
        html = self.client.get(self.detail_url(run.pk)).content.decode('utf-8')
        self.assertNotIn('СЫРОЙ ПРОМПТ', html)
        self.assertNotIn('СЫРОЙ ОТВЕТ', html)
        self.assertNotIn('СЫРОЕ СООБЩЕНИЕ', html)

    def test_empty_events_and_spans_show_placeholders(self):
        run = self.make_finished_run()
        html = self.client.get(self.detail_url(run.pk)).content.decode('utf-8')
        self.assertIn('Спанов пока нет.', html)
        self.assertIn('Событий пока нет.', html)

    def test_foreign_run_returns_404_without_leaking(self):
        foreign_graph = self.make_graph(
            company=self.other_company, name='Чужой граф', user=self.other_admin,
        )
        foreign = self.make_run(
            foreign_graph, status=AgentRun.Status.FAILED,
            error_code='secret_code', error_message='Чужой секретный запуск',
        )
        self.make_span(foreign, name='Чужой спан')
        response = self.client.get(self.detail_url(foreign.pk))
        self.assertEqual(response.status_code, 404)
        html = response.content.decode('utf-8')
        self.assertNotIn('Чужой секретный запуск', html)
        self.assertNotIn('Чужой спан', html)
        # владелец компании B открывает свой запуск
        self.client.force_login(self.other_admin)
        self.assertEqual(self.client.get(self.detail_url(foreign.pk)).status_code, 200)

    def test_missing_run_returns_404(self):
        self.assertEqual(self.client.get(self.detail_url(999999)).status_code, 404)

    def test_viewer_can_open_detail(self):
        run = self.make_finished_run()
        self.client.force_login(self.reader)
        self.assertEqual(self.client.get(self.detail_url(run.pk)).status_code, 200)

    def test_roles_without_read_access_get_403(self):
        run = self.make_finished_run()
        for role in ('contractor', 'customer', 'group_leader', 'unknown'):
            user = self.make_user(f'detail_noaccess_{role}', self.company, role)
            self.client.force_login(user)
            self.assertEqual(self.client.get(self.detail_url(run.pk)).status_code, 403, role)

    def test_anonymous_redirects_to_login(self):
        run = self.make_finished_run()
        self.client.logout()
        response = self.client.get(self.detail_url(run.pk))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response['Location'].startswith('/login/?next='))
        self.assertIn(f'/agent-builder/runs/{run.pk}/', response['Location'])

    def test_post_is_not_allowed(self):
        run = self.make_finished_run()
        self.assertEqual(self.client.post(self.detail_url(run.pk)).status_code, 405)

    def test_run_with_deleted_graph_detail_ok(self):
        graph = self.make_graph(name='Удаляемый')
        run = self.make_finished_run(graph)
        graph.delete()
        response = self.client.get(self.detail_url(run.pk))
        self.assertEqual(response.status_code, 200)
        self.assertIn('граф удалён', response.content.decode('utf-8'))
