"""Контрактные тесты отчёта о покрытии разделов (§5.8, §5.8.1) — пакет С13.

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.5: §5.8 (пять
обязательных полей конверта К3: ``coverage_applied``, ``section_scope``,
``section_coverage[]``, ``uncovered_sections[]``, ``out_of_scope_waves``),
§5.8.1 (правила счёта 1–6: ``has_gap`` ⇔ ``increments_count == 0``; сумма
строк может превышать итог этапа; покрытие входит в ``payload_version``;
``uncovered_sections`` = множество ``has_gap``; покрытие не хранится; раздел,
вышедший из области, виден как ``out_of_scope_waves``), §5.3.1 (правило OR для
мультираздельного цикла и приоритет ручного отнесения), §5.4 (смена области —
новая версия этапа без переотнесения циклов).

Модуль отдельный от ``test_k3_sets_api.py`` по правилу репозитория «файл
≤ 800 строк»; окружение и фабрики берутся из базовых классов пакетов К2/К3 —
второй фикстуры не заводится.
"""

from external_api.tests.test_k3_sets_api import STAGE_ID, STAGE_ID_2, K3TestBase
from storage.domain.models import Section
from storage.domain.services.section_lifecycle import SECTION_REMOVED, remove_section
from storage.domain.spine_models import SpineReleaseStage
from waves.domain.models import Increment, IncrementItem, IncrementStatusLog


def assert_coverage_invariant(case, body):
    """Инвариант §5.8.1 правила 4: ``uncovered_sections`` ≡ коды с ``has_gap``.

    Проверка вынесена функцией, чтобы её можно было **предъявить сломанной**:
    тест ``CoverageInvariantTests.test_checker_detects_desync`` подаёт
    в неё рассогласованное тело и требует отказа. Так «тест на инвариант» —
    это не сравнение двух полей одного и того же расчёта, а действующая
    проверка: рассинхрон в коде (или подмена одного из полей) её роняет.
    """
    if not body['coverage_applied']:
        case.assertIsNone(body['section_coverage'])
        case.assertIsNone(body['section_scope'])
        case.assertEqual(body['uncovered_sections'], [])
        return

    rows = body['section_coverage']
    gaps = {row['code'] for row in rows if row['has_gap']}
    case.assertEqual(
        set(body['uncovered_sections']),
        gaps,
        'uncovered_sections обязан совпадать с множеством code, где has_gap',
    )
    case.assertEqual(
        len(body['uncovered_sections']),
        len(set(body['uncovered_sections'])),
        'uncovered_sections не должен содержать дублей',
    )
    for row in rows:
        case.assertEqual(
            row['has_gap'],
            row['increments_count'] == 0,
            f'has_gap разошёлся с increments_count у раздела {row["code"]}',
        )


class CoverageTestBase(K3TestBase):
    """Этап с заданной областью плюс сверка пяти полей покрытия (§5.8)."""

    def stage_with_scope(self, scope, external_id=STAGE_ID):
        """Область этапа: ``section_scope`` — реквизит записи этапа (§5.2).

        Запись этапа создана базовым классом (``section_scope=None``); здесь она
        получает область так же, как это делает приём К2 (upsert того же
        ``external_id`` — второй этап не заводится, §7.1).
        """
        stage = SpineReleaseStage.objects.get(
            project=self.project, external_id=external_id,
        )
        stage.section_scope = scope
        stage.save(update_fields=['section_scope'])
        return stage

    def body(self, external_id=STAGE_ID):
        response = self.get(external_id=external_id)
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        assert_coverage_invariant(self, body)
        return body

    def row_of(self, body, code):
        for row in body['section_coverage'] or ():
            if row['code'] == code:
                return row
        self.fail(f'раздел {code!r} отсутствует в section_coverage')

    def gap_codes_from_db(self, scope, external_id=STAGE_ID):
        """Независимый пересчёт «раздел без отгрузки» прямо по БД.

        Считается по ``IncrementItem`` (состав комплектов) и привязке цикла к
        этапу — то есть **не** из полей ответа: иначе проверка инварианта
        сравнивала бы расчёт с самим собой и рассинхрон не ловила бы.
        """
        codes = set()
        for code in scope:
            section = Section.objects.get(project=self.project, code=code)
            items = IncrementItem.objects.filter(
                increment__project=self.project,
                increment__wave__release_stage_external_id=external_id,
                document_version__document__section=section,
            )
            if not items.exists():
                codes.add(code)
        return codes


