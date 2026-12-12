"""Доменные тесты группировки циклов по этапу — §5.3 шаг 5, §5.3.1 (пакет С5).

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.5: §5.3 шаг 5
(отнесение по пересечению дат, область по правилу OR), §5.3.1 (три строки
правила OR и приоритет ручного решения лида), §5.4 (жизненный цикл этапа).

Матрица (каждый пункт — отдельный тест):

* границы рамки: касание (``start_date == planned_end``), частичное
  пересечение, непересечение — считается только пересечение включительно;
* правило OR §5.3.1: все разделы цикла в области — относим; часть в области —
  относим; ни один — не относим;
* раздел цикла берётся из комплектов **любого** статуса, включая ``draft`` (В3);
* коды сравниваются после обрезки пробелов и без учёта регистра (В3);
* уже отнесённый цикл не переотносится (В2, §5.3 шаг 5);
* этап без плановых дат: ничего не относит и отдаёт замечание (В1);
* ``cancelled``: отвязка в ``null``, циклы не удаляются, чужие этапы целы (§5.4);
* ``accepted`` / ``closed``: новые циклы не привязываются (§5.4);
* решение лида: заполняет пустую привязку, чужой цикл не отбирает, ``detach``
  снимает (В5, В6);
* смена границ после группировки: замечание ``release_stage_frame_changed``,
  переотнесения нет (§5.4, M-1 аудита С5);
* решение лида при ``cancelled`` не применяется и не теряется молча (m-5);
* цикл без комплектов при заданной области не относится; при ``cancelled``
  свободный цикл рамки остаётся ``None`` (m-8).
"""

from datetime import date

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from storage.domain.models import (
    Company,
    Document,
    DocumentVersion,
    Project,
    Section,
    UserProfile,
)
from storage.domain.spine_models import SpineReleaseStage
from waves.domain.models import Increment, IncrementItem, Wave
from waves.domain.release_stage_grouping import (
    WARNING_DECISION_IGNORED,
    WARNING_FRAME_CHANGED,
    WARNING_FRAME_NOT_SET,
    LeadDecision,
    group_waves,
)
from waves.domain.services import create_wave

User = get_user_model()

STAGE = 'gip-stage-aaaaaaaaaaaaaaaa'
STAGE_OTHER = 'gip-stage-bbbbbbbbbbbbbbbb'

FRAME_START = date(2026, 12, 1)
FRAME_END = date(2026, 12, 31)


class WaveGroupingTestBase(TestCase):
    """Проект с разделами АР/КР, цикл-фабрика и комплекты с версиями."""

    def setUp(self):
        self.company = Company.objects.create(name='Компания С5')
        self.user = User.objects.create_user('c5-user', password='pass')
        UserProfile.objects.update_or_create(
            user=self.user,
            defaults={'role': 'admin', 'company': self.company},
        )
        self.project = Project.objects.create(
            company=self.company,
            code='C5-01',
            name='Проект С5',
            status='active',
            created_by=self.user,
        )
        self.section_ar = Section.objects.create(
            project=self.project, code='АР', name='Архитектурные решения',
            order=1,
        )
        self.section_kr = Section.objects.create(
            project=self.project, code='КР', name='Конструкции', order=2,
        )
        self.section_io = Section.objects.create(
            project=self.project, code='ИОС', name='Инженерные системы',
            order=3,
        )
        self._wave_numbers = 0

    # --- хелперы -----------------------------------------------------

    def _wave(self, start_date, end_date, goal='Цикл', increment_sections=(),
              status=None):
        self._wave_numbers += 1
        wave = Wave.objects.create(
            project=self.project,
            number=self._wave_numbers,
            goal=goal,
            start_date=start_date,
            end_date=end_date,
            created_by=self.user,
        )
        if increment_sections:
            self._increment(wave, increment_sections, status=status)
        return wave

    def _increment(self, wave, sections, status=None, number=None):
        increment = Increment.objects.create(
            project=self.project,
            wave=wave,
            number=number or (wave.pk * 100 + Increment.objects.count() + 1),
            name=f'Комплект цикла {wave.number}',
            created_by=self.user,
        )
        for section in sections:
            IncrementItem.objects.create(
                increment=increment,
                document_version=self._version(section),
            )
        return increment

    def _version(self, section):
        document = Document.objects.create(
            project=self.project,
            section=section,
            code=f'{section.code}-{Document.objects.count() + 1}',
            name=f'Документ {section.code}',
            doc_type='drawing',
            status='draft',
            created_by=self.user,
        )
        return DocumentVersion.objects.create(
            document=document,
            version_number=1,
            file=f'documents/c5-{document.code}.pdf',
            file_size=1024,
            uploaded_by=self.user,
            reason_text='Тестовая версия (фикстура С5)',
        )

    def _group(self, waves=None, **kwargs):
        kwargs.setdefault('project', self.project)
        kwargs.setdefault('external_id', STAGE)
        kwargs.setdefault('status', SpineReleaseStage.STATUS_IN_PROGRESS)
        kwargs.setdefault('planned_start_date', FRAME_START)
        kwargs.setdefault('planned_end_date', FRAME_END)
        return group_waves(**kwargs)

    def _bound(self, wave):
        wave.refresh_from_db()
        return wave.release_stage_external_id


