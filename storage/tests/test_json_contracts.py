"""Контрактные тесты JSON-ответов storage/issues (шаг ТД-2).

Фронт (``static/js/``) читает поля ручных ``JsonResponse`` напрямую, поэтому
любое переименование ключа на бэкенде — молчаливая регрессия. Здесь
закреплены эндпоинты, которые реально потребляет JS: точный состав ключей
верхнего уровня, типы значений и формат ошибки (ключ/структура + код).

Тесты не зависят от порядка ключей и от конкретных данных: проверяются
только множества ключей, типы и коды ответа. Код эндпоинтов на шаге ТД-2 не
менялся; на шаге ``refactor/json-errors`` выровнен формат ошибок пилотной
группы (``{status, error, code}``, см. ``docs/JSON_CONTRACTS.md`` §5), контракты
успеха не менялись. Сводная таблица и найденные расхождения — там же.
"""

import json
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from issues.models import Issue, Notification
from storage.domain.models import (
    Company,
    Document,
    Project,
    ProjectMembership,
    Section,
    UserProfile,
)
from storage.domain.services import create_folder

User = get_user_model()

#: Ключи успешного ответа workflow-действий (зоны и внутренний статус).
#: ``outcome_override`` — пометка переопределения итога (решение владельца
#: 21.12.2026: отдельный явный случай; в API — кто/когда/C → B/обоснование).
WORKFLOW_KEYS = {
    'status',
    'document_id',
    'zone_code',
    'zone_name',
    'status_code',
    'status_display',
    'suitability_code',
    'suitability_display',
    'internal_status',
    'internal_display',
    'open_issues',
    'outcome_override',
    'message',
    'actions',
}

#: Ключи замечания в ответе ``issues:issue_create`` (``_issue_payload``).
ISSUE_PAYLOAD_KEYS = {
    'id',
    'page_number',
    'x_ratio',
    'y_ratio',
    'x1_ratio',
    'y1_ratio',
    'x2_ratio',
    'y2_ratio',
    'status',
    'status_label',
    'is_blocking',
    'category',
    'category_label',
    'description',
    'author',
    'assignee',
    'version',
    'department',
    'project_organization',
    'due_date',
    'actual_fix_date',
    'revision',
    'answer_text',
    'crop_image_url',
    'document_url',
    'status_options',
}


#: Точный набор ключей конверта ошибки пилотной группы (JSON_CONTRACTS §4.2).
ERROR_KEYS = {'status', 'error', 'code'}

#: Машинные коды ошибок пилотной группы.
ERROR_CODES = {'permission_denied', 'validation_error', 'invalid_request'}


class JsonContractTestBase(TestCase):
    """Минимальные фикстуры: компания, проект, раздел, пользователи.

    Документы создаются напрямую (без файлов): контрактные тесты проверяют
    слой сериализации, а не загрузку файлов и не файловое хранилище.
    """

    def setUp(self):
        self.company = Company.objects.create(name='Contract Company')
        self.gip = User.objects.create_user('contract_gip', password='pass')
        UserProfile.objects.update_or_create(
            user=self.gip,
            defaults={'role': 'gip', 'company': self.company},
        )
        self.admin = User.objects.create_user('contract_admin', password='pass')
        UserProfile.objects.update_or_create(
            user=self.admin,
            defaults={'role': 'admin', 'company': self.company},
        )
        self.viewer = User.objects.create_user('contract_viewer', password='pass')
        UserProfile.objects.update_or_create(
            user=self.viewer,
            defaults={'role': 'viewer', 'company': self.company},
        )

        self.project = Project.objects.create(
            company=self.company,
            code='JC-1',
            name='Contracts',
            status='active',
            created_by=self.gip,
        )
        ProjectMembership.objects.update_or_create(
            project=self.project,
            user=self.gip,
            defaults={'role_in_project': 'gip'},
        )
        self.section = Section.objects.create(
            project=self.project,
            code='AR',
            name='Architecture',
            order=1,
        )
        self.document = self._make_document()

    def _make_document(self, code='JC-DOC-1', state=Document.STATE_WIP_DRAFT):
        return Document.objects.create(
            project=self.project,
            section=self.section,
            code=code,
            name=f'Document {code}',
            doc_type='drawing',
            state=state,
            created_by=self.gip,
        )

    def _make_issue(self, status='NEW', document=None, author=None):
        return Issue.objects.create(
            document=document or self.document,
            description='Замечание для контракта',
            author=author or self.gip,
            status=status,
        )

    def assert_json(self, response, expected_keys, status=200):
        """Проверяет код, JSON-тип и ТОЧНЫЙ набор ключей верхнего уровня."""
        self.assertEqual(
            response.status_code,
            status,
            msg=getattr(response, 'content', b'')[:500],
        )
        self.assertEqual(
            response['Content-Type'].split(';')[0],
            'application/json',
        )
        data = response.json()
        self.assertEqual(set(data), set(expected_keys))
        return data

    def assert_json_error(self, response, expected_keys, status):
        """Формат ошибки: тот же строгий конверт + ожидаемый код."""
        return self.assert_json(response, expected_keys, status=status)

    def _ajax(self, method, url, data=None, **extra):
        extra.setdefault('HTTP_X_REQUESTED_WITH', 'XMLHttpRequest')
        return getattr(self.client, method)(url, data or {}, **extra)