class CoverageNotAppliedTests(CoverageTestBase):
    """``coverage_applied=false``: область не ограничена (§5.8)."""

    def test_scope_null_gives_null_coverage(self):
        self.stage_with_scope(None)
        wave = self._wave(sections=[self.section_ar])
        self.bind(wave)

        body = self.body()

        self.assertFalse(body['coverage_applied'])
        self.assertIsNone(body['section_scope'])
        self.assertIsNone(body['section_coverage'])
        self.assertEqual(body['uncovered_sections'], [])
        self.assertEqual(body['out_of_scope_waves'], 0)

    def test_all_five_fields_present(self):
        self.stage_with_scope(None)

        body = self.body()

        for field in (
            'coverage_applied', 'section_scope', 'section_coverage',
            'uncovered_sections', 'out_of_scope_waves',
        ):
            self.assertIn(field, body, f'поле {field} обязательно (§5.8)')


class CoverageRowsTests(CoverageTestBase):
    """Строка ``section_coverage[]`` и правила счёта (§5.8.1)."""

    def test_scope_is_echoed_normalized(self):
        """Эхо — нормализованное и дедуплицированное, а не присланное (§5.8)."""
        self.stage_with_scope(['АР', ' ар ', 'АР'])

        body = self.body()

        self.assertTrue(body['coverage_applied'])
        self.assertEqual(body['section_scope'], ['АР'])

    def test_rows_ordered_by_section_order(self):
        """Порядок строк — ``order`` из К0-a, а не порядок области (§5.8)."""
        self.stage_with_scope(['ТХ', 'КР', 'АР'])

        body = self.body()

        self.assertEqual(
            [row['code'] for row in body['section_coverage']],
            list(
                Section.objects
                .filter(project=self.project, code__in=['АР', 'КР', 'ТХ'])
                .order_by('order')
                .values_list('code', flat=True)
            ),
        )

    def test_section_without_increments_is_gap(self):
        """Раздел в области без комплектов → ``has_gap`` и ``uncovered`` (§5.8.1 п. 1)."""
        self.stage_with_scope(['АР', 'КР'])
        wave = self._wave(sections=[self.section_ar])
        self.bind(wave)

        body = self.body()
        row = self.row_of(body, 'КР')

        self.assertEqual(row['increments_count'], 0)
        self.assertEqual(row['waves_count'], 0)
        self.assertTrue(row['has_gap'])
        self.assertEqual(body['uncovered_sections'], ['КР'])
        self.assertEqual(body['uncovered_sections'], sorted(body['uncovered_sections']))

    def test_covered_section_counters(self):
        self.stage_with_scope(['АР', 'КР'])
        wave = self._wave(sections=[self.section_ar])
        self.bind(wave)
        increment = Increment.objects.get(wave=wave)

        row = self.row_of(self.body(), 'АР')

        self.assertEqual(row['waves_count'], 1)
        self.assertEqual(row['increments_count'], 1)
        self.assertEqual(row['accepted_count'], 0)
        self.assertFalse(row['has_gap'])
        self.assertEqual(row['section_state'], Section.STATE_ACTIVE)
        self.assertEqual(row['code'], 'АР')
        self.assertIn(increment.number, [
            item['number'] for item in self.body()['increments']
        ])

    def test_accepted_count_uses_status_log(self):
        """``accepted_count`` — статусы ``accepted``/``accepted_with_remarks`` (§5.8.1)."""
        self.stage_with_scope(['АР'])
        wave = self._wave(sections=[self.section_ar])
        self.bind(wave)
        increment = Increment.objects.get(wave=wave)
        IncrementStatusLog.objects.create(
            increment=increment,
            old_status=Increment.Status.PRESENTED,
            new_status=Increment.Status.ACCEPTED_WITH_REMARKS,
            changed_by=self.admin,
        )

        row = self.row_of(self.body(), 'АР')

        self.assertEqual(row['increments_count'], 1)
        self.assertEqual(row['accepted_count'], 1)

    def test_accepted_count_takes_last_log_entry(self):
        """Журнал — история: считается последняя запись комплекта (§5.8.1)."""
        self.stage_with_scope(['АР'])
        wave = self._wave(sections=[self.section_ar])
        self.bind(wave)
        increment = Increment.objects.get(wave=wave)
        IncrementStatusLog.objects.create(
            increment=increment,
            old_status=Increment.Status.PRESENTED,
            new_status=Increment.Status.ACCEPTED,
            changed_by=self.admin,
        )
        IncrementStatusLog.objects.create(
            increment=increment,
            old_status=Increment.Status.ACCEPTED,
            new_status=Increment.Status.REJECTED,
            changed_by=self.admin,
        )

        row = self.row_of(self.body(), 'АР')

        self.assertEqual(row['accepted_count'], 0)

    def test_archived_section_in_scope_marked_archived(self):
        """Архивный раздел в области — виден сразу (§5.8.1)."""
        self.stage_with_scope(['АР', 'ТХ'])
        wave = self._wave(sections=[self.section_archived])
        self.bind(wave)

        row = self.row_of(self.body(), 'ТХ')

        self.assertEqual(row['section_state'], Section.STATE_ARCHIVED)
        self.assertEqual(row['increments_count'], 1)
        self.assertFalse(row['has_gap'])

    def test_archived_section_without_increments_is_gap(self):
        self.stage_with_scope(['ТХ'])

        body = self.body()

        self.assertEqual(body['uncovered_sections'], ['ТХ'])