class GroupingFrameTest(WaveGroupingTestBase):
    """Границы рамки и правило OR (§5.3 шаг 5, §5.3.1)."""

    def test_touching_border_counts_as_overlap(self):
        """Цикл, начинающийся ровно в день конца рамки, — пересечение."""
        wave = self._wave(FRAME_END, date(2027, 1, 10))
        result = self._group()
        self.assertEqual(result.grouped, (wave.pk,))
        self.assertEqual(self._bound(wave), STAGE)

    def test_partial_overlap_is_grouped(self):
        wave = self._wave(date(2026, 11, 1), FRAME_START)
        self._group()
        self.assertEqual(self._bound(wave), STAGE)

    def test_no_overlap_is_not_grouped(self):
        wave = self._wave(date(2027, 2, 1), date(2027, 3, 1))
        result = self._group()
        self.assertEqual(result.grouped, ())
        self.assertIsNone(self._bound(wave))

    def test_all_sections_in_scope(self):
        """§5.3.1 строка 1: все разделы цикла в области — относим."""
        wave = self._wave(FRAME_START, FRAME_END,
                          increment_sections=[self.section_ar])
        self._group(section_scope=['АР'])
        self.assertEqual(self._bound(wave), STAGE)

    def test_partial_sections_in_scope(self):
        """§5.3.1 строка 2: часть разделов в области — относим (OR)."""
        wave = self._wave(
            FRAME_START, FRAME_END,
            increment_sections=[self.section_ar, self.section_kr],
        )
        result = self._group(section_scope=['КР'])
        self.assertEqual(result.grouped, (wave.pk,))
        self.assertEqual(self._bound(wave), STAGE)

    def test_no_sections_in_scope(self):
        """§5.3.1 строка 3: ни один раздел цикла не в области — не относим."""
        wave = self._wave(FRAME_START, FRAME_END,
                          increment_sections=[self.section_io])
        result = self._group(section_scope=['АР'])
        self.assertEqual(result.grouped, ())
        self.assertIsNone(self._bound(wave))

    def test_draft_increment_sections_count(self):
        """В3: раздел цикла — разделы комплектов любого статуса, включая draft."""
        wave = self._wave(FRAME_START, FRAME_END)
        increment = self._increment(wave, [self.section_ar])
        self.assertEqual(increment.status, Increment.Status.DRAFT)
        self._group(section_scope=['АР'])
        self.assertEqual(self._bound(wave), STAGE)

    def test_scope_code_normalized(self):
        """В3: «АР» и « ар » — один код (обрезка пробелов, регистр не значим)."""
        wave = self._wave(FRAME_START, FRAME_END,
                          increment_sections=[self.section_ar])
        self._group(section_scope=[' ар '])
        self.assertEqual(self._bound(wave), STAGE)

    def test_null_scope_groups_all_overlapping(self):
        """Области нет — этап по всем разделам (§5.2.1)."""
        wave = self._wave(FRAME_START, FRAME_END,
                          increment_sections=[self.section_io])
        self._group(section_scope=None)
        self.assertEqual(self._bound(wave), STAGE)

    def test_wave_without_increments_not_grouped_under_scope(self):
        """m-8(а): цикл без комплектов разделов не имеет — при области не относим."""
        wave = self._wave(FRAME_START, FRAME_END)
        result = self._group(section_scope=['АР'])
        self.assertEqual(result.grouped, ())
        self.assertIsNone(self._bound(wave))


