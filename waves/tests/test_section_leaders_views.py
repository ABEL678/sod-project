"""Руководители разделов и приёмка работ (Ф0.2, спека §2.2 п. 5).

Блок «Руководители разделов» на вкладке «Участники проекта» (назначение
и снятие через форму), кнопки «Принять работу»/«Назначить исполнителя» в
карточке задания и фильтр «задания моего раздела».

Права складываются из пары «роль профиля ``group_leader`` + назначение
на раздел»: назначение без роли и роль без назначения прав не дают.
Тесты смотрят на отрендеренную форму и на содержимое страницы, а не
только на POST — иначе расхождение имён контекста с шаблоном проходит
незамеченным (пустой ``<select>``).
"""

from django.urls import reverse

from storage.domain.models import (
    DesignTask,
    SectionAssignment,
    UserProfile,
)

from waves.domain import section_work
from waves.tests.increment_ui_base import IncrementUiTestBase, count_anchors


class SectionLeadersBlockTests(IncrementUiTestBase):

    def _participants_url(self):
        return reverse(
            'storage:project_detail', args=[self.project.pk],
        ) + '?tab=participants'

    def test_gip_sees_leaders_table(self):
        self._login(self.gip)
        response = self.client.get(self._participants_url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-role="section-leaders-toolbar"')
        self.assertContains(response, 'data-role="section-leaders-table"')
        self.assertContains(response, 'data-role="section-leader-row"')
        self.assertContains(response, 'data-role="section-leader-assign"')
        self.assertContains(response, 'data-role="section-leader-gap-checkbox"')

    def test_empty_state_when_nobody_assigned(self):
        from waves.domain.services import remove_section_leader

        remove_section_leader(self.gip, self.project, self.section_ar)
        remove_section_leader(self.gip, self.project, self.section_kr)
        self._login(self.gip)
        response = self.client.get(self._participants_url())
        self.assertContains(response, 'data-role="section-leaders-empty"')
        self.assertContains(response, 'Руководители разделов не назначены')

    def test_assign_form_lists_free_sections(self):
        """В форме назначения есть ``<option>`` свободного раздела.

        Страж BLOCKER F1: шаблон должен перебирать именно ту переменную
        контекста, которую отдаёт ``section_leaders_context``. Пустой
        ``<select>`` делал назначение через интерфейс невозможным, а
        тест на POST этого не ловил (он постит в обход формы).
        """
        from waves.domain.services import remove_section_leader

        remove_section_leader(self.gip, self.project, self.section_kr)
        self._login(self.gip)
        response = self.client.get(self._participants_url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-role="section-leader-section"')
        self.assertContains(
            response, f'<option value="{self.section_kr.pk}">',
        )
        # Закреплённый раздел в списке свободных не предлагается.
        self.assertNotContains(
            response, f'<option value="{self.section_ar.pk}">',
        )

    def test_assign_form_empty_state_when_all_sections_taken(self):
        self._login(self.gip)
        response = self.client.get(self._participants_url())
        self.assertContains(response, 'Все разделы уже закреплены')

    def test_assign_and_remove_leader_through_ui(self):
        from waves.domain.services import remove_section_leader

        remove_section_leader(self.gip, self.project, self.section_kr)
        self._login(self.gip)
        response = self.client.post(
            reverse('waves:section_leader_assign', args=[self.project.pk]),
            {'section': str(self.section_kr.pk), 'user': str(self.leader_kr.pk)},
        )
        self.assertEqual(response.status_code, 302)
        assignment = SectionAssignment.objects.get(
            project=self.project, section=self.section_kr,
        )
        self.assertEqual(assignment.user_id, self.leader_kr.pk)
        self.assertFalse(assignment.is_gap)

        self.client.post(reverse(
            'waves:section_leader_remove',
            args=[self.project.pk, self.section_kr.pk],
        ))
        self.assertFalse(
            SectionAssignment.objects.filter(
                project=self.project, section=self.section_kr,
            ).exists(),
        )

    def test_gap_signature_only_for_ar_section(self):
        self._login(self.gip)
        response = self.client.post(
            reverse('waves:section_leader_assign', args=[self.project.pk]),
            {
                'section': str(self.section_kr.pk),
                'user': str(self.leader_kr.pk),
                'is_gap': '1',
            },
            follow=True,
        )
        self.assertContains(
            response, 'Подпись ГАП допустима только для раздела АР',
        )
        assignment = SectionAssignment.objects.get(
            project=self.project, section=self.section_kr,
        )
        self.assertFalse(assignment.is_gap)

        self.client.post(
            reverse('waves:section_leader_assign', args=[self.project.pk]),
            {
                'section': str(self.section_ar.pk),
                'user': str(self.leader_ar.pk),
                'is_gap': '1',
            },
        )
        assignment = SectionAssignment.objects.get(
            project=self.project, section=self.section_ar,
        )
        self.assertTrue(assignment.is_gap)

    def test_outsider_must_be_project_member(self):
        self._login(self.gip)
        response = self.client.post(
            reverse('waves:section_leader_assign', args=[self.project.pk]),
            {
                'section': str(self.section_ar.pk),
                'user': str(self.outsider.pk),
            },
            follow=True,
        )
        self.assertContains(
            response, 'Руководитель группы должен быть участником проекта',
        )

    def test_block_hidden_and_post_forbidden_for_others(self):
        self._login(self.dev)
        response = self.client.get(self._participants_url())
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'data-role="section-leaders-toolbar"')
        response = self.client.post(
            reverse('waves:section_leader_assign', args=[self.project.pk]),
            {'section': str(self.section_ar.pk), 'user': str(self.dev.pk)},
        )
        self.assertEqual(response.status_code, 403)
        assignment = SectionAssignment.objects.get(
            project=self.project, section=self.section_ar,
        )
        self.assertEqual(assignment.user_id, self.leader_ar.pk)

    def test_customer_post_forbidden(self):
        self._login(self.customer)
        response = self.client.post(
            reverse('waves:section_leader_assign', args=[self.project.pk]),
            {'section': str(self.section_ar.pk), 'user': str(self.customer.pk)},
        )
        self.assertEqual(response.status_code, 403)


class TaskSectionWorkUiTests(IncrementUiTestBase):
    """Кнопки «Принять работу»/«Назначить исполнителя» и фильтр заданий."""

    def _tasks_url(self, suffix=''):
        return reverse(
            'storage:project_detail', args=[self.project.pk],
        ) + f'?tab=tasks{suffix}'

    def _task_url(self, task):
        return reverse('storage:task_detail', args=[self.project.pk, task.pk])

    def _task_to_ar(self, **kwargs):
        """Задание, у которого раздел-цель — АР (принимает leader_ar)."""
        task = self._task(source=self.section_kr, target=self.section_ar,
                          **kwargs)
        task.status = DesignTask.Status.COMPLETED
        task.save(update_fields=['status'])
        return task

    def test_leader_sees_accept_button_for_own_target_section(self):
        task = self._task_to_ar()
        self._login(self.leader_ar)
        response = self.client.get(self._task_url(task))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-role="task-section-work"')
        self.assertContains(response, 'data-role="task-accept-button"')
        self.assertContains(response, 'data-role="task-my-sections"')

    def test_leader_of_other_section_has_no_accept_button(self):
        task = self._task_to_ar()
        self._login(self.leader_kr)
        response = self.client.get(self._task_url(task))
        self.assertNotContains(response, 'data-role="task-accept-button"')

    def test_developer_has_no_section_work_block(self):
        task = self._task_to_ar()
        self._login(self.dev)
        response = self.client.get(self._task_url(task))
        self.assertNotContains(response, 'data-role="task-section-work"')

    def test_accept_button_hidden_for_open_task(self):
        task = self._task(source=self.section_kr, target=self.section_ar)
        self._login(self.leader_ar)
        response = self.client.get(self._task_url(task))
        self.assertNotContains(response, 'data-role="task-accept-button"')

    def test_accept_work_by_target_section_leader(self):
        task = self._task_to_ar()
        self._login(self.leader_ar)
        response = self.client.post(
            reverse(
                'waves:task_accept', args=[self.project.pk, task.pk],
            ),
            follow=True,
        )
        task.refresh_from_db()
        self.assertEqual(task.status, DesignTask.Status.ACCEPTED)
        self.assertEqual(task.closed_by_id, self.leader_ar.pk)
        self.assertContains(response, 'принята')

    def test_accept_work_refused_for_other_section_leader(self):
        task = self._task_to_ar()
        self._login(self.leader_kr)
        response = self.client.post(
            reverse(
                'waves:task_accept', args=[self.project.pk, task.pk],
            ),
            follow=True,
        )
        task.refresh_from_db()
        self.assertEqual(task.status, DesignTask.Status.COMPLETED)
        self.assertContains(
            response,
            'Принимать работу раздела может его руководитель группы',
        )

    def test_assignee_assigned_by_source_section_leader(self):
        task = self._task(source=self.section_ar, target=self.section_kr)
        self._login(self.leader_ar)
        response = self.client.post(
            reverse(
                'waves:task_assignee', args=[self.project.pk, task.pk],
            ),
            {'assignee': str(self.dev.pk)},
            follow=True,
        )
        task.refresh_from_db()
        self.assertEqual(task.assignee_id, self.dev.pk)
        self.assertContains(response, 'Исполнитель задания')

    def test_assignee_refused_without_rights(self):
        task = self._task(source=self.section_ar, target=self.section_kr)
        self._login(self.dev)
        response = self.client.post(
            reverse(
                'waves:task_assignee', args=[self.project.pk, task.pk],
            ),
            {'assignee': str(self.dev.pk)},
            follow=True,
        )
        task.refresh_from_db()
        self.assertIsNone(task.assignee_id)
        self.assertContains(
            response,
            'Назначать исполнителя может руководитель группы',
        )

    def test_assignee_locked_on_accepted_task(self):
        task = self._task(source=self.section_ar, target=self.section_kr)
        task.status = DesignTask.Status.ACCEPTED
        task.save(update_fields=['status'])
        self._login(self.leader_ar)
        response = self.client.post(
            reverse(
                'waves:task_assignee', args=[self.project.pk, task.pk],
            ),
            {'assignee': str(self.dev.pk)},
            follow=True,
        )
        task.refresh_from_db()
        self.assertIsNone(task.assignee_id)
        self.assertContains(
            response, 'У принятого или отменённого задания исполнитель',
        )

    def test_my_section_filter_visible_to_leader_only(self):
        self._login(self.leader_ar)
        response = self.client.get(self._tasks_url())
        self.assertContains(response, 'data-role="task-mine-filter"')

        self._login(self.dev)
        response = self.client.get(self._tasks_url())
        self.assertNotContains(response, 'data-role="task-mine-filter"')

    def test_my_section_filter_narrows_task_list(self):
        own = self._task(source=self.section_ar, target=self.section_kr,
                         title='Работа моего раздела')
        foreign = self._task(
            source=self.section_kr, target=self.section_kr,
            title='Работа чужого раздела', author=self.gip,
        )
        self._login(self.leader_ar)
        response = self.client.get(self._tasks_url('&mine=1'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, own.title)
        self.assertNotContains(response, foreign.title)

    def test_mine_filter_does_not_break_acl_without_leader_role(self):
        """``?mine=1`` без роли руководителя не расширяет чтение заданий.

        Назначение на раздел без роли профиля ``group_leader`` прав не
        даёт (доктрина «роль + назначение»): фильтр не включается, чужие
        задания раздела не показываются в обход ACL вкладки «Задания».
        """
        foreign = self._task(
            source=self.section_ar, target=self.section_kr,
            title='Работа раздела без права чтения',
        )
        UserProfile.objects.filter(user=self.leader_ar).update(
            role='developer',
        )
        self.assertFalse(
            section_work.section_tasks(self.leader_ar, self.project).exists(),
        )
        self._login(self.leader_ar)
        response = self.client.get(self._tasks_url('&mine=1'))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'data-role="task-mine-filter"')
        self.assertNotContains(response, foreign.title)


class SectionLeadersAssignmentServiceUiTests(IncrementUiTestBase):
    """Роль руководителя группы связывает назначение и права в UI."""

    def test_leader_without_profile_role_gets_no_buttons(self):
        # Роль профиля снята — назначение без роли прав не даёт.
        UserProfile.objects.filter(user=self.leader_ar).update(
            role='developer',
        )
        increment = self._increment()
        self._login(self.leader_ar)
        response = self.client.get(
            reverse('waves:increment_detail', args=[increment.pk]),
        )
        self.assertEqual(count_anchors(response, 'increment-dod-button'), 0)

    def test_project_member_without_assignment_cannot_accept(self):
        task = self._task(source=self.section_kr, target=self.section_ar)
        task.status = DesignTask.Status.COMPLETED
        task.save(update_fields=['status'])
        SectionAssignment.objects.filter(
            project=self.project, section=self.section_ar,
        ).delete()
        self._login(self.leader_ar)
        response = self.client.get(
            reverse('storage:task_detail', args=[self.project.pk, task.pk]),
        )
        self.assertNotContains(response, 'data-role="task-accept-button"')
