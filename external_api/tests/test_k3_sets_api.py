"""Контрактные тесты К3 «комплекты и покрытие» (§4, §5.1, §5.6) — пакет К3.

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.5: §4 (путь
``/api/v1/projects/{code}/increments/``, схема ``k3-sets-v1``, конверт
pull-ответов, обязательный ``release_stage_external_id``), §5.1 (неизвестный
этап → ``404``), §5.6 (фильтр по группировке, ``unassigned_increments``),
§7.1 (версия на факт), §7.2 (``external_id`` комплекта через реестр), §2.1
(scope ``tasks:read``) и §2.2/§2.3 (единый конверт, правило «честного
отсутствия»).

Окружение (компании, проект, разделы, токены) и фабрики циклов/комплектов
берутся из базовых классов пакета К2 — второй фикстуры не заводится; тесты
покрытия §5.8 — отдельным модулем ``test_k3_coverage_api.py`` (правило
репозитория «файл ≤ 800 строк»).
"""

import re

from django.test import TestCase
from django.utils import timezone

from external_api.models import ApiToken
from external_api.tests.test_k2_release_stage_grouping_api import (
    ReleaseStageGroupingApiTestBase,
)
from storage.domain.models import Section
from storage.domain.services import register_external_id
from storage.domain.spine_models import SpineExternalId, SpineReleaseStage
from waves.domain.k3_sets import SCHEMA_SETS
from waves.domain.models import Increment, Wave

INCREMENTS_URL = '/api/v1/projects/{code}/increments/'

# Форма версии факта §7.1: `<schema>.<sha256[:12]>`.
PAYLOAD_VERSION_RE = re.compile(r'^k3-sets-v1\.[0-9a-f]{12}$')

STAGE_ID = 'gip-stage-k3-0123456789ab'
STAGE_ID_2 = 'gip-stage-k3-fedcba987654'
STAGE_ID_FOREIGN = 'gip-stage-k3-ffffffffffff'

# Маркер «токен не передан»: явный ``None`` — запрос без заголовка.
_ANONYMOUS = object()


class K3TestBase(ReleaseStageGroupingApiTestBase):
    """Этапы проекта плюс токен ``tasks:read`` (§2.1: К3 идёт под ним)."""

    def setUp(self):
        super().setUp()
        self.tasks_token, self.tasks_raw = self._make_token(
            self.company,
            self.admin,
            ApiToken.Scope.TASKS_READ,
            'k3-tasks',
        )
        self.foreign_tasks_token, self.foreign_tasks_raw = self._make_token(
            self.foreign_company,
            self.foreign_admin,
            ApiToken.Scope.TASKS_READ,
            'k3-foreign-tasks',
        )
        self.stage = self._stage(STAGE_ID)
        self.other_stage = self._stage(
            STAGE_ID_2, section_scope=None, name='Второй этап',
        )
        self.foreign_stage = self._stage(
            STAGE_ID_FOREIGN, project=self.foreign_project,
        )

    def _stage(self, external_id, *, project=None, section_scope=None,
               status='in_progress', name='Этап К3'):
        """Запись этапа — факт приёма К2 (пакет С4), без повторного HTTP."""
        return SpineReleaseStage.objects.create(
            project=project or self.project,
            external_id=external_id,
            name=name,
            stage='PD',
            status=status,
            planned_start_date='2027-01-10',
            planned_end_date='2027-03-31',
            section_scope=section_scope,
            payload_version='k2-stage-v1.0123456789ab',
            payload_hash='0' * 64,
        )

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
            INCREMENTS_URL.format(code=code or self.project.code),
            query,
            **headers,
        )

    def bind(self, wave, external_id=STAGE_ID):
        """Отнесение цикла к этапу — то, что делает группировка пакета С5."""
        Wave.objects.filter(pk=wave.pk).update(
            release_stage_external_id=external_id,
        )

    def rows(self, response):
        return response.json()['increments']


class K3AccessTests(K3TestBase):
    """Шаг доступа: токен, scope, изоляция компании (§2, §2.1)."""

    def test_without_token_unauthorized(self):
        response = self.get(raw=None)

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()['code'], 'unauthorized')

    def test_token_without_tasks_scope_forbidden(self):
        """Этап принимается под `release-stage:sync`, читается под `tasks:read`."""
        response = self.get(raw=self.raw)

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()['code'], 'forbidden')

    def test_foreign_project_not_found(self):
        response = self.get(
            raw=self.foreign_tasks_raw,
            code=self.project.code,
            external_id=STAGE_ID,
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()['code'], 'not_found')

    def test_foreign_stage_of_foreign_project_not_found(self):
        """Этап другой компании неотличим от несуществующего (§5.1)."""
        response = self.get(external_id=STAGE_ID_FOREIGN)

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()['code'], 'not_found')


