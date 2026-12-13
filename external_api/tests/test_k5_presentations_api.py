"""Контрактные тесты К5 «исходы предъявлений» (§4, §4.2, §4.4, §4.5).

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md``: §4 (путь, схема
``k5-presentations-v1``, обязательный параметр этапа), §4.2 (полевая схема),
§4.3 (правило перехода ``501`` ↔ частичный ``200``), §4.4 (статусы А/В/С),
§4.5 (запрет выдавать нули и пустоту за факт), §5.1 (неизвестный этап →
``404``), §7.1 (версия на факт).

Данные создаются **штатными доменными сервисами** (``present_increments`` /
``record_outcome``) — обходов модели в фикстуре нет: снимок проверяется на тех
же фактах, что пишет продукт.

Группы:

* ``K5RouteTests`` — ответы маршрута: ``200`` с данными, ``400`` без
  параметра, ``404`` на неизвестный и чужой этап, версия на факт, доступ;
* ``K5HonestyTests`` — честность снимка: протокол без исхода не выдумывает
  исход, наихудший исход строки, отсутствие фейковых нулей, маркеры;
* ``K5StatusWireTests`` — отображение статусов А/В/С и промежуточных
  состояний на провод (§4.4).
"""

import re
from datetime import date

from external_api.tests.test_k3_sets_api import (
    STAGE_ID,
    STAGE_ID_2,
    STAGE_ID_FOREIGN,
    K3TestBase,
)
from storage.domain.spine_models import SpineExternalId
from waves.domain import presentations
from waves.domain.k5_presentations import (
    NOT_IMPLEMENTED,
    SCHEMA_PRESENTATIONS_WIRE,
    build_presentations_snapshot,
    wire_set_status,
)
from waves.domain.models import Increment

PRESENTATIONS_URL = '/api/v1/projects/{code}/presentations/'

# Форма версии факта §7.1: `<schema>.<sha256[:12]>`.
PAYLOAD_VERSION_RE = re.compile(r'^k5-presentations-v1\.[0-9a-f]{12}$')

TODAY = date(2027, 1, 15)

_ANONYMOUS = object()


class K5TestBase(K3TestBase):
    """Окружение К3 (этапы, компании, токены) плюс фабрика предъявления."""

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
            PRESENTATIONS_URL.format(code=code or self.project.code),
            query,
            **headers,
        )

    def ready(self, wave):
        """Комплект цикла в статусе «Готов» — предусловие предъявления."""
        increment = Increment.objects.get(wave=wave)
        Increment.objects.filter(pk=increment.pk).update(
            status=Increment.Status.READY,
        )
        increment.refresh_from_db()
        return increment

    def present(self, wave, increments, outcomes=()):
        """Протокол через доменный сервис плюс исходы (по паре «комплект → исход»)."""
        record = presentations.present_increments(
            self.admin,
            wave,
            [increment.pk for increment in increments],
            TODAY,
            'Стороны предъявления',
        )
        for increment, outcome in outcomes:
            increment.refresh_from_db()
            presentations.record_outcome(
                self.admin, record, increment, outcome,
            )
        return record

    def stage_wave(self, external_id=STAGE_ID):
        wave = self._wave(sections=[self.section_ar])
        self.bind(wave, external_id)
        return wave

    def scenario(self, outcome=Increment.Status.ACCEPTED):
        """Цикл этапа + комплект + протокол с одним записанным исходом."""
        wave = self.stage_wave()
        increment = self.ready(wave)
        record = self.present(wave, [increment], [(increment, outcome)])
        return wave, increment, record

    def snapshot(self, stage=None):
        """Снимок сервиса напрямую — сверка с ответом маршрута."""
        return build_presentations_snapshot(
            self.project, stage or self.stage,
        )

    def row(self, body, record):
        for row in body['presentations']:
            if row['external_id'] == record.external_id:
                return row
        self.fail(f'в снимке нет строки протокола {record.external_id}')