class UploadContractTests(JsonContractTestBase):
    """POST /projects/<id>/upload-ajax/ — app.js:510-519."""

    def _url(self):
        return reverse(
            'storage:document_upload_ajax', args=[self.project.pk],
        )

    def test_success_shape_and_document_header(self):
        self.client.force_login(self.gip)
        fake_version = SimpleNamespace(
            version_number=2, document_id=self.document.pk,
        )
        with patch(
            'storage.adapters.views.uploads.upload_document',
            return_value=fake_version,
        ):
            response = self.client.post(
                self._url(),
                {
                    'section_id': self.section.pk,
                    'file': SimpleUploadedFile('plan.pdf', b'data'),
                    'name': 'План',
                },
            )

        data = self.assert_json(response, {'status', 'version'})
        self.assertEqual(response['X-Document-Id'], str(self.document.pk))
        self.assertEqual(data['status'], 'ok')
        self.assertIsInstance(data['version'], int)

    def test_error_without_file(self):
        self.client.force_login(self.gip)
        response = self._ajax('post', self._url(), {'section_id': self.section.pk})
        data = self.assert_json_error(response, {'error'}, status=400)
        self.assertIsInstance(data['error'], str)

    def test_error_for_anonymous(self):
        response = self._ajax('post', self._url())
        self.assert_json_error(response, {'error'}, status=403)


class DocumentMoveContractTests(JsonContractTestBase):
    """POST /documents/<id>/move/ — app.js:940-950, 1205-1206."""

    def test_success_shape(self):
        folder = create_folder(
            self.gip, self.project, 'Куда', section=self.section,
        )
        self.client.force_login(self.gip)
        response = self.client.post(
            reverse('storage:document_move', args=[self.document.pk]),
            {'folder_id': folder.pk},
        )
        data = self.assert_json(
            response,
            {'status', 'document_id', 'folder_id', 'section_id'},
        )
        self.assertEqual(data['status'], 'ok')
        self.assertEqual(data['document_id'], self.document.pk)
        self.assertEqual(data['folder_id'], folder.pk)
        self.assertEqual(data['section_id'], self.section.pk)

    def test_error_for_unknown_folder(self):
        self.client.force_login(self.gip)
        response = self.client.post(
            reverse('storage:document_move', args=[self.document.pk]),
            {'folder_id': '999999'},
        )
        data = self.assert_json_error(
            response, ERROR_KEYS, status=400,
        )
        self.assertEqual(data['status'], 'error')
        self.assertEqual(data['code'], 'invalid_request')
        self.assertIsInstance(data['error'], str)