class K3ParameterTests(K3TestBase):
    """Обязательный query-параметр (§4) и неизвестный этап (§5.1)."""

    def test_missing_parameter_validation_error(self):
        response = self.get(external_id=None)

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['code'], 'validation_error')

    def test_blank_parameter_validation_error(self):
        response = self.get(external_id='   ')

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['code'], 'validation_error')

    def test_too_long_parameter_validation_error(self):
        response = self.get(external_id='gip-stage-' + 'x' * 100)

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['code'], 'validation_error')

    def test_unknown_stage_not_found(self):
        response = self.get(external_id='gip-stage-unknown')

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()['code'], 'not_found')

    def test_unknown_field_in_response_is_absent(self):
        """Отказ не притворяется пустым успехом (§2.3, правило различения)."""
        body = self.get(external_id='gip-stage-unknown').json()

        self.assertNotIn('increments', body)
        self.assertEqual(body['status'], 'error')


class K3EnvelopeTests(K3TestBase):
    """Конверт pull-ответа и честно пустая выборка (§4, §2.3)."""

    def test_envelope_fields(self):
        wave = self._wave(sections=[self.section_ar])
        self.bind(wave)
        increment = Increment.objects.get(wave=wave)

        body = self.get().json()

        self.assertEqual(body['schema_version'], SCHEMA_SETS)
        self.assertEqual(body['schema_version'], 'k3-sets-v1')
        self.assertEqual(body['release_stage_external_id'], STAGE_ID)
        self.assertEqual(body['project_code'], self.project.code)
        self.assertIn('generated_at', body)
        self.assertRegex(body['payload_version'], PAYLOAD_VERSION_RE)
        self.assertEqual(
            self.rows(self.get())[0]['number'],
            increment.number,
        )

    def test_stage_without_increments_is_200(self):
        """Источник есть, выборка пуста — ``200`` с ``increments: []`` (§2.3)."""
        response = self.get()

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['increments'], [])
        self.assertEqual(response.json()['unassigned_increments'], 0)


class K3FilterTests(K3TestBase):
    """Фильтр по группировке циклов, а не по проектной сущности (§4, §5.6)."""

    def test_only_increments_of_stage_waves(self):
        mine = self._wave(sections=[self.section_ar])
        self.bind(mine)
        other = self._wave(sections=[self.section_kr])
        self.bind(other, STAGE_ID_2)

        body = self.get().json()

        numbers = [row['number'] for row in body['increments']]
        self.assertEqual(
            numbers,
            list(Increment.objects.filter(wave=mine).values_list(
                'number', flat=True,
            )),
        )
        self.assertNotIn(
            Increment.objects.get(wave=other).number,
            numbers,
        )

    def test_other_stage_sees_its_own_increments(self):
        mine = self._wave(sections=[self.section_ar])
        self.bind(mine)

        body = self.get(external_id=STAGE_ID_2).json()

        self.assertEqual(body['increments'], [])
        self.assertEqual(body['release_stage_external_id'], STAGE_ID_2)

    def test_unassigned_increments_counted_project_wide(self):
        """§5.6: счётчик не отнесённых ни к одному этапу — по проекту."""
        bound = self._wave(sections=[self.section_ar])
        self.bind(bound)
        free_one = self._wave(sections=[self.section_kr])
        free_two = self._wave(sections=[self.section_ar])
        self.assertEqual(free_one.release_stage_external_id, None)
        self.assertEqual(free_two.release_stage_external_id, None)

        body = self.get().json()

        self.assertEqual(body['unassigned_increments'], 2)
        # Поле про проект, а не про этап: у второго этапа тот же счётчик.
        self.assertEqual(
            self.get(external_id=STAGE_ID_2).json()['unassigned_increments'],
            2,
        )

    def test_increment_of_wave_without_increment_is_not_counted(self):
        self._wave(sections=())

        body = self.get().json()

        self.assertEqual(body['increments'], [])
        self.assertEqual(body['unassigned_increments'], 0)

    def test_archived_section_wave_still_filtered_by_stage(self):
        """Архивный раздел — код проекта: цикл на нём участвует в выборке (§3.5)."""
        wave = self._wave(sections=[self.section_archived])
        self.bind(wave)

        body = self.get().json()

        self.assertEqual(len(body['increments']), 1)


