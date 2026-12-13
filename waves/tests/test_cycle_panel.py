"""Панель цикла Ф2.2 (R5-часть 2): burn-up, отклонение от плана, прогноз.

Покрывает то, что заявлено в шаге, и ровно то, чего в нём нет:

* burn-up по разделам считается на нескольких приёмах — накопительно по датам,
  в разрезе разделов, в единице «принятые комплекты»; непринятые комплекты в
  ряд не входят; комплект без записи журнала не получает выдуманной даты
  (``undated_accepted``), но остаётся в счётчиках; комплект, затронувший два
  раздела, учтён в каждом (правило счёта названо признаком);
* прогноз даты приёмки: при малом числе приёмок — ``insufficient_data`` без
  цифры; при достаточных данных — экстраполяция темпа с оговоркой «при
  сохранении темпа» и признаком приближения; завершённая приёмка — ``complete``;
* отклонение от плана: база — плановая дата окончания цикла (``Wave.end_date``),
  состояние ``fact`` для принятого цикла и ``forecast`` (приближение) для
  непринятого; без данных — ``insufficient_data`` без чисел; отклонения по
  объёму нет и причина названа (``not_available``), а не выдумана база;
* страница цикла рисует панель и не ломается без данных; JSON-API отдаёт те же
  величины с маркерами, а ``not_implemented`` больше не врёт про прогноз.
"""

from datetime import date, datetime

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from storage.domain.models import (
    Company,
    Document,
    DocumentVersion,
    Project,
    ProjectMembership,
    Section,
    UserProfile,
)
from waves.domain.cycle_panel import (
    MIN_FORECAST_POINTS,
    MIN_FORECAST_WINDOW_DAYS,
    cycle_panel,
    forecast,
    panel_payload,
)
from waves.domain.models import Increment, IncrementItem, IncrementStatusLog, Wave

User = get_user_model()

PLAN_END = date(2026, 12, 10)


def _at(day, hour=10):
    """Момент приёмки: локальное время проекта, чтобы дата была однозначной."""
    return timezone.make_aware(datetime(day.year, day.month, day.day, hour, 0))


class PanelTestBase(TestCase):
    """Проект с разделами АР/КР, цикл и фабрики комплектов с журналом статусов."""

    def setUp(self):
        self.company = Company.objects.create(name='Компания панели')
        self.gip = User.objects.create_user('gip_panel', password='pass')
        UserProfile.objects.update_or_create(
            user=self.gip,
            defaults={'role': 'gip', 'company': self.company},
        )
        self.project = Project.objects.create(
            company=self.company,
            code='PANEL-1',
            name='Проект панели',
            status='active',
            created_by=self.gip,
        )
        ProjectMembership.objects.update_or_create(
            project=self.project,
            user=self.gip,
            defaults={'role_in_project': 'gip'},
        )
        self.section_ar = Section.objects.create(
            project=self.project, code='АР', name='Архитектурные решения', order=1,
        )
        self.section_kr = Section.objects.create(
            project=self.project, code='КР', name='Конструкции', order=2,
        )
        self._wave_numbers = 0
        self._increment_numbers = 0
        self.wave = self._wave(date(2026, 12, 1), PLAN_END)

    # --- хелперы -----------------------------------------------------

    def _wave(self, start_date, end_date, goal='Цикл'):
        self._wave_numbers += 1
        return Wave.objects.create(
            project=self.project,
            number=self._wave_numbers,
            goal=goal,
            start_date=start_date,
            end_date=end_date,
            created_by=self.gip,
        )

    def _version(self, section):
        document = Document.objects.create(
            project=self.project,
            section=section,
            code=f'{section.code}-{Document.objects.count() + 1}',
            name=f'Документ {section.code}',
            doc_type='drawing',
            status='draft',
            created_by=self.gip,
        )
        return DocumentVersion.objects.create(
            document=document,
            version_number=1,
            file=f'documents/panel-{document.code}.pdf',
            file_size=1024,
            uploaded_by=self.gip,
            reason_text='Тестовая версия (фикстура панели)',
        )

    def _increment(self, wave=None, sections=(), status=Increment.Status.DRAFT):
        self._increment_numbers += 1
        increment = Increment.objects.create(
            project=self.project,
            wave=wave or self.wave,
            number=self._increment_numbers,
            name=f'Комплект {self._increment_numbers}',
            status=status,
            created_by=self.gip,
        )
        for section in sections:
            IncrementItem.objects.create(
                increment=increment,
                document_version=self._version(section),
            )
        return increment

    def _accept(self, increment, day, status=Increment.Status.ACCEPTED):
        """Приёмка комплекта в конкретный день — запись журнала с датой."""
        entry = IncrementStatusLog.objects.create(
            increment=increment,
            old_status=Increment.Status.PRESENTED,
            new_status=status,
            changed_by=self.gip,
        )
        IncrementStatusLog.objects.filter(pk=entry.pk).update(created_at=_at(day))
        return entry

    def _sections(self, panel):
        return {row['code']: row for row in panel['burn_up']['sections']}