class FolderMoveContractTests(JsonContractTestBase):
    """POST /folders/<id>/move/ — app.js:2428-2443."""

    def test_success_and_error_shapes(self):
        parent = create_folder(
            self.gip, self.project, 'Родитель', section=self.section,
        )
        folder = create_folder(
            self.gip, self.project, 'Ребёнок', section=self.section,
        )
        self.client.force_login(self.gip)
        url = reverse('storage:folder_move', args=[folder.pk])
        data = self.assert_json(
            self.client.post(url, {'parent_id': parent.pk}),
            {'status', 'folder_id', 'parent_id', 'section_id'},
        )
        self.assertEqual(data['status'], 'ok')
        self.assertEqual(data['parent_id'], parent.pk)

        error = self.assert_json_error(
            self.client.post(url, {'section_id': '999999'}), ERROR_KEYS,
            status=400,
        )
        self.assertEqual(error['status'], 'error')
        self.assertEqual(error['code'], 'invalid_request')


class FolderReorderContractTests(JsonContractTestBase):
    """POST /projects/<id>/folders/reorder/ — app.js:2588-2597."""

    def test_success_shape(self):
        first = create_folder(self.gip, self.project, 'A', section=self.section)
        second = create_folder(self.gip, self.project, 'B', section=self.section)
        self.client.force_login(self.gip)
        response = self.client.post(
            reverse('storage:folder_reorder', args=[self.project.pk]),
            {'ids': [second.pk, first.pk]},
        )
        data = self.assert_json(response, {'status', 'updated'})
        self.assertEqual(data['status'], 'ok')
        self.assertIsInstance(data['updated'], int)

    def test_error_for_viewer(self):
        """403 для viewer: единственная ошибка вьюхи (PermissionDenied)."""
        folder = create_folder(self.gip, self.project, 'A', section=self.section)
        self.client.force_login(self.viewer)
        response = self.client.post(
            reverse('storage:folder_reorder', args=[self.project.pk]),
            {'ids': [folder.pk]},
        )
        data = self.assert_json_error(response, ERROR_KEYS, status=403)
        self.assertEqual(data['status'], 'error')
        self.assertEqual(data['code'], 'permission_denied')
        self.assertIsInstance(data['error'], str)


class ShareLinkContractTests(JsonContractTestBase):
    """POST /documents/<id>/share/ и .../share/revoke/ — app.js:1313-1434."""

    def test_create_success_shape(self):
        self.client.force_login(self.gip)
        response = self.client.post(
            reverse('storage:document_share_link', args=[self.document.pk]),
        )
        data = self.assert_json(response, {'token', 'url', 'expires_at'})
        self.assertIsInstance(data['token'], str)
        self.assertIsInstance(data['url'], str)
        self.assertIn('share=', data['url'])
        self.assertTrue(
            data['expires_at'] is None or isinstance(data['expires_at'], str)
        )

    def test_revoke_success_shape(self):
        self.client.force_login(self.gip)
        url = reverse('storage:document_share_revoke', args=[self.document.pk])
        data = self.assert_json(self.client.post(url), {'status'})
        self.assertEqual(data['status'], 'ok')

    def test_revoke_error_shape(self):
        self.client.force_login(self.viewer)
        response = self.client.post(
            reverse('storage:document_share_revoke', args=[self.document.pk]),
        )
        self.assert_json_error(response, {'status', 'error'}, status=403)


class DocumentDeleteContractTests(JsonContractTestBase):
    """POST /documents/<id>/delete/ — app.js:1465-1471."""

    def test_success_shape(self):
        self.client.force_login(self.gip)
        response = self.client.post(
            reverse('storage:document_delete', args=[self.document.pk]),
        )
        data = self.assert_json(response, {'status', 'document_id'})
        self.assertEqual(data['status'], 'ok')
        self.assertEqual(data['document_id'], self.document.pk)

    def test_error_shape(self):
        self.client.force_login(self.viewer)
        response = self.client.post(
            reverse('storage:document_delete', args=[self.document.pk]),
        )
        data = self.assert_json_error(response, ERROR_KEYS, status=403)
        self.assertEqual(data['code'], 'permission_denied')


