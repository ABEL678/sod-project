"""Сервисы контура циклов (спека 4.0, §2.1 п. 4 и п. 6).

Покрывает: create_wave (пустая цель, даты, нумерация после удаления,
пересечение дат), статусную машину и запись WaveStatusLog, защиту от
смены статуса в обход сервисов, assign_task (права и границы проекта),
assign_section_leader (is_gap только АР, уникальность на раздел),
is_section_leader и матрицу прав роли «Руководитель группы»
(действует только в назначенных разделах).
"""

from datetime import date
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.db.utils import IntegrityError
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from storage.domain.models import (
    Company,
    DesignTask,
    Project,
    ProjectMembership,
    Section,
    SectionAssignment,
    UserProfile,
)
from storage.domain.services import (
    check_read_permission,
    check_write_permission,
    check_zone_permission,
    create_task,
    update_task_status,
)

from waves.domain.models import Wave, WaveStatusLog
from waves.domain.services import (
    assign_section_leader,
    assign_task,
    can_view_cycles,
    close_cycle,
    create_wave,
    is_section_leader,
    list_project_waves,
    move_cycle_to_review,
    remove_planned_cycle,
    remove_section_leader,
    start_cycle,
    waves_for_task_assignment,
)

User = get_user_model()

TODAY = date(2026, 12, 8)


class WaveServiceTestBase(TestCase):
    """Фикстуры: компания, проект, ГИП, разработчик, заказчик, чужая компания."""

    def setUp(self):
        self.company = Company.objects.create(name='Компания циклов')
        self.other_company = Company.objects.create(name='Чужая компания')

        self.gip = User.objects.create_user('gip_wave', password='pass')
        self._profile(self.gip, 'gip')
        self.admin = User.objects.create_superuser('admin_wave', 'aw@a.ru', 'pass')
        self.dev = User.objects.create_user('dev_wave', password='pass')
        self._profile(self.dev, 'developer')
        self.customer = User.objects.create_user('customer_wave', password='pass')
        self._profile(self.customer, 'customer')
        self.leader = User.objects.create_user('leader_wave', password='pass')
        self._profile(self.leader, 'group_leader')
        self.outsider = User.objects.create_user('outsider_wave', password='pass')
        self._profile(self.outsider, 'developer', company=self.other_company)

        self.project = Project.objects.create(
            company=self.company,
            code='WAVE-1',
            name='Проект циклов',
            status='active',
            created_by=self.gip,
        )
        ProjectMembership.objects.update_or_create(
            project=self.project, user=self.gip,
            defaults={'role_in_project': 'gip'},
        )
        for user, role in (
            (self.dev, 'developer'),
            (self.customer, 'customer'),
            (self.leader, 'developer'),
        ):
            ProjectMembership.objects.update_or_create(
                project=self.project, user=user,
                defaults={'role_in_project': role},
            )

        self.section_ar = Section.objects.create(
            project=self.project, code='АР', name='Архитектурные решения', order=1,
        )
        self.section_kr = Section.objects.create(
            project=self.project, code='КР', name='Конструкции', order=2,
        )
        self.dev.userprofile.allowed_sections.add(self.section_ar)

    def _profile(self, user, role, company=None):
        UserProfile.objects.update_or_create(
            user=user,
            defaults={'role': role, 'company': company or self.company},
        )

    def _wave(self, goal='Довести ПД раздела АР до предъявления', **kwargs):
        defaults = {
            'start_date': TODAY,
            'end_date': date(2026, 12, 14),
        }
        defaults.update(kwargs)
        return create_wave(self.gip, self.project, goal, **defaults)

    def _task(self, title='Шифровка листов'):
        return create_task(
            self.dev,
            self.project,
            self.section_ar,
            self.section_kr,
            title=title,
            description='Описание задания',
        )


class RoleGateTests(WaveServiceTestBase):
    """Предикаты прав: просмотр/управление и видимость заказчику."""

    def test_group_leader_choice_exists_in_role_choices(self):
        roles = dict(UserProfile.ROLE_CHOICES)
        self.assertIn('group_leader', roles)
        self.assertEqual(roles['group_leader'], 'Руководитель группы')

    def test_customer_does_not_see_cycles(self):
        self.assertFalse(can_view_cycles(self.customer, self.project))

    def test_gip_and_developer_see_cycles(self):
        self.assertTrue(can_view_cycles(self.gip, self.project))
        self.assertTrue(can_view_cycles(self.dev, self.project))

    def test_outsider_company_does_not_see_cycles(self):
        self.assertFalse(can_view_cycles(self.outsider, self.project))