class CoverageMissingStateTests(CoverageTestBase):
    """Третье состояние ``section_state="missing"`` (дополнение 2.6 № 2, `К3-4`).

    Сценарий достижим и без обхода контракта: пустой раздел (без документов и
    назначений) удаляется **физически** — `remove_section()` держит §3.5, —
    а код остаётся в `section_scope` этапа, потому что приём К2 был раньше.
    До `К3-4` снимок подставлял такому коду `archived`, то есть сообщал
    состояние, которого не наблюдал (§2.3, «честное отсутствие»).

    Матрица: раздела нет → `missing` + WARNING в лог (один на снимок, с кодом
    раздела и проектом); существующий раздел по-прежнему отдаёт `active` либо
    `archived`; порядок строки (в конец) и арифметика покрытия не меняются;
    инвариант «`uncovered_sections` ≡ множество `has_gap`» держится.
    """

    LOGGER_NAME = 'waves.domain.k3_sets'

    def drop_section(self, section):
        """Физическое удаление пустого раздела — через сервис, а не мимо него."""
        self.assertEqual(remove_section(section), SECTION_REMOVED)
        self.assertFalse(Section.objects.filter(pk=section.pk).exists())

    def test_missing_section_reported_as_missing_with_warning(self):
        """Код в области, раздела нет → ``missing``, а не подставленный `archived`."""
        self.stage_with_scope(['АР', 'КР'])
        wave = self._wave(sections=[self.section_ar])
        self.bind(wave)
        self.drop_section(self.section_kr)

        with self.assertLogs(self.LOGGER_NAME, level='WARNING') as logs:
            body = self.body()

        self.assertEqual(self.row_of(body, 'КР')['section_state'], 'missing')
        self.assertIn('КР', logs.output[0], 'код раздела обязан быть в логе')
        self.assertIn(self.project.code, logs.output[0], 'проект обязан быть в логе')

    def test_missing_row_goes_last_and_stays_gap(self):
        """Порядок строки и арифметика прежние: `missing` — не «покрыто»."""
        self.stage_with_scope(['АР', 'КР', 'ТХ'])
        wave = self._wave(sections=[self.section_ar])
        self.bind(wave)
        self.drop_section(self.section_kr)

        with self.assertLogs(self.LOGGER_NAME, level='WARNING'):
            body = self.body()

        codes = [row['code'] for row in body['section_coverage']]
        self.assertEqual(codes[-1], 'КР', 'исчезнувший раздел — в конце списка')
        row = self.row_of(body, 'КР')
        self.assertEqual(row['increments_count'], 0)
        self.assertEqual(row['waves_count'], 0)
        self.assertEqual(row['accepted_count'], 0)
        self.assertTrue(row['has_gap'])
        self.assertEqual(
            body['uncovered_sections'], ['ТХ', 'КР'],
            'uncovered_sections — ровно коды с has_gap (§5.8.1 п. 4), '
            'в порядке строк покрытия',
        )
        present = self.row_of(body, 'АР')
        self.assertFalse(present['has_gap'])
        self.assertEqual(present['increments_count'], 1)
        self.assertEqual(present['section_state'], Section.STATE_ACTIVE)

    def test_archived_and_missing_are_distinguishable(self):
        """Наличие раздела — `archived`, отсутствие — `missing`: это разные факты."""
        self.stage_with_scope(['АР', 'ТХ', 'КР'])
        wave = self._wave(sections=[self.section_archived])
        self.bind(wave)
        self.drop_section(self.section_kr)

        with self.assertLogs(self.LOGGER_NAME, level='WARNING'):
            body = self.body()

        self.assertEqual(
            self.row_of(body, 'ТХ')['section_state'], Section.STATE_ARCHIVED,
        )
        self.assertEqual(self.row_of(body, 'КР')['section_state'], 'missing')

    def test_warning_is_one_per_snapshot(self):
        """Два исчезнувших раздела — одна запись в логе, оба кода в ней."""
        self.stage_with_scope(['АР', 'КР', 'ТХ'])
        self.drop_section(self.section_kr)
        self.drop_section(self.section_archived)

        with self.assertLogs(self.LOGGER_NAME, level='WARNING') as logs:
            body = self.body()

        warns = [line for line in logs.output if 'missing' in line]
        self.assertEqual(len(warns), 1, logs.output)
        self.assertIn('КР', warns[0])
        self.assertIn('ТХ', warns[0])
        self.assertEqual(
            {
                row['code'] for row in body['section_coverage']
                if row['section_state'] == 'missing'
            },
            {'КР', 'ТХ'},
        )