class K5RouteTests(K5TestBase):
    """Маршрут ``/presentations/``: частичный ``200`` по схеме §4.2."""

    def test_returns_200_snapshot(self):
        wave, increment, record = self.scenario()

        response = self.get()

        self.assertEqual(response.status_code, 200, response.content)
        payload = response.json()
        self.assertEqual(payload['schema_version'], SCHEMA_PRESENTATIONS_WIRE)
        self.assertEqual(payload['release_stage_external_id'], STAGE_ID)
        self.assertEqual(payload['project_code'], self.project.code)
        self.assertRegex(payload['payload_version'], PAYLOAD_VERSION_RE)
        self.assertEqual(payload['summary']['presentations_total'], 1)
        self.assertEqual(payload['summary']['presentations_with_outcome'], 1)
        self.assertEqual(payload['summary']['presentations_without_outcome'], 0)
        self.assertEqual(payload['summary']['increments_accepted'], 1)
        # Остаток предмета объявлен, а не отдан пустым полем (§4.3 п. 2).
        self.assertTrue(payload['not_implemented'])
        fields = {row['field'] for row in payload['not_implemented']}
        self.assertEqual(
            fields,
            {'backlog_item_external_ids', 'remark_severity_grading'},
        )
        self.assertIn('unassigned_presentations', payload)

        row = self.row(payload, record)
        self.assertEqual(row['number'], record.number)
        self.assertEqual(row['outcome'], 'accepted')
        self.assertEqual(row['set_status'], 'A')
        self.assertEqual(row['presented_at'], '2027-01-15T00:00:00Z')
        self.assertEqual(row['increment_external_id'], increment.external_id)
        self.assertEqual(row['increments'][0]['outcome'], 'accepted')
        # Замечаний к протоколу не заводили: пустой список — факт (§4.2).
        self.assertEqual(row['remarks'], [])

    def test_route_answer_matches_service_snapshot(self):
        self.scenario()

        payload = self.get().json()
        snapshot = self.snapshot()

        self.assertEqual(payload['payload_version'], snapshot['payload_version'])
        self.assertEqual(payload['summary'], snapshot['summary'])
        self.assertEqual(payload['presentations'], snapshot['presentations'])

    def test_missing_param_is_400(self):
        response = self.get(external_id=None)

        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(response.json()['code'], 'validation_error')

    def test_unknown_stage_is_404(self):
        response = self.get(external_id='gip-stage-unknown')

        self.assertEqual(response.status_code, 404, response.content)
        self.assertEqual(response.json()['code'], 'not_found')

    def test_foreign_stage_is_404(self):
        response = self.get(external_id=STAGE_ID_FOREIGN)

        self.assertEqual(response.status_code, 404, response.content)

    def test_empty_stage_is_honest_200(self):
        """Пустой этап — ``200`` с нулями и маркерами, а не пустой успех (§4.5)."""
        payload = self.get(external_id=STAGE_ID_2).json()

        self.assertEqual(payload['presentations'], [])
        self.assertEqual(payload['summary']['presentations_total'], 0)
        self.assertEqual(payload['summary']['presentations_with_outcome'], 0)
        self.assertTrue(payload['not_implemented'])

    def test_payload_version_is_of_fact(self):
        self.scenario()

        first = self.get().json()['payload_version']
        second = self.get().json()['payload_version']

        self.assertEqual(first, second)

    def test_requires_token_and_scope(self):
        without_token = self.get(raw=None)
        without_scope = self.get(raw=self.narrow_raw)

        self.assertEqual(without_token.status_code, 401)
        self.assertEqual(without_scope.status_code, 403)


