"""Руководитель группы: приёмка работ и задания своего раздела (R22-2).

Спека 4.0, §2.2: сценарий «Руководитель группы (Иванов, АР)» —
создание задания своего раздела, приёмка выполненной работы, фильтр
«задания моего раздела». Покрывает: полную цепочку «создал → исполнил →
принял», журнал задания, негативы по чужим разделам и ролям, приёмку
ГИПом и права руководителя без назначения.

Приёмку выполняет руководитель **раздела-цели** задания — так задаёт
нормативная таблица сервисов §2.2 п. 4 («руководитель группы
раздела-цели (или ГИП/админ)»); заказчик работы (раздел-источник)
приёмку не выполняет. Расхождение этой нормы со сценарием §2.2, где
Иванов (АР) сам создаёт задание и сам его принимает, вынесено в отчёт
пакета.
"""

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.test import TestCase

from storage.domain.models import (
    Company,
    DesignTask,
    DesignTaskAttachment,
    DesignTaskStatusLog,
    Project,
    ProjectMembership,
    Section,
    UserProfile,
)
from storage.domain.services import create_task, issue_task, update_task_status

from waves.domain import section_work
from waves.domain.services import assign_section_leader

User = get_user_model()


class SectionWorkTestBase(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Компания раздела')
        self.gip = self._user('gip_sec', 'gip')
        self.dev = self._user('dev_sec', 'developer')
        self.customer = self._user('customer_sec', 'customer')
        self.checker = self._user('checker_sec', 'checker')
        self.leader_ar = self._user('leader_ar_sec', 'group_leader')
        self.leader_kr = self._user('leader_kr_sec', 'group_leader')
        self.leader_no_section = self._user('leader_none_sec', 'group_leader')

        self.project = Project.objects.create(
            company=self.company, code='SEC-1', name='Проект раздела',
            status='active', created_by=self.gip,
        )
        for user, role in (
            (self.gip, 'gip'),
            (self.dev, 'developer'),
            (self.customer, 'customer'),
            (self.checker, 'checker'),
            (self.leader_ar, 'developer'),
            (self.leader_kr, 'developer'),
            (self.leader_no_section, 'developer'),
        ):
            ProjectMembership.objects.update_or_create(
                project=self.project, user=user,
                defaults={'role_in_project': role},
            )

        self.section_ar = Section.objects.create(
            project=self.project, code='АР', name='Архитектурные решения',
            order=1,
        )
        self.section_kr = Section.objects.create(
            project=self.project, code='КР', name='Конструкции', order=2,
        )
        assign_section_leader(self.gip, self.project, self.section_ar,
                              self.leader_ar)
        assign_section_leader(self.gip, self.project, self.section_kr,
                              self.leader_kr)

    def _user(self, username, role):
        user = User.objects.create_user(username, password='pass')
        UserProfile.objects.update_or_create(
            user=user, defaults={'role': role, 'company': self.company},
        )
        return user

    def _leader_task(self, source=None, target=None, assignee=None, user=None):
        return section_work.create_section_task(
            user or self.leader_ar,
            source or self.section_ar,
            target or self.section_kr,
            title='Шифровка листов',
            description='Подготовить листы к предъявлению',
            assignee=assignee or self.dev,
        )

    def _completed_task(self):
        """Задание своего раздела, доведённое разработчиком до «Выполнено»."""
        task = self._leader_task()
        issue_task(self.leader_ar, task)
        update_task_status(self.dev, task, DesignTask.Status.IN_PROGRESS)
        DesignTaskAttachment.objects.create(
            task=task,
            kind=DesignTaskAttachment.Kind.OUTPUT,
            uploaded_by=self.dev,
        )
        update_task_status(self.dev, task, DesignTask.Status.COMPLETED)
        task.refresh_from_db()
        return task


class SectionScopeTests(SectionWorkTestBase):
    """«Мои разделы» и «задания моего раздела» — только свои."""

    def test_my_sections_for_leader(self):
        self.assertEqual(
            list(section_work.my_sections(self.leader_ar, self.project)),
            [self.section_ar],
        )
        self.assertTrue(
            section_work.has_section_assignments(self.leader_ar, self.project),
        )
        self.assertFalse(
            section_work.has_section_assignments(
                self.leader_no_section, self.project,
            ),
        )
        self.assertFalse(
            section_work.my_sections(self.leader_no_section, self.project)
            .exists(),
        )

    def test_section_tasks_only_own_section(self):
        own = self._leader_task()
        foreign = create_task(
            self.gip, self.project, self.section_kr, self.section_kr,
            title='Чужое задание', description='Не нашего раздела',
        )
        tasks = list(section_work.section_tasks(self.leader_ar, self.project))
        self.assertIn(own, tasks)
        self.assertNotIn(foreign, tasks)

    def test_section_tasks_include_incoming_work(self):
        # Задание в раздел АР из другого раздела — это работа моего раздела.
        incoming = create_task(
            self.gip, self.project, self.section_kr, self.section_ar,
            title='Задание в АР', description='От смежников',
        )
        tasks = list(section_work.section_tasks(self.leader_ar, self.project))
        self.assertIn(incoming, tasks)

    def test_section_tasks_empty_without_assignment(self):
        self._leader_task()
        self.assertFalse(
            section_work.section_tasks(
                self.leader_no_section, self.project,
            ).exists(),
        )


class CreateSectionTaskTests(SectionWorkTestBase):
    """Создание задания своего раздела — права и валидации."""

    def test_leader_creates_task_of_own_section(self):
        task = self._leader_task()
        self.assertEqual(task.source_section_id, self.section_ar.pk)
        self.assertEqual(task.target_section_id, self.section_kr.pk)
        self.assertEqual(task.status, DesignTask.Status.DRAFT)
        self.assertEqual(task.author_id, self.leader_ar.pk)
        self.assertEqual(task.assignee_id, self.dev.pk)

    def test_leader_cannot_create_task_of_foreign_section(self):
        with self.assertRaises(PermissionDenied):
            self._leader_task(source=self.section_kr)

    def test_leader_without_assignment_cannot_create(self):
        with self.assertRaises(PermissionDenied):
            self._leader_task(user=self.leader_no_section)

    def test_other_roles_cannot_create_section_task(self):
        for user in (self.dev, self.customer, self.checker, self.gip):
            with self.subTest(user=user.username):
                with self.assertRaises(PermissionDenied):
                    self._leader_task(user=user)

    def test_sections_of_other_project_rejected(self):
        other_project = Project.objects.create(
            company=self.company, code='SEC-2', name='Другой проект',
            status='active', created_by=self.gip,
        )
        other_section = Section.objects.create(
            project=other_project, code='АР', name='АР другого проекта',
            order=1,
        )
        with self.assertRaises(ValueError):
            self._leader_task(target=other_section)


class AcceptSectionWorkTests(SectionWorkTestBase):
    """Приёмка работы: свой раздел, чужая работа, роли, журнал."""

    def test_target_section_leader_accepts_work(self):
        task = self._completed_task()
        section_work.accept_section_work(self.leader_kr, task)
        task.refresh_from_db()
        self.assertEqual(task.status, DesignTask.Status.ACCEPTED)
        self.assertEqual(task.closed_by_id, self.leader_kr.pk)
        self.assertIsNotNone(task.accepted_at)

        log = DesignTaskStatusLog.objects.filter(task=task).latest('created_at')
        self.assertEqual(
            (log.old_status, log.new_status, log.changed_by_id),
            ('COMPLETED', 'ACCEPTED', self.leader_kr.pk),
        )
        self.assertEqual(
            log.comment, 'Принято руководителем группы раздела КР',
        )

    def test_leader_accepts_from_review_status(self):
        task = self._completed_task()
        update_task_status(self.gip, task, DesignTask.Status.REVIEW)
        section_work.accept_section_work(self.leader_kr, task)
        task.refresh_from_db()
        self.assertEqual(task.status, DesignTask.Status.ACCEPTED)

    def test_foreign_section_leader_cannot_accept(self):
        task = self._completed_task()
        # Раздел-источник (АР) работу не принимает: приёмка — у раздела-цели.
        with self.assertRaises(PermissionDenied):
            section_work.accept_section_work(self.leader_ar, task)
        task.refresh_from_db()
        self.assertEqual(task.status, DesignTask.Status.COMPLETED)

    def test_leader_without_assignment_cannot_accept(self):
        task = self._completed_task()
        with self.assertRaises(PermissionDenied):
            section_work.accept_section_work(self.leader_no_section, task)

    def test_gip_and_admin_can_accept(self):
        task = self._completed_task()
        section_work.accept_section_work(self.gip, task)
        task.refresh_from_db()
        self.assertEqual(task.status, DesignTask.Status.ACCEPTED)
        self.assertEqual(task.closed_by_id, self.gip.pk)
        log = DesignTaskStatusLog.objects.filter(task=task).latest('created_at')
        self.assertEqual(log.comment, '')

    def test_accept_requires_completed_status(self):
        task = self._leader_task()
        issue_task(self.leader_ar, task)
        update_task_status(self.dev, task, DesignTask.Status.IN_PROGRESS)
        with self.assertRaisesMessage(
            ValueError, 'Принять работу можно только у задания в статусе',
        ):
            section_work.accept_section_work(self.leader_kr, task)

    def test_accept_twice_rejected(self):
        task = self._completed_task()
        section_work.accept_section_work(self.leader_kr, task)
        with self.assertRaisesMessage(
            ValueError, 'Принять работу можно только у задания в статусе',
        ):
            section_work.accept_section_work(self.leader_kr, task)

    def test_customer_and_dev_cannot_accept(self):
        task = self._completed_task()
        for user in (self.customer, self.dev, self.checker, self.leader_ar):
            with self.subTest(user=user.username):
                with self.assertRaises(PermissionDenied):
                    section_work.accept_section_work(user, task)
        task.refresh_from_db()
        self.assertEqual(task.status, DesignTask.Status.COMPLETED)

    def test_can_accept_predicate_matches_service(self):
        task = self._completed_task()
        self.assertTrue(
            section_work.can_accept_section_work(self.leader_kr, task),
        )
        self.assertFalse(
            section_work.can_accept_section_work(self.leader_ar, task),
        )
        self.assertFalse(
            section_work.can_accept_section_work(self.customer, task),
        )


class SectionWorkScenarioTests(SectionWorkTestBase):
    """Сквозной сценарий спеки: задание → исполнение → приёмка."""

    def test_full_section_cycle(self):
        task = section_work.create_section_task(
            self.leader_ar,
            self.section_ar,
            self.section_kr,
            'Шифровка и штампы',
            'Подготовить листы АР к предъявлению',
            assignee=self.dev,
        )
        issue_task(self.leader_ar, task)
        update_task_status(self.dev, task, DesignTask.Status.IN_PROGRESS)
        DesignTaskAttachment.objects.create(
            task=task,
            kind=DesignTaskAttachment.Kind.OUTPUT,
            uploaded_by=self.dev,
        )
        update_task_status(self.dev, task, DesignTask.Status.COMPLETED)
        task.refresh_from_db()
        self.assertEqual(task.status, DesignTask.Status.COMPLETED)

        section_work.accept_section_work(self.leader_kr, task)
        task.refresh_from_db()
        self.assertEqual(task.status, DesignTask.Status.ACCEPTED)
        self.assertEqual(
            list(
                DesignTaskStatusLog.objects.filter(task=task)
                .order_by('created_at')
                .values_list('new_status', flat=True)
            ),
            ['ISSUED', 'IN_PROGRESS', 'COMPLETED', 'ACCEPTED'],
        )
        # Задание остаётся в выборке «моего раздела» после приёмки.
        self.assertIn(
            task, list(section_work.section_tasks(self.leader_ar, self.project)),
        )
