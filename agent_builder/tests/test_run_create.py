"""Тесты сервиса создания запуска (шаг 5.1): валидация графа и on_commit."""

from unittest.mock import patch

from django.contrib.auth.models import User
from django.db import transaction

from agent_builder.models import AgentRun
from agent_builder.services import (
    InvalidGraphError,
    RunNotFoundError,
    RunServiceError,
    create_run,
)
from agent_builder.tests.runtime_helpers import graph_workflow_llm
from agent_builder.tests.service_helpers import ServiceTestBase
from storage.domain.models import Project, UserProfile


class CreateRunTests(ServiceTestBase):
    def setUp(self):
        super().setUp()
        self.version = self.make_version(graph_workflow_llm())

    def test_create_run_queued_and_schedules_once_after_commit(self):
        with patch('agent_builder.tasks.execute_run.delay') as delay:
            with self.captureOnCommitCallbacks(execute=True) as callbacks:
                run = create_run(self.version, {'query': 'вопрос'}, user=self.user)
            delay.assert_called_once_with(run.pk)
        self.assertEqual(len(callbacks), 1)
        run.refresh_from_db()
        self.assertEqual(run.status, AgentRun.Status.QUEUED)
        self.assertEqual(run.graph_version_id, self.version.pk)
        self.assertEqual(run.company_id, self.company.pk)
        self.assertEqual(run.created_by_id, self.user.pk)
        self.assertEqual(run.project_id, None)
        self.assertEqual(run.input, {'query': 'вопрос'})
        self.assertEqual(run.state, {})
        self.assertFalse(run.cancel_requested)
        self.assertIsNone(run.started_at)
        self.assertIsNone(run.finished_at)

    def test_task_not_scheduled_when_transaction_rolled_back(self):
        with patch('agent_builder.tasks.execute_run.delay') as delay:
            with self.captureOnCommitCallbacks(execute=True) as callbacks:
                with self.assertRaises(RuntimeError):
                    with transaction.atomic():
                        create_run(self.version, {'query': 'x'}, user=self.user)
                        raise RuntimeError('откат')
            delay.assert_not_called()
        self.assertEqual(callbacks, [])
        self.assertFalse(AgentRun.objects.exists())

    def test_invalid_graph_refused_without_run(self):
        graph = graph_workflow_llm()
        graph['nodes'][1]['data']['model'] = ''
        version = self.make_version(graph)
        with patch('agent_builder.tasks.execute_run.delay') as delay:
            with self.captureOnCommitCallbacks(execute=True):
                with self.assertRaises(InvalidGraphError) as caught:
                    create_run(version, {'query': 'x'}, user=self.user)
            delay.assert_not_called()
        error = caught.exception
        self.assertEqual(error.code, 'invalid_graph')
        self.assertEqual(error.http_status, 422)
        self.assertTrue(error.issues)
        self.assertIn(
            'missing_required_field',
            [item['code'] for item in error.issues],
        )
        self.assertFalse(AgentRun.objects.exists())

    def test_company_from_graph_and_project_from_graph(self):
        project = Project.objects.create(
            company=self.company, code='P-1', name='Проект',
            status='active', created_by=self.user,
        )
        version = self.make_version(graph_workflow_llm(), project=project)
        with patch('agent_builder.tasks.execute_run.delay'):
            with self.captureOnCommitCallbacks(execute=True):
                run = create_run(version, {}, user=self.user)
        self.assertEqual(run.company_id, self.company.pk)
        self.assertEqual(run.project_id, project.pk)

    def test_company_from_user_profile(self):
        UserProfile.objects.update_or_create(
            user=self.user, defaults={'company': self.company, 'role': 'admin'},
        )
        with patch('agent_builder.tasks.execute_run.delay'):
            with self.captureOnCommitCallbacks(execute=True):
                run = create_run(self.version, {}, user=self.user)
        self.assertEqual(run.company_id, self.company.pk)

    def test_foreign_company_refused(self):
        with patch('agent_builder.tasks.execute_run.delay') as delay:
            with self.assertRaises(RunServiceError) as caught:
                create_run(
                    self.version, {}, company=self.other_company, user=self.user,
                )
            delay.assert_not_called()
        self.assertEqual(caught.exception.code, 'graph_forbidden')
        self.assertEqual(caught.exception.http_status, 403)
        self.assertFalse(AgentRun.objects.exists())

    def test_foreign_project_refused(self):
        foreign_project = Project.objects.create(
            company=self.other_company, code='P-2', name='Чужой проект',
            status='active', created_by=self.user,
        )
        with patch('agent_builder.tasks.execute_run.delay') as delay:
            with self.assertRaises(RunServiceError) as caught:
                create_run(
                    self.version, {}, user=self.user, project=foreign_project,
                )
            delay.assert_not_called()
        self.assertEqual(caught.exception.code, 'project_forbidden')
        self.assertFalse(AgentRun.objects.exists())

    def test_missing_graph_version_not_found(self):
        with self.assertRaises(RunNotFoundError) as caught:
            create_run(10_000_000, {}, user=self.user)
        self.assertEqual(caught.exception.code, 'graph_version_not_found')
        self.assertEqual(caught.exception.http_status, 404)

    def test_created_by_defaults_to_user(self):
        other = User.objects.create_user(username='author', password='x')
        with patch('agent_builder.tasks.execute_run.delay'):
            with self.captureOnCommitCallbacks(execute=True):
                run = create_run(self.version, {'query': 'x'}, user=self.user)
        self.assertEqual(run.created_by_id, self.user.pk)
        with patch('agent_builder.tasks.execute_run.delay'):
            with self.captureOnCommitCallbacks(execute=True):
                run2 = create_run(
                    self.version, {'query': 'y'}, user=self.user, created_by=other,
                )
        self.assertEqual(run2.created_by_id, other.pk)