class CoverageOrRuleTests(CoverageTestBase):
    """Правило OR §5.3.1 и учёт с пересечениями (§5.8.1 п. 2)."""

    def test_multisection_wave_counted_in_each_section(self):
        self.stage_with_scope(['АР', 'КР'])
        wave = self._wave(sections=[self.section_ar, self.section_kr])
        self.bind(wave)

        body = self.body()

        for code in ('АР', 'КР'):
            row = self.row_of(body, code)
            self.assertEqual(row['waves_count'], 1)
            self.assertEqual(row['increments_count'], 1)
            self.assertFalse(row['has_gap'])
        self.assertEqual(body['uncovered_sections'], [])

    def test_sum_of_rows_exceeds_stage_increments(self):
        """Сумма строк может превышать итог этапа — итоги суммированием не выводятся."""
        self.stage_with_scope(['АР', 'КР'])
        wave = self._wave(sections=[self.section_ar, self.section_kr])
        self.bind(wave)

        body = self.body()

        total = sum(row['increments_count'] for row in body['section_coverage'])
        self.assertEqual(total, 2)
        self.assertGreater(total, len(body['increments']))
        self.assertEqual(len(body['increments']), 1)

    def test_two_increments_of_one_wave(self):
        """Комплекты одного цикла в разных разделах считаются в свои строки."""
        self.stage_with_scope(['АР', 'КР'])
        wave = self._wave(sections=[self.section_ar])
        self._increment(wave, [self.section_kr])
        self.bind(wave)

        body = self.body()

        self.assertEqual(self.row_of(body, 'АР')['increments_count'], 1)
        self.assertEqual(self.row_of(body, 'КР')['increments_count'], 1)
        self.assertEqual(self.row_of(body, 'АР')['waves_count'], 1)
        self.assertEqual(self.row_of(body, 'КР')['waves_count'], 1)


class CoverageOutOfScopeTests(CoverageTestBase):
    """Циклы вне области не отвязываются, а диагностируются (§5.3.1, §5.8)."""

    def test_manual_binding_outside_scope_counted(self):
        self.stage_with_scope(['АР'])
        wave = self._wave(sections=[self.section_kr])
        self.bind(wave)

        body = self.body()

        self.assertEqual(body['out_of_scope_waves'], 1)
        # Комплект вне области остаётся в снимке: скрытого удаления нет (§5.6).
        self.assertEqual(len(body['increments']), 1)
        # И область при этом не покрыта — расхождение видно (§5.8.1 п. 6).
        self.assertEqual(body['uncovered_sections'], ['АР'])

    def test_partially_covered_wave_is_not_out_of_scope(self):
        """Правило OR: часть разделов в области — цикл внутри выпуска (§5.3.1)."""
        self.stage_with_scope(['АР'])
        wave = self._wave(sections=[self.section_ar, self.section_kr])
        self.bind(wave)

        body = self.body()

        self.assertEqual(body['out_of_scope_waves'], 0)
        self.assertEqual(self.row_of(body, 'АР')['waves_count'], 1)

    def test_wave_of_other_stage_not_counted(self):
        self.stage_with_scope(['АР'])
        wave = self._wave(sections=[self.section_kr])
        self.bind(wave, STAGE_ID_2)

        body = self.body()

        self.assertEqual(body['out_of_scope_waves'], 0)

    def test_wave_without_increments_not_blamed(self):
        """Цикл этапа без комплектов разделов не имеет — обвинять не в чем."""
        self.stage_with_scope(['АР'])
        wave = self._wave(sections=())
        self.bind(wave)

        body = self.body()

        self.assertEqual(body['out_of_scope_waves'], 0)


