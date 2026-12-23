"""S-17: HTMX-панель находок и человеческие решения — HTTP-сценарии.

Флаг AI_CHECKS_ENABLED=True (рабочий режим); гейт при False — test_s20_flag.
Проверяются: списки/фильтры/пагинация/пустые состояния, карточка находки
(цитата/реквизиты/страница/раздел/OCR/хэш/PDF-ссылка), форма и журнал
решений (HTMX-частичный ответ и обычный POST/redirect), CSRF, RBAC/Company,
и главное — решение не меняет Issue/Document и не закрывает замечание.
"""

from __future__ import annotations

import html

from django.test import Client, override_settings
from django.urls import reverse

from institute.domain.decision_models import FindingHumanDecision
from institute.domain.services import save_finding
from institute.tests import builders, ui_fixtures
from institute.tests.ui_fixtures import InstituteDataTestCase
from institute.views import PAGE_SIZE
from issues.models import Issue, IssueClosureLog
from storage.domain.models import Document


@override_settings(AI_CHECKS_ENABLED=True)
class ReviewPanelUiTests(InstituteDataTestCase):
    def _urls(self, task=None, finding=None):
        task = task or self.task
        finding = finding or self.finding
        return {
            'reviews': reverse('institute:review_list'),
            'review': reverse('institute:review_detail', args=[task.pk]),
            'findings': reverse('institute:finding_list'),
            'finding': reverse('institute:finding_detail', args=[finding.pk]),
            'decision': reverse('institute:finding_decision', args=[finding.pk]),
        }

    def test_anonymous_redirected_to_login(self):
        urls = self._urls()
        for name in ('reviews', 'review', 'findings', 'finding'):
            with self.subTest(route=name):
                resp = self.client.get(urls[name])
                self.assertEqual(resp.status_code, 302)
                self.assertIn('/login/', resp['Location'])
        resp = self.client.post(urls['decision'], {'decision': 'accepted'})
        self.assertEqual(resp.status_code, 302)
        self.assertIn('/login/', resp['Location'])
        self.assertFalse(FindingHumanDecision.objects.exists())

    def test_user_without_profile_or_company_gets_403(self):
        no_profile = ui_fixtures.make_user('s17-ui-no-profile', None, None)
        self.client.force_login(no_profile)
        urls = self._urls()
        self.assertEqual(self.client.get(urls['reviews']).status_code, 403)
        self.assertEqual(self.client.get(urls['findings']).status_code, 403)
        self.assertEqual(self.client.get(urls['review']).status_code, 403)
        self.assertEqual(
            self.client.post(urls['decision'], {'decision': 'accepted'}).status_code,
            403,
        )
        self.assertFalse(FindingHumanDecision.objects.exists())

    def test_checker_sees_only_own_company_data(self):
        checker = self.user('checker')
        foreign_doc, foreign_ver, foreign_author = (
            ui_fixtures.db_helpers.make_document_fixture()
        )
        foreign_issue = ui_fixtures.db_helpers.make_issue(
            foreign_doc, foreign_ver, foreign_author,
        )
        foreign_task = ui_fixtures.make_raw_task(
            foreign_doc, foreign_ver, position=self.position,
            skill=self.skill, issue=foreign_issue,
        )
        foreign_finding = save_finding(
            task=foreign_task, draft=builders.make_draft(),
        )
        self.client.force_login(checker)

        urls = self._urls()
        resp = self.client.get(urls['reviews'])
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn(f'data-task-id="{self.task.pk}"', body)
        self.assertNotIn(f'data-task-id="{foreign_task.pk}"', body)
        self.assertNotIn(foreign_doc.code, body)
        self.assertIn('Панель находок', body)

        resp = self.client.get(urls['findings'])
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn(f'data-finding-id="{self.finding.pk}"', body)
        self.assertNotIn(f'data-finding-id="{foreign_finding.pk}"', body)

        # Чужие ID — 404 без раскрытия существования.
        self.assertEqual(
            self.client.get(
                reverse('institute:review_detail', args=[foreign_task.pk]),
            ).status_code, 404,
        )
        self.assertEqual(
            self.client.get(
                reverse('institute:finding_detail', args=[foreign_finding.pk]),
            ).status_code, 404,
        )

    def test_unknown_ids_give_404(self):
        checker = self.user('checker')
        self.client.force_login(checker)
        self.assertEqual(
            self.client.get(reverse('institute:review_detail', args=[999999])).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(reverse('institute:finding_detail', args=[999999])).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                reverse('institute:finding_decision', args=[999999]),
                {'decision': 'accepted'},
            ).status_code,
            404,
        )

    def test_empty_states(self):
        lonely_company = ui_fixtures.Company.objects.create(
            name='Пустая тестовая компания (фикстура)',
        )
        user = self.user('checker', company=lonely_company)
        self.client.force_login(user)
        urls = self._urls()
        resp = self.client.get(urls['reviews'])
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Задач сверки пока нет')
        resp = self.client.get(urls['findings'])
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Находок пока нет')

    def test_review_list_filters_and_pagination(self):
        checker = self.user('checker')
        other_doc, other_ver = ui_fixtures.make_other_document(
            self.project, self.section, self.author, code='W1-DOC-OTHER-LIST',
        )
        other_task = ui_fixtures.make_raw_task(
            other_doc, other_ver, position=self.position, skill=self.skill,
        )
        # Ещё 23 задачи — всего 25 (базовая + other + 23): 2 страницы по 20.
        for _ in range(PAGE_SIZE + 3):
            ui_fixtures.make_raw_task(
                other_doc, other_ver, position=self.position, skill=self.skill,
            )
        self.client.force_login(checker)
        urls = self._urls()

        resp = self.client.get(urls['reviews'])
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn('Страница 1 из 2', body)
        self.assertEqual(body.count('data-task-id="'), PAGE_SIZE)
        self.assertNotIn(f'data-task-id="{self.task.pk}"', body)

        resp = self.client.get(urls['reviews'], {'page': 2})
        body = resp.content.decode()
        self.assertIn(f'data-task-id="{self.task.pk}"', body)
        self.assertIn(f'data-task-id="{other_task.pk}"', body)
        self.assertEqual(body.count('data-task-id="'), 5)

        # Фильтр по документу и статусу.
        resp = self.client.get(urls['reviews'], {'document': other_doc.pk})
        body = resp.content.decode()
        self.assertIn('W1-DOC-OTHER-LIST', body)
        self.assertNotIn(f'data-task-id="{self.task.pk}"', body)

        resp = self.client.get(
            urls['reviews'], {'document': other_doc.pk, 'page': 2},
        )
        body = resp.content.decode()
        self.assertIn(f'data-task-id="{other_task.pk}"', body)
        self.assertNotIn(f'data-task-id="{self.task.pk}"', body)

        resp = self.client.get(urls['reviews'], {'status': 'done'})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Задач сверки по выбранным фильтрам нет')
        self.assertNotIn('data-task-id="', resp.content.decode())

        resp = self.client.get(urls['reviews'], {'task': 'not-a-number'})
        self.assertEqual(resp.status_code, 200)

    def test_finding_list_filters_and_strict_machine_status(self):
        checker = self.user('checker')
        self.client.force_login(checker)
        urls = self._urls()

        resp = self.client.get(urls['findings'])
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn(f'data-finding-id="{self.finding.pk}"', body)
        self.assertIn('Подтверждено', body)
        self.assertIn('Не подтверждено', body)
        self.assertIn('Недостаточно данных', body)
        self.assertIn('data-machine-status="confirmed"', body)
        # Никаких новых вердиктов А/В/С/И и «исправлено» в машинном статусе.
        for forbidden in ('data-machine-status="approved"', 'data-machine-status="fixed"'):
            self.assertNotIn(forbidden, body)

        resp = self.client.get(urls['findings'], {'task': self.task.pk})
        self.assertIn(f'data-finding-id="{self.finding.pk}"', resp.content.decode())
        resp = self.client.get(urls['findings'], {'task': 999999})
        self.assertContains(resp, 'Находок по выбранным фильтрам нет')
        resp = self.client.get(urls['findings'], {'status': 'not_confirmed'})
        self.assertContains(resp, 'Находок по выбранным фильтрам нет')
        resp = self.client.get(urls['findings'], {'document': self.document.pk})
        self.assertIn(f'data-finding-id="{self.finding.pk}"', resp.content.decode())
        resp = self.client.get(urls['findings'], {'status': 'confirmed'})
        self.assertIn(f'data-finding-id="{self.finding.pk}"', resp.content.decode())

    def test_finding_list_pagination(self):
        checker = self.user('checker')
        for _ in range(PAGE_SIZE + 1):
            save_finding(task=self.task, draft=builders.make_draft())
        self.client.force_login(checker)
        urls = self._urls()
        resp = self.client.get(urls['findings'])
        body = resp.content.decode()
        self.assertEqual(resp.status_code, 200)
        self.assertIn('Страница 1 из 2', body)
        self.assertEqual(body.count('data-finding-id="'), PAGE_SIZE)
        resp = self.client.get(urls['findings'], {'page': 2})
        self.assertEqual(resp.content.decode().count('data-finding-id="'), 2)

    def test_review_detail_shows_evidence_and_viewer_url(self):
        checker = self.user('checker')
        self.client.force_login(checker)
        urls = self._urls()
        resp = self.client.get(urls['review'])
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Находка #%s' % self.finding.pk)
        self.assertContains(resp, 'Подтверждено')
        self.assertContains(resp, builders.QUOTE)
        self.assertContains(resp, builders.NORM_DOCUMENT)
        self.assertContains(resp, builders.NORM_CLAUSE)
        self.assertContains(resp, builders.NORM_REVISION)
        self.assertContains(resp, '0.97')
        self.assertContains(resp, builders.make_citation().fragment_hash)
        self.assertContains(resp, 'нет данных')  # section пуст — честное «нет данных»
        self.assertContains(resp, urls['decision'])

        body = html.unescape(resp.content.decode())
        expected = reverse('storage:document_detail', args=[self.document.pk])
        expected += f'?version={self.version.pk}&page=7#issue-{self.issue.pk}'
        self.assertIn(expected, body)
        self.assertContains(resp, 'Статус замечания не меняется решением по находке')

    def test_finding_detail_shows_machine_status_and_human_history_separately(self):
        checker = self.user('checker')
        self.client.force_login(checker)
        urls = self._urls()
        resp = self.client.get(urls['finding'])
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn('data-machine-status="confirmed"', body)
        self.assertIn('Подтверждено', body)
        self.assertIn('Решений по находке ещё нет.', body)
        self.assertIn('Записать решение', body)
        self.assertIn('Статус замечания и документа не меняется', body)

    def test_finding_outside_issue_links_to_version_page_and_no_data_is_honest(self):
        checker = self.user('checker')
        task = ui_fixtures.make_raw_task(
            self.document, self.version, position=self.position, skill=self.skill,
        )
        citation = builders.make_citation(
            page_number=3, section='Раздел 5', ocr_confidence=None,
        )
        finding = save_finding(task=task, draft=builders.make_draft(citation=citation))
        self.assertIsNone(finding.issue_id)
        self.client.force_login(checker)
        url = reverse('institute:finding_detail', args=[finding.pk])
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        body = html.unescape(resp.content.decode())
        self.assertIn(
            reverse('storage:document_detail', args=[self.document.pk])
            + f'?version={self.version.pk}&page=3"',
            body,
        )
        self.assertNotIn('#issue-', body)
        self.assertContains(resp, 'Находка вне замечания')
        self.assertContains(resp, 'нет данных')  # OCR NULL и пустые поля

    def test_insufficient_data_finding_has_no_fabricated_citation(self):
        checker = self.user('checker')
        task = ui_fixtures.make_raw_task(
            self.document, self.version, position=self.position, skill=self.skill,
        )
        citation = builders.make_citation(
            quote='', fragment_hash='', page_number=None, section='',
            ocr_confidence=None,
        )
        finding = save_finding(
            task=task,
            draft=builders.make_draft(
                collector_status='insufficient_data',
                verifier_status='insufficient_data',
                citation=citation,
            ),
        )
        self.client.force_login(checker)
        url = reverse('institute:finding_detail', args=[finding.pk])
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn('Недостаточно данных', body)
        self.assertIn('data-machine-status="insufficient_data"', body)
        self.assertNotIn(builders.QUOTE, body)
        self.assertContains(resp, '<div class="text-muted mb-2">нет данных</div>', html=True)
        self.assertNotContains(resp, 'page=')
        self.assertContains(resp, 'нет данных')

    def test_decision_post_redirects_and_appends_history(self):
        checker = self.user('checker')
        self.client.force_login(checker)
        urls = self._urls()
        issue_before = Issue.objects.values().get(pk=self.issue.pk)
        doc_before = Document.objects.values().get(pk=self.document.pk)

        resp = self.client.post(urls['decision'], {
            'decision': 'accepted',
            'comment': 'Цитата подтверждает вывод',
        })
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp['Location'], f"{urls['finding']}#decisions")
        row = FindingHumanDecision.objects.get()
        self.assertEqual(row.decision, 'accepted')
        self.assertEqual(row.comment, 'Цитата подтверждает вывод')
        self.assertEqual(row.author_id, checker.pk)
        self.assertEqual(row.author_role, 'checker')

        # «Принято» не означает «исправлено»/«закрыто»: Issue/Document не тронуты.
        self.assertEqual(Issue.objects.values().get(pk=self.issue.pk), issue_before)
        self.assertEqual(Document.objects.values().get(pk=self.document.pk), doc_before)
        self.assertFalse(IssueClosureLog.objects.exists())

        # История видна после перезагрузки; повторное решение — новая строка.
        self.client.post(urls['decision'], {
            'decision': 'rejected', 'comment': 'Нужна ручная проверка',
        })
        resp = self.client.get(urls['finding'])
        body = resp.content.decode()
        self.assertEqual(FindingHumanDecision.objects.count(), 2)
        self.assertIn('Цитата подтверждает вывод', body)
        self.assertIn('Нужна ручная проверка', body)
        self.assertIn('Принято', body)
        self.assertIn('Отклонено', body)
        self.assertIn(checker.username, body)
        self.assertIn('роль: checker', body)

    def test_htmx_decision_returns_partial_with_history_and_errors(self):
        checker = self.user('checker')
        self.client.force_login(checker)
        urls = self._urls()
        htmx = {'HTTP_HX_REQUEST': 'true'}

        resp = self.client.post(
            urls['decision'],
            {'decision': 'accepted', 'comment': 'Принято в работу'},
            **htmx,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn(
            'institute/_finding_decisions.html',
            [t.name for t in resp.templates if t.name],
        )
        body = resp.content.decode()
        self.assertIn('Принято в работу', body)
        self.assertContains(resp, 'finding-decisions-%s' % self.finding.pk)
        self.assertEqual(FindingHumanDecision.objects.count(), 1)

        # Ошибка валидации: 200 с частичной формой и сообщением, данных не пишем.
        resp = self.client.post(
            urls['decision'], {'decision': 'rejected', 'comment': '   '}, **htmx,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'нужен комментарий')
        self.assertContains(resp, 'alert-danger')
        self.assertEqual(FindingHumanDecision.objects.count(), 1)

        # Исправленная отправка: HTMX-ответ содержит обе записи истории.
        resp = self.client.post(
            urls['decision'],
            {'decision': 'rejected', 'comment': 'Не подтверждено цитатой'},
            **htmx,
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertEqual(FindingHumanDecision.objects.count(), 2)
        self.assertIn('Принято в работу', body)
        self.assertIn('Не подтверждено цитатой', body)
        self.assertLess(body.index('Не подтверждено цитатой'), body.index('Принято в работу'))

    def test_plain_post_validation_error_rerenders_page_without_saving(self):
        checker = self.user('checker')
        self.client.force_login(checker)
        urls = self._urls()
        resp = self.client.post(
            urls['decision'], {'decision': 'needs_rework', 'comment': ''},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'нужен комментарий')
        self.assertContains(resp, 'finding-decisions-%s' % self.finding.pk)
        self.assertFalse(FindingHumanDecision.objects.exists())

    def test_viewer_is_read_only_in_ui(self):
        viewer = self.user('viewer')
        self.client.force_login(viewer)
        urls = self._urls()
        resp = self.client.get(urls['finding'])
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'только просмотр')
        self.assertNotContains(resp, 'hx-post=')
        resp = self.client.get(urls['review'])
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'только просмотр')
        self.assertNotContains(resp, 'hx-post=')
        resp = self.client.post(urls['decision'], {
            'decision': 'accepted', 'comment': 'наблюдатель не решает',
        })
        self.assertEqual(resp.status_code, 403)
        self.assertFalse(FindingHumanDecision.objects.exists())

    def test_foreign_company_gets_404_on_detail_and_decision(self):
        stranger = ui_fixtures.make_user(
            's17-ui-foreign-admin', self.foreign_company(), 'admin',
        )
        self.client.force_login(stranger)
        urls = self._urls()
        self.assertEqual(self.client.get(urls['review']).status_code, 404)
        self.assertEqual(self.client.get(urls['finding']).status_code, 404)
        self.assertEqual(
            self.client.post(
                urls['decision'], {'decision': 'accepted', 'comment': 'x'},
            ).status_code,
            404,
        )
        self.assertFalse(FindingHumanDecision.objects.exists())
        resp = self.client.get(urls['reviews'])
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Задач сверки пока нет')
        resp = self.client.get(urls['findings'])
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Находок пока нет')

    def test_developer_without_membership_gets_404_then_member_ok(self):
        developer = self.user('developer')
        self.client.force_login(developer)
        urls = self._urls()
        self.assertEqual(self.client.get(urls['review']).status_code, 404)
        self.assertEqual(self.client.get(urls['finding']).status_code, 404)
        self.assertEqual(
            self.client.post(urls['decision'], {'decision': 'accepted'}).status_code,
            404,
        )
        self.assertFalse(FindingHumanDecision.objects.exists())

        ui_fixtures.add_member(self.project, developer, 'developer')
        self.assertEqual(self.client.get(urls['review']).status_code, 200)
        resp = self.client.post(urls['decision'], {
            'decision': 'accepted', 'comment': 'участник проекта',
        })
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(FindingHumanDecision.objects.count(), 1)

    def test_decision_get_is_not_allowed(self):
        checker = self.user('checker')
        self.client.force_login(checker)
        resp = self.client.get(self._urls()['decision'])
        self.assertEqual(resp.status_code, 405)

    def test_decision_post_requires_csrf(self):
        client = Client(enforce_csrf_checks=True)
        checker = self.user('checker')
        client.force_login(checker)
        urls = self._urls()
        resp = client.post(urls['decision'], {
            'decision': 'accepted', 'comment': 'без токена',
        })
        self.assertEqual(resp.status_code, 403)
        self.assertFalse(FindingHumanDecision.objects.exists())

        resp = client.get(urls['finding'])
        self.assertEqual(resp.status_code, 200)
        token = client.cookies.get('csrftoken')
        self.assertIsNotNone(token)
        resp = client.post(urls['decision'], {
            'decision': 'accepted', 'comment': 'с токеном',
            'csrfmiddlewaretoken': token.value,
        })
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(FindingHumanDecision.objects.count(), 1)

    def test_topbar_has_panel_link_when_enabled(self):
        checker = self.user('checker')
        self.client.force_login(checker)
        resp = self.client.get(reverse('institute:review_list'))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn('Панель находок', body)
        self.assertIn(reverse('institute:review_list'), body)