class K3ExternalIdTests(K3TestBase):
    """``external_id`` комплекта — через реестр (§7.2, строка С6)."""

    def _reset_increment_registry(self, increment):
        """Снять строки реестра комплекта — состояние «до К3-6» для приоритета.

        С правкой K-1 создание комплекта **само** пишет строку реестра, поэтому
        сценарий «реестр пуст» приходится строить явно: иначе активным
        источником был бы автоматически присвоенный ``inc:{code}:{number}``.
        """
        SpineExternalId.objects.filter(
            project=self.project,
            object_type='increment',
            object_id=str(increment.pk),
        ).delete()

    def test_registry_is_source_of_truth(self):
        wave = self._wave(sections=[self.section_ar])
        self.bind(wave)
        increment = Increment.objects.get(wave=wave)
        self._reset_increment_registry(increment)
        Increment.objects.filter(pk=increment.pk).update(
            external_id='sod-denorm-1',
        )
        register_external_id(
            project=self.project,
            source='sod',
            external_id='sod-increment-registry-1',
            object_type='increment',
            object_id=str(increment.pk),
            payload_version='k3-sets-v1.0123456789ab',
            payload_hash='a' * 64,
        )

        row = self.rows(self.get())[0]

        self.assertEqual(row['external_id'], 'sod-increment-registry-1')

    def test_denormalized_field_used_when_registry_empty(self):
        wave = self._wave(sections=[self.section_ar])
        self.bind(wave)
        increment = Increment.objects.get(wave=wave)
        self._reset_increment_registry(increment)
        Increment.objects.filter(pk=increment.pk).update(
            external_id='sod-increment-1',
        )

        row = self.rows(self.get())[0]

        self.assertEqual(row['external_id'], 'sod-increment-1')

    def test_increment_without_external_id_is_impossible(self):
        """Ред. 2.6 (``К3-6``): у комплекта в снимке всегда непустой id.

        До пакета К3-6 поле не заполнял никто (``create_increment`` его не
        передавал), поэтому строка уходила с ``external_id: null``, а приёмник
        отклоняет **весь** снимок этапа из-за одной такой строки (§4). Теперь
        идентификатор присваивается при создании по формату §1.2.
        """
        wave = self._wave(sections=[self.section_ar])
        self.bind(wave)
        increment = Increment.objects.get(wave=wave)

        row = self.rows(self.get())[0]

        self.assertEqual(
            row['external_id'],
            f'inc:{self.project.code}:{increment.number}',
        )

    def test_snapshot_with_several_increments_has_no_empty_external_ids(self):
        """Снимок из нескольких строк: пустых ``external_id`` нет ни в одной."""
        first = self._wave(sections=[self.section_ar], name='Первый')
        second = self._wave(sections=[self.section_archived], name='Второй')
        self.bind(first)
        self.bind(second)

        rows = self.rows(self.get())

        self.assertEqual(len(rows), 2)
        for row in rows:
            self.assertTrue(row['external_id'])
            self.assertTrue(row['external_id'].startswith('inc:'))
        self.assertEqual(
            len({row['external_id'] for row in rows}), 2,
        )


class K3PayloadVersionTests(K3TestBase):
    """Версия на факт (§7.1): стабильна без изменений, растёт при изменении."""

    def test_version_stable_between_calls(self):
        wave = self._wave(sections=[self.section_ar])
        self.bind(wave)

        first = self.get().json()
        second = self.get().json()

        self.assertEqual(first['payload_version'], second['payload_version'])
        self.assertNotEqual(first['generated_at'], None)

    def test_version_changes_with_fact(self):
        wave = self._wave(sections=[self.section_ar])
        self.bind(wave)
        before = self.get().json()['payload_version']

        self._increment(wave, [self.section_kr])
        after = self.get().json()['payload_version']

        self.assertNotEqual(before, after)

    def test_version_differs_between_stages(self):
        wave = self._wave(sections=[self.section_ar])
        self.bind(wave)

        self.assertNotEqual(
            self.get().json()['payload_version'],
            self.get(external_id=STAGE_ID_2).json()['payload_version'],
        )


class K3NoWriteTests(K3TestBase):
    """Чтение ничего не меняет: К3 — pull-контракт (§1.1)."""

    def test_get_writes_nothing(self):
        wave = self._wave(sections=[self.section_ar])
        self.bind(wave)
        before = Wave.objects.get(pk=wave.pk).release_stage_external_id
        counts = (
            Wave.objects.count(),
            Increment.objects.count(),
            Section.objects.count(),
        )

        self.get()

        self.assertEqual(
            counts,
            (
                Wave.objects.count(),
                Increment.objects.count(),
                Section.objects.count(),
            ),
        )
        self.assertEqual(
            Wave.objects.get(pk=wave.pk).release_stage_external_id,
            before,
        )