class CreateWaveTests(WaveServiceTestBase):

    def test_create_wave_defaults_and_numbering(self):
        wave = self._wave('  Довести ПД АР  ')
        self.assertEqual(wave.number, 1)
        self.assertEqual(wave.goal, 'Довести ПД АР')
        self.assertEqual(wave.status, Wave.Status.PLANNED)
        self.assertEqual(wave.created_by_id, self.gip.pk)
        second = self._wave()
        self.assertEqual(second.number, 2)

    def test_empty_goal_rejected(self):
        with self.assertRaisesMessage(
            ValueError,
            'Цель цикла обязательна: одно предложение о том, что предъявляем',
        ):
            create_wave(
                self.gip, self.project, '   ',
                start_date=TODAY, end_date=date(2026, 12, 14),
            )
        self.assertFalse(Wave.objects.exists())

    def test_end_before_start_rejected(self):
        with self.assertRaisesMessage(
            ValueError,
            'Дата окончания не может быть раньше даты начала',
        ):
            create_wave(
                self.gip, self.project, 'Цель',
                start_date=date(2026, 12, 14),
                end_date=date(2026, 12, 8),
            )

    def test_numbering_after_removal_uses_max_plus_one(self):
        first = self._wave()
        second = self._wave()
        remove_planned_cycle(self.gip, second)
        third = self._wave()
        # Номер = max(project)+1: после удаления последнего номера он
        # освобождается (журнал цикла в PROGRESS.md фиксирует факт снятия).
        self.assertEqual(third.number, 2)
        self.assertEqual(first.number, 1)

    def test_only_gip_or_admin_creates(self):
        with self.assertRaises(PermissionDenied):
            create_wave(
                self.dev, self.project, 'Цель',
                start_date=TODAY, end_date=date(2026, 12, 14),
            )
        with self.assertRaises(PermissionDenied):
            create_wave(
                self.customer, self.project, 'Цель',
                start_date=TODAY, end_date=date(2026, 12, 14),
            )
        wave = create_wave(
            self.admin, self.project, 'Цель',
            start_date=TODAY, end_date=date(2026, 12, 14),
        )
        self.assertEqual(wave.status, Wave.Status.PLANNED)

    def test_overlap_notice_does_not_block(self):
        self._wave()
        overlapping = self._wave(
            'Второй цикл',
            start_date=date(2026, 12, 10),
            end_date=date(2026, 12, 12),
        )
        self.assertIn('№1', overlapping.date_overlap_notice)
        far = self._wave(
            'Третий цикл',
            start_date=date(2027, 1, 11),
            end_date=date(2027, 1, 17),
        )
        self.assertIsNone(far.date_overlap_notice)

    def test_overlap_shared_boundary_day_flagged(self):
        """Интервалы включительно: общий день на границе — пересечение."""
        self._wave()  # 08.12–14.12
        touching = self._wave(
            'Общий день на границе',
            start_date=date(2026, 12, 14),
            end_date=date(2026, 12, 20),
        )
        self.assertIn('№1', touching.date_overlap_notice)

    def test_overlap_adjacent_days_not_flagged(self):
        """Интервалы включительно: смежные интервалы не пересекаются."""
        self._wave()  # 08.12–14.12
        adjacent = self._wave(
            'Соседний интервал',
            start_date=date(2026, 12, 15),
            end_date=date(2026, 12, 20),
        )
        self.assertIsNone(adjacent.date_overlap_notice)

    def test_numbering_locks_project_row(self):
        """Нумерация выдаётся под SELECT … FOR UPDATE строки проекта."""
        with CaptureQueriesContext(connection) as queries:
            self._wave()
        lock_sql = [
            query['sql'] for query in queries.captured_queries
            if 'FOR UPDATE' in query['sql'].upper()
        ]
        self.assertTrue(
            any('storage_project' in sql for sql in lock_sql),
            f'Блокировка строки проекта не бралась: {lock_sql}',
        )

    def test_number_conflict_reports_clear_error(self):
        """Гонка номеров даёт ValueError, а не IntegrityError из БД."""
        existing = self._wave()
        with mock.patch(
            'waves.domain.services._allocate_wave_number',
            return_value=existing.number,
        ):
            with self.assertRaisesMessage(
                ValueError,
                'Номер цикла уже занят другим циклом проекта',
            ):
                self._wave('Конфликт номера')
        self.assertEqual(Wave.objects.count(), 1)


