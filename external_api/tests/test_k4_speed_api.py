"""Контрактные тесты К4 «скорость и прогноз» (§4, §2.3, С10).

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md``: §2.3 и С10 (:798) —
«К4/К5 — явный ``501`` на весь роут **+ тест** на отсутствие пустого
успеха»; §5.6 (:656), критерий готовности (:887), Э7 (:871) — ``501`` до
Ф2.1/Ф2.2, снятие отдельным этапом после ревизии контракта.

Почему маршрут снова ``501`` — вердикт аудита
``docs/audit/2026-12-15-k4-speed.md`` (§2.2, B-1): приёмник ГИП уже вызывает
``/speed/`` и разбирает ``k4-speed-v1`` своим ``parse_k4``; частичный конверт
он принимает как ``status=ok`` (``burnup=[]``, ``norm_hours_*=None``), а
``not_implemented[]`` не читает — панель этапа молча пустая.

Две группы тестов:

* ``K4Route*`` — контракт маршрута: доступ, изоляция компании и ``501``;
* ``K4Snapshot*`` — внутренний сервис :func:`waves.domain.k4_speed.
  build_speed_snapshot` напрямую (без HTTP). Расчёт сохранён под ревизию 2.7:
  «работа не теряется, контракт не ломается». Тесты вызывают сервис, а не
  маршрут, поэтому включение снимка в маршрут их не сломает.

Окружение (компании, проект, разделы, этапы, токены) и фабрики циклов /
комплектов берутся из базового класса К3 — второй фикстуры не заводится.
"""

import re

from external_api.models import ApiToken
from external_api.tests.test_k3_sets_api import (
    STAGE_ID,
    STAGE_ID_2,
    STAGE_ID_FOREIGN,
    K3TestBase,
)
from storage.domain.estimate_models import TaskEstimate
from storage.domain.models import DesignTask
from waves.domain.k4_speed import SCHEMA_SPEED, build_speed_snapshot
from waves.domain.models import Increment

SPEED_URL = '/api/v1/projects/{code}/speed/'

# Форма версии факта §7.1: `<schema>.<sha256[:12]>`.
PAYLOAD_VERSION_RE = re.compile(r'^k4-speed-v1\.[0-9a-f]{12}$')

# Величины, объявленные предметом К4, но не отдаваемые: Ф2.2 (burn-up,
# прогноз, отклонение от плана) и приближение Ф2.1 (принятость по заданию).
EXPECTED_NOT_IMPLEMENTED = {
    'burn_up',
    'forecast',
    'plan_deviation',
    'task_level_acceptance',
}

# Ключи, которых в снимке не должно быть **вообще**: ноль или `null` под ними
# читались бы как факт («прогноз — сегодня», «работали мгновенно»).
FORBIDDEN_FACT_KEYS = ('burn_up', 'forecast', 'plan_deviation', 'acceptance_date')

# Ключи снимка: маршрут, отдающий `501`, не должен отдавать ни одного из них —
# иначе «не реализовано» снова станет неотличимо от «всё хорошо» (:287).
SNAPSHOT_KEYS = (
    'schema_version',
    'summary',
    'cycles',
    'not_implemented',
    'payload_version',
)

_ANONYMOUS = object()


class K4TestBase(K3TestBase):
    """Этапы К3 (``STAGE_ID``, второй, чужой) плюс оценки заданий цикла."""

    def get(self, *, external_id=STAGE_ID, raw=_ANONYMOUS, code=None,
            params=None):
        headers = {}
        token = self.tasks_raw if raw is _ANONYMOUS else raw
        if token is not None:
            headers['HTTP_AUTHORIZATION'] = f'Bearer {token}'
        query = {}
        if external_id is not None:
            query['release_stage_external_id'] = external_id
        query.update(params or {})
        return self.client.get(
            SPEED_URL.format(code=code or self.project.code),
            query,
            **headers,
        )

    def task_with_estimate(self, wave, norm_hours):
        """Задание цикла с оценкой в нормо-часах — вход скорости (Ф2.1)."""
        task = DesignTask.objects.create(
            project=self.project,
            wave=wave,
            source_section=self.section_ar,
            target_section=self.section_ar,
            author=self.admin,
            title=f'Задание цикла {wave.number}',
            description='Тестовое задание (фикстура К4)',
        )
        TaskEstimate.objects.create(
            project=self.project,
            task=task,
            norm_hours=norm_hours,
        )
        return task

    def accept(self, increment):
        """Приёмка комплекта полем статуса (журнала нет — резерв §5.8.1 п. 9)."""
        Increment.objects.filter(pk=increment.pk).update(status='accepted')

    def snapshot(self, stage=None):
        """Снимок сервиса напрямую — маршрут в этом шаге отдаёт ``501``."""
        return build_speed_snapshot(self.project, stage or self.stage)

    def cycle_row(self, body, wave):
        for row in body['cycles']:
            if row['wave_id'] == wave.pk:
                return row
        self.fail(f'в снимке нет строки цикла {wave.pk}')


