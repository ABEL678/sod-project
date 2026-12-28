"""S-44 (M-2): при фильтре provider/model стоимость, токены и латентность
прогонов, overview, трасс, звеньев и бригад считаются только по отфильтрованным
LLMCallLog; known/unknown/not_applicable раздельно; дедуп по pk сохраняется."""

from __future__ import annotations

import uuid
from decimal import Decimal

from django.test import override_settings
from django.urls import reverse

from institute.domain.services import brigade as brigade_services
from institute.domain.services import links as link_services
from institute.domain.services.observability import build_dashboard, build_run_traces
from institute.tests.test_s44_observability import ObservabilityBase, _aware
from institute.tests.ui_fixtures import make_user


@override_settings(AI_CHECKS_ENABLED=True)
class CostFilterTests(ObservabilityBase):
    """Фильтры стоимости; флаг ИИ-контура включён явно (в CI по умолчанию False)."""

    def _mixed_run(self):
        """Один прогон, два вызова разных провайдеров/моделей."""
        run = self._run(
            correlation_id='corr-mixed', cost_spent='3.0000', created_at=_aware(10, 9, 0),
        )
        log_a = self._log(
            correlation_id='corr-mixed', provider='prov-a', model='model-a',
            cost_est='1.0000', prompt_tokens=100, completion_tokens=50,
            latency_ms=120, created_at=_aware(10, 9, 5),
        )
        log_b = self._log(
            correlation_id='corr-mixed', provider='prov-b', model='model-b',
            cost_est='2.0000', prompt_tokens=200, completion_tokens=80,
            latency_ms=300, created_at=_aware(10, 9, 6),
        )
        self._step(
            run, step_id='s2', llm_call=log_a, provider='prov-a', model='model-a',
            prompt_tokens=100, completion_tokens=50, latency_ms=120,
        )
        self._step(
            run, step_id='s3', llm_call=log_b, provider='prov-b', model='model-b',
            prompt_tokens=200, completion_tokens=80, latency_ms=300,
        )
        return run, log_a, log_b

    def _admin(self):
        return self.user('admin', name=f's44-mix-admin-{uuid.uuid4().hex[:8]}')

    def test_filtered_run_cost_tokens_latency_match_calls_in_all_breakdowns(self):
        self._mixed_run()
        admin = self._admin()
        cases = [
            ({'provider': 'prov-a'}, '1.0000', 100, 50, 120, 1),
            ({'model': 'model-b'}, '2.0000', 200, 80, 300, 1),
            ({}, '3.0000', 300, 130, 420, 2),
        ]
        for raw_filters, cost, prompt, completion, latency, calls_count in cases:
            with self.subTest(filters=raw_filters):
                expected_cost = Decimal(cost)
                expected_tokens = prompt + completion
                context = build_dashboard(admin, raw_filters)
                self.assertEqual(context['overview']['runs']['runs'], 1)
                calls = context['overview']['calls']
                run_cost = context['overview']['run_cost']
                # run_cost — только по отфильтрованным вызовам, не полная сумма.
                self.assertEqual(run_cost, calls)
                for summary in (calls, run_cost):
                    self.assertEqual(summary.calls, calls_count)
                    self.assertEqual(summary.known_calls, calls_count)
                    self.assertEqual(summary.unknown_calls, 0)
                    self.assertEqual(summary.not_applicable_calls, 0)
                    self.assertEqual(summary.cost_known, expected_cost)
                    self.assertEqual(summary.prompt_tokens, prompt)
                    self.assertEqual(summary.completion_tokens, completion)
                    self.assertEqual(summary.tokens_total, expected_tokens)
                    self.assertEqual(summary.latency_ms_total, latency)

                # Все разрезы прогонов (задача/день/должность/скилл) — те же цифры.
                for dimension, rows in context['run_breakdown'].items():
                    self.assertEqual(len(rows), 1, dimension)
                    row = rows[0]
                    self.assertEqual(row.runs, 1, dimension)
                    self.assertEqual(row.cost.cost_known, expected_cost, dimension)
                    self.assertEqual(row.cost.calls, calls_count, dimension)
                    self.assertEqual(row.prompt_tokens, prompt, dimension)
                    self.assertEqual(row.completion_tokens, completion, dimension)
                    self.assertEqual(row.tokens_total, expected_tokens, dimension)
                    self.assertEqual(row.cost.latency_ms_total, latency, dimension)
                    self.assertEqual(row.cost.tokens_total, expected_tokens, dimension)

                # Call-разрез по провайдеру/модели/дню сходится с run-разрезом.
                for dimension, call_rows in context['call_breakdown'].items():
                    self.assertEqual(
                        sum((row.cost.cost_known for row in call_rows), Decimal('0')),
                        expected_cost, dimension,
                    )
                    self.assertEqual(
                        sum(row.cost.tokens_total for row in call_rows),
                        expected_tokens, dimension,
                    )
                    self.assertEqual(
                        sum(row.cost.latency_ms_total for row in call_rows),
                        latency, dimension,
                    )
                    self.assertEqual(
                        sum(row.cost.calls for row in call_rows), calls_count, dimension,
                    )
                if raw_filters.get('provider') == 'prov-a':
                    self.assertEqual(
                        {row.key for row in context['call_breakdown']['provider']}, {'prov-a'},
                    )
                    self.assertEqual(
                        {row.key for row in context['call_breakdown']['model']}, {'model-a'},
                    )
                if raw_filters.get('model') == 'model-b':
                    self.assertEqual(
                        {row.key for row in context['call_breakdown']['provider']}, {'prov-b'},
                    )
                    self.assertEqual(
                        {row.key for row in context['call_breakdown']['model']}, {'model-b'},
                    )

    def test_unknown_and_not_applicable_are_not_zero_and_follow_the_same_filter(self):
        run = self._run(
            correlation_id='corr-statuses', cost_spent='1.0000', created_at=_aware(10, 9, 0),
        )
        priced = self._log(
            correlation_id='corr-statuses', provider='prov-a', model='model-a',
            cost_est='1.0000', prompt_tokens=100, completion_tokens=50,
            latency_ms=120, created_at=_aware(10, 9, 5),
        )
        unknown = self._log(
            correlation_id='corr-statuses', provider='prov-a', model='model-u',
            cost_status='unknown', cost_est=None, prompt_tokens=10, completion_tokens=5,
            latency_ms=50, created_at=_aware(10, 9, 6),
        )
        not_applicable = self._log(
            correlation_id='corr-statuses', provider='prov-b', model='model-na',
            cost_status='not_applicable', cost_est=None, prompt_tokens=0,
            completion_tokens=0, latency_ms=0, created_at=_aware(10, 9, 7),
        )
        for index, log in enumerate((priced, unknown, not_applicable), start=2):
            self._step(
                run, step_id=f's{index}', llm_call=log, provider=log.provider,
                model=log.model,
            )
        admin = self._admin()

        # Только unknown: сумма известных = 0, но unknown_calls=1 и cost_unknown=True.
        unknown_ctx = build_dashboard(admin, {'model': 'model-u'})
        for summary in (unknown_ctx['overview']['calls'], unknown_ctx['overview']['run_cost']):
            self.assertEqual(summary.calls, 1)
            self.assertEqual(summary.known_calls, 0)
            self.assertEqual(summary.unknown_calls, 1)
            self.assertEqual(summary.not_applicable_calls, 0)
            self.assertEqual(summary.cost_known, Decimal('0'))
            self.assertTrue(summary.cost_unknown)
            self.assertEqual(summary.prompt_tokens, 10)
            self.assertEqual(summary.completion_tokens, 5)
        task_row = unknown_ctx['run_breakdown']['task'][0]
        self.assertEqual(task_row.cost.unknown_calls, 1)
        self.assertTrue(task_row.cost.cost_unknown)
        self.assertEqual(task_row.tokens_total, 15)

        # Только not_applicable: отдельный счётчик, не unknown и не known.
        na_ctx = build_dashboard(admin, {'model': 'model-na'})
        for summary in (na_ctx['overview']['calls'], na_ctx['overview']['run_cost']):
            self.assertEqual(summary.calls, 1)
            self.assertEqual(summary.known_calls, 0)
            self.assertEqual(summary.unknown_calls, 0)
            self.assertEqual(summary.not_applicable_calls, 1)
            self.assertEqual(summary.cost_known, Decimal('0'))
            self.assertFalse(summary.cost_unknown)
        self.assertEqual(na_ctx['run_breakdown']['task'][0].cost.not_applicable_calls, 1)

        # Провайдер A: priced + unknown, без not_applicable провайдера B.
        a_ctx = build_dashboard(admin, {'provider': 'prov-a'})
        a_calls = a_ctx['overview']['calls']
        self.assertEqual(a_calls, a_ctx['overview']['run_cost'])
        self.assertEqual(a_calls.calls, 2)
        self.assertEqual(a_calls.known_calls, 1)
        self.assertEqual(a_calls.unknown_calls, 1)
        self.assertEqual(a_calls.not_applicable_calls, 0)
        self.assertEqual(a_calls.cost_known, Decimal('1.0000'))
        self.assertTrue(a_calls.cost_unknown)
        self.assertEqual(a_calls.tokens_total, 165)
        self.assertEqual(a_calls.latency_ms_total, 170)
        self.assertEqual(a_ctx['run_breakdown']['task'][0].cost, a_calls)

        # Без фильтра: все три статуса раздельно, суммы сходятся с call-разрезом.
        all_ctx = build_dashboard(admin, {})
        all_calls = all_ctx['overview']['calls']
        self.assertEqual(all_calls, all_ctx['overview']['run_cost'])
        self.assertEqual(all_calls.calls, 3)
        self.assertEqual(all_calls.known_calls, 1)
        self.assertEqual(all_calls.unknown_calls, 1)
        self.assertEqual(all_calls.not_applicable_calls, 1)
        self.assertEqual(all_calls.cost_known, Decimal('1.0000'))
        self.assertTrue(all_calls.cost_unknown)
        for dimension, rows in all_ctx['run_breakdown'].items():
            self.assertEqual(len(rows), 1, dimension)
            self.assertEqual(rows[0].cost, all_calls, dimension)
        provider_rows = all_ctx['call_breakdown']['provider']
        self.assertEqual(
            {row.key: (row.cost.known_calls, row.cost.unknown_calls, row.cost.not_applicable_calls)
             for row in provider_rows},
            {'prov-a': (1, 1, 0), 'prov-b': (0, 0, 1)},
        )
        self.assertEqual(
            sum(row.cost.calls for row in provider_rows), all_calls.calls,
        )
        self.assertEqual(
            sum(row.cost.cost_known for row in provider_rows), all_calls.cost_known,
        )

    def test_links_and_brigades_use_the_same_filtered_calls(self):
        self._mixed_run()
        admin = self._admin()
        human = make_user(f's44-mix-human-{uuid.uuid4().hex[:8]}', self.company, 'developer')
        link = link_services.create_link(
            actor=admin, company=self.company, human_user=human,
            agent_position=self.position, project=self.project,
            human_role='проверяющий', priority=100,
        )
        brigade = brigade_services.create_brigade(
            actor=admin, company=self.company, name='Бригада M-2',
            task='Сверка стоимости', coordinator=admin, project=self.project,
            coordinator_role='координатор',
        )
        brigade_services.add_brigade_link(
            brigade, link, actor=admin, role_in_brigade='сборщик',
        )
        cases = [
            ({'provider': 'prov-a'}, '1.0000', 150, 120, 1),
            ({'model': 'model-b'}, '2.0000', 280, 300, 1),
            ({}, '3.0000', 430, 420, 2),
        ]
        for raw_filters, cost, tokens, latency, calls_count in cases:
            with self.subTest(filters=raw_filters):
                context = build_dashboard(admin, raw_filters)
                link_panel = {p.link_id: p for p in context['panels']['links']}[link.pk]
                brigade_panel = {
                    p.brigade_id: p for p in context['panels']['brigades']
                }[brigade.pk]
                for panel_cost in (link_panel.cost, brigade_panel.cost):
                    self.assertEqual(panel_cost.cost_known, Decimal(cost))
                    self.assertEqual(panel_cost.calls, calls_count)
                    self.assertEqual(panel_cost.tokens_total, tokens)
                    self.assertEqual(panel_cost.latency_ms_total, latency)
                self.assertEqual(link_panel.tasks_count, 1)
                self.assertEqual(brigade_panel.tasks_count, 1)
                self.assertEqual(brigade_panel.members[0].cost, link_panel.cost)
                self.assertEqual(
                    context['overview']['run_cost'], link_panel.cost,
                )

    def test_trace_and_traces_view_show_only_filtered_calls_and_steps(self):
        run, log_a, _log_b = self._mixed_run()
        full = build_run_traces([run])[0]
        self.assertEqual(full.cost.calls, 2)
        self.assertEqual(full.cost.cost_known, Decimal('3.0000'))
        self.assertEqual(full.cost.tokens_total, 430)
        self.assertEqual(len(full.steps), 2)

        by_provider = build_run_traces([run], {'provider': 'prov-a'})[0]
        self.assertEqual(by_provider.cost.calls, 1)
        self.assertEqual(by_provider.cost.cost_known, Decimal('1.0000'))
        self.assertEqual(by_provider.cost.tokens_total, 150)
        self.assertEqual(by_provider.cost.latency_ms_total, 120)
        self.assertEqual([s.pk for s in by_provider.steps], [
            s.pk for s in full.steps if s.provider == 'prov-a'
        ])

        by_model = build_run_traces([run], {'model': 'model-b'})[0]
        self.assertEqual(by_model.cost.calls, 1)
        self.assertEqual(by_model.cost.cost_known, Decimal('2.0000'))
        self.assertEqual(by_model.cost.tokens_total, 280)
        self.assertEqual([s.pk for s in by_model.steps], [
            s.pk for s in full.steps if s.model == 'model-b'
        ])

        admin = self._admin()
        self.client.force_login(admin)
        response = self.client.get(
            reverse('institute:observability_traces'), {'provider': 'prov-a'},
        )
        self.assertEqual(response.status_code, 200)
        traces = list(response.context['traces'])
        self.assertEqual(len(traces), 1)
        self.assertEqual(traces[0].cost.cost_known, Decimal('1.0000'))
        self.assertEqual(traces[0].cost.calls, 1)
        self.assertEqual(len(traces[0].steps), 1)