class K5HonestyTests(K5TestBase):
    """Честность снимка: ни выдуманных исходов, ни фейковых нулей (§4.2, §4.5)."""

    def test_protocol_without_outcome_is_counted_not_invented(self):
        """Протокол без исхода — «на согласовании», а не строка с придуманным исходом."""
        wave = self.stage_wave()
        increment = self.ready(wave)
        self.present(wave, [increment])

        payload = self.get().json()

        self.assertEqual(payload['presentations'], [])
        self.assertEqual(payload['summary']['presentations_total'], 1)
        self.assertEqual(payload['summary']['presentations_with_outcome'], 0)
        self.assertEqual(payload['summary']['presentations_without_outcome'], 1)
        snapshot = self.snapshot()
        self.assertEqual(snapshot['presentations'], [])
        self.assertTrue(snapshot['not_implemented'])

    def test_worst_outcome_of_protocol_is_reported(self):
        """Исход строки — наихудший записанный исход её комплектов (§4.4 п. 3)."""
        wave = self.stage_wave()
        first = self.ready(wave)
        second = Increment.objects.create(
            project=self.project,
            wave=wave,
            number=Increment.objects.count() + 1,
            name='Второй комплект',
            created_by=self.admin,
        )
        Increment.objects.filter(pk=second.pk).update(
            status=Increment.Status.READY,
        )
        second.refresh_from_db()
        record = self.present(
            wave,
            [first, second],
            [
                (first, 'accepted'),
                (second, 'rejected'),
            ],
        )

        payload = self.get().json()
        row = self.row(payload, record)

        self.assertEqual(row['outcome'], 'rejected')
        self.assertEqual(row['set_status'], 'C')
        # Два комплекта в протоколе — единственного адреса нет (§4.2).
        self.assertIsNone(row['increment_external_id'])
        self.assertEqual(
            {item['outcome'] for item in row['increments']},
            {'accepted', 'rejected'},
        )
        self.assertEqual(payload['summary']['increments_accepted'], 1)
        self.assertEqual(payload['summary']['increments_rejected'], 1)

    def test_protocol_without_outcome_does_not_lower_version_dishonestly(self):
        """Версия на факт: запись исхода меняет ``payload_version`` (факт изменился)."""
        wave = self.stage_wave()
        increment = self.ready(wave)
        record = self.present(wave, [increment])

        before = self.get().json()['payload_version']
        increment.refresh_from_db()
        presentations.record_outcome(
            self.admin, record, increment, 'accepted_with_remarks',
        )
        after = self.get().json()['payload_version']

        self.assertNotEqual(before, after)
        self.assertEqual(self.row(self.get().json(), record)['set_status'], 'B')

    def test_increments_with_outcome_counts_sets_not_outcomes(self):
        """Один комплект в двух протоколах — один комплект с исходом (§4.2).

        `increments_with_outcome` объявлен как «комплектов с записанным
        исходом», а три поля «из них» обязаны складываться в него. Дрейф
        «комплект предъявлен дважды» строится явно: сервис предъявления
        требует статус «Готов», поэтому статус возвращается прямым UPDATE
        мимо сервиса — так выглядят данные после ручной правки.
        """
        wave = self.stage_wave()
        increment = self.ready(wave)
        self.present(wave, [increment], [(increment, 'accepted')])
        Increment.objects.filter(pk=increment.pk).update(
            status=Increment.Status.READY,
        )
        increment.refresh_from_db()
        self.present(wave, [increment], [(increment, 'rejected')])

        summary = self.get().json()['summary']

        self.assertEqual(summary['presentations_total'], 2)
        self.assertEqual(summary['increments_with_outcome'], 1)
        # Наихудший записанный исход комплекта (§4.4 п. 3): комплект один.
        self.assertEqual(summary['increments_rejected'], 1)
        self.assertEqual(summary['increments_accepted'], 0)
        self.assertEqual(
            summary['increments_accepted']
            + summary['increments_accepted_with_remarks']
            + summary['increments_rejected'],
            summary['increments_with_outcome'],
        )

    def test_other_stage_protocols_are_absent(self):
        """Снимок этапа не смешивается с протоколами другого этапа (§5.3)."""
        mine = self.stage_wave()
        increment = self.ready(mine)
        record = self.present(mine, [increment], [(increment, 'accepted')])
        other_wave = self.stage_wave(STAGE_ID_2)

        payload = self.get(external_id=STAGE_ID_2).json()

        self.assertEqual(payload['presentations'], [])
        self.assertEqual(payload['summary']['presentations_total'], 0)
        self.assertNotEqual(other_wave.pk, mine.pk)
        self.assertEqual(len(self.get().json()['presentations']), 1)
        self.assertEqual(self.row(self.get().json(), record)['outcome'], 'accepted')

    def test_unassigned_presentations_counter(self):
        """Протокол вне этапа виден счётчиком, а не пропадает молча (§4.2)."""
        wave = self._wave(sections=[self.section_ar])
        increment = self.ready(wave)
        self.present(wave, [increment], [(increment, 'accepted')])

        payload = self.get().json()

        self.assertEqual(payload['presentations'], [])
        self.assertEqual(payload['unassigned_presentations'], 1)