class GroupingLifecycleTest(WaveGroupingTestBase):
    """Инварианты В2, В1 и статусная часть §5.4."""

    def test_already_assigned_is_not_reassigned(self):
        """В2: цикл с непустой привязкой автоматика не трогает."""
        wave = self._wave(FRAME_START, FRAME_END)
        Wave.objects.filter(pk=wave.pk).update(release_stage_external_id=STAGE_OTHER)
        result = self._group()
        self.assertEqual(result.grouped, ())
        self.assertEqual(self._bound(wave), STAGE_OTHER)

    def test_stage_without_frame_warns_and_groups_nothing(self):
        """В1: этап без плановых дат — ничего не относим, замечание видно."""
        wave = self._wave(FRAME_START, FRAME_END)
        result = self._group(planned_start_date=None, planned_end_date=None)
        self.assertEqual(result.grouped, ())
        self.assertEqual(result.warning_list(), [WARNING_FRAME_NOT_SET])
        self.assertFalse(result.frame_applied)
        self.assertIsNone(self._bound(wave))

    def test_cancelled_detaches_to_null(self):
        """§5.4: отмена отвязывает в null, цикл не удаляется.

        Решения других этапов не затираются, и освобождённый цикл в этом же
        вызове ни к какому этапу не переотносится.
        """
        mine = self._wave(FRAME_START, FRAME_END)
        foreign = self._wave(FRAME_START, FRAME_END)
        Wave.objects.filter(pk=mine.pk).update(release_stage_external_id=STAGE)
        Wave.objects.filter(pk=foreign.pk).update(
            release_stage_external_id=STAGE_OTHER,
        )

        result = self._group(status=SpineReleaseStage.STATUS_CANCELLED)

        self.assertEqual(result.detached, (mine.pk,))
        self.assertIsNone(self._bound(mine))
        self.assertEqual(self._bound(foreign), STAGE_OTHER)
        self.assertTrue(Wave.objects.filter(pk=mine.pk).exists())

    def test_accepted_stage_does_not_bind(self):
        """§5.4: accepted — новые циклы не привязываются."""
        wave = self._wave(FRAME_START, FRAME_END,
                          increment_sections=[self.section_ar])
        result = self._group(status=SpineReleaseStage.STATUS_ACCEPTED)
        self.assertEqual(result.grouped, ())
        self.assertIsNone(self._bound(wave))

    def test_closed_stage_does_not_bind(self):
        """§5.4: closed — новые циклы не привязываются."""
        wave = self._wave(FRAME_START, FRAME_END)
        result = self._group(status=SpineReleaseStage.STATUS_CLOSED)
        self.assertEqual(result.grouped, ())
        self.assertIsNone(self._bound(wave))

    def test_cancelled_leaves_free_wave_in_frame_unbound(self):
        """m-8(б): при отмене свободный цикл рамки остаётся ``None``."""
        bound = self._wave(FRAME_START, FRAME_END)
        free = self._wave(FRAME_START, FRAME_END)
        Wave.objects.filter(pk=bound.pk).update(
            release_stage_external_id=STAGE,
        )

        result = self._group(status=SpineReleaseStage.STATUS_CANCELLED)

        self.assertEqual(result.detached, (bound.pk,))
        self.assertEqual(result.grouped, ())
        self.assertIsNone(self._bound(free))


