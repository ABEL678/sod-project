"""Сквозные тесты шага 5 §5.3 — группировка циклов при приёме этапа (пакет С5).

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.5: §5.3 шаг 5
(«СОД относит к этапу циклы, попадающие в рамку по пересечению дат; если
область задана — только циклы, у которых хотя бы один раздел входит в
``section_scope``»), §5.3.1 (правило OR и приоритет ручного решения лида),
§5.4 (``accepted``/``closed`` — новые циклы не привязываются, ``cancelled`` —
отвязка в ``null``), §5.2.1 (``details.warnings[]``) и решения владельца
В1–В4 пакета С5.

Модуль отдельный — правило репозитория «файл ≤ 800 строк»: базовое окружение
(компания, проект, разделы, токен, тело этапа) берётся из
``test_k2_release_stage_sync_api.ReleaseStageSyncTestBase``, здесь — только
матрица группировки. Доменные единицы — ``waves.tests.test_release_stage_grouping``.

Что проверяется сквозь маршрут:

* цикл в рамке относится при приёме; цикл вне рамки — нет;
* область сужает отнесение по правилу OR, комплекты ``draft`` учитываются (В3);
* повтор того же факта (``duplicate``) **не** группирует;
* ``partial`` по вехам группирует — запись этапа состоялась;
* ``accepted``/``closed`` новые циклы не привязывают;
* ``cancelled`` отвязывает цикл в ``null``, цикл не удаляется (§5.4);
* этап без плановых дат ничего не относит и даёт замечание в ответе (В1);
* смена границ после группировки — циклы не переотнесены, замечание в ответе
  (``release_stage_frame_changed``, §5.4, M-1 аудита С5);
* отказ по области (``409``, ``422 empty_section_scope``) — ноль записи, в том
  числе ноль привязок;
* отказ шага 6 (реестр) откатывает привязки шага 5 — строка цикла остаётся
  ``None``, записи нет вовсе (M-2 аудита С5, атомарность §5.3).
"""

from datetime import date
from unittest import mock

from external_api.tests.test_k2_release_stage_sync_api import (
    EXTERNAL_ID,
    ReleaseStageSyncTestBase,
)
from storage.domain.models import Document, DocumentVersion
from storage.domain.services import (
    ExternalIdConflict,
    ExternalIdVersionRollback,
)
from waves.domain.models import Increment, IncrementItem, Wave
from waves.domain.release_stage_grouping import (
    WARNING_FRAME_CHANGED,
    WARNING_FRAME_NOT_SET,
)

# Рамка этапа по умолчанию в базовом теле: 2027-01-10 .. 2027-03-31.
FRAME_START = date(2027, 1, 10)
FRAME_END = date(2027, 3, 31)


class ReleaseStageGroupingApiTestBase(ReleaseStageSyncTestBase):
    """Базовое окружение К2 плюс фабрики циклов и комплектов."""

    def _wave(self, start_date=FRAME_START, end_date=FRAME_END,
              sections=(), name='Цикл'):
        number = Wave.objects.filter(project=self.project).count() + 1
        wave = Wave.objects.create(
            project=self.project,
            number=number,
            goal=f'Предъявить ПД: {name}',
            start_date=start_date,
            end_date=end_date,
            created_by=self.admin,
        )
        if sections:
            self._increment(wave, sections)
        return wave

    def _increment(self, wave, sections):
        increment = Increment.objects.create(
            project=self.project,
            wave=wave,
            number=Increment.objects.count() + 1,
            name=f'Комплект цикла {wave.number}',
            created_by=self.admin,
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
            created_by=self.admin,
        )
        return DocumentVersion.objects.create(
            document=document,
            version_number=1,
            file=f'documents/k2-c5-{document.code}.pdf',
            file_size=1024,
            uploaded_by=self.admin,
            reason_text='Тестовая версия (фикстура С5)',
        )

    def bound_to(self, wave, expected):
        """Привязка цикла к этапу — единственный признак отнесения (С5-1)."""
        wave.refresh_from_db()
        self.assertEqual(wave.release_stage_external_id, expected)