class K3MissingExternalIdTests(K3TestBase):
    """Отказ снимка при комплекте без ``external_id`` (дополнение 2.6, `К3-6`).

    Контракт (§2.3, §4, §5.6) запрещает оба обхода: `200` с `external_id: null`
    (приёмник отклоняет весь снимок) и молчаливое выбрасывание строки (это ложь
    о покрытии — `increments_count` падает, `has_gap` становится `true`). Поэтому
    снимок в этом состоянии **не отдаётся**: `409 state_conflict` с перечнем.

    Состояние «комплект без идентификатора» через сервис недостижимо
    (`Increment.save` присваивает его при вставке), поэтому оно строится явно —
    `QuerySet.update()` и снятие строк реестра: ровно так выглядят легаси-данные,
    ручная правка в админке и импорт мимо ORM.
    """

    def _break_external_id(self, increment):
        SpineExternalId.objects.filter(
            project=self.project,
            object_type='increment',
            object_id=str(increment.pk),
        ).delete()
        Increment.objects.filter(pk=increment.pk).update(external_id=None)

    def test_snapshot_refused_with_offender_list(self):
        wave = self._wave(sections=[self.section_ar])
        self.bind(wave)
        increment = Increment.objects.get(wave=wave)
        self._break_external_id(increment)

        response = self.get()

        self.assertEqual(response.status_code, 409)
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
        # Никакой «частичной правды»: ни снимка, ни блока покрытия в теле нет.
        self.assertNotIn('increments', body)
        self.assertNotIn('section_coverage', body)
        self.assertNotIn('unassigned_increments', body)
        # Перечень в теле сохранён целиком — это и есть «честный отказ».
        self.assertIn('details', body)

    def test_refusal_lists_every_offender(self):
        first = self._wave(sections=[self.section_ar], name='Первый')
        second = self._wave(sections=[self.section_archived], name='Второй')
        self.bind(first)
        self.bind(second)
        increments = sorted(
            Increment.objects.filter(wave__in=[first, second]),
            key=lambda item: item.number,
        )
        for increment in increments:
            self._break_external_id(increment)

        body = self.get().json()

        self.assertEqual(body['details']['count'], 2)
        self.assertEqual(
            [item['increment_id'] for item in body['details']['increments']],
            [increment.pk for increment in increments],
        )

    def test_snapshot_returns_after_data_fixed(self):
        wave = self._wave(sections=[self.section_ar])
        self.bind(wave)
        increment = Increment.objects.get(wave=wave)
        self._break_external_id(increment)
        self.assertEqual(self.get().status_code, 409)

        restored = f'inc:{self.project.code}:{increment.number}'
        Increment.objects.filter(pk=increment.pk).update(external_id=restored)

        response = self.get()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()['increments'][0]['external_id'], restored,
        )

    def test_closed_registry_row_falls_back_to_denormalized_id(self):
        """Закрытая строка реестра — не идентификатор; резерв — поле (§7.2)."""
        wave = self._wave(sections=[self.section_ar])
        self.bind(wave)
        increment = Increment.objects.get(wave=wave)
        SpineExternalId.objects.filter(
            project=self.project,
            object_type='increment',
            object_id=str(increment.pk),
        ).update(is_active=False, superseded_at=timezone.now())

        response = self.get()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()['increments'][0]['external_id'],
            increment.external_id,
        )

    def test_deleted_registry_row_without_field_is_refused(self):
        """Строка реестра удалена и поле пусто — отказ, а не `null`."""
        wave = self._wave(sections=[self.section_ar])
        self.bind(wave)
        increment = Increment.objects.get(wave=wave)
        self._break_external_id(increment)
        self.assertFalse(
            SpineExternalId.objects.filter(
                object_id=str(increment.pk),
            ).exists(),
        )

        response = self.get()

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()['details']['count'], 1)

    def test_increment_of_other_stage_does_not_block_snapshot(self):
        """Отказ относится к этапу запроса, а не к проекту целиком."""
        broken_stage = self._wave(sections=[self.section_ar], name='Чужой')
        self.bind(broken_stage, STAGE_ID_2)
        broken = Increment.objects.get(wave=broken_stage)
        self._break_external_id(broken)
        own = self._wave(sections=[self.section_ar], name='Свой')
        self.bind(own)

        response = self.get()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()['increments']), 1)


class K3RouteTests(TestCase):
    """Маршрут объявлен под именами, которые ожидает ГИП (§4)."""

    def test_route_name_and_path(self):
        from django.urls import reverse

        self.assertEqual(
            reverse('api_project_increments', args=['K2-01']),
            '/api/v1/projects/K2-01/increments/',
        )
