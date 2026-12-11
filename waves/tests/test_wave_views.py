"""UI контура циклов (спека 4.0, §2.1 п. 5–6): вкладка, форма, карточка.

Проверяет: вкладку «Циклы» у ГИПа и её отсутствие у заказчика;
HTMX-форму создания (успех, пустая цель, HX-Redirect); список с
целью/статус-чипом/счётчиком заданий; переходы статусов POST-ами;
карточку цикла с заглушками «Комплекты»/«Протоколы»; поле «Цикл» в
карточке задания; отсутствие N+1 в счётчиках списка; назначение
руководителя группы через админку Django.
"""

from datetime import date

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import RequestFactory, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from storage.admin import CASCADE_DELETE_BLOCKED
from storage.domain.models import (
    Company,
    Project,
    ProjectMembership,
    Section,
    SectionAssignment,
    UserProfile,
)
from storage.domain.services import create_task

from waves.adapters.tab import cycles_tab_context
from waves.domain.models import Wave, WaveStatusLog
from waves.domain.services import create_wave

User = get_user_model()

TODAY = date(2026, 12, 8)


class WaveViewTestBase(TestCase):

    def setUp(self):
        self.company = Company.objects.create(name='Компания циклов UI')

        self.gip = User.objects.create_user('gip_ui_wave', password='pass')
        self._profile(self.gip, 'gip')
        self.admin = User.objects.create_superuser(
            'admin_ui_wave', 'auw@a.ru', 'pass',
        )
        self.dev = User.objects.create_user('dev_ui_wave', password='pass')
        self._profile(self.dev, 'developer')
        self.customer = User.objects.create_user(
            'customer_ui_wave', password='pass',
        )
        self._profile(self.customer, 'customer')
        self.no_write = User.objects.create_user('nowrite_ui_wave', password='pass')
        self._profile(self.no_write, 'developer')

        self.project = Project.objects.create(
            company=self.company,
            code='WAVE-UI',
            name='Проект циклов UI',
            status='active',
            created_by=self.gip,
        )
        for user, role in (
            (self.gip, 'gip'),
            (self.dev, 'developer'),
            (self.customer, 'customer'),
            (self.no_write, 'developer'),
        ):
            ProjectMembership.objects.update_or_create(
                project=self.project, user=user,
                defaults={'role_in_project': role},
            )
        self.section_ar = Section.objects.create(
            project=self.project, code='АР', name='АР', order=1,
        )
        self.section_kr = Section.objects.create(
            project=self.project, code='КР', name='КР', order=2,
        )
        self.dev.userprofile.allowed_sections.add(self.section_ar)

        self.project_url = reverse(
            'storage:project_detail', args=[self.project.pk],
        )
        self.cycles_url = self.project_url + '?tab=cycles'
        self.create_url = reverse(
            'waves:wave_create', args=[self.project.pk],
        )

    def _profile(self, user, role, company=None):
        UserProfile.objects.update_or_create(
            user=user,
            defaults={'role': role, 'company': company or self.company},
        )

    def _wave(self, goal='Довести ПД АР до предъявления'):
        return create_wave(
            self.gip, self.project, goal,
            start_date=TODAY, end_date=date(2026, 12, 14),
        )

    def _task(self, title='Шифровка листов'):
        return create_task(
            self.dev, self.project, self.section_ar, self.section_kr,
            title=title, description='Описание',
        )

    def _login(self, user):
        self.client.force_login(user)