class ReleaseStageGroupingApiTests(ReleaseStageGroupingApiTestBase):
    """Отнесение по рамке, области и статусу этапа (§5.3 шаг 5, §5.3.1)."""

    def test_wave_in_frame_is_grouped(self):
        wave = self._wave(sections=[self.section_ar])

        response = self.post(self.payload())

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['status'], 'ok')
        self.bound_to(wave, EXTERNAL_ID)

    def test_wave_outside_frame_is_not_grouped(self):
        wave = self._wave(date(2028, 1, 1), date(2028, 2, 1))

        response = self.post(self.payload())

        self.assertEqual(response.status_code, 200, response.content)
        self.bound_to(wave, None)

    def test_scope_limits_grouping(self):
        """Область сужает отнесение: цикл чужого раздела не привязывается."""
        mine = self._wave(sections=[self.section_ar])
        foreign = self._wave(sections=[self.section_kr])

        response = self.post(self.payload(section_scope=['АР']))

        self.assertEqual(response.status_code, 200, response.content)
        self.bound_to(mine, EXTERNAL_ID)
        self.bound_to(foreign, None)

    def test_multisection_wave_grouped_by_partial_scope(self):
        """§5.3.1 правило OR: часть разделов в области — цикл относится."""
        wave = self._wave(sections=[self.section_ar, self.section_kr])

        response = self.post(self.payload(section_scope=['КР']))

        self.assertEqual(response.status_code, 200, response.content)
        self.bound_to(wave, EXTERNAL_ID)

    def test_draft_increment_counts(self):
        """В3: раздел цикла — разделы комплектов любого статуса, включая draft."""
        wave = self._wave(sections=[self.section_ar])
        self.assertEqual(
            Increment.objects.get(wave=wave).status,
            Increment.Status.DRAFT,
        )

        response = self.post(self.payload(section_scope=['АР']))

        self.assertEqual(response.status_code, 200, response.content)
        self.bound_to(wave, EXTERNAL_ID)


class ReleaseStageGroupingRepeatTests(ReleaseStageGroupingApiTestBase):
    """Повтор и ``partial``: шаг 5 идёт только по состоявшейся записи (§5.3)."""

    def test_duplicate_does_not_group(self):
        """Повтор того же факта — ``duplicate`` и ноль привязок."""
        self._wave(sections=[self.section_ar])
        first = self.post(self.payload())
        self.assertEqual(first.status_code, 200, first.content)

        late = self._wave(sections=[self.section_ar])
        repeat = self.post(self.payload())

        self.assertEqual(repeat.status_code, 200, repeat.content)
        self.assertEqual(repeat.json()['status'], 'duplicate')
        self.bound_to(late, None)

    def test_partial_by_milestones_still_groups(self):
        """``partial`` по вехам запись этапа выполняет — шаг 5 тоже."""
        wave = self._wave(sections=[self.section_ar])
        payload = self.payload(
            milestones=[
                {
                    'external_id': 'gip-ms-1',
                    'formulation': 'Согласование ПД',
                    'milestone_type': 'approval',
                    'planned_date': '2027-02-01',
                },
                {'external_id': 'gip-ms-bad', 'planned_date': 'не-дата'},
            ],
        )

        response = self.post(payload)

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['status'], 'partial')
        self.bound_to(wave, EXTERNAL_ID)

    def test_unknown_section_code_writes_nothing(self):
        """``409`` по области — ноль записи, значит и ноль привязок."""
        wave = self._wave(sections=[self.section_ar])

        response = self.post(self.payload(section_scope=['НЕТ-ТАКОГО']))

        self.assertEqual(response.status_code, 409, response.content)
        self.bound_to(wave, None)
        self.assertNoWrite()

    def test_empty_section_scope_writes_no_bindings(self):
        """m-10: ``section_scope: []`` → ``422`` и ноль привязок (§5.2.1)."""
        wave = self._wave(sections=[self.section_ar])

        response = self.post(self.payload(section_scope=[]))

        self.assertEqual(response.status_code, 422, response.content)
        self.assertEqual(
            response.json()['details'],
            {'reason': 'empty_section_scope'},
        )
        self.bound_to(wave, None)
        self.assertNoWrite()