class WorkflowContractTests(JsonContractTestBase):
    """Workflow зон и внутренний статус — app.js:2092-2114, document_detail."""

    def test_zone_workflow_success_shape(self):
        document = self._make_document(
            code='JC-SHARED', state=Document.STATE_SHARED,
        )
        self.client.force_login(self.gip)
        response = self.client.post(
            reverse('storage:document_workflow', args=[document.pk]),
            {'action': 'return_wip'},
        )
        data = self.assert_json(response, WORKFLOW_KEYS)
        self.assertEqual(data['status'], 'ok')
        self.assertEqual(data['document_id'], document.pk)
        self.assertIsInstance(data['zone_code'], str)
        self.assertIsInstance(data['zone_name'], str)
        self.assertIsInstance(data['status_code'], str)
        self.assertIsInstance(data['status_display'], str)
        self.assertIsInstance(data['suitability_display'], str)
        self.assertIsInstance(data['internal_display'], str)
        self.assertIsInstance(data['open_issues'], int)
        self.assertIsInstance(data['actions'], list)
        for action in data['actions']:
            self.assertEqual(set(action), {'code', 'label', 'icon', 'kind', 'url'})

    def test_zone_workflow_error_shape(self):
        self.client.force_login(self.gip)
        response = self.client.post(
            reverse('storage:document_workflow', args=[self.document.pk]),
            {'action': 'no-such-action'},
        )
        data = self.assert_json_error(response, ERROR_KEYS, status=400)
        self.assertEqual(data['status'], 'error')
        self.assertEqual(data['code'], 'invalid_request')

    def test_internal_status_success_shape(self):
        self.client.force_login(self.gip)
        response = self.client.post(
            reverse(
                'storage:document_internal_status_update',
                args=[self.document.pk],
            ),
            {'action': 'send_to_review'},
        )
        self.assert_json(response, WORKFLOW_KEYS)

    def test_internal_status_error_shape(self):
        self.client.force_login(self.gip)
        response = self.client.post(
            reverse(
                'storage:document_internal_status_update',
                args=[self.document.pk],
            ),
            {'action': 'no-such-action'},
        )
        data = self.assert_json_error(response, ERROR_KEYS, status=400)
        self.assertEqual(data['status'], 'error')
        self.assertEqual(data['code'], 'invalid_request')


class PaletteContractTests(JsonContractTestBase):
    """GET /palette/ — palette.js:89-113."""

    def test_search_success_shape(self):
        self._make_issue()
        self.client.force_login(self.gip)
        response = self.client.get(
            reverse('storage:palette_search'), {'q': 'JC'},
        )
        data = self.assert_json(
            response, {'projects', 'documents', 'issues'},
        )
        self.assertIsInstance(data['projects'], list)
        self.assertIsInstance(data['documents'], list)
        self.assertIsInstance(data['issues'], list)
        for item in data['projects']:
            self.assertEqual(set(item), {'title', 'url'})
        for item in data['documents'] + data['issues']:
            self.assertEqual(set(item), {'title', 'meta', 'url'})

    def test_short_query_returns_same_envelope(self):
        self.client.force_login(self.gip)
        response = self.client.get(reverse('storage:palette_search'), {'q': 'J'})
        data = self.assert_json(
            response, {'projects', 'documents', 'issues'},
        )
        self.assertEqual(data, {'projects': [], 'documents': [], 'issues': []})


