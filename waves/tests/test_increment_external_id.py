"""``external_id`` комплекта — §1.2, §4, §7.1, §7.2 (пакет К3-6, шаг R6).

Покрывает: присвоение идентификатора при создании по формату §1.2,
``inc:{project_code}:{number}``; запись строки реестра ``spine_external_id``
(``object_type="increment"``, ``source="sod"``) в той же транзакции, что
создание; невозможность комплекта без идентификатора (инвариант модели для
путей мимо сервиса); отсутствие переиспользования номера и идентификатора
после удаления черновика; бэкфилл ``waves.0005`` и его обратный ход.

Реестр — единственный источник истины о соответствии (§7.2), поэтому проверки
идут по строкам ``spine_external_id``, а не только по полю модели.
"""

import importlib
from unittest.mock import patch

from django.apps import apps

from storage.domain.spine_models import SpineExternalId
from storage.domain.services.spine_external_ids import SOURCE_SOD

from waves.domain import increments
from waves.domain.increment_registry import increment_fact
from waves.domain.models import Increment, increment_external_id
from waves.tests.increment_base import IncrementTestBase

BACKFILL_MODULE = 'waves.migrations.0005_increment_external_id_backfill'


def _backfill(name):
    """Функция миграции бэкфилла: ``(apps, None)`` — schema_editor не нужен."""
    module = importlib.import_module(BACKFILL_MODULE)
    return getattr(module, name)(apps, None)


class IncrementExternalIdTests(IncrementTestBase):
    """Присвоение и регистрация идентификатора при создании комплекта."""

    def test_create_assigns_external_id_by_contract_format(self):
        increment = self._increment()

        self.assertEqual(
            increment.external_id,
            increment_external_id(self.project.code, increment.number),
        )
        self.assertTrue(increment.external_id.startswith('inc:'))

    def test_create_registers_row_in_registry(self):
        increment = self._increment()

        row = SpineExternalId.objects.get(
            project=self.project,
            source=SOURCE_SOD,
            external_id=increment.external_id,
        )
        self.assertEqual(row.object_type, SpineExternalId.ObjectType.INCREMENT)
        self.assertEqual(row.object_id, str(increment.pk))
        self.assertTrue(row.is_active)
        payload_version, payload_hash = increment_fact(increment)
        self.assertEqual(row.payload_version, payload_version)
        self.assertEqual(row.payload_hash, payload_hash)

    def test_two_increments_get_distinct_external_ids(self):
        first = self._increment('Комплект 1')
        second = self._increment('Комплект 2')

        self.assertNotEqual(first.external_id, second.external_id)
        self.assertEqual(
            SpineExternalId.objects.filter(
                project=self.project, object_type='increment',
            ).count(),
            2,
        )

    def test_increment_without_external_id_is_impossible_via_orm(self):
        """Путь мимо сервиса тоже оставляет непустой идентификатор."""
        increment = Increment.objects.create(
            project=self.project,
            wave=self.wave,
            number=99,
            name='Комплект мимо сервиса',
            created_by=self.gip,
        )

        self.assertEqual(
            increment.external_id,
            increment_external_id(self.project.code, 99),
        )

    def test_registry_failure_rolls_back_creation(self):
        """Запись реестра — в той же транзакции: отказал реестр — нет комплекта."""
        with patch(
            'waves.domain.increment_registry.register_external_id',
            side_effect=RuntimeError('реестр недоступен'),
        ):
            with self.assertRaises(RuntimeError):
                self._increment()

        self.assertFalse(Increment.objects.filter(project=self.project).exists())
        self.assertFalse(
            SpineExternalId.objects.filter(
                project=self.project, object_type='increment',
            ).exists(),
        )

    def test_number_and_external_id_are_not_reused_after_draft_deleted(self):
        """§1.2: идентификатор не переиспользуется — номер после удаления не отдаётся.

        ``delete_draft_increment`` удаляет строку физически, а номер выдавался
        как ``max + 1``: без пропуска занятых номеров повторная сборка получила
        бы тот же ``external_id`` на другом объекте, и реестр отказал бы
        созданию (§7.2 — перевешивание запрещено).
        """
        first = self._increment('Первый')
        first_number, first_external_id = first.number, first.external_id
        increments.delete_draft_increment(self.gip, first)

        second = self._increment('Второй')

        self.assertGreater(second.number, first_number)
        self.assertNotEqual(second.external_id, first_external_id)
        # Строка реестра удалённого комплекта остаётся историей (§7.2).
        self.assertTrue(
            SpineExternalId.objects.filter(
                project=self.project,
                source=SOURCE_SOD,
                external_id=first_external_id,
            ).exists(),
        )


class IncrementExternalIdBackfillTests(IncrementTestBase):
    """Бэкфилл ``waves.0005``: формат §1.2, строка реестра, обратный ход."""

    def setUp(self):
        super().setUp()
        self.increment = self._increment()
        # Состояние «до миграции»: поле пустое, строки реестра нет.
        Increment.objects.filter(pk=self.increment.pk).update(external_id=None)
        SpineExternalId.objects.filter(
            project=self.project, object_type='increment',
        ).delete()
        self.increment.refresh_from_db()

    def test_backfill_assigns_format(self):
        _backfill('assign_increment_external_ids')

        self.increment.refresh_from_db()
        self.assertEqual(
            self.increment.external_id,
            increment_external_id(self.project.code, self.increment.number),
        )

    def test_backfill_registers_row(self):
        _backfill('assign_increment_external_ids')

        self.increment.refresh_from_db()
        row = SpineExternalId.objects.get(
            project=self.project,
            source=SOURCE_SOD,
            external_id=self.increment.external_id,
        )
        self.assertEqual(row.object_id, str(self.increment.pk))
        self.assertTrue(row.is_active)

    def test_backfill_is_idempotent(self):
        _backfill('assign_increment_external_ids')
        _backfill('assign_increment_external_ids')

        self.assertEqual(
            SpineExternalId.objects.filter(
                project=self.project, object_type='increment',
            ).count(),
            1,
        )

    def test_reverse_takes_back_assigned_values_and_rows(self):
        _backfill('assign_increment_external_ids')
        _backfill('clear_increment_external_ids')

        self.increment.refresh_from_db()
        self.assertIsNone(self.increment.external_id)
        self.assertFalse(
            SpineExternalId.objects.filter(
                project=self.project, object_type='increment',
            ).exists(),
        )

    def test_reverse_keeps_composition_and_checklist(self):
        items = self.increment.items.count()
        dod_items = self.increment.dod_items.count()
        _backfill('assign_increment_external_ids')
        _backfill('clear_increment_external_ids')

        self.increment.refresh_from_db()
        self.assertEqual(self.increment.items.count(), items)
        self.assertEqual(self.increment.dod_items.count(), dod_items)