class StatusMachineTests(WaveServiceTestBase):

    def test_start_writes_status_log(self):
        wave = self._wave()
        start_cycle(self.gip, wave)
        self.assertEqual(wave.status, Wave.Status.IN_PROGRESS)
        log = WaveStatusLog.objects.get(wave=wave)
        self.assertEqual(log.old_status, Wave.Status.PLANNED)
        self.assertEqual(log.new_status, Wave.Status.IN_PROGRESS)
        self.assertEqual(log.changed_by_id, self.gip.pk)

    def test_start_requires_planned_status(self):
        wave = self._wave()
        start_cycle(self.gip, wave)
        with self.assertRaisesMessage(
            ValueError,
            'Запустить можно только цикл в статусе «Планируется»',
        ):
            start_cycle(self.gip, wave)

    def test_cycle_without_goal_does_not_start(self):
        wave = self._wave()
        # Повреждённая запись мимо формы создания: цель пуста в БД.
        Wave.objects.filter(pk=wave.pk).update(goal='')
        wave.refresh_from_db()
        with self.assertRaisesMessage(ValueError, 'Цель цикла обязательна'):
            start_cycle(self.gip, wave)
        wave.refresh_from_db()
        self.assertEqual(wave.status, Wave.Status.PLANNED)

    def test_start_requires_manager_rights(self):
        wave = self._wave()
        with self.assertRaises(PermissionDenied):
            start_cycle(self.dev, wave)

    def test_review_only_from_in_progress(self):
        wave = self._wave()
        with self.assertRaisesMessage(
            ValueError,
            'На ревью можно перевести только цикл в статусе «В работе»',
        ):
            move_cycle_to_review(self.gip, wave)
        start_cycle(self.gip, wave)
        move_cycle_to_review(self.gip, wave)
        self.assertEqual(wave.status, Wave.Status.REVIEW)
        self.assertEqual(
            list(
                WaveStatusLog.objects.filter(wave=wave)
                .values_list('new_status', flat=True)
            ),
            [Wave.Status.IN_PROGRESS, Wave.Status.REVIEW],
        )

    def test_close_from_review_lists_open_tasks(self):
        wave = self._wave()
        start_cycle(self.gip, wave)
        task = self._task()
        assign_task(self.gip, task, wave)
        move_cycle_to_review(self.gip, wave)
        open_tasks = close_cycle(self.gip, wave, comment='2 переносим')
        self.assertEqual(wave.status, Wave.Status.CLOSED)
        self.assertEqual([t.pk for t in open_tasks], [task.pk])
        log = WaveStatusLog.objects.filter(wave=wave).last()
        self.assertEqual(log.comment, '2 переносим')

    def test_close_requires_review(self):
        wave = self._wave()
        with self.assertRaisesMessage(
            ValueError,
            'Завершить можно только цикл в статусе «На ревью»',
        ):
            close_cycle(self.gip, wave)

    def test_status_change_outside_service_rejected(self):
        wave = self._wave()
        wave.status = Wave.Status.IN_PROGRESS
        with self.assertRaises(ValidationError):
            wave.save()
        wave.refresh_from_db()
        self.assertEqual(wave.status, Wave.Status.PLANNED)

    def test_remove_only_planned(self):
        wave = self._wave()
        start_cycle(self.gip, wave)
        with self.assertRaisesMessage(
            ValueError,
            'Снять с планирования можно только цикл в статусе «Планируется»',
        ):
            remove_planned_cycle(self.gip, wave)
        with self.assertRaises(ValidationError):
            # Savepoint: отказ приходит из транзакции удаления, поэтому
            # без atomic() тестовая транзакция была бы помечена на откат.
            with transaction.atomic():
                wave.delete()

    def test_bulk_delete_rejected_for_non_planned(self):
        """Массовое удаление (QuerySet.delete) не сносит цикл вне planned."""
        wave = self._wave()
        start_cycle(self.gip, wave)
        with self.assertRaisesMessage(
            ValidationError,
            'Снять с планирования можно только цикл в статусе «Планируется»',
        ):
            with transaction.atomic():
                Wave.objects.filter(pk=wave.pk).delete()
        self.assertTrue(Wave.objects.filter(pk=wave.pk).exists())

    def test_bulk_delete_mixed_status_deletes_nothing(self):
        """Смешанный набор статусов: отказ целиком, плановый цикл цел."""
        planned = self._wave('Плановый цикл')
        started = self._wave('Запущенный цикл')
        start_cycle(self.gip, started)
        with self.assertRaises(ValidationError):
            with transaction.atomic():
                Wave.objects.filter(
                    pk__in=[planned.pk, started.pk],
                ).delete()
        self.assertTrue(Wave.objects.filter(pk=planned.pk).exists())
        self.assertTrue(Wave.objects.filter(pk=started.pk).exists())

    def test_bulk_delete_allowed_for_planned(self):
        wave = self._wave()
        Wave.objects.filter(pk=wave.pk).delete()
        self.assertFalse(Wave.objects.filter(pk=wave.pk).exists())

    def test_stale_status_refreshed_from_db(self):
        """TOCTOU: статус в памяти устарел — решает статус в БД.

        Инстанс прочитан в planned, параллельный запрос запустил цикл.
        Проверка по ``instance.status`` пропустила бы удаление «живого»
        цикла; сигнал перечитывает статус под блокировкой строки.
        """
        wave = self._wave()
        stale = Wave.objects.get(pk=wave.pk)
        self.assertEqual(stale.status, Wave.Status.PLANNED)
        # Обходим save()-guard: имитация параллельного start_cycle.
        Wave.objects.filter(pk=wave.pk).update(
            status=Wave.Status.IN_PROGRESS,
        )
        with self.assertRaisesMessage(
            ValidationError,
            'Снять с планирования можно только цикл в статусе «Планируется»',
        ):
            with transaction.atomic():
                stale.delete()
        self.assertTrue(Wave.objects.filter(pk=wave.pk).exists())

    def test_cascade_project_delete_rejected_for_non_planned(self):
        """Каскад от Project.delete() тоже упирается в guard (pre_delete)."""
        cascade_project = Project.objects.create(
            company=self.company,
            code='WAVE-CASCADE',
            name='Проект с активным циклом',
            status='active',
            created_by=self.gip,
        )
        ProjectMembership.objects.create(
            project=cascade_project, user=self.gip, role_in_project='gip',
        )
        wave = create_wave(
            self.gip, cascade_project, 'Цель каскадного цикла',
            start_date=TODAY, end_date=date(2026, 12, 14),
        )
        start_cycle(self.gip, wave)
        with self.assertRaisesMessage(
            ValidationError,
            'Снять с планирования можно только цикл в статусе «Планируется»',
        ):
            # Savepoint: откат после отказа оставляет тестовую транзакцию
            # рабочей для проверки состояния.
            with transaction.atomic():
                cascade_project.delete()
        self.assertTrue(Wave.objects.filter(pk=wave.pk).exists())
        self.assertTrue(Project.objects.filter(pk=cascade_project.pk).exists())

    def test_cascade_project_delete_allowed_for_planned(self):
        """Законный сценарий: каскад проекта, где все циклы в planned."""
        cascade_project = Project.objects.create(
            company=self.company,
            code='WAVE-CASCADE-OK',
            name='Проект с плановым циклом',
            status='active',
            created_by=self.gip,
        )
        ProjectMembership.objects.create(
            project=cascade_project, user=self.gip, role_in_project='gip',
        )
        wave = create_wave(
            self.gip, cascade_project, 'Цель планового цикла',
            start_date=TODAY, end_date=date(2026, 12, 14),
        )
        cascade_project.delete()
        self.assertFalse(Wave.objects.filter(pk=wave.pk).exists())
        self.assertFalse(Project.objects.filter(pk=cascade_project.pk).exists())

    def test_remove_planned_returns_progress_data(self):
        wave = self._wave()
        task = self._task()
        assign_task(self.gip, task, wave)
        data = remove_planned_cycle(self.gip, wave)
        self.assertEqual(data['project'], 'WAVE-1')
        self.assertEqual(data['number'], wave.number)
        self.assertEqual(data['detached_tasks'], 1)
        self.assertFalse(Wave.objects.filter(pk=wave.pk).exists())
        task.refresh_from_db()
        self.assertIsNone(task.wave)

    def test_status_values_are_four(self):
        self.assertEqual(
            Wave.Status.values,
            ['planned', 'in_progress', 'review', 'closed'],
        )