class FeedbackContractTests(JsonContractTestBase):
    """Формы обратной связи — feedback.js:139-185, 243-272."""

    def test_submit_success_shape(self):
        self.client.force_login(self.gip)
        response = self._ajax(
            'post',
            reverse('storage:feedback_submit'),
            {'message': 'Не работает кнопка', 'category': 'BUG'},
        )
        data = self.assert_json(response, {'ok', 'id'})
        self.assertIs(data['ok'], True)
        self.assertIsInstance(data['id'], int)

    def test_submit_error_shape(self):
        self.client.force_login(self.gip)
        response = self._ajax(
            'post', reverse('storage:feedback_submit'), {'message': '   '},
        )
        data = self.assert_json_error(
            response, {'ok', 'errors'}, status=400,
        )
        self.assertIs(data['ok'], False)
        self.assertIsInstance(data['errors'], dict)
        self.assertIn('message', data['errors'])

    def test_status_update_success_shape(self):
        self.client.force_login(self.gip)
        self._ajax(
            'post',
            reverse('storage:feedback_submit'),
            {'message': 'Заявка для статуса'},
        )
        from storage.domain.models import Feedback

        feedback = Feedback.objects.get()
        self.client.force_login(self.admin)
        response = self._ajax(
            'post',
            reverse('storage:feedback_status_update', args=[feedback.pk]),
            {'status': 'RESOLVED'},
        )
        data = self.assert_json(
            response,
            {'ok', 'id', 'status', 'status_display', 'status_class'},
        )
        self.assertIs(data['ok'], True)
        self.assertEqual(data['status'], 'RESOLVED')
        self.assertIsInstance(data['status_display'], str)
        self.assertIsInstance(data['status_class'], str)

    def test_status_update_error_shape(self):
        self.client.force_login(self.gip)
        self._ajax(
            'post',
            reverse('storage:feedback_submit'),
            {'message': 'Заявка для ошибки'},
        )
        from storage.domain.models import Feedback

        feedback = Feedback.objects.get()
        self.client.force_login(self.admin)
        response = self._ajax(
            'post',
            reverse('storage:feedback_status_update', args=[feedback.pk]),
            {'status': 'NO-SUCH'},
        )
        data = self.assert_json_error(
            response, {'ok', 'errors'}, status=400,
        )
        self.assertIs(data['ok'], False)


class IssueCreateContractTests(JsonContractTestBase):
    """POST /documents/<id>/issues/create/ (AJAX) — pdf_viewer.js:2681-2718."""

    def _url(self):
        return reverse('issues:issue_create', args=[self.document.pk])

    def test_success_shape(self):
        self.client.force_login(self.gip)
        response = self._ajax(
            'post', self._url(), {'description': 'Новое замечание'},
        )
        data = self.assert_json(response, {'status', 'issue'}, status=201)
        self.assertEqual(data['status'], 'ok')
        self.assertEqual(set(data['issue']), ISSUE_PAYLOAD_KEYS)
        self.assertIsInstance(data['issue']['id'], int)
        self.assertIsInstance(data['issue']['status_options'], list)

    def test_error_shape(self):
        self.client.force_login(self.gip)
        response = self._ajax('post', self._url(), {'description': ''})
        data = self.assert_json_error(
            response, {'status', 'error'}, status=400,
        )
        self.assertEqual(data['status'], 'error')


class IssueStatusContractTests(JsonContractTestBase):
    """POST /issues/<id>/status/ (JSON) — sync.js:216-231."""

    def test_success_shape(self):
        issue = self._make_issue()
        self.client.force_login(self.gip)
        response = self.client.post(
            reverse('issues:issue_status', args=[issue.pk]),
            data=json.dumps({'status': 'IN_PROGRESS'}),
            content_type='application/json',
        )
        data = self.assert_json(response, {'status'})
        self.assertEqual(data['status'], 'ok')

    def test_error_shape(self):
        issue = self._make_issue()
        self.client.force_login(self.gip)
        response = self.client.post(
            reverse('issues:issue_status', args=[issue.pk]),
            data=json.dumps({'status': 'NO-SUCH'}),
            content_type='application/json',
        )
        data = self.assert_json_error(response, {'error'}, status=400)
        self.assertIsInstance(data['error'], str)