class K4RouteAccessTests(K4TestBase):
    """Шаг доступа маршрута: токен, scope, изоляция компании (§2, §2.1)."""

    def test_without_token_unauthorized(self):
        response = self.get(raw=None)

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()['code'], 'unauthorized')

    def test_token_without_tasks_scope_forbidden(self):
        response = self.get(raw=self.raw)

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()['code'], 'forbidden')

    def test_foreign_project_not_found(self):
        response = self.get(raw=self.foreign_tasks_raw, code=self.project.code)

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()['code'], 'not_found')


class K4RouteNotImplementedTests(K4TestBase):
    """С10 (:798): К4 — явный ``501`` на весь роут, а не пустой ``200``."""

    def assert_not_implemented(self, response):
        self.assertEqual(response.status_code, 501)
        payload = response.json()
        self.assertEqual(payload['code'], 'not_implemented')
        self.assertEqual(payload['status'], 'error')
        for key in SNAPSHOT_KEYS:
            with self.subTest(key=key):
                self.assertNotIn(key, payload)

    def test_speed_returns_501(self):
        self.assert_not_implemented(self.get())

    def test_501_is_whole_route_not_parameter_refusal(self):
        """``501`` и без параметра: отказ не «по параметру» (С10, :798)."""
        self.assert_not_implemented(self.get(external_id=None))

    def test_501_for_unknown_stage(self):
        """Неизвестный этап не даёт ``404``: маршрут объявлен, реализации нет."""
        self.assert_not_implemented(self.get(external_id='gip-stage-unknown'))

    def test_501_for_too_long_parameter(self):
        self.assert_not_implemented(
            self.get(external_id='gip-stage-' + 'x' * 100),
        )

    def test_501_is_not_affected_by_data(self):
        """Даже при наличии данных и приёмки маршрут отдаёт ``501``."""
        wave = self._wave(sections=[self.section_ar])
        self.bind(wave)
        self.task_with_estimate(wave, '8.00')
        self.accept(Increment.objects.get(wave=wave))

        self.assert_not_implemented(self.get())

    def test_501_for_foreign_stage_id(self):
        """Чужой этап при живом проекте — тоже ``501``, а не ``404``."""
        self.assert_not_implemented(self.get(external_id=STAGE_ID_FOREIGN))

    def test_empty_stage_is_501_not_empty_success(self):
        self.assert_not_implemented(self.get(external_id=STAGE_ID_2))


class K4SnapshotEnvelopeTests(K4TestBase):
    """Внутренний снимок: конверт pull-ответа (§4) и версия факта (§7.1)."""

    def test_envelope_fields(self):
        wave = self._wave(sections=[self.section_ar])
        self.bind(wave)
        self.task_with_estimate(wave, '8.00')

        body = self.snapshot()

        self.assertEqual(body['schema_version'], SCHEMA_SPEED)
        self.assertEqual(body['release_stage_external_id'], STAGE_ID)
        self.assertEqual(body['project_code'], self.project.code)
        self.assertRegex(body['payload_version'], PAYLOAD_VERSION_RE)
        self.assertIn('generated_at', body)
        self.assertEqual(len(body['cycles']), 1)

    def test_payload_version_is_of_fact_not_of_call(self):
        """Два вызова по неизменному факту дают одну версию (§7.1)."""
        wave = self._wave(sections=[self.section_ar])
        self.bind(wave)
        self.task_with_estimate(wave, '8.00')

        first = self.snapshot()['payload_version']
        second = self.snapshot()['payload_version']

        self.assertEqual(first, second)

    def test_payload_version_changes_with_fact(self):
        wave = self._wave(sections=[self.section_ar])
        self.bind(wave)
        self.task_with_estimate(wave, '8.00')
        before = self.snapshot()['payload_version']

        self.task_with_estimate(wave, '2.00')

        self.assertNotEqual(before, self.snapshot()['payload_version'])