class K5IncrementExternalIdRefusalTests(K5TestBase):
    """Комплект строки без ``external_id`` — отказ снимка, а не ``null`` (§4.2).

    Поле ``increments[].external_id`` объявлено **непустым**: ``null`` приёмник
    отклоняет снимком целиком, молчаливое выбрасывание строки — ложь о
    покрытии. Поэтому снимок в этом состоянии **не отдаётся** — ``409
    state_conflict`` с перечнем, ровно как у К3 (дополнение 2.6, `К3-6`).

    Состояние «комплект без идентификатора» через сервис недостижимо
    (``Increment.save`` присваивает его при вставке), поэтому оно строится
    явно — ``QuerySet.update()`` и снятие строк реестра: так выглядят
    легаси-данные, ручная правка в админке и импорт мимо ORM.
    """

    def _break_external_id(self, increment):
        SpineExternalId.objects.filter(
            project=self.project,
            object_type='increment',
            object_id=str(increment.pk),
        ).delete()
        Increment.objects.filter(pk=increment.pk).update(external_id=None)

    def test_snapshot_refused_with_offender_list(self):
        wave = self.stage_wave()
        increment = self.ready(wave)
        self.present(wave, [increment], [(increment, 'accepted')])
        self._break_external_id(increment)

        response = self.get()

        self.assertEqual(response.status_code, 409, response.content)
        body = response.json()
        self.assertEqual(body['status'], 'error')
        self.assertEqual(body['code'], 'state_conflict')
        self.assertEqual(
            body['details']['reason'], 'increment_external_id_missing',
        )
        self.assertEqual(body['details']['count'], 1)
        self.assertEqual(
            body['details']['increments'],
            [{
                'increment_id': increment.pk,
                'number': increment.number,
                'project_code': self.project.code,
            }],
        )
        # Никакой «частичной правды» вместо обязательного поля: снимка нет.
        self.assertNotIn('presentations', body)
        self.assertNotIn('summary', body)
        self.assertNotIn('payload_version', body)

    def test_refusal_does_not_depend_on_registry_row_being_closed(self):
        """Закрытая строка реестра — тот же отказ: идентификатора больше нет."""
        wave = self.stage_wave()
        increment = self.ready(wave)
        self.present(wave, [increment], [(increment, 'accepted')])
        SpineExternalId.objects.filter(
            project=self.project,
            object_type='increment',
            object_id=str(increment.pk),
        ).update(is_active=False)
        Increment.objects.filter(pk=increment.pk).update(external_id='')

        response = self.get()

        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual(
            response.json()['details']['reason'],
            'increment_external_id_missing',
        )

    def test_registry_identifier_is_used_when_field_is_empty(self):
        """Идентификатор берётся из реестра (§7.2), поле — резерв: отказа нет."""
        wave = self.stage_wave()
        increment = self.ready(wave)
        self.present(wave, [increment], [(increment, 'accepted')])
        registry_id = 'inc:REG-K5:777'
        SpineExternalId.objects.filter(
            project=self.project,
            object_type='increment',
            object_id=str(increment.pk),
        ).update(external_id=registry_id)
        Increment.objects.filter(pk=increment.pk).update(external_id='')

        payload = self.get().json()

        row = payload['presentations'][0]
        self.assertEqual(row['increments'][0]['external_id'], registry_id)
        self.assertEqual(row['increment_external_id'], registry_id)


class K5StatusWireTests(K5TestBase):
    """Статусы на проводе (§4.4 п. 1 и п. 4): А/В/С и промежуточные состояния."""

    def test_final_and_interim_states(self):
        cases = {
            'A': 'A',
            'B': 'B',
            'C': 'C',
            'in_review': 'under_review',
            'annulled': 'annulled',
        }
        for internal, wire in cases.items():
            with self.subTest(status=internal):
                self.assertEqual(wire_set_status(internal), wire)

    def test_no_status_is_null_not_empty_string(self):
        self.assertIsNone(wire_set_status(''))
        self.assertIsNone(wire_set_status(None))

    def test_unknown_status_is_refused(self):
        """Fail-closed: неизвестное значение не превращается в «А» (§4.4 п. 6)."""
        with self.assertRaises(ValueError):
            wire_set_status('что-то новое')

    def test_not_implemented_rows_have_reasons(self):
        for field, reason in NOT_IMPLEMENTED:
            with self.subTest(field=field):
                self.assertTrue(field)
                self.assertTrue(reason)
