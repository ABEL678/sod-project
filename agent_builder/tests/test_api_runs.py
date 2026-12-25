"""API-тесты запусков: создание, список, детали, cancel, resume (волна 6, шаг 6.3)."""

from __future__ import annotations

from unittest.mock import patch

from agent_builder.models import AgentRun
from agent_builder.services import execute_run
from agent_builder.tests.api_helpers import APITestBase
from agent_builder.tests.graph_helpers import edge, linear_graph, make_graph, node
from agent_builder.tests.runtime_helpers import graph_human
from agent_builder.tests.service_helpers import fake_llm, registry_with


def invalid_graph():
    return make_graph(
        [node('llm_1', 'llm', model='m', prompt='p'), node('end_1', 'end')],
        [edge('e1', 'llm_1', 'end_1')],
    )


class RunCreateAPITests(APITestBase):
    def test_create_run_by_version(self):
        graph = self.make_graph(name='G')
        version = graph.versions.get()
        resp = self.post_api('api-runs', {
            'graph_version': version.pk, 'input': {'query': 'x'},
            'company_id': self.other_company.pk,
        })
        self.assertEqual(resp.status_code, 201, resp.content[:400])
        data = resp.json()['run']
        run = AgentRun.objects.get(pk=data['id'])
        self.assertEqual(run.status, 'queued')
        self.assertEqual(run.company_id, self.company.pk)
        self.assertEqual(run.graph_version_id, version.pk)
        self.assertEqual(run.created_by, self.admin)
        self.assertEqual(run.input, {'query': 'x'})
        self.assertEqual(data['graph_id'], graph.pk)
        self.assertEqual(data['graph_version'], 1)
        # on_commit-постановка задачи не исполняется синхронно в запросе
        self.assertEqual(self.delay.call_count, 0)

    def test_create_run_by_graph_and_version(self):
        graph = self.make_graph()
        resp = self.post_api('api-runs', {
            'graph': graph.pk, 'version': 1, 'input': {},
        })
        self.assertEqual(resp.status_code, 201, resp.content[:400])
        self.assertEqual(AgentRun.objects.count(), 1)

    def test_create_run_missing_version_ref_400(self):
        resp = self.post_api('api-runs', {'input': {}})
        data = self.assert_error(resp, 400, 'invalid_request')
        self.assertEqual(data['issues'][0]['path'], 'graph_version')
        self.assertEqual(AgentRun.objects.count(), 0)

    def test_create_run_invalid_graph_422_no_run(self):
        bad = self.make_graph(name='Bad', graph_json=invalid_graph())
        version = bad.versions.get()
        resp = self.post_api('api-runs', {'graph_version': version.pk, 'input': {}})
        data = self.assert_error(resp, 422, 'invalid_graph')
        self.assertTrue(data['issues'])
        self.assertIn('missing_start', [item['code'] for item in data['issues']])
        self.assertEqual(AgentRun.objects.count(), 0)

    def test_create_run_read_role_403_no_run(self):
        self.client.force_login(self.reader)
        graph = self.make_graph()
        version = graph.versions.get()
        resp = self.post_api('api-runs', {'graph_version': version.pk, 'input': {}})
        self.assert_error(resp, 403, 'permission_denied')
        self.assertEqual(AgentRun.objects.count(), 0)

    def test_create_run_input_not_object_400(self):
        graph = self.make_graph()
        version = graph.versions.get()
        resp = self.post_api('api-runs', {
            'graph_version': version.pk, 'input': [1, 2],
        })
        self.assert_error(resp, 400, 'invalid_request')
        self.assertEqual(AgentRun.objects.count(), 0)


class RunListDetailTests(APITestBase):
    def setUp(self):
        super().setUp()
        self.g1 = self.make_graph(name='G1')
        self.g2 = self.make_graph(name='G2')
        self.r_queued = self.make_run(self.g1, status='queued')
        self.r_failed = self.make_run(self.g1, status='failed')
        self.r_other = self.make_run(self.g2, status='failed')
        self.foreign = self.make_run(self.make_graph(
            company=self.other_company, name='Чужой', user=self.other_admin,
        ))

    def test_list_all_own(self):
        data = self.get_api('api-runs').json()
        self.assertEqual(data['count'], 3)
        self.assertEqual(
            {row['id'] for row in data['runs']},
            {self.r_queued.pk, self.r_failed.pk, self.r_other.pk},
        )

    def test_filter_status(self):
        data = self.get_api('api-runs', status='failed').json()
        self.assertEqual(
            {row['id'] for row in data['runs']},
            {self.r_failed.pk, self.r_other.pk},
        )

    def test_filter_graph(self):
        data = self.get_api('api-runs', graph=self.g1.pk).json()
        self.assertEqual(
            {row['id'] for row in data['runs']},
            {self.r_queued.pk, self.r_failed.pk},
        )

    def test_filter_graph_and_status(self):
        data = self.get_api('api-runs', graph=self.g1.pk, status='failed').json()
        self.assertEqual([row['id'] for row in data['runs']], [self.r_failed.pk])

    def test_invalid_status_filter_400(self):
        resp = self.get_api('api-runs', status='bogus')
        self.assert_error(resp, 400, 'invalid_filter')

    def test_graph_filter_foreign_404(self):
        resp = self.get_api(
            'api-runs', graph=self.foreign.graph_version.graph_id,
        )
        self.assert_error(resp, 404, 'graph_not_found')

    def test_foreign_run_not_in_list(self):
        data = self.get_api('api-runs').json()
        self.assertNotIn(self.foreign.pk, {row['id'] for row in data['runs']})

    def test_detail(self):
        resp = self.get_api('api-run-detail', self.r_failed.pk)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()['run']
        self.assertEqual(data['status'], 'failed')
        self.assertEqual(data['graph_version'], 1)

    def test_detail_foreign_404(self):
        resp = self.get_api('api-run-detail', self.foreign.pk)
        self.assert_error(resp, 404, 'run_not_found')