class CyclesTabTests(WaveViewTestBase):

    def test_gip_sees_cycles_tab_and_empty_state(self):
        self._login(self.gip)
        response = self.client.get(self.cycles_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-role="cycles-tab"')
        self.assertContains(response, 'data-role="waves-empty"')
        self.assertContains(response, 'data-role="wave-create"')
        self.assertContains(response, 'Циклов ещё нет')

    def test_customer_does_not_see_cycles_tab(self):
        self._login(self.customer)
        response = self.client.get(self.cycles_url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'data-role="cycles-tab"')
        self.assertNotContains(response, 'data-role="wave-create"')
        # Подделанный ?tab=cycles мягко откатывается на «Документы».
        self.assertNotContains(response, 'data-role="waves-list"')

    def test_developer_sees_tab_but_not_create_button(self):
        self._login(self.dev)
        response = self.client.get(self.cycles_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-role="cycles-tab"')
        self.assertNotContains(response, 'data-role="wave-create"')

    def test_list_shows_goal_status_and_task_count(self):
        wave = self._wave()
        task = self._task()
        from waves.domain.services import assign_task

        assign_task(self.gip, task, wave)
        self._login(self.gip)
        response = self.client.get(self.cycles_url)
        self.assertContains(response, 'data-role="waves-list"')
        self.assertContains(response, 'data-role="wave-status-chip"')
        self.assertContains(response, 'Цикл №1')
        self.assertContains(response, 'Довести ПД АР до предъявления')
        self.assertContains(response, 'заданий: 1')

    def test_wave_counters_have_no_n_plus_one(self):
        self._wave()
        with CaptureQueriesContext(connection) as small:
            first = cycles_tab_context(self.gip, self.project)
        Wave.objects.create(
            project=self.project, number=2, goal='Второй цикл',
            start_date=TODAY, end_date=date(2026, 12, 14),
            created_by=self.gip,
        )
        Wave.objects.create(
            project=self.project, number=3, goal='Третий цикл',
            start_date=TODAY, end_date=date(2026, 12, 14),
            created_by=self.gip,
        )
        with CaptureQueriesContext(connection) as many:
            second = cycles_tab_context(self.gip, self.project)
        self.assertEqual(len(first['waves']), 1)
        self.assertEqual(len(second['waves']), 3)
        self.assertEqual(len(small), len(many))


class WaveCreateViewTests(WaveViewTestBase):

    def test_get_form_fragment_for_gip(self):
        self._login(self.gip)
        response = self.client.get(self.create_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-role="wave-form"')
        self.assertContains(response, 'data-role="wave-goal-counter"')
        self.assertContains(response, 'Цель — одно предложение')

    def test_form_forbidden_to_developer_and_customer(self):
        for user in (self.dev, self.customer):
            self._login(user)
            response = self.client.get(self.create_url)
            self.assertEqual(response.status_code, 403, user.username)

    def test_post_creates_wave_and_redirects(self):
        self._login(self.gip)
        response = self.client.post(self.create_url, {
            'goal': '  Довести ПД АР до предъявления  ',
            'start_date': '2026-12-08',
            'end_date': '2026-12-14',
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.endswith('?tab=cycles'))
        wave = Wave.objects.get(project=self.project)
        self.assertEqual(wave.goal, 'Довести ПД АР до предъявления')
        self.assertEqual(wave.number, 1)
        self.assertEqual(wave.status, Wave.Status.PLANNED)

    def test_post_empty_goal_returns_form_error(self):
        self._login(self.gip)
        response = self.client.post(self.create_url, {
            'goal': '   ',
            'start_date': '2026-12-08',
            'end_date': '2026-12-14',
        })
        self.assertEqual(response.status_code, 400)
        self.assertContains(
            response,
            'Цель цикла обязательна: одно предложение о том, что предъявляем',
            status_code=400,
        )
        self.assertFalse(Wave.objects.exists())

    def test_post_bad_dates_returns_form_error(self):
        self._login(self.gip)
        response = self.client.post(self.create_url, {
            'goal': 'Цель',
            'start_date': '2026-12-14',
            'end_date': '2026-12-08',
        })
        self.assertEqual(response.status_code, 400)
        self.assertContains(
            response, 'Дата окончания не может быть раньше даты начала',
            status_code=400,
        )

    def test_htmx_post_returns_redirect_header(self):
        self._login(self.gip)
        response = self.client.post(
            self.create_url,
            {
                'goal': 'Цель цикла',
                'start_date': '2026-12-08',
                'end_date': '2026-12-14',
            },
            HTTP_HX_REQUEST='true',
        )
        self.assertEqual(response.status_code, 204)
        self.assertIn('?tab=cycles', response['HX-Redirect'])
        self.assertTrue(Wave.objects.exists())


class WaveStatusViewTests(WaveViewTestBase):

    def test_full_status_flow(self):
        wave = self._wave()
        task = self._task()
        from waves.domain.services import assign_task

        assign_task(self.gip, task, wave)
        self._login(self.gip)
        action_url = reverse('waves:wave_status', args=[wave.pk])

        response = self.client.post(action_url, {'action': 'start'})
        self.assertEqual(response.status_code, 302)
        wave.refresh_from_db()
        self.assertEqual(wave.status, Wave.Status.IN_PROGRESS)

        self.client.post(action_url, {'action': 'review'})
        wave.refresh_from_db()
        self.assertEqual(wave.status, Wave.Status.REVIEW)

        response = self.client.post(
            action_url, {'action': 'close', 'comment': '1 задание переносим'},
        )
        self.assertEqual(response.status_code, 302)
        wave.refresh_from_db()
        self.assertEqual(wave.status, Wave.Status.CLOSED)
        self.assertEqual(WaveStatusLog.objects.filter(wave=wave).count(), 3)

    def test_action_forbidden_for_developer(self):
        wave = self._wave()
        self._login(self.dev)
        response = self.client.post(
            reverse('waves:wave_status', args=[wave.pk]),
            {'action': 'start'},
        )
        self.assertEqual(response.status_code, 302)
        wave.refresh_from_db()
        self.assertEqual(wave.status, Wave.Status.PLANNED)

    def test_remove_planned_cycle_deletes(self):
        wave = self._wave()
        self._login(self.gip)
        response = self.client.post(
            reverse('waves:wave_status', args=[wave.pk]),
            {'action': 'remove'},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Wave.objects.filter(pk=wave.pk).exists())


class WaveDetailTests(WaveViewTestBase):

    def test_detail_shows_goal_tasks_and_placeholders(self):
        wave = self._wave()
        task = self._task()
        from waves.domain.services import assign_task

        assign_task(self.gip, task, wave)
        self._login(self.gip)
        response = self.client.get(
            reverse('waves:wave_detail', args=[wave.pk]),
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-role="wave-card"')
        self.assertContains(response, 'data-role="wave-goal"')
        self.assertContains(response, 'data-role="wave-tasks"')
        self.assertContains(response, 'Шифровка листов')
        # Ф0.2 заменил заглушку «Комплекты» реальным блоком (§2.2 п. 5).
        self.assertContains(response, 'data-role="wave-increments"')
        self.assertContains(response, 'data-role="wave-records-placeholder"')
        self.assertContains(response, 'data-role="wave-actions"')

    def test_detail_forbidden_to_customer(self):
        wave = self._wave()
        self._login(self.customer)
        response = self.client.get(
            reverse('waves:wave_detail', args=[wave.pk]),
        )
        self.assertEqual(response.status_code, 403)

    def test_detail_badges_visible_to_developer(self):
        wave = self._wave()
        self._login(self.dev)
        response = self.client.get(
            reverse('waves:wave_detail', args=[wave.pk]),
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-role="wave-status"')


class TaskWaveFieldTests(WaveViewTestBase):

    def _task_url(self, task):
        return reverse(
            'storage:task_detail', args=[self.project.pk, task.pk],
        )

    def test_task_card_shows_cycle_field_for_gip(self):
        task = self._task()
        wave = self._wave()
        self._login(self.gip)
        response = self.client.get(self._task_url(task))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-role="task-wave-field"')
        self.assertContains(response, 'data-role="task-wave-select"')
        self.assertContains(response, f'value="{wave.pk}"')

    def test_task_card_hides_cycle_field_from_customer(self):
        task = self._task()
        self._wave()
        self._login(self.customer)
        response = self.client.get(self._task_url(task))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'data-role="task-wave-field"')

    def test_assign_and_detach_wave(self):
        task = self._task()
        wave = self._wave()
        self._login(self.gip)
        url = reverse(
            'waves:task_wave', args=[self.project.pk, task.pk],
        )
        response = self.client.post(url, {'wave': str(wave.pk)})
        self.assertEqual(response.status_code, 302)
        task.refresh_from_db()
        self.assertEqual(task.wave_id, wave.pk)

        self.client.post(url, {'wave': '0'})
        task.refresh_from_db()
        self.assertIsNone(task.wave_id)

    def test_assign_forbidden_without_task_rights(self):
        task = self._task()
        wave = self._wave()
        self._login(self.no_write)
        url = reverse(
            'waves:task_wave', args=[self.project.pk, task.pk],
        )
        self.client.post(url, {'wave': str(wave.pk)})
        task.refresh_from_db()
        self.assertIsNone(task.wave_id)


class AdminRoleTests(WaveViewTestBase):

    def test_admin_section_assignment_form_accepts_group_leader(self):
        self._login(self.admin)
        target = User.objects.create_user('leader_admin', password='pass')
        self._profile(target, 'group_leader')
        ProjectMembership.objects.create(
            project=self.project, user=target, role_in_project='developer',
        )
        add_url = reverse('admin:storage_sectionassignment_add')
        response = self.client.post(add_url, {
            'project': str(self.project.pk),
            'section': str(self.section_ar.pk),
            'user': str(target.pk),
            'is_gap': '',
            'created_by': str(self.admin.pk),
        })
        self.assertEqual(response.status_code, 302)
        assignment = SectionAssignment.objects.get(
            project=self.project, section=self.section_ar,
        )
        self.assertEqual(assignment.user_id, target.pk)

    def test_admin_role_choices_include_group_leader(self):
        self._login(self.admin)
        response = self.client.get(reverse('admin:storage_userprofile_add'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Руководитель группы')


class AdminDeleteProtectionTests(WaveViewTestBase):
    """Удаление цикла и журнала статусов закрыто в админке (MAJOR аудита).

    Инвариант «физическое удаление только из planned» проверяется на
    двух путях админки: карточка удаления (Model.delete) и массовое
    действие delete_selected (QuerySet.delete).
    """

    def _started_wave(self):
        from waves.domain.services import start_cycle

        wave = self._wave()
        start_cycle(self.gip, wave)
        return wave

    def test_wave_delete_view_forbidden(self):
        self._login(self.admin)
        wave = self._started_wave()
        response = self.client.get(
            reverse('admin:waves_wave_delete', args=[wave.pk]),
        )
        self.assertEqual(response.status_code, 403)
        self.assertTrue(Wave.objects.filter(pk=wave.pk).exists())

    def test_wave_delete_forbidden_even_for_planned(self):
        """Снятие с планирования — только сервис (запись в PROGRESS.md)."""
        self._login(self.admin)
        wave = self._wave()
        response = self.client.get(
            reverse('admin:waves_wave_delete', args=[wave.pk]),
        )
        self.assertEqual(response.status_code, 403)
        self.assertTrue(Wave.objects.filter(pk=wave.pk).exists())

    def test_delete_selected_action_does_not_delete_wave(self):
        self._login(self.admin)
        wave = self._started_wave()
        request = RequestFactory().get('/admin/waves/wave/')
        request.user = self.admin
        # Действия без права 'delete' Django не отдаёт вовсе.
        self.assertNotIn(
            'delete_selected',
            admin.site._registry[Wave].get_actions(request),
        )
        response = self.client.post(
            reverse('admin:waves_wave_changelist'),
            {
                'action': 'delete_selected',
                '_selected_action': [str(wave.pk)],
                'index': '0',
                'post': 'yes',
            },
        )
        self.assertNotEqual(response.status_code, 500)
        self.assertTrue(Wave.objects.filter(pk=wave.pk).exists())

    def test_status_log_cannot_be_deleted(self):
        wave = self._wave()
        from waves.domain.services import start_cycle

        start_cycle(self.gip, wave)
        log = WaveStatusLog.objects.get(wave=wave)
        self._login(self.admin)
        response = self.client.get(
            reverse('admin:waves_wavestatuslog_delete', args=[log.pk]),
        )
        self.assertEqual(response.status_code, 403)
        self.assertTrue(WaveStatusLog.objects.filter(pk=log.pk).exists())

    def test_status_log_bulk_delete_leaves_logs(self):
        wave = self._wave()
        from waves.domain.services import start_cycle

        start_cycle(self.gip, wave)
        log = WaveStatusLog.objects.get(wave=wave)
        self._login(self.admin)
        self.client.post(
            reverse('admin:waves_wavestatuslog_changelist'),
            {
                'action': 'delete_selected',
                '_selected_action': [str(log.pk)],
                'index': '0',
                'post': 'yes',
            },
        )
        self.assertTrue(WaveStatusLog.objects.filter(pk=log.pk).exists())


class ProjectCascadeAdminTests(WaveViewTestBase):
    """Каскад проекта/компании с «живым» циклом: отказ вместо 500.

    Правка по повторному аудиту Ф0.1. Два слоя админки ``storage.admin``:

    1. ``get_deleted_objects`` — страница отказа вместо подтверждения
       (и штучное, и массовое удаление);
    2. ``delete_model``/``delete_queryset`` — перехват доменного
       ``ValidationError`` с сообщением (страховка от гонки статусов).
    """

    def _started_wave(self):
        from waves.domain.services import start_cycle

        wave = self._wave()
        start_cycle(self.gip, wave)
        return wave

    def _request(self):
        from django.contrib.messages.storage.fallback import FallbackStorage

        request = RequestFactory().post('/admin/')
        request.user = self.admin
        request.session = self.client.session
        request._messages = FallbackStorage(request)
        return request

    def _project_admin(self):
        return admin.site._registry[Project]

    def test_project_delete_page_explains_blocking_cycles(self):
        self._login(self.admin)
        self._started_wave()
        response = self.client.get(
            reverse('admin:storage_project_delete', args=[self.project.pk]),
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Циклы вне статуса «Планируется»')
        self.assertTrue(Project.objects.filter(pk=self.project.pk).exists())

    def test_project_delete_post_blocked_without_500(self):
        self._login(self.admin)
        wave = self._started_wave()
        response = self.client.post(
            reverse('admin:storage_project_delete', args=[self.project.pk]),
            {'post': 'yes'},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Циклы вне статуса «Планируется»')
        self.assertTrue(Project.objects.filter(pk=self.project.pk).exists())
        self.assertTrue(Wave.objects.filter(pk=wave.pk).exists())

    def test_company_delete_post_blocked_without_500(self):
        self._login(self.admin)
        self._started_wave()
        response = self.client.post(
            reverse('admin:storage_company_delete', args=[self.company.pk]),
            {'post': 'yes'},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Циклы вне статуса «Планируется»')
        self.assertTrue(Company.objects.filter(pk=self.company.pk).exists())

    def test_project_delete_allowed_for_planned_wave(self):
        """Законный сценарий: проект с плановым циклом удаляется."""
        self._login(self.admin)
        self._wave()
        response = self.client.post(
            reverse('admin:storage_project_delete', args=[self.project.pk]),
            {'post': 'yes'},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Project.objects.filter(pk=self.project.pk).exists())

    def test_delete_model_reports_error_instead_of_raising(self):
        """Страховка: статус изменился между страницей и подтверждением."""
        self._started_wave()
        model_admin = self._project_admin()
        request = self._request()
        model_admin.delete_model(request, self.project)
        self.assertTrue(Project.objects.filter(pk=self.project.pk).exists())
        # И никакого «удалено успешно»: response_delete уводит на список,
        # поэтому в очереди сообщений остаётся только отказ.
        response = model_admin.response_delete(
            request, str(self.project), self.project.pk,
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            [str(message) for message in request._messages],
            [CASCADE_DELETE_BLOCKED],
        )

    def test_delete_queryset_reports_error_instead_of_raising(self):
        self._started_wave()
        model_admin = self._project_admin()
        request = self._request()
        model_admin.delete_queryset(
            request, Project.objects.filter(pk=self.project.pk),
        )
        self.assertTrue(Project.objects.filter(pk=self.project.pk).exists())
        self.assertEqual(
            [str(message) for message in request._messages],
            [CASCADE_DELETE_BLOCKED],
        )