class IssueAnswerContractTests(JsonContractTestBase):
    """POST /issues/<id>/answer/ (AJAX) — pdf_viewer.js:2327-2343."""

    def test_success_shape(self):
        issue = self._make_issue(author=self.gip)
        self.client.force_login(self.gip)
        response = self._ajax(
            'post',
            reverse('issues:issue_answer', args=[issue.pk]),
            {'answer_text': 'Принято'},
        )
        data = self.assert_json(response, {'status', 'answer_text'})
        self.assertEqual(data['status'], 'ok')
        self.assertEqual(data['answer_text'], 'Принято')

    def test_error_shape(self):
        issue = self._make_issue(author=self.gip)
        self.client.force_login(self.viewer)
        response = self._ajax(
            'post',
            reverse('issues:issue_answer', args=[issue.pk]),
            {'answer_text': 'Чужой ответ'},
        )
        self.assert_json_error(response, {'error'}, status=403)


class IssueDeleteContractTests(JsonContractTestBase):
    """POST /issues/<id>/delete/ (AJAX) — pdf_viewer.js:1291-1303."""

    def test_success_shape(self):
        issue = self._make_issue(author=self.gip)
        self.client.force_login(self.gip)
        response = self._ajax(
            'post', reverse('issues:issue_delete', args=[issue.pk]),
        )
        data = self.assert_json(response, {'status'})
        self.assertEqual(data['status'], 'ok')

    def test_error_shape(self):
        issue = self._make_issue(author=self.admin)
        self.client.force_login(self.gip)
        response = self._ajax(
            'post', reverse('issues:issue_delete', args=[issue.pk]),
        )
        self.assert_json_error(response, {'error'}, status=403)


class NotificationContractTests(JsonContractTestBase):
    """POST /notifications/<id>/read/ — notifications.js:67-83."""

    def test_success_shape(self):
        notification = Notification.objects.create(
            recipient=self.gip,
            actor=self.admin,
            verb='assigned',
            url='/',
        )
        self.client.force_login(self.gip)
        response = self.client.post(
            reverse(
                'issues:notification_mark_read', args=[notification.pk],
            ),
        )
        data = self.assert_json(response, {'status', 'unread_count'})
        self.assertEqual(data['status'], 'ok')
        self.assertEqual(data['unread_count'], 0)


class ErrorEnvelopePilotTests(JsonContractTestBase):
    """Единый конверт ошибки пилотной группы (шаг ``refactor/json-errors``).

    До шага шесть эндпоинтов отдавали ``{status, error}``; теперь конверт
    одинаковый: ``{status, error, code}``. Тест дёргает все шесть в
    ошибочном сценарии и проверяет один и тот же точный набор ключей,
    ``status == 'error'``, код из фиксированного множества и непустой
    текст ошибки. HTTP-коды не менялись (403/400).
    """

    def _assert_envelope(self, response, status):
        data = self.assert_json_error(response, ERROR_KEYS, status=status)
        self.assertEqual(data['status'], 'error')
        self.assertIn(data['code'], ERROR_CODES)
        self.assertIsInstance(data['error'], str)
        self.assertTrue(data['error'].strip())
        return data

    def test_group_shares_same_error_envelope(self):
        folder = create_folder(
            self.gip, self.project, 'Папка пилота', section=self.section,
        )
        self.client.force_login(self.gip)
        self._assert_envelope(
            self.client.post(
                reverse('storage:document_move', args=[self.document.pk]),
                {'folder_id': '999999'},
            ),
            400,
        )
        self._assert_envelope(
            self.client.post(
                reverse('storage:document_workflow', args=[self.document.pk]),
                {'action': 'no-such-action'},
            ),
            400,
        )
        self._assert_envelope(
            self.client.post(
                reverse(
                    'storage:document_internal_status_update',
                    args=[self.document.pk],
                ),
                {'action': 'no-such-action'},
            ),
            400,
        )
        self._assert_envelope(
            self.client.post(
                reverse('storage:folder_move', args=[folder.pk]),
                {'section_id': '999999'},
            ),
            400,
        )
        self.client.force_login(self.viewer)
        self._assert_envelope(
            self.client.post(
                reverse('storage:document_delete', args=[self.document.pk]),
            ),
            403,
        )
        self._assert_envelope(
            self.client.post(
                reverse('storage:folder_reorder', args=[self.project.pk]),
                {'ids': [folder.pk]},
            ),
            403,
        )