class AssignTaskTests(WaveServiceTestBase):

    def test_assign_and_detach(self):
        wave = self._wave()
        task = self._task()
        assign_task(self.gip, task, wave)
        task.refresh_from_db()
        self.assertEqual(task.wave_id, wave.pk)
        self.assertIn(task, list(wave.design_tasks.all()))
        assign_task(self.gip, task, None)
        task.refresh_from_db()
        self.assertIsNone(task.wave_id)

    def test_wave_of_other_project_rejected(self):
        other_project = Project.objects.create(
            company=self.company, code='WAVE-2', name='Другой',
            status='active', created_by=self.gip,
        )
        ProjectMembership.objects.create(
            project=other_project, user=self.gip, role_in_project='gip',
        )
        other_wave = create_wave(
            self.gip, other_project, 'Чужой проект',
            start_date=TODAY, end_date=date(2026, 12, 14),
        )
        task = self._task()
        with self.assertRaisesMessage(
            ValueError, 'Цикл относится к другому проекту',
        ):
            assign_task(self.gip, task, other_wave)

    def test_assign_rejected_in_review_and_closed(self):
        wave = self._wave()
        start_cycle(self.gip, wave)
        move_cycle_to_review(self.gip, wave)
        task = self._task()
        with self.assertRaisesMessage(
            ValueError,
            'Привязать задание можно только к циклу в статусе '
            '«Планируется» или «В работе»',
        ):
            assign_task(self.gip, task, wave)

    def test_assign_requires_task_rights(self):
        wave = self._wave()
        task = self._task()
        no_write = User.objects.create_user('nowrite_wave', password='pass')
        self._profile(no_write, 'developer')
        ProjectMembership.objects.create(
            project=self.project, user=no_write, role_in_project='developer',
        )
        with self.assertRaises(PermissionDenied):
            assign_task(no_write, task, wave)

    def test_assignment_options_exclude_review_and_closed(self):
        planned = self._wave()
        started = self._wave(
            'В работе', start_date=date(2027, 1, 1),
            end_date=date(2027, 1, 7),
        )
        start_cycle(self.gip, started)
        closed = self._wave(
            'Завершён', start_date=date(2027, 2, 1),
            end_date=date(2027, 2, 7),
        )
        start_cycle(self.gip, closed)
        move_cycle_to_review(self.gip, closed)
        close_cycle(self.gip, closed)
        available = list(waves_for_task_assignment(self.project))
        self.assertEqual({w.pk for w in available}, {planned.pk, started.pk})