class K4SnapshotStageIsolationTests(K4TestBase):
    """Данные этапа не смешиваются с другими и с неотнесёнными циклами."""

    def test_other_stage_cycles_absent(self):
        own = self._wave(sections=[self.section_ar], name='Свой')
        foreign = self._wave(sections=[self.section_ar], name='Чужой')
        self.bind(own, STAGE_ID)
        self.bind(foreign, STAGE_ID_2)
        self.task_with_estimate(own, '8.00')
        self.task_with_estimate(foreign, '99.00')

        body = self.snapshot()

        self.assertEqual([row['wave_id'] for row in body['cycles']], [own.pk])
        self.assertEqual(
            body['summary']['norm_hours_cycles_with_acceptance'], '0.00',
        )

    def test_unassigned_cycle_absent(self):
        """Цикл без привязки к этапу в снимок этапа не попадает (§5.3)."""
        bound = self._wave(sections=[self.section_ar], name='Привязан')
        loose = self._wave(sections=[self.section_ar], name='Без этапа')
        self.bind(bound, STAGE_ID)
        self.task_with_estimate(bound, '8.00')
        self.task_with_estimate(loose, '40.00')

        body = self.snapshot()

        wave_ids = [row['wave_id'] for row in body['cycles']]
        self.assertEqual(wave_ids, [bound.pk])
        self.assertNotIn(loose.pk, wave_ids)

    def test_hours_do_not_leak_between_stages(self):
        """Сумма по этапу считается только по его циклам."""
        own = self._wave(sections=[self.section_ar], name='Свой')
        foreign = self._wave(sections=[self.section_ar], name='Чужой')
        self.bind(own, STAGE_ID)
        self.bind(foreign, STAGE_ID_2)
        self.task_with_estimate(own, '8.00')
        self.task_with_estimate(own, '2.50')
        self.task_with_estimate(foreign, '100.00')
        self.accept(Increment.objects.get(wave=own))

        body = self.snapshot()

        self.assertEqual(
            body['summary']['norm_hours_cycles_with_acceptance'], '10.50',
        )
        row = self.cycle_row(body, own)
        self.assertEqual(row['norm_hours'], '10.50')
        self.assertEqual(row['tasks_count'], 2)
        self.assertEqual(row['accepted_increments_count'], 1)

    def test_foreign_stage_hours_not_visible(self):
        foreign = self._wave(sections=[self.section_ar], name='Чужой')
        self.bind(foreign, STAGE_ID_2)
        self.task_with_estimate(foreign, '99.00')

        body = self.snapshot()

        self.assertEqual(body['cycles'], [])
        self.assertEqual(
            body['summary']['norm_hours_cycles_with_acceptance'], '0.00',
        )


class K4SnapshotHonestyMarkerTests(K4TestBase):
    """Маркеры приближения и неготовности: «не реализовано» ≠ «всё хорошо»."""

    def test_approximation_is_marked_next_to_number(self):
        wave = self._wave(sections=[self.section_ar])
        self.bind(wave)
        self.task_with_estimate(wave, '8.00')
        self.accept(Increment.objects.get(wave=wave))

        summary = self.snapshot()['summary']

        self.assertIs(summary['approximation'], True)
        self.assertEqual(summary['basis'], 'cycles_with_acceptance')
        self.assertEqual(summary['norm_hours_cycles_with_acceptance'], '8.00')

    def test_not_implemented_lists_every_missing_term(self):
        wave = self._wave(sections=[self.section_ar])
        self.bind(wave)

        rows = self.snapshot()['not_implemented']

        self.assertEqual({row['field'] for row in rows}, EXPECTED_NOT_IMPLEMENTED)
        for row in rows:
            with self.subTest(field=row['field']):
                # Причина обязательна: перечень без неё читается как шум.
                self.assertTrue(row['reason'].strip())

    def test_missing_values_are_not_faked_as_zero(self):
        """Прогноз и burn-up не отдаются ни нулём, ни ``null`` (§2.3, П3)."""
        wave = self._wave(sections=[self.section_ar])
        self.bind(wave)
        self.task_with_estimate(wave, '8.00')

        body = self.snapshot()

        for key in FORBIDDEN_FACT_KEYS:
            with self.subTest(key=key):
                self.assertNotIn(key, body)
                self.assertNotIn(key, body['summary'])
        # И ни одна строка цикла не несёт выдуманного прогноза.
        for row in body['cycles']:
            for key in FORBIDDEN_FACT_KEYS:
                with self.subTest(row=row['wave_id'], key=key):
                    self.assertNotIn(key, row)

    def test_no_accepted_cycle_gives_null_not_zero(self):
        """Без приёмки производная — ``None``: ноль значил бы «мгновенно»."""
        wave = self._wave(sections=[self.section_ar])
        self.bind(wave)
        self.task_with_estimate(wave, '8.00')

        summary = self.snapshot()['summary']

        self.assertIsNone(summary['norm_hours_per_accepted_cycle'])
        self.assertEqual(summary['cycles_accepted'], 0)
        self.assertEqual(summary['norm_hours_cycles_with_acceptance'], '0.00')


class K4SnapshotEmptyStageTests(K4TestBase):
    """Честно пустой этап в снимке: пустой список и нулевые счётчики (§2.3)."""

    def test_stage_without_cycles_is_empty_snapshot(self):
        body = self.snapshot(self.other_stage)

        self.assertEqual(body['cycles'], [])
        self.assertEqual(body['summary']['cycles_total'], 0)
        self.assertEqual(body['summary']['increments_count'], 0)
        self.assertEqual(
            body['summary']['norm_hours_cycles_with_acceptance'], '0.00',
        )
        self.assertIsNone(body['summary']['norm_hours_per_accepted_cycle'])
        # Даже пустой снимок не выглядит как «всё хорошо»: остаток К4 назван.
        self.assertTrue(body['not_implemented'])

    def test_cycle_without_estimates_is_zero_hours_zero_tasks(self):
        """«Оценок не заводили» — факт ``0`` в строке, а не ``null`` (§2.3)."""
        wave = self._wave(sections=[self.section_ar])
        self.bind(wave)

        body = self.snapshot()

        row = self.cycle_row(body, wave)
        self.assertEqual(row['norm_hours'], '0.00')
        self.assertEqual(row['tasks_count'], 0)
        self.assertEqual(body['summary']['cycles_total'], 1)