class BurnUpTests(PanelTestBase):
    """Burn-up по разделам ПП № 87: накопительная динамика приёмки по датам."""

    def test_cumulative_by_section_on_several_acceptances(self):
        first_ar = self._increment(sections=[self.section_ar])
        second_ar = self._increment(sections=[self.section_ar])
        kr = self._increment(sections=[self.section_kr])
        self._increment(sections=[self.section_ar])  # черновик — не принят
        self._accept(first_ar, date(2026, 12, 1))
        self._accept(second_ar, date(2026, 12, 5))
        self._accept(kr, date(2026, 12, 3), Increment.Status.ACCEPTED_WITH_REMARKS)

        panel = cycle_panel(self.project)
        sections = self._sections(panel)

        self.assertEqual(panel['burn_up']['unit'], 'increments')
        self.assertEqual(
            panel['burn_up']['basis'], 'increment_acceptance_log',
        )
        self.assertEqual(sections['АР']['accepted_count'], 2)
        self.assertEqual(sections['АР']['increments_count'], 3)
        self.assertEqual(
            sections['АР']['series'],
            [
                {'date': date(2026, 12, 1), 'accepted': 1},
                {'date': date(2026, 12, 5), 'accepted': 2},
            ],
        )
        self.assertEqual(sections['АР']['last_accepted_date'], date(2026, 12, 5))
        self.assertEqual(sections['КР']['accepted_count'], 1)
        self.assertEqual(
            sections['КР']['series'],
            [{'date': date(2026, 12, 3), 'accepted': 1}],
        )
        # Разделы идут в порядке Section.order, а не в порядке появления.
        self.assertEqual(
            [row['code'] for row in panel['burn_up']['sections']],
            ['АР', 'КР'],
        )
        total = panel['burn_up']['total']
        self.assertEqual(total['accepted_count'], 3)
        self.assertEqual(total['increments_count'], 4)
        self.assertEqual(total['undated_accepted'], 0)
        self.assertEqual(
            total['series'],
            [
                {'date': date(2026, 12, 1), 'accepted': 1},
                {'date': date(2026, 12, 3), 'accepted': 2},
                {'date': date(2026, 12, 5), 'accepted': 3},
            ],
        )
        self.assertFalse(panel['burn_up']['sections_sum_exceeds_total'])

    def test_multi_section_increment_counts_in_each_section_once(self):
        increment = self._increment(
            sections=[self.section_ar, self.section_kr],
        )
        self._accept(increment, date(2026, 12, 2))

        panel = cycle_panel(self.project)
        sections = self._sections(panel)

        self.assertEqual(sections['АР']['accepted_count'], 1)
        self.assertEqual(sections['КР']['accepted_count'], 1)
        # ... а в общем итоге комплект один: правило счёта названо признаком.
        self.assertEqual(panel['burn_up']['total']['accepted_count'], 1)
        self.assertTrue(panel['burn_up']['sections_sum_exceeds_total'])

    def test_increment_without_section_goes_to_separate_bucket(self):
        increment = self._increment()
        self._accept(increment, date(2026, 12, 4))

        panel = cycle_panel(self.project)
        sections = panel['burn_up']['sections']

        self.assertEqual(len(sections), 1)
        self.assertIsNone(sections[0]['code'])
        self.assertEqual(sections[0]['name'], 'Без раздела')
        self.assertEqual(sections[0]['accepted_count'], 1)

    def test_not_accepted_increments_are_not_in_burn_up(self):
        draft = self._increment(sections=[self.section_ar])
        presented = self._increment(
            sections=[self.section_ar], status=Increment.Status.PRESENTED,
        )
        self._accept(presented, date(2026, 12, 6))
        # Журнал говорит «предъявлен» — текущий статус не принят.
        IncrementStatusLog.objects.filter(increment=presented).update(
            new_status=Increment.Status.PRESENTED,
        )
        Increment.objects.filter(pk=presented.pk).update(
            status=Increment.Status.PRESENTED,
        )

        panel = cycle_panel(self.project)
        section = self._sections(panel)['АР']

        self.assertEqual(section['accepted_count'], 0)
        self.assertEqual(section['series'], [])
        self.assertEqual(section['increments_count'], 2)
        self.assertEqual(panel['burn_up']['total']['accepted_count'], 0)
        self.assertEqual(draft.status, Increment.Status.DRAFT)

    def test_accepted_increment_without_journal_gets_no_invented_date(self):
        accepted = self._increment(
            sections=[self.section_ar], status=Increment.Status.ACCEPTED,
        )

        panel = cycle_panel(self.project)
        total = panel['burn_up']['total']
        section = self._sections(panel)['АР']

        self.assertEqual(total['accepted_count'], 1)
        self.assertEqual(accepted.status, Increment.Status.ACCEPTED)
        self.assertEqual(total['undated_accepted'], 1)
        self.assertEqual(total['series'], [])
        # В счётчике раздела он есть, в графике — нет: даты у него не существует.
        self.assertEqual(section['accepted_count'], 1)
        self.assertEqual(section['series'], [])
        self.assertIsNone(section['last_accepted_date'])

    def test_empty_project_has_empty_burn_up(self):
        panel = cycle_panel(self.project)
        self.assertEqual(panel['burn_up']['sections'], [])
        self.assertEqual(panel['burn_up']['total']['accepted_count'], 0)
        self.assertEqual(panel['burn_up']['total']['series'], [])