class SectionLeaderTests(WaveServiceTestBase):

    def _participant(self, username):
        user = User.objects.create_user(username, password='pass')
        self._profile(user, 'group_leader')
        ProjectMembership.objects.create(
            project=self.project, user=user, role_in_project='developer',
        )
        return user

    def test_assign_and_is_section_leader(self):
        target = self._participant('leader_ar')
        assign_section_leader(
            self.gip, self.project, self.section_ar, target,
        )
        self.assertTrue(
            is_section_leader(target, self.project, self.section_ar),
        )
        self.assertFalse(
            is_section_leader(target, self.project, self.section_kr),
        )
        self.assertFalse(
            is_section_leader(self.leader, self.project, self.section_ar),
        )

    def test_reassign_replaces_not_duplicates(self):
        first = self._participant('leader_first')
        second = self._participant('leader_second')
        assign_section_leader(
            self.gip, self.project, self.section_ar, first,
        )
        assign_section_leader(
            self.gip, self.project, self.section_ar, second,
        )
        assignments = SectionAssignment.objects.filter(
            project=self.project, section=self.section_ar,
        )
        self.assertEqual(assignments.count(), 1)
        self.assertEqual(assignments.get().user_id, second.pk)
        self.assertFalse(
            is_section_leader(first, self.project, self.section_ar),
        )

    def test_gap_only_for_architecture_section(self):
        target = self._participant('leader_gap')
        assign_section_leader(
            self.gip, self.project, self.section_ar, target, is_gap=True,
        )
        self.assertTrue(
            SectionAssignment.objects.get(
                project=self.project, section=self.section_ar,
            ).is_gap,
        )
        with self.assertRaisesMessage(
            ValueError, 'Подпись ГАП допустима только для раздела АР',
        ):
            assign_section_leader(
                self.gip, self.project, self.section_kr, target, is_gap=True,
            )
        # Модельный guard закрывает обход через админку/shell.
        with self.assertRaises(ValidationError):
            SectionAssignment.objects.create(
                project=self.project, section=self.section_kr,
                user=target, is_gap=True, created_by=self.gip,
            )

    def test_target_must_be_project_participant(self):
        with self.assertRaisesMessage(
            ValueError, 'Руководитель группы должен быть участником проекта',
        ):
            assign_section_leader(
                self.gip, self.project, self.section_ar, self.outsider,
            )

    def test_assign_requires_manager(self):
        target = self._participant('leader_perm')
        with self.assertRaises(PermissionDenied):
            assign_section_leader(
                self.dev, self.project, self.section_ar, target,
            )

    def test_remove_section_leader(self):
        target = self._participant('leader_remove')
        assign_section_leader(
            self.gip, self.project, self.section_ar, target,
        )
        self.assertTrue(
            remove_section_leader(self.gip, self.project, self.section_ar),
        )
        self.assertFalse(
            is_section_leader(target, self.project, self.section_ar),
        )
        self.assertFalse(
            remove_section_leader(self.gip, self.project, self.section_ar),
        )

    def test_assignment_without_group_leader_role_grants_nothing(self):
        """Назначение на раздел без роли прав не даёт (флаг = права).

        Админка позволяет создать SectionAssignment любому участнику,
        минуя сервис. Такой участник не должен выглядеть руководителем:
        is_section_leader и check_write_permission отвечают согласованно.
        """
        developer = User.objects.create_user('leader_no_role', password='pass')
        self._profile(developer, 'developer')
        ProjectMembership.objects.create(
            project=self.project, user=developer, role_in_project='developer',
        )
        assign_section_leader(
            self.gip, self.project, self.section_ar, developer,
        )
        self.assertTrue(
            SectionAssignment.objects.filter(
                project=self.project, section=self.section_ar,
                user=developer,
            ).exists(),
        )
        self.assertFalse(
            is_section_leader(developer, self.project, self.section_ar),
        )
        self.assertFalse(check_write_permission(developer, self.section_ar))

    def test_group_leader_has_no_rights_without_assignment(self):
        self.assertFalse(
            check_write_permission(self.leader, self.section_ar),
        )
        self.assertFalse(
            check_write_permission(self.leader, self.section_kr),
        )

    def test_group_leader_writes_only_assigned_section(self):
        assign_section_leader(
            self.gip, self.project, self.section_ar, self.leader,
        )
        self.assertTrue(check_write_permission(self.leader, self.section_ar))
        self.assertFalse(check_write_permission(self.leader, self.section_kr))
        self.assertTrue(
            check_zone_permission(
                self.leader, None, self.section_ar, zone='WIP',
            ),
        )
        self.assertFalse(
            check_zone_permission(
                self.leader, None, self.section_kr, zone='WIP',
            ),
        )
        self.assertFalse(
            check_zone_permission(
                self.leader, None, self.section_ar, zone='SHARED',
            ),
        )

    def test_group_leader_reads_projects_where_participant(self):
        document = _make_document(self)
        self.assertTrue(check_read_permission(self.leader, document))

    def test_section_assignment_unique_per_section(self):
        target = self._participant('leader_unique')
        assign_section_leader(
            self.gip, self.project, self.section_ar, target,
        )
        with self.assertRaises(IntegrityError):
            SectionAssignment.objects.create(
                project=self.project, section=self.section_ar,
                user=target, created_by=self.gip,
            )


def _make_document(testcase):
    """Документ проекта для проверки чтения (без файла: версия не нужна)."""
    from storage.domain.models import Document

    return Document.objects.create(
        project=testcase.project,
        section=testcase.section_ar,
        code='АР-01',
        name='План',
        doc_type='drawing',
        created_by=testcase.gip,
    )


class ListWavesTests(WaveServiceTestBase):

    def test_list_annotates_task_counts(self):
        wave = self._wave()
        task = self._task()
        assign_task(self.gip, task, wave)
        rows = list(list_project_waves(self.project))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].tasks_count, 1)

    def test_derived_status_matches_workflow(self):
        wave = self._wave()
        start_cycle(self.gip, wave)
        task = self._task()
        assign_task(self.gip, task, wave)
        update_task_status(
            self.dev, task, DesignTask.Status.CANCELLED, comment='не нужно',
        )
        open_tasks = close_cycle(
            self.gip,
            _advance_to_review(self.gip, wave),
        )
        self.assertEqual(open_tasks, [])


def _advance_to_review(user, wave):
    move_cycle_to_review(user, wave)
    return wave
