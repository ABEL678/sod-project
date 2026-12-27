"""S-44 (FR-24): HTTP-слой наблюдаемости — гейт флага, доступ S-19, UI.

- ``AI_CHECKS_ENABLED=False`` → 404 на все маршруты наблюдаемости (аноним и
  аутентифицированный), данные не меняются;
- аноним при включённом флаге → 302 на вход; пользователь без компании → 403;
- Company-изоляция: чужая компания не видит трассы/стоимость/звенья, чужой
  прогон по ID → 404; viewer (только чтение) видит панель;
- трассы: фильтры (статус/день/должность/скилл/провайдер/модель/задача),
  пагинация, детали прогона; сырых LLM/секретов/ПД и output шага нет;
- пустые данные: страницы 200 с пустыми состояниями;
- навигационная ссылка на наблюдаемость есть в панели находок;
- только GET (POST → 405).
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from django.test import override_settings
from django.urls import reverse

from ai_checks.domain.models import LLMCallLog
from institute.domain.coordinator_models import SkillRun
from institute.domain.services.observability import build_dashboard
from institute.tests.test_s44_observability import ObservabilityBase, _aware
from institute.tests.ui_fixtures import make_user


@override_settings(AI_CHECKS_ENABLED=False)
class ObservabilityFlagOffTests(ObservabilityBase):
    def test_all_observability_routes_404_when_flag_off_anonymous(self):
        run = self._run()
        urls = [
            reverse('institute:observability_dashboard'),
            reverse('institute:observability_traces'),
            reverse('institute:observability_run_detail', args=[run.pk]),
        ]
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 404)

    def test_all_observability_routes_404_when_flag_off_authenticated(self):
        run = self._run()
        self._log(correlation_id=run.correlation_id, cost_est='1.0000')
        checker = self.user('checker')
        self.client.force_login(checker)
        before_runs = list(SkillRun.objects.order_by('pk').values())
        before_logs = list(LLMCallLog.objects.order_by('pk').values())
        urls = [
            reverse('institute:observability_dashboard'),
            reverse('institute:observability_traces'),
            reverse('institute:observability_run_detail', args=[run.pk]),
        ]
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(list(SkillRun.objects.order_by('pk').values()), before_runs)
        self.assertEqual(list(LLMCallLog.objects.order_by('pk').values()), before_logs)


@override_settings(AI_CHECKS_ENABLED=True)
class ObservabilityAccessTests(ObservabilityBase):
    def _urls(self, run):
        return [
            reverse('institute:observability_dashboard'),
            reverse('institute:observability_traces'),
            reverse('institute:observability_run_detail', args=[run.pk]),
        ]

    def test_anonymous_redirects_to_login(self):
        run = self._run()
        for url in self._urls(run):
            with self.subTest(url=url):
                resp = self.client.get(url)
                self.assertEqual(resp.status_code, 302)
                self.assertIn('/login/', resp['Location'])

    def test_user_without_company_gets_403(self):
        run = self._run()
        user = make_user(f's44-nocompany-{uuid.uuid4().hex[:8]}', None, None)
        self.client.force_login(user)
        for url in self._urls(run):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)

    def test_viewer_can_read_panel_traces_and_run_detail(self):
        run = self._run(correlation_id='corr-viewer', cost_spent='1.5000')
        log = self._log(correlation_id='corr-viewer', cost_est='1.5000')
        self._step(run, step_id='s2', llm_call=log)
        viewer = self.user('viewer')
        self.client.force_login(viewer)
        dash = self.client.get(reverse('institute:observability_dashboard'))
        self.assertEqual(dash.status_code, 200)
        self.assertContains(dash, '1.5000 USD')
        self.assertContains(dash, f'Задача #{self.task.pk}')
        traces = self.client.get(reverse('institute:observability_traces'))
        self.assertEqual(traces.status_code, 200)
        self.assertContains(traces, f'data-run-id="{run.pk}"')
        detail = self.client.get(
            reverse('institute:observability_run_detail', args=[run.pk]),
        )
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, 'corr-viewer')
        self.assertContains(detail, f'#{log.pk}')

    def test_post_is_not_allowed(self):
        viewer = self.user('viewer')
        self.client.force_login(viewer)
        for url in (
            reverse('institute:observability_dashboard'),
            reverse('institute:observability_traces'),
        ):
            with self.subTest(url=url):
                self.assertEqual(self.client.post(url).status_code, 405)

    def test_foreign_company_sees_nothing_and_foreign_run_is_404(self):
        run = self._run(correlation_id='corr-secret-run', cost_spent='7.7700')
        self._log(correlation_id='corr-secret-run', cost_est='7.7700')
        self._step(run, step_id='s2')
        outsider = make_user(
            f's44-foreign-{uuid.uuid4().hex[:8]}', self.foreign_company(), 'admin',
        )
        self.client.force_login(outsider)
        dash = self.client.get(reverse('institute:observability_dashboard'))
        self.assertEqual(dash.status_code, 200)
        self.assertNotContains(dash, 'corr-secret-run')
        self.assertNotContains(dash, '7.7700')
        traces = self.client.get(reverse('institute:observability_traces'))
        self.assertEqual(traces.status_code, 200)
        self.assertNotContains(traces, f'data-run-id="{run.pk}"')
        self.assertNotContains(traces, 'corr-secret-run')
        detail = self.client.get(
            reverse('institute:observability_run_detail', args=[run.pk]),
        )
        self.assertEqual(detail.status_code, 404)
        self.assertNotContains(detail, 'corr-secret-run', status_code=404)

    def test_run_detail_of_unknown_id_is_404(self):
        viewer = self.user('viewer')
        self.client.force_login(viewer)
        resp = self.client.get(
            reverse('institute:observability_run_detail', args=[999999]),
        )
        self.assertEqual(resp.status_code, 404)

    def test_nav_link_present_on_review_panel(self):
        checker = self.user('checker')
        self.client.force_login(checker)
        resp = self.client.get(reverse('institute:review_list'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, reverse('institute:observability_dashboard'))


@override_settings(AI_CHECKS_ENABLED=True)
class ObservabilityUiTests(ObservabilityBase):
    def setUp(self):
        super().setUp()
        self.viewer = self.user('viewer')

    def _login(self, user=None):
        self.client.force_login(user or self.viewer)

    def test_dashboard_empty_data_renders_all_sections(self):
        self._login()
        resp = self.client.get(reverse('institute:observability_dashboard'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Наблюдаемость и экономика')
        self.assertContains(resp, 'Запусков скиллов')
        self.assertContains(resp, 'Запусков скиллов за выбранный период нет')
        self.assertContains(resp, 'Звеньев вашей компании пока нет')
        self.assertContains(resp, 'Бригад вашей компании пока нет')
        self.assertContains(resp, 'Вызовов LLM, привязанных к задачам, нет')

    def test_traces_empty_data_renders_empty_state(self):
        self._login()
        resp = self.client.get(reverse('institute:observability_traces'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Прогонов скиллов пока нет')

    def test_traces_pagination(self):
        base_time = _aware(10, 8, 0)
        runs = []
        for index in range(25):
            runs.append(self._run(
                correlation_id=f'corr-page-{index}', created_at=base_time + timedelta(minutes=index),
            ))
        self._login()
        url = reverse('institute:observability_traces')
        page1 = self.client.get(url)
        self.assertEqual(page1.status_code, 200)
        self.assertEqual(len(page1.context['traces']), 20)
        self.assertEqual(page1.context['total_count'], 25)
        self.assertContains(page1, 'Страница 1 из 2')
        newest = runs[-1]
        oldest = runs[0]
        self.assertContains(page1, f'data-run-id="{newest.pk}"')
        self.assertNotContains(page1, f'data-run-id="{oldest.pk}"')
        page2 = self.client.get(url, {'page': 2})
        self.assertEqual(page2.status_code, 200)
        self.assertEqual(len(page2.context['traces']), 5)
        self.assertContains(page2, f'data-run-id="{oldest.pk}"')
        self.assertNotContains(page2, f'data-run-id="{newest.pk}"')
        # Номер страницы вне диапазона — последняя страница, не 500.
        out_of_range = self.client.get(url, {'page': 99})
        self.assertEqual(out_of_range.status_code, 200)
        self.assertEqual(len(out_of_range.context['traces']), 5)

    def test_traces_filters_status_day_provider_and_invalid_params(self):
        done_run = self._run(correlation_id='corr-ui-done', status='done',
                             cost_spent='1.0000', created_at=_aware(10, 9, 0))
        self._log(correlation_id='corr-ui-done', cost_est='1.0000',
                  provider='prov-ui-a', model='model-ui-a', created_at=_aware(10, 9, 5))
        self._step(done_run, step_id='s2', provider='prov-ui-a', model='model-ui-a')
        failed_run = self._run(correlation_id='corr-ui-fail', status='failed',
                               manual=True, failure_reason='step_timeout',
                               cost_spent='2.0000', created_at=_aware(11, 9, 0))
        self._log(correlation_id='corr-ui-fail', cost_est='2.0000',
                  provider='prov-ui-b', model='model-ui-b', created_at=_aware(11, 9, 5))
        self._step(failed_run, step_id='s2', provider='prov-ui-b', model='model-ui-b',
                   status='failed', stop_reason='step_timeout')
        self._login()
        url = reverse('institute:observability_traces')

        by_status = self.client.get(url, {'status': 'failed'})
        self.assertEqual([t.run_id for t in by_status.context['traces']], [failed_run.pk])
        self.assertContains(by_status, f'data-run-id="{failed_run.pk}"')
        self.assertNotContains(by_status, f'data-run-id="{done_run.pk}"')
        self.assertContains(by_status, 'Таймаут шага — нужна проверка человеком')

        by_day = self.client.get(url, {'day': '2026-12-10'})
        self.assertEqual([t.run_id for t in by_day.context['traces']], [done_run.pk])

        by_provider = self.client.get(url, {'provider': 'prov-ui-b'})
        self.assertEqual([t.run_id for t in by_provider.context['traces']], [failed_run.pk])

        by_model = self.client.get(url, {'model': 'model-ui-a'})
        self.assertEqual([t.run_id for t in by_model.context['traces']], [done_run.pk])

        by_task = self.client.get(url, {'task': self.task.pk})
        self.assertEqual(len(by_task.context['traces']), 2)

        by_position = self.client.get(url, {'position': self.position.pk})
        self.assertEqual(len(by_position.context['traces']), 2)

        by_skill = self.client.get(url, {'skill': self.skill.pk})
        self.assertEqual(len(by_skill.context['traces']), 2)

        invalid = self.client.get(url, {
            'status': 'hacker', 'day': 'bad-date', 'position': 'x', 'task': '-1',
        })
        self.assertEqual(invalid.status_code, 200)
        self.assertEqual(len(invalid.context['traces']), 2)

    def test_run_detail_shows_trace_and_hides_raw_llm_and_secrets(self):
        run = self._run(
            correlation_id='corr-ui-detail', status='failed', manual=True,
            failure_reason='provider_error', cost_spent='1.5000',
            last_error='Bearer supersecrettoken user@example.com',
        )
        log = self._log(
            correlation_id='corr-ui-detail', cost_est='1.5000', model='model-ui-x',
            provider='prov-ui-x', prompt_tokens=120, completion_tokens=30,
            latency_ms=456,
        )
        self._log(correlation_id='corr-ui-detail', cost_status='unknown', cost_est=None,
                  model='model-ui-x', provider='prov-ui-x')
        self._step(
            run, step_id='s2', llm_call=log, model='model-ui-x', provider='prov-ui-x',
            prompt_tokens=120, completion_tokens=30, cost_est=None,
            cost_status='unknown', latency_ms=456, attempts=2,
            error='api_key=sk-SECRET1234567890 phone +7 999 123-45-67',
            output={'raw': 'SECRET_ANSWER'},
        )
        self._login()
        url = reverse('institute:observability_run_detail', args=[run.pk])
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Трасса прогона')
        self.assertContains(resp, 'model-ui-x')
        self.assertContains(resp, 'prov-ui-x')
        self.assertContains(resp, '1.5000 USD')
        self.assertContains(resp, f'#{log.pk}')
        self.assertContains(resp, 'Цена неизвестна')
        self.assertNotContains(resp, 'SECRET_ANSWER')
        self.assertNotContains(resp, 'supersecrettoken')
        self.assertNotContains(resp, 'user@example.com')
        self.assertNotContains(resp, 'sk-SECRET123456')

    def test_dashboard_aggregates_and_links_render(self):
        admin = self.user('admin', name=f's44-ui-admin-{uuid.uuid4().hex[:8]}')
        human = make_user(f's44-ui-human-{uuid.uuid4().hex[:8]}', self.company, 'developer')
        run = self._run(correlation_id='corr-ui-dash', cost_spent='3.2500')
        log = self._log(correlation_id='corr-ui-dash', cost_est='3.2500',
                        provider='prov-dash', model='model-dash')
        self._step(run, step_id='s2', llm_call=log, provider='prov-dash', model='model-dash')
        from institute.domain.services import links as link_services

        link_services.create_link(
            actor=admin, company=self.company, human_user=human,
            agent_position=self.position, project=self.project,
            human_role='проверяющий',
        )
        self._login(admin)
        resp = self.client.get(reverse('institute:observability_dashboard'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, self.position.code)
        self.assertContains(resp, 'prov-dash')
        self.assertContains(resp, 'model-dash')
        self.assertContains(resp, '3.2500 USD')
        self.assertContains(resp, human.username)
        self.assertContains(resp, f'Задача #{self.task.pk}')
        self.assertContains(resp, 'Звенья: нагрузка, стоимость, участники')

    def test_traces_expandable_steps_render(self):
        run = self._run(correlation_id='corr-ui-steps', cost_spent='1.0000')
        log = self._log(correlation_id='corr-ui-steps', cost_est='1.0000')
        self._step(run, step_id='s2', llm_call=log, prompt_tokens=11,
                   completion_tokens=7, cost_est=None, cost_status='unknown')
        self._login()
        resp = self.client.get(reverse('institute:observability_traces'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Шаги прогона (1)')
        self.assertContains(resp, 's2')
        self.assertContains(resp, 'TEST-SKILL-01/s2-v1')
        self.assertContains(resp, 'Цена неизвестна')

    def test_observability_access_helpers_scope_runs(self):
        run = self._run()
        from institute.domain import access

        outsider = make_user(
            f's44-helper-{uuid.uuid4().hex[:8]}', self.foreign_company(), 'admin',
        )
        self.assertEqual(list(access.accessible_runs(outsider)), [])
        viewer = self.user('viewer')
        self.assertIn(run, list(access.accessible_runs(viewer)))
        self.assertEqual(access.get_visible_run(viewer, run.pk).pk, run.pk)
        with self.assertRaises(Exception):
            access.get_visible_run(outsider, run.pk)

    def test_dashboard_context_matches_repository_builder(self):
        run = self._run(correlation_id='corr-ctx', cost_spent='1.0000')
        self._log(correlation_id='corr-ctx', cost_est='1.0000')
        self._step(run, step_id='s2')
        self._login()
        resp = self.client.get(reverse('institute:observability_dashboard'))
        expected = build_dashboard(self.viewer, {})
        self.assertEqual(resp.context['overview'], expected['overview'])
        self.assertEqual(resp.context['run_breakdown'], expected['run_breakdown'])
        self.assertEqual(resp.context['panels'], expected['panels'])


@override_settings(AI_CHECKS_ENABLED=True)
class AgentBuilderSubnavOnInstituteTests(ObservabilityBase):
    """Та же под-навигация «ИИ-агенты» на страницах института, активный таб."""

    TABS = (
        'agent-builder-tab-graphs',
        'agent-builder-tab-runs',
        'agent-builder-tab-institute-agents',
        'agent-builder-tab-institute-grants',
        'agent-builder-tab-institute-skills',
        'agent-builder-tab-findings',
        'agent-builder-tab-observability',
    )

    def _nav(self, resp):
        html = resp.content.decode('utf-8')
        self.assertIn('data-role="agent-builder-subnav"', html)
        return html.split('data-role="agent-builder-subnav"', 1)[1].split('</nav>', 1)[0]

    def _assert_tabs_and_active(self, resp, active_role):
        self.assertEqual(resp.status_code, 200)
        nav = self._nav(resp)
        self.assertEqual(nav.count('data-role="agent-builder-tab-'), 7)
        for role in self.TABS:
            with self.subTest(tab=role):
                marker = nav.index(f'data-role="{role}"')
                attrs = nav[nav.rfind('<a', 0, marker):nav.index('>', marker)]
                if role == active_role:
                    self.assertIn('class="nav-link active"', attrs)
                    self.assertIn('aria-current="page"', attrs)
                else:
                    self.assertNotIn(' active"', attrs)
                    self.assertNotIn('aria-current', attrs)
        self.assertIn('href="/agent-builder/graphs/"', nav)
        self.assertIn('href="/agent-builder/runs/"', nav)
        self.assertIn('href="/institute/agents/"', nav)
        self.assertIn('href="/institute/reviews/"', nav)
        self.assertIn('href="/institute/observability/"', nav)

    def test_review_list_shows_subnav_with_findings_active(self):
        self.client.force_login(self.user('checker'))
        resp = self.client.get(reverse('institute:review_list'))
        self._assert_tabs_and_active(resp, 'agent-builder-tab-findings')

    def test_review_detail_keeps_findings_active(self):
        self.client.force_login(self.user('checker'))
        resp = self.client.get(reverse('institute:review_detail', args=[self.task.pk]))
        self._assert_tabs_and_active(resp, 'agent-builder-tab-findings')

    def test_observability_dashboard_shows_subnav_with_observability_active(self):
        self.client.force_login(self.user('viewer'))
        resp = self.client.get(reverse('institute:observability_dashboard'))
        self._assert_tabs_and_active(resp, 'agent-builder-tab-observability')

    def test_observability_traces_keeps_observability_active(self):
        self.client.force_login(self.user('viewer'))
        resp = self.client.get(reverse('institute:observability_traces'))
        self._assert_tabs_and_active(resp, 'agent-builder-tab-observability')

    def test_observability_run_detail_keeps_observability_active(self):
        run = self._run()
        self.client.force_login(self.user('viewer'))
        resp = self.client.get(
            reverse('institute:observability_run_detail', args=[run.pk]),
        )
        self._assert_tabs_and_active(resp, 'agent-builder-tab-observability')

    def test_viewer_on_review_list_still_sees_five_tabs(self):
        """Видимость вкладок — по флагу AI_CHECKS_ENABLED, не по роли."""
        self.client.force_login(self.user('viewer'))
        resp = self.client.get(reverse('institute:review_list'))
        self._assert_tabs_and_active(resp, 'agent-builder-tab-findings')