class ForecastTests(PanelTestBase):
    """Прогноз даты приёмки: экстраполяция темпа либо честный отказ."""

    def _enough_acceptances(self):
        for day in (date(2026, 12, 1), date(2026, 12, 8), date(2026, 12, 15)):
            self._accept(
                self._increment(sections=[self.section_ar]), day,
            )

    def test_insufficient_data_with_few_points(self):
        self._accept(self._increment(), date(2026, 12, 1))
        self._accept(self._increment(), date(2026, 12, 4))
        self._increment(status=Increment.Status.PRESENTED)

        panel = cycle_panel(self.project)
        result = panel['forecast']

        self.assertEqual(result['status'], 'insufficient_data')
        self.assertIsNone(result['forecast_date'])
        self.assertEqual(result['points'], 2)
        self.assertIn(str(MIN_FORECAST_POINTS), result['reason'])
        self.assertIn(str(MIN_FORECAST_WINDOW_DAYS), result['reason'])

    def test_short_window_is_insufficient_too(self):
        """Три приёмки, но окно короче порога — данных всё равно мало."""
        for day in (date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 3)):
            self._accept(self._increment(), day)
        self._increment(status=Increment.Status.PRESENTED)

        result = cycle_panel(self.project)['forecast']

        self.assertEqual(result['status'], 'insufficient_data')
        self.assertEqual(result['window_days'], 2)
        self.assertIsNone(result['forecast_date'])

    def test_extrapolates_acceptance_pace(self):
        self._enough_acceptances()
        for _ in range(3):
            self._increment(status=Increment.Status.PRESENTED)

        result = cycle_panel(self.project)['forecast']

        self.assertEqual(result['status'], 'ok')
        self.assertIs(result['approximation'], True)
        self.assertEqual(result['remaining'], 3)
        self.assertEqual(result['points'], 3)
        self.assertEqual(result['window_days'], 14)
        # Темп = (3−1)/14; остаток 3 комплекта → 21 день от 15.12.2026.
        self.assertEqual(result['pace_per_day'], 0.1429)
        self.assertEqual(result['forecast_date'], date(2027, 1, 5))
        self.assertIn('при сохранении темпа', result['note'])

    def test_complete_acceptance_is_not_a_forecast(self):
        self._enough_acceptances()

        result = cycle_panel(self.project)['forecast']

        self.assertEqual(result['status'], 'complete')
        self.assertEqual(result['forecast_date'], date(2026, 12, 15))
        self.assertIsNone(result['reason'])

    def test_no_increments_at_all(self):
        result = cycle_panel(self.project)['forecast']
        self.assertEqual(result['status'], 'no_increments')
        self.assertIsNone(result['forecast_date'])

    def test_forecast_helper_is_pure(self):
        """Порог проверяется на пустом входе — без БД и без догадок."""
        result = forecast([], remaining=5, total=5)
        self.assertEqual(result['status'], 'insufficient_data')
        self.assertIsNone(result['forecast_date'])


