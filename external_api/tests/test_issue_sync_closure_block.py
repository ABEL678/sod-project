"""Внешний канал не закрывает и не аннулирует замечание.

Решение владельца (дословно): «Внешний канал (интеграционный шлюз) может сам
прислать замечанию статус "закрыто" или "аннулировано". закрытие через него
запрещаем.»

Проверяется по каждому пункту:

* элемент со статусом ``CLOSED``/``CANCELLED`` уходит в ``rejected[]`` ответа
  ``200`` с причиной ``closing_forbidden_by_external_channel``, замечание не
  меняется и не создаётся;
* остальные статусы принимаются как раньше, отказ одного элемента не мешает
  остальным (``status="partial"``);
* сервис ``sync_issues`` без сборщика отказов падает ``ValueError`` — правило
  нельзя обойти вызовом в обход вьюхи;
* внутри системы человек по-прежнему закрывает и аннулирует замечание
  (``update_issue_status`` + строка журнала ``IssueClosureLog``).
"""

import json

from django.contrib.auth import get_user_model
from django.test import TestCase

from external_api.models import ApiToken
from issues.models import Issue, IssueClosureLog
from storage.domain.models import (
    Company,
    Document,
    Project,
    Section,
    UserProfile,
)
from storage.domain.services import (
    create_api_token,
    sync_issues,
    update_issue_status,
)

User = get_user_model()


class IssueSyncClosureBlockTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Компания канала')
        self.admin = User.objects.create_user('api-closure', password='pass')
        UserProfile.objects.update_or_create(
            user=self.admin, defaults={'role': 'admin', 'company': self.company},
        )
        self.project = Project.objects.create(
            company=self.company,
            code='PROJECT-CLOSURE',
            name='Проект канала',
            status='active',
            created_by=self.admin,
        )
        self.section = Section.objects.create(
            project=self.project, code='AR', name='АР', order=1,
        )
        self.document = Document.objects.create(
            project=self.project,
            section=self.section,
            code='DOC-CLOSURE-01',
            name='Документ канала',
            doc_type='drawing',
            status='draft',
            created_by=self.admin,
        )
        self.token, self.raw = create_api_token(
            self.admin,
            self.company,
            'issues sync',
            [ApiToken.Scope.ISSUES_SYNC, ApiToken.Scope.ISSUES_READ],
        )
        self.url = f'/api/v1/projects/{self.project.code}/issues/sync/'

    def _post(self, payload):
        return self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type='application/json',
            HTTP_AUTHORIZATION=f'Bearer {self.raw}',
        )

    def _validated(self, payload):
        from external_api.serializers import IssueSyncSerializer

        serializer = IssueSyncSerializer(data=payload, many=True)
        serializer.is_valid(raise_exception=True)
        return serializer.validated_data

    def _issue(self, external_id='VITRO-CLOSE', description='Замечание канала'):
        return Issue.objects.create(
            document=self.document,
            author=self.admin,
            description=description,
            status='NEW',
            external_id=external_id,
        )

    def test_channel_cannot_close_issue(self):
        issue = self._issue()

        response = self._post([{
            'external_id': issue.external_id,
            'document_code': self.document.code,
            'issue_text': issue.description,
            'status': 'CLOSED',
        }])

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body['status'], 'partial')
        self.assertEqual(body['synced'], 0)
        self.assertEqual(len(body['rejected']), 1)
        self.assertEqual(
            body['rejected'][0]['reason'], 'closing_forbidden_by_external_channel',
        )
        self.assertEqual(body['rejected'][0]['external_id'], issue.external_id)
        self.assertTrue(body['rejected'][0]['detail'])
        issue.refresh_from_db()
        self.assertEqual(issue.status, 'NEW')
        self.assertIsNone(issue.closed_at)
        self.assertIsNone(issue.closed_by)
        self.assertFalse(
            IssueClosureLog.objects.filter(issue=issue).exists(),
        )

    def test_channel_cannot_cancel_issue(self):
        issue = self._issue(external_id='VITRO-CANCEL')

        response = self._post([{
            'external_id': issue.external_id,
            'document_code': self.document.code,
            'issue_text': issue.description,
            'status': 'CANCELLED',
        }])

        body = response.json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(body['rejected'][0]['reason'],
                         'closing_forbidden_by_external_channel')
        issue.refresh_from_db()
        self.assertEqual(issue.status, 'NEW')
        self.assertFalse(IssueClosureLog.objects.filter(issue=issue).exists())

    def test_closed_status_does_not_create_new_issue(self):
        response = self._post([{
            'external_id': 'VITRO-NEW-CLOSED',
            'document_code': self.document.code,
            'issue_text': 'Замечание, которое канал пытается закрыть сразу',
            'status': 'CLOSED',
        }])

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['synced'], 0)
        self.assertFalse(Issue.objects.filter(
            external_id='VITRO-NEW-CLOSED',
        ).exists())

    def test_other_statuses_pass_while_closing_is_rejected(self):
        patched = self._issue(external_id='VITRO-OPEN')
        blocked = self._issue(
            external_id='VITRO-BLOCKED', description='Второе замечание',
        )

        response = self._post([
            {
                'external_id': patched.external_id,
                'document_code': self.document.code,
                'issue_text': patched.description,
                'status': 'IN_PROGRESS',
            },
            {
                'external_id': blocked.external_id,
                'document_code': self.document.code,
                'issue_text': blocked.description,
                'status': 'CLOSED',
            },
        ])

        body = response.json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(body['status'], 'partial')
        self.assertEqual(body['synced'], 1)
        self.assertEqual(body['rejected'][0]['index'], 1)
        patched.refresh_from_db()
        blocked.refresh_from_db()
        self.assertEqual(patched.status, 'IN_PROGRESS')
        self.assertEqual(blocked.status, 'NEW')
        self.assertFalse(IssueClosureLog.objects.filter(issue=blocked).exists())

    def test_service_refuses_closing_without_rejection_collector(self):
        issue = self._issue(external_id='VITRO-SERVICE')

        with self.assertRaises(ValueError):
            sync_issues(
                self.admin,
                self.project,
                self._validated([{
                    'external_id': issue.external_id,
                    'document_code': self.document.code,
                    'issue_text': issue.description,
                    'status': 'CLOSED',
                }]),
            )

        issue.refresh_from_db()
        self.assertEqual(issue.status, 'NEW')

    def test_human_can_still_close_issue_inside_system(self):
        issue = self._issue(external_id='VITRO-HUMAN')

        update_issue_status(self.admin, issue, 'CLOSED')

        issue.refresh_from_db()
        self.assertEqual(issue.status, 'CLOSED')
        log = IssueClosureLog.objects.get(issue=issue)
        self.assertEqual(log.status, 'CLOSED')
        self.assertEqual(log.closed_by, self.admin)