class GroupingFrameChangeTest(WaveGroupingTestBase):
    """§5.4 «Смена границ (даты)»: рамка изменена после группировки (M-1).

    Приём с новыми плановыми датами уже сгруппированные циклы не переотносит
    (§5.4), но расхождение «границы новые, циклы по старым» обязано быть видно:
    иначе ГИП считает, что отнесение сделано по объявленной рамке.
    """

    def _group_changed_frame(self, **kwargs):
        kwargs.setdefault('planned_start_date', FRAME_START)
        kwargs.setdefault('planned_end_date', date(2027, 1, 31))
        kwargs.setdefault('previous_frame', (FRAME_START, FRAME_END))
        return self._group(**kwargs)

    def test_changed_frame_with_grouped_wave_warns(self):
        """Даты изменились, циклы уже отнесены — замечание, привязка цела."""
        wave = self._wave(FRAME_START, FRAME_END)
        self._group()
        self.assertEqual(self._bound(wave), STAGE)

        result = self._group_changed_frame()

        self.assertIn(WARNING_FRAME_CHANGED, result.warning_list())
        self.assertEqual(result.grouped, ())
        self.assertEqual(self._bound(wave), STAGE)

    def test_unchanged_frame_does_not_warn(self):
        """Тот же факт заново — рамка не менялась, замечания нет."""
        self._wave(FRAME_START, FRAME_END)
        self._group()

        result = self._group(previous_frame=(FRAME_START, FRAME_END))

        self.assertEqual(result.warning_list(), [])

    def test_first_acceptance_does_not_warn(self):
        """Первый приём: прежних дат нет, сравнивать не с чем."""
        self._wave(FRAME_START, FRAME_END)

        result = self._group()

        self.assertEqual(result.warning_list(), [])

    def test_first_acceptance_after_manual_attach_does_not_warn(self):
        """С5-1: рамки не было — ``(None, None)``, ручная привязка не «изменение».

        Запись этапа создаётся при первом приёме без дат (``apply_record``
        возвращает ``(None, None)``), а цикл мог быть отнесён лидом вручную
        до этого приёма. Приём с датами в такой ситуации объявляет «рамка
        изменена после группировки», хотя рамки не задавали ни разу — замечание
        ложное.
        """
        wave = self._wave(date(2027, 5, 1), date(2027, 6, 1))
        self._group(decision=LeadDecision(attach=(wave.pk,)))
        self.assertEqual(self._bound(wave), STAGE)

        result = self._group(previous_frame=(None, None))

        self.assertEqual(result.warning_list(), [])
        self.assertEqual(self._bound(wave), STAGE)

    def test_changed_frame_without_grouped_waves_does_not_warn(self):
        """Рамка изменилась, но циклов у этапа нет — предупреждать не о чем."""
        self._wave(date(2028, 1, 1), date(2028, 2, 1))

        result = self._group_changed_frame()

        self.assertEqual(result.warning_list(), [])

    def test_changed_frame_on_closed_stage_still_warns(self):
        """``accepted``/``closed``: новых привязок нет, но замечание видно."""
        wave = self._wave(FRAME_START, FRAME_END)
        Wave.objects.filter(pk=wave.pk).update(
            release_stage_external_id=STAGE,
        )

        result = self._group_changed_frame(
            status=SpineReleaseStage.STATUS_CLOSED,
        )

        self.assertEqual(result.warning_list(), [WARNING_FRAME_CHANGED])
        self.assertEqual(self._bound(wave), STAGE)


class GroupingLeadDecisionTest(WaveGroupingTestBase):
    """Ручное решение лида: интерфейс поверх сервиса без переделки (В5, В6)."""

    def test_manual_attach_fills_empty_binding(self):
        """Цикл вне рамки лид относит вручную."""
        wave = self._wave(date(2027, 5, 1), date(2027, 6, 1))
        result = self._group(decision=LeadDecision(attach=(wave.pk,)))
        self.assertEqual(result.grouped, (wave.pk,))
        self.assertEqual(self._bound(wave), STAGE)

    def test_manual_attach_does_not_steal_foreign_wave(self):
        """Ручное решение не отбирает цикл у другого этапа (§5.4, В6)."""
        wave = self._wave(FRAME_START, FRAME_END)
        Wave.objects.filter(pk=wave.pk).update(release_stage_external_id=STAGE_OTHER)
        result = self._group(decision=LeadDecision(attach=(wave.pk,)))
        self.assertEqual(result.grouped, ())
        self.assertEqual(result.skipped_assigned, 1)
        self.assertEqual(self._bound(wave), STAGE_OTHER)

    def test_manual_detach_is_not_regrouped(self):
        """Снятый лидом цикл в этом же вызове автоматикой не переотносится."""
        wave = self._wave(FRAME_START, FRAME_END)
        Wave.objects.filter(pk=wave.pk).update(release_stage_external_id=STAGE)
        result = self._group(decision=LeadDecision(detach=(wave.pk,)))
        self.assertEqual(result.grouped, ())
        self.assertIsNone(self._bound(wave))

    def test_empty_binding_string_counts_as_free(self):
        """Пустая строка привязки = привязки нет (поле nullable)."""
        wave = self._wave(FRAME_START, FRAME_END)
        Wave.objects.filter(pk=wave.pk).update(release_stage_external_id='')
        self._group()
        self.assertEqual(self._bound(wave), STAGE)

    def test_cancelled_ignores_decision_but_reports_it(self):
        """m-5: при отмене решение лида не применяется — и не теряется молча."""
        wave = self._wave(FRAME_START, FRAME_END)

        result = self._group(
            status=SpineReleaseStage.STATUS_CANCELLED,
            decision=LeadDecision(attach=(wave.pk,)),
        )

        self.assertEqual(result.grouped, ())
        self.assertEqual(result.warning_list(), [WARNING_DECISION_IGNORED])
        self.assertIsNone(self._bound(wave))