class PlanDeviationTests(PanelTestBase):
    """Отклонение от плана: база — плановая дата окончания цикла."""

    def _row(self, panel, wave=None):
        rows = {
            row['wave_id']: row for row in panel['plan_deviation']['cycles']
        }
        return rows[(wave or self.wave).pk]

    def test_fact_deviation_for_fully_accepted_cycle(self):
        self._accept(self._increment(sections=[self.section_ar]), date(2026, 12, 9))
        self._accept(self._increment(sections=[self.section_kr]), date(2026, 12, 12))

        panel = cycle_panel(self.project)
        row = self._row(panel)

        self.assertEqual(panel['plan_deviation']['basis'], 'wave_end_date')
        self.assertEqual(row['state'], 'fact')
        self.assertEqual(row['plan_date'], PLAN_END)
        self.assertEqual(row['actual_date'], date(2026, 12, 12))
        self.assertEqual(row['deviation_days'], 2)
        self.assertFalse(row['approximation'])

    def test_fact_deviation_can_be_negative(self):
        self._accept(self._increment(), date(2026, 12, 6))

        row = self._row(cycle_panel(self.project))

        self.assertEqual(row['state'], 'fact')
        self.assertEqual(row['deviation_days'], -4)

    def test_forecast_deviation_is_marked_as_approximation(self):
        for day in (date(2026, 12, 1), date(2026, 12, 8), date(2026, 12, 12)):
            self._accept(self._increment(), day)
        self._increment(status=Increment.Status.PRESENTED)

        row = self._row(cycle_panel(self.project))

        self.assertEqual(row['state'], 'forecast')
        self.assertIs(row['approximation'], True)
        self.assertIsNotNone(row['forecast_date'])
        self.assertEqual(
            row['deviation_days'],
            (row['forecast_date'] - PLAN_END).days,
        )
        self.assertIsNone(row['actual_date'])

    def test_insufficient_data_gives_no_number(self):
        self._accept(self._increment(), date(2026, 12, 5))
        self._increment(status=Increment.Status.PRESENTED)

        row = self._row(cycle_panel(self.project))

        self.assertEqual(row['state'], 'insufficient_data')
        self.assertIsNone(row['deviation_days'])
        self.assertIsNone(row['forecast_date'])
        self.assertTrue(row['reason'])

    def test_cycle_without_increments_has_no_deviation(self):
        row = self._row(cycle_panel(self.project))
        self.assertEqual(row['state'], 'no_increments')
        self.assertIsNone(row['deviation_days'])

    def test_volume_deviation_is_refused_with_reason(self):
        panel = cycle_panel(self.project)
        fields = {
            row['field']: row['reason']
            for row in panel['plan_deviation']['not_available']
        }

        self.assertIn('planned_norm_hours_volume', fields)
        # Плановый объём в СОД теперь **хранится** (ввод — руководитель
        # раздела, `storage.domain.services.plan_volume`), поэтому строка
        # снимается, как только план введён. Здесь плана нет — строка на месте,
        # но причина называет именно это состояние, а не прежнее «не хранится».
        self.assertIn('не введён', fields['planned_norm_hours_volume'])
        self.assertIn('norm_hours_by_section', fields)
        self.assertIn('stage_plan_deviation', fields)
        # База названа, а не подразумевается.
        self.assertEqual(
            panel['plan_deviation']['plan_label'],
            'плановая дата окончания цикла (Wave.end_date)',
        )