class ReleaseStageGroupingLifecycleTests(ReleaseStageGroupingApiTestBase):
    """Жизненный цикл этапа и рамка (В1, §5.4)."""

    def test_accepted_stage_does_not_bind(self):
        wave = self._wave(sections=[self.section_ar])

        response = self.post(self.payload(status='accepted'))

        self.assertEqual(response.status_code, 200, response.content)
        self.bound_to(wave, None)

    def test_closed_stage_does_not_bind(self):
        wave = self._wave(sections=[self.section_ar])

        response = self.post(self.payload(status='closed'))

        self.assertEqual(response.status_code, 200, response.content)
        self.bound_to(wave, None)

    def test_cancelled_detaches_to_null(self):
        """§5.4: отмена отвязывает цикл, строка цикла остаётся."""
        wave = self._wave(sections=[self.section_ar])
        first = self.post(self.payload())
        self.assertEqual(first.status_code, 200, first.content)
        self.bound_to(wave, EXTERNAL_ID)

        cancel = self.post(self.payload(status='cancelled'))

        self.assertEqual(cancel.status_code, 200, cancel.content)
        self.bound_to(wave, None)
        self.assertTrue(Wave.objects.filter(pk=wave.pk).exists())

    def test_stage_without_frame_warns(self):
        """В1: этап без плановых дат — циклы не отнесены, замечание видно."""
        wave = self._wave(sections=[self.section_ar])

        response = self.post(self.payload(
            planned_start_date=None,
            planned_end_date=None,
        ))

        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertIn(WARNING_FRAME_NOT_SET, body['details']['warnings'])
        self.bound_to(wave, None)

    def test_changed_frame_after_grouping_warns(self):
        """§5.4 «Смена границ (даты)»: привязка цела, расхождение видно (M-1)."""
        wave = self._wave(sections=[self.section_ar])
        first = self.post(self.payload())
        self.assertEqual(first.status_code, 200, first.content)
        self.bound_to(wave, EXTERNAL_ID)
        self.assertNotIn(
            WARNING_FRAME_CHANGED,
            first.json()['details']['warnings'],
        )

        changed = self.post(self.payload(planned_end_date='2027-04-30'))

        self.assertEqual(changed.status_code, 200, changed.content)
        self.assertIn(
            WARNING_FRAME_CHANGED,
            changed.json()['details']['warnings'],
        )
        # §5.4: уже сгруппированные циклы не переотнос**ятся** — только замечание.
        self.bound_to(wave, EXTERNAL_ID)


class ReleaseStageGroupingAtomicityTests(ReleaseStageGroupingApiTestBase):
    """Атомарность шагов 5 и 6 (§5.3): отказ реестра откатывает привязки.

    M-2 аудита С5: инвариант «отказ шага 6 откатывает привязки цикла вместе с
    этапом и вехами» объявлен в ARCHITECTURE 1.44 п. 4, но закоммиченного
    теста не имел. Подмена ``register_external_id`` — единственный способ
    воспроизвести отказ реестра без порчи строк реестра.
    """

    def _post_with_registry_error(self, error):
        wave = self._wave(sections=[self.section_ar])
        with mock.patch(
            'storage.domain.services.spine_release_stages.register_external_id',
            side_effect=error,
        ):
            response = self.post()
        return wave, response

    def test_registry_conflict_rolls_back_bindings(self):
        """``ExternalIdConflict`` → ``409``, цикл в рамке остаётся свободным."""
        wave, response = self._post_with_registry_error(
            ExternalIdConflict('та же версия факта, другой хеш'),
        )

        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual(response.json()['code'], 'idempotency_conflict')
        self.bound_to(wave, None)
        self.assertNoWrite()

    def test_registry_version_rollback_rolls_back_bindings(self):
        """``ExternalIdVersionRollback`` → ``422``, привязки тоже откатаны."""
        wave, response = self._post_with_registry_error(
            ExternalIdVersionRollback('версия старее активной'),
        )

        self.assertEqual(response.status_code, 422, response.content)
        self.assertEqual(response.json()['code'], 'version_rollback')
        self.bound_to(wave, None)
        self.assertNoWrite()