class GroupingLockOrderTest(WaveGroupingTestBase):
    """Порядок захвата блокировок: строка проекта — первой, затем строки циклов.

    Сверка с существующими путями записи волн (``waves.domain.services``):
    ``create_wave`` берёт ``select_for_update()`` по строке проекта
    (``_allocate_wave_number``) **до** вставки цикла; переходы статуса
    (``start_cycle`` / ``move_cycle_to_review`` / ``close_cycle``) блокируют
    только строку цикла и строку проекта не трогают; приём этапа
    (``apply_release_stage``) блокирует строку проекта первой. Группировка
    встаёт в тот же порядок «проект → циклы» — поэтому дедлока между приёмом
    этапа, созданием цикла и сменой статуса нет.

    Проверка явная, по порядку SQL: сначала ``SELECT ... FOR UPDATE`` по
    таблице проекта, только потом ``UPDATE`` по таблице циклов. Если порядок
    когда-нибудь поменяют, тест упадёт — это и есть защита от дедлока.
    """

    def _sql(self):
        with CaptureQueriesContext(connection) as captured:
            self._group()
        return [query['sql'] for query in captured.captured_queries]

    def _index_of(self, statements, needle, *, start=0):
        for index in range(start, len(statements)):
            if needle in statements[index]:
                return index
        self.fail(f'в запросах нет {needle!r}: {statements}')

    def test_grouping_locks_project_row_before_waves(self):
        wave = self._wave(FRAME_START, FRAME_END)
        statements = self._sql()

        project_table = Project._meta.db_table
        wave_table = Wave._meta.db_table
        lock_index = self._index_of(statements, 'FOR UPDATE', start=0)
        self.assertIn(
            project_table, statements[lock_index],
            'первая блокировка группировки — строка проекта',
        )
        update_index = next(
            (
                index for index, sql in enumerate(statements)
                if sql.lstrip().upper().startswith('UPDATE')
                and wave_table in sql
            ),
            None,
        )
        self.assertIsNotNone(update_index, 'привязка цикла не записана')
        self.assertLess(
            lock_index, update_index,
            'строка проекта блокируется до обновления строк циклов',
        )
        wave.refresh_from_db()
        self.assertEqual(wave.release_stage_external_id, STAGE)

    def test_grouping_does_not_lock_wave_rows_explicitly(self):
        """Циклы обновляются пачкой под блокировкой проекта, без своей блокировки.

        Явный ``FOR UPDATE`` по строкам циклов означал бы второй порядок
        захвата — источник дедлока с путём смены статуса, который держит
        строку цикла и ждёт проект.
        """
        self._wave(FRAME_START, FRAME_END)
        statements = self._sql()

        wave_table = Wave._meta.db_table
        locked_waves = [
            sql for sql in statements
            if 'FOR UPDATE' in sql and wave_table in sql
        ]
        self.assertEqual(locked_waves, [])

    def test_wave_creation_locks_project_row_first(self):
        """Существующий путь записи волн — тот же порядок (сверка, не догадка)."""
        with CaptureQueriesContext(connection) as captured:
            create_wave(
                self.user, self.project, 'Новый цикл под блокировкой проекта',
                FRAME_START, FRAME_END,
            )
        statements = [query['sql'] for query in captured.captured_queries]

        project_table = Project._meta.db_table
        wave_table = Wave._meta.db_table
        lock_index = self._index_of(statements, 'FOR UPDATE')
        self.assertIn(project_table, statements[lock_index])
        insert_index = self._index_of(statements, f'INSERT INTO "{wave_table}"')
        self.assertLess(lock_index, insert_index)