class PanelPayloadTests(PanelTestBase):
    """JSON-представление: даты строками, маркеры на месте."""

    def test_dates_are_iso_strings(self):
        increment = self._increment(sections=[self.section_ar])
        self._accept(increment, date(2026, 12, 2))
        self._increment(status=Increment.Status.PRESENTED)

        payload = panel_payload(cycle_panel(self.project))

        self.assertEqual(
            payload['burn_up']['sections'][0]['series'],
            [{'date': '2026-12-02', 'accepted': 1}],
        )
        self.assertEqual(
            payload['burn_up']['total']['last_accepted_date'], '2026-12-02',
        )
        self.assertEqual(
            payload['plan_deviation']['cycles'][0]['plan_date'],
            '2026-12-10',
        )
        self.assertEqual(
            payload['forecast']['status'], 'insufficient_data',
        )
        self.assertTrue(payload['not_available'])


class CyclePanelUiTests(PanelTestBase):
    """Страница цикла: панель видна и не ломается без данных."""

    def _page(self):
        self.client.force_login(self.gip)
        url = reverse('storage:project_detail', args=[self.project.pk])
        return self.client.get(url + '?tab=cycles')

    def test_panel_renders_without_any_data(self):
        response = self._page()

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-role="cycle-panel"')
        self.assertContains(response, 'data-role="cycle-burnup"')
        self.assertContains(response, 'единица: принятые комплекты')
        self.assertContains(response, 'data-role="cycle-forecast-empty"')
        self.assertContains(response, 'data-role="cycle-plan-basis"')
        self.assertContains(response, 'data-role="cycle-not-available"')

    def test_panel_shows_burn_up_and_insufficient_forecast(self):
        increment = self._increment(sections=[self.section_ar])
        self._accept(increment, date(2026, 12, 2))
        self._increment(status=Increment.Status.PRESENTED)

        response = self._page()

        self.assertContains(response, 'data-role="cycle-burnup-row"')
        self.assertContains(response, 'АР')
        self.assertContains(response, 'data-role="cycle-forecast-insufficient"')
        self.assertContains(response, 'недостаточно данных')
        # Состояние отклонения видно в строке цикла: здесь данных на прогноз
        # мало, поэтому — «нет данных», а не выдуманная цифра.
        self.assertContains(response, 'data-role="wave-plan-deviation')
        self.assertContains(response, 'отклонение: нет данных')

    def test_panel_shows_forecast_with_approximation_marker(self):
        for day in (date(2026, 12, 1), date(2026, 12, 8), date(2026, 12, 15)):
            self._accept(self._increment(), day)
        self._increment(status=Increment.Status.PRESENTED)

        response = self._page()

        self.assertContains(response, 'data-role="cycle-forecast-date"')
        self.assertContains(response, 'data-role="cycle-forecast-approximation"')
        self.assertContains(response, 'при сохранении темпа')


class CycleSpeedApiPanelTests(PanelTestBase):
    """JSON-API скорости отдаёт панель, а ``not_implemented`` больше не врёт."""

    def _api(self):
        self.client.force_login(self.gip)
        url = reverse('storage:cycle_speed_api', args=[self.project.pk])
        return self.client.get(url).json()

    def test_api_carries_panel_with_markers(self):
        increment = self._increment(sections=[self.section_ar])
        self._accept(increment, date(2026, 12, 2))
        self._increment(status=Increment.Status.PRESENTED)

        payload = self._api()

        self.assertEqual(payload['burn_up']['unit'], 'increments')
        self.assertEqual(
            payload['burn_up']['total']['accepted_count'], 1,
        )
        self.assertEqual(
            payload['burn_up']['total']['series'],
            [{'date': '2026-12-02', 'accepted': 1}],
        )
        self.assertEqual(
            payload['forecast']['status'], 'insufficient_data',
        )
        self.assertEqual(
            payload['plan_deviation']['basis'], 'wave_end_date',
        )
        self.assertTrue(payload['plan_deviation']['not_available'])
        # Прогноз и отклонение реализованы — «не реализовано» про них больше нет.
        self.assertEqual(payload['not_implemented'], ['task_level_acceptance'])
