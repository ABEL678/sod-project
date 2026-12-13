"""Контрактные тесты К4 «скорость и прогноз» (§4, §4.1, §4.3, §4.5, §2.3).

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md``: §4 (путь, схема
``k4-speed-v1``, обязательный параметр этапа), §4.1 (полевая схема),
§4.3 (правило перехода ``501`` ↔ частичный ``200``), §4.5 (запрет выдавать
нули и пустоту за факт), §5.1 (неизвестный этап → ``404``), §7.1 (версия на
факт).

Маршрут с ревизии 2.7 отдаёт **частичный ``200``** (решение владельца
«включить оба сразу»), поэтому прежние тесты «``501`` на весь роут» заменены
проверками ответа: ``200`` с данными, ``400`` без обязательного параметра,
``404`` на неизвестный и чужой этап, отсутствие фейковых нулей, честно пустой
этап, версия на факт.

Две группы тестов:

* ``K4Route*`` — контракт маршрута: доступ, изоляция компании, ответы;
* ``K4Snapshot*`` — доменный сервис :func:`waves.domain.k4_speed.
  build_speed_snapshot` напрямую (без HTTP): конверт, изоляция этапов,
  маркеры честности, пустой этап и «оценок нет».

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
        """Снимок сервиса напрямую — сверка с ответом маршрута (без второй логики)."""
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


class K4RouteResponseTests(K4TestBase):
    """Маршрут с ревизии 2.7: частичный ``200`` по схеме §4.1, не ``501``."""

    def test_route_returns_200_snapshot(self):
        wave = self._wave(sections=[self.section_ar])
        self.bind(wave)
        self.task_with_estimate(wave, '8.00')
        self.accept(Increment.objects.get(wave=wave))

        response = self.get()

        self.assertEqual(response.status_code, 200, response.content)
        payload = response.json()
        self.assertEqual(payload['schema_version'], SCHEMA_SPEED)
        self.assertEqual(payload['release_stage_external_id'], STAGE_ID)
        self.assertEqual(payload['project_code'], self.project.code)
        self.assertEqual(payload['summary']['cycles_total'], 1)
        self.assertEqual(payload['summary']['accepted_increments_count'], 1)
        # Пустой ``not_implemented`` запрещён: остаток Ф2.2 объявлен (§4.3 п. 2).
        self.assertTrue(payload['not_implemented'])
        # Приближение помечено рядом с числом (§4.1, §4.5).
        self.assertTrue(payload['summary']['approximation'])
        self.assertEqual(
            payload['summary']['basis'], 'cycles_with_acceptance',
        )
        # Знаменатель есть всегда: ноль без него непроверяем (§4.5).
        self.assertIn('unassigned_cycles', payload['summary'])

    def test_route_answer_matches_service_snapshot(self):
        """Маршрут отдаёт ровно то, что считает доменный сервис (без второй логики)."""
        wave = self._wave(sections=[self.section_ar])
        self.bind(wave)
        self.task_with_estimate(wave, '12.00')

        payload = self.get().json()
        snapshot = self.snapshot()

        self.assertEqual(payload['payload_version'], snapshot['payload_version'])
        self.assertEqual(payload['summary'], snapshot['summary'])
        self.assertEqual(payload['cycles'], snapshot['cycles'])

    def test_missing_param_is_400(self):
        """§4: обязательный параметр — ``400``, а не ``200`` без фильтра."""
        response = self.get(external_id=None)

        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(response.json()['code'], 'validation_error')

    def test_too_long_param_is_400(self):
        response = self.get(external_id='gip-stage-' + 'x' * 100)

        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(response.json()['code'], 'validation_error')

    def test_unknown_stage_is_404(self):
        """§5.1: неизвестный этап — не «ещё не реализовано», его просто нет."""
        response = self.get(external_id='gip-stage-unknown')

        self.assertEqual(response.status_code, 404, response.content)
        self.assertEqual(response.json()['code'], 'not_found')

    def test_foreign_stage_id_is_404(self):
        """Этап чужого проекта — тот же ``404``: изоляция компании (§5.1)."""
        response = self.get(external_id=STAGE_ID_FOREIGN)

        self.assertEqual(response.status_code, 404, response.content)

    def test_empty_stage_is_honest_200_not_empty_success(self):
        """Пустой этап — ``200`` с нулями и ``null`` производной, не пустой успех."""
        payload = self.get(external_id=STAGE_ID_2).json()

        self.assertEqual(payload['cycles'], [])
        self.assertEqual(payload['summary']['cycles_total'], 0)
        self.assertEqual(payload['summary']['increments_count'], 0)
        self.assertEqual(payload['summary']['norm_hours_cycles_with_acceptance'], '0.00')
        self.assertIsNone(payload['summary']['norm_hours_per_accepted_cycle'])
        self.assertTrue(payload['not_implemented'])

    def test_no_fake_zeros_for_missing_terms(self):
        """Отсутствующие величины не отдаются ни нулём, ни ``null`` (§4.5)."""
        payload = self.get().json()

        for key in FORBIDDEN_FACT_KEYS:
            with self.subTest(key=key):
                self.assertNotIn(key, payload)
                self.assertNotIn(key, payload['summary'])

    def test_route_payload_version_is_of_fact(self):
        """§7.1 на маршруте: два вызова по неизменному факту — одна версия."""
        wave = self._wave(sections=[self.section_ar])
        self.bind(wave)
        self.task_with_estimate(wave, '5.00')

        first = self.get().json()['payload_version']
        second = self.get().json()['payload_version']

        self.assertEqual(first, second)
        self.assertRegex(first, PAYLOAD_VERSION_RE)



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
        # Все циклы проекта привязаны к этапам — неотнесённых нет (значение,
        # а не только ключ: счётчик «всегда 0» тест не должен проходить).
        self.assertEqual(body['summary']['unassigned_cycles'], 0)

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
        # Неотнесённый цикл не исчезает молча: он виден знаменателем (§4.1).
        self.assertEqual(body['summary']['unassigned_cycles'], 1)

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

    def test_cycle_without_increments_and_estimates_is_a_row(self):
        """Цикл этапа без комплектов и оценок — строка с нулями, а не пропуск.

        §4.1: ``cycles_total`` — знаменатель, без которого «сколько всего»
        непроверяемо; §4.5: ноль обязан быть отличим от «величины нет».
        Пока такой цикл молча выпадал из ``cycles[]``, знаменатель был меньше
        факта, и этого не было видно ни человеку, ни приёмнику.
        """
        filled = self._wave(sections=[self.section_ar], name='С данными')
        empty = self._wave(name='Пустой')  # без комплектов и без оценок
        self.bind(filled, STAGE_ID)
        self.bind(empty, STAGE_ID)
        self.task_with_estimate(filled, '8.00')

        body = self.snapshot()

        self.assertEqual(body['summary']['cycles_total'], 2)
        self.assertEqual(
            sorted(row['wave_id'] for row in body['cycles']),
            sorted([filled.pk, empty.pk]),
        )
        row = self.cycle_row(body, empty)
        self.assertEqual(row['wave_number'], empty.number)
        self.assertEqual(row['increments_count'], 0)
        self.assertEqual(row['accepted_increments_count'], 0)
        self.assertEqual(row['tasks_count'], 0)
        self.assertEqual(row['norm_hours'], '0.00')
        self.assertEqual(row['norm_hours_cycles_with_acceptance'], '0.00')
        self.assertFalse(row['is_accepted'])