class RunCancelAPITests(APITestBase):
    def setUp(self):
        super().setUp()
        self.graph = self.make_graph()

    def test_cancel_queued(self):
        run = self.make_run(self.graph)
        resp = self.post_api('api-run-cancel', None, run.pk)
        self.assertEqual(resp.status_code, 200, resp.content[:400])
        run.refresh_from_db()
        self.assertEqual(run.status, 'cancelled')
        self.assertTrue(run.cancel_requested)
        self.assertIsNotNone(run.finished_at)
        self.assertEqual(resp.json()['run']['status'], 'cancelled')

    def test_cancel_terminal_409_unchanged(self):
        run = self.make_run(self.graph, status='succeeded')
        before = (run.status, run.finished_at, run.cancel_requested)
        resp = self.post_api('api-run-cancel', None, run.pk)
        self.assert_error(resp, 409, 'run_terminal')
        run.refresh_from_db()
        self.assertEqual(
            (run.status, run.finished_at, run.cancel_requested), before,
        )

    def test_cancel_read_only_403_unchanged(self):
        run = self.make_run(self.graph)
        self.client.force_login(self.reader)
        resp = self.post_api('api-run-cancel', None, run.pk)
        self.assert_error(resp, 403, 'permission_denied')
        run.refresh_from_db()
        self.assertEqual(run.status, 'queued')

    def test_cancel_foreign_404(self):
        foreign = self.make_run(self.make_graph(
            company=self.other_company, user=self.other_admin,
        ))
        resp = self.post_api('api-run-cancel', None, foreign.pk)
        self.assert_error(resp, 404, 'run_not_found')
        foreign.refresh_from_db()
        self.assertEqual(foreign.status, 'queued')

    def test_cancel_missing_404(self):
        resp = self.post_api('api-run-cancel', None, 999999)
        self.assert_error(resp, 404, 'run_not_found')


class RunResumeAPITests(APITestBase):
    def _paused(self):
        graph = self.make_graph(graph_json=graph_human())
        run = self.make_run(graph, input={'query': 'x'})
        fake, _calls = fake_llm(['Черновик'])
        with patch('agent_builder.adapters.llm.call_llm', fake), patch(
            'agent_builder.services.execution.build_default_tools',
            return_value=registry_with(),
        ):
            return execute_run(run.pk)

    def test_resume_not_paused_409(self):
        run = self.make_run(self.make_graph())
        resp = self.post_api('api-run-resume', {'decision': 'approve'}, run.pk)
        self.assert_error(resp, 409, 'run_not_paused')
        run.refresh_from_db()
        self.assertEqual(run.status, 'queued')

    def test_resume_approve_200_running(self):
        run = self._paused()
        self.assertEqual(run.status, 'paused_human')
        resp = self.post_api('api-run-resume', {
            'decision': 'approve', 'comment': 'ок',
        }, run.pk)
        self.assertEqual(resp.status_code, 200, resp.content[:400])
        run.refresh_from_db()
        self.assertEqual(run.status, 'running')
        self.assertEqual(resp.json()['run']['status'], 'running')

    def test_resume_reject_200_failed(self):
        run = self._paused()
        resp = self.post_api('api-run-resume', {'decision': 'reject'}, run.pk)
        self.assertEqual(resp.status_code, 200, resp.content[:400])
        run.refresh_from_db()
        self.assertEqual(run.status, 'failed')
        self.assertEqual(run.error_code, 'human_rejected')

    def test_resume_invalid_decision_400(self):
        run = self._paused()
        resp = self.post_api('api-run-resume', {'decision': 'maybe'}, run.pk)
        data = self.assert_error(resp, 400, 'invalid_request')
        self.assertEqual(data['issues'][0]['path'], 'decision')
        run.refresh_from_db()
        self.assertEqual(run.status, 'paused_human')

    def test_resume_edit_without_data_422_unchanged(self):
        run = self._paused()
        resp = self.post_api('api-run-resume', {'decision': 'edit'}, run.pk)
        self.assert_error(resp, 422, 'invalid_human_decision')
        run.refresh_from_db()
        self.assertEqual(run.status, 'paused_human')
        self.assertEqual(self.delay.call_count, 0)

    def test_resume_read_only_403_unchanged(self):
        run = self._paused()
        self.client.force_login(self.reader)
        resp = self.post_api('api-run-resume', {'decision': 'approve'}, run.pk)
        self.assert_error(resp, 403, 'permission_denied')
        run.refresh_from_db()
        self.assertEqual(run.status, 'paused_human')

    def test_resume_foreign_404(self):
        foreign_graph = self.make_graph(
            company=self.other_company, user=self.other_admin,
            graph_json=graph_human(),
        )
        foreign = self.make_run(
            foreign_graph, input={'query': 'x'}, created_by=self.other_admin,
        )
        resp = self.post_api('api-run-resume', {'decision': 'approve'}, foreign.pk)
        self.assert_error(resp, 404, 'run_not_found')
        foreign.refresh_from_db()
        self.assertEqual(foreign.status, 'queued')