class CoverageInvariantTests(CoverageTestBase):
    """Инвариант §5.8.1 п. 4 — и способность проверки падать при рассинхроне."""

    def test_uncovered_matches_independent_recount(self):
        self.stage_with_scope(['АР', 'КР', 'ТХ'])
        wave = self._wave(sections=[self.section_ar])
        self.bind(wave)

        body = self.body()

        self.assertEqual(
            set(body['uncovered_sections']),
            self.gap_codes_from_db(['АР', 'КР', 'ТХ']),
        )
        self.assertEqual(
            {row['code'] for row in body['section_coverage'] if row['has_gap']},
            self.gap_codes_from_db(['АР', 'КР', 'ТХ']),
        )

    def test_checker_detects_desync_missing_uncovered(self):
        """Расчёт забыл непокрытый раздел → проверка обязана упасть."""
        body = {
            'coverage_applied': True,
            'section_scope': ['АР'],
            'section_coverage': [
                {
                    'code': 'АР', 'section_state': 'active', 'waves_count': 0,
                    'increments_count': 0, 'accepted_count': 0, 'has_gap': True,
                },
            ],
            'uncovered_sections': [],
        }

        with self.assertRaises(AssertionError):
            assert_coverage_invariant(self, body)

    def test_checker_detects_desync_extra_uncovered(self):
        """Лишний код в ``uncovered_sections`` → проверка обязана упасть."""
        body = {
            'coverage_applied': True,
            'section_scope': ['АР', 'КР'],
            'section_coverage': [
                {
                    'code': 'АР', 'section_state': 'active', 'waves_count': 1,
                    'increments_count': 1, 'accepted_count': 0, 'has_gap': False,
                },
                {
                    'code': 'КР', 'section_state': 'active', 'waves_count': 0,
                    'increments_count': 0, 'accepted_count': 0, 'has_gap': True,
                },
            ],
            'uncovered_sections': ['АР', 'КР'],
        }

        with self.assertRaises(AssertionError):
            assert_coverage_invariant(self, body)

    def test_checker_detects_has_gap_inconsistency(self):
        """``has_gap`` разошёлся с ``increments_count`` → проверка обязана упасть."""
        body = {
            'coverage_applied': True,
            'section_scope': ['АР'],
            'section_coverage': [
                {
                    'code': 'АР', 'section_state': 'active', 'waves_count': 1,
                    'increments_count': 1, 'accepted_count': 0, 'has_gap': True,
                },
            ],
            'uncovered_sections': ['АР'],
        }

        with self.assertRaises(AssertionError):
            assert_coverage_invariant(self, body)


class CoverageVersionTests(CoverageTestBase):
    """Покрытие входит в ``payload_version`` снимка (§5.8.1 п. 3, §7.1)."""

    def test_version_changes_when_scope_changes(self):
        stage = self.stage_with_scope(['АР', 'КР'])
        wave = self._wave(sections=[self.section_ar])
        self.bind(wave)
        before = self.body()['payload_version']

        stage.section_scope = ['АР']
        stage.save(update_fields=['section_scope'])
        after = self.body()['payload_version']

        self.assertNotEqual(before, after)
        self.assertEqual(self.body()['section_scope'], ['АР'])

    def test_version_stable_without_changes(self):
        self.stage_with_scope(['АР'])

        self.assertEqual(
            self.body()['payload_version'],
            self.body()['payload_version'],
        )


class CoverageNoWriteTests(CoverageTestBase):
    """Покрытие не хранится: чтение ничего не пишет (§5.8.1 п. 5)."""

    def test_reading_coverage_persists_nothing(self):
        self.stage_with_scope(['АР', 'КР'])
        wave = self._wave(sections=[self.section_ar])
        self.bind(wave)
        counts = (
            Section.objects.count(),
            Increment.objects.count(),
            IncrementItem.objects.count(),
            IncrementStatusLog.objects.count(),
        )

        self.body()

        self.assertEqual(
            counts,
            (
                Section.objects.count(),
                Increment.objects.count(),
                IncrementItem.objects.count(),
                IncrementStatusLog.objects.count(),
            ),
        )
