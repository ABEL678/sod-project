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
from django.core.exceptions import ValidationError
from django.db import connection
from django.test.utils import CaptureQueriesContext

from storage.domain.spine_models import SpineExternalId
from storage.domain.services.spine_external_ids import SOURCE_SOD

from waves.domain import increments
from waves.domain.increment_registry import increment_fact
from waves.domain.models import (
    Increment,
    IncrementNumberSequence,
    increment_external_id,
)
from waves.tests.increment_base import IncrementTestBase

BACKFILL_MODULE = 'waves.migrations.0005_increment_external_id_backfill'
SEQUENCE_MODULE = 'waves.migrations.0006_increment_number_sequence'


def _backfill(name):
    """Функция миграции бэкфилла: ``(apps, None)`` — schema_editor не нужен."""
    module = importlib.import_module(BACKFILL_MODULE)
    return getattr(module, name)(apps, None)


def _sequence_migration(name):
    """Шаг миграции счётчика номеров; ``apps`` — актуальные модели (см. K-4)."""
    module = importlib.import_module(SEQUENCE_MODULE)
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

    def test_orm_created_increment_registers_registry_row(self):
        """K-1(а): путь мимо сервиса тоже оставляет строку реестра (§7.2)."""
        increment = Increment.objects.create(
            project=self.project,
            wave=self.wave,
            number=42,
            name='Комплект мимо сервиса',
            created_by=self.gip,
        )

        row = SpineExternalId.objects.get(
            project=self.project,
            source=SOURCE_SOD,
            external_id=increment_external_id(self.project.code, 42),
        )
        self.assertEqual(row.object_id, str(increment.pk))
        self.assertEqual(row.object_type, SpineExternalId.ObjectType.INCREMENT)
        self.assertTrue(row.is_active)

    def test_orm_created_number_is_not_reused_after_deletion(self):
        """K-1(б): удаление комплекта мимо сервиса не открывает номер заново.

        До правки номер считался свободным, если строки реестра нет: комплект,
        заведённый в обход сервиса и удалённый, отдавал свой ``external_id``
        новому объекту — прямое нарушение §1.2.
        """
        bypass = Increment.objects.create(
            project=self.project,
            wave=self.wave,
            number=7,
            name='Комплект мимо сервиса',
            created_by=self.gip,
        )
        bypass_external_id = bypass.external_id
        increments.delete_draft_increment(self.gip, bypass)

        created = self._increment('После удаления')

        self.assertGreater(created.number, 7)
        self.assertNotEqual(created.external_id, bypass_external_id)
        self.assertEqual(
            Increment.objects.filter(
                project=self.project, number=7,
            ).count(),
            0,
        )
        self.assertEqual(
            IncrementNumberSequence.objects.get(project=self.project).last_number,
            created.number,
        )

    def test_delete_draft_increment_closes_registry_row(self):
        """K-3: активная строка реестра удалённого комплекта закрывается (§7.2)."""
        increment = self._increment('Черновик')
        external_id = increment.external_id

        increments.delete_draft_increment(self.gip, increment)

        row = SpineExternalId.objects.get(
            project=self.project,
            source=SOURCE_SOD,
            external_id=external_id,
        )
        self.assertFalse(row.is_active)
        self.assertIsNotNone(row.superseded_at)
        # Закрытая строка держит номер: номер занят и в реестре, и счётчиком.
        self.assertEqual(
            IncrementNumberSequence.objects.get(project=self.project).last_number,
            increment.number,
        )

    def test_sequence_counts_issued_numbers(self):
        """Счётчик хранит наибольший выданный номер проекта (K-1)."""
        first = self._increment('Комплект 1')
        second = self._increment('Комплект 2')

        self.assertEqual(first.number, 1)
        self.assertEqual(second.number, 2)
        self.assertEqual(
            IncrementNumberSequence.objects.get(project=self.project).last_number,
            2,
        )

    def test_explicit_number_of_deleted_increment_is_refused(self):
        """H-1: явный номер удалённого комплекта не занимается повторно (§1.2).

        До правки проверка была только на активной строке реестра: закрытая
        строка удалённого комплекта не мешала вставке с тем же номером, и тот
        же ``external_id`` уезжал на новый объект — обход §1.2 через явный
        ``number``.
        """
        deleted = Increment.objects.create(
            project=self.project,
            wave=self.wave,
            number=7,
            name='Удаляемый комплект',
            created_by=self.gip,
        )
        deleted_external_id = deleted.external_id
        increments.delete_draft_increment(self.gip, deleted)

        with self.assertRaisesMessage(
            ValidationError, 'уже выдавался',
        ):
            Increment.objects.create(
                project=self.project,
                wave=self.wave,
                number=7,
                name='Подмена идентификатора',
                created_by=self.gip,
            )

        # Объекта нет и идентификатор не перевешен на другой объект.
        self.assertFalse(
            Increment.objects.filter(project=self.project, number=7).exists(),
        )
        active_rows = SpineExternalId.objects.filter(
            project=self.project,
            source=SOURCE_SOD,
            external_id=deleted_external_id,
            is_active=True,
        )
        self.assertFalse(active_rows.exists())

    def test_explicit_number_is_refused_without_registry_row(self):
        """H-1: номер держит и счётчик — даже если строки реестра нет."""
        created = Increment.objects.create(
            project=self.project,
            wave=self.wave,
            number=5,
            name='Комплект мимо сервиса',
            created_by=self.gip,
        )
        # Состояние «истории в реестре нет»: занятость держит только счётчик.
        SpineExternalId.objects.filter(
            project=self.project, object_type='increment',
        ).delete()
        created.delete()

        with self.assertRaisesMessage(ValidationError, 'уже выдавался'):
            Increment.objects.create(
                project=self.project,
                wave=self.wave,
                number=5,
                name='Повтор номера',
                created_by=self.gip,
            )

    def test_number_is_reserved_after_project_lock(self):
        """H-2: порядок блокировок «проект → счётчик» на пути ``save()``.

        Обратный порядок (счётчик → проект) давал цикл с сервисной выдачей
        номера (``_allocate_increment_number``) и дедлок. Проверяется по
        последовательности SQL: ``FOR UPDATE`` строки проекта идёт до записи в
        ``waves_incrementnumbersequence``.
        """
        self._increment('Первый комплект')

        with CaptureQueriesContext(connection) as queries:
            Increment.objects.create(
                project=self.project,
                wave=self.wave,
                number=10,
                name='Второй комплект',
                created_by=self.gip,
            )

        sql = [query['sql'] for query in queries.captured_queries]
        counter_table = IncrementNumberSequence._meta.db_table
        project_lock = next(
            index for index, text in enumerate(sql)
            if 'FOR UPDATE' in text and 'storage_project' in text
        )
        counter_write = next(
            index for index, text in enumerate(sql)
            if counter_table in text
            and (text.lstrip().upper().startswith('UPDATE')
                 or text.lstrip().upper().startswith('INSERT'))
        )
        self.assertLess(project_lock, counter_write)

    def test_delete_outside_service_closes_registry_row(self):
        """H-3: любой путь удаления закрывает строку реестра (§7.2).

        ``QuerySet.delete()`` идёт через коллектор Django и ``Model.delete()``
        не вызывает — сторож стоит на ``pre_delete`` модели, поэтому строка не
        остаётся активной на удалённый объект.
        """
        increment = self._increment('Комплект мимо сервиса')
        external_id = increment.external_id

        Increment.objects.filter(pk=increment.pk).delete()

        row = SpineExternalId.objects.get(
            project=self.project,
            source=SOURCE_SOD,
            external_id=external_id,
        )
        self.assertFalse(row.is_active)
        self.assertIsNotNone(row.superseded_at)
        # История осталась: номер по-прежнему занят.
        self.assertTrue(
            SpineExternalId.objects.filter(
                project=self.project,
                source=SOURCE_SOD,
                external_id=external_id,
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

    def test_reverse_keeps_foreign_and_closed_rows(self):
        """M-1: обратный ход снимает только строки своей версии факта."""
        _backfill('assign_increment_external_ids')
        self.increment.refresh_from_db()
        payload_version, payload_hash = increment_fact(self.increment)
        SpineExternalId.objects.create(
            project=self.project,
            source=SOURCE_SOD,
            external_id=increment_external_id(
                self.project.code, self.increment.number,
            ),
            object_type=SpineExternalId.ObjectType.INCREMENT,
            object_id=str(self.increment.pk),
            payload_version='k3-sets-v1.manual000000',
            payload_hash=payload_hash,
            is_active=False,
        )

        _backfill('clear_increment_external_ids')

        self.assertEqual(
            SpineExternalId.objects.filter(
                project=self.project, object_type='increment',
            ).count(),
            1,
        )
        self.assertTrue(
            SpineExternalId.objects.filter(
                project=self.project,
                payload_version='k3-sets-v1.manual000000',
            ).exists(),
        )
        self.assertFalse(
            SpineExternalId.objects.filter(
                project=self.project,
                payload_version=payload_version,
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

class IncrementNumberSequenceMigrationTests(IncrementTestBase):
    """Миграция ``waves.0006`` — счётчик по истории и обратный ход (K-1)."""

    def test_seed_uses_registry_history_of_deleted_increment(self):
        """Счётчик поднимается по реестру: номер физически удалённого занят."""
        increment = self._increment('Удалённый черновик')
        number = increment.number
        increments.delete_draft_increment(self.gip, increment)
        # Состояние «до миграции»: счётчика нет, история осталась в реестре.
        IncrementNumberSequence.objects.all().delete()

        _sequence_migration('seed_increment_number_sequences')

        self.assertEqual(
            IncrementNumberSequence.objects.get(project=self.project).last_number,
            number,
        )

    def test_reverse_drops_counters(self):
        """Обратный ход снимает строки счётчиков (выдача возвращается к max+1)."""
        self._increment('Комплект')

        _sequence_migration('drop_increment_number_sequences')

        self.assertFalse(
            IncrementNumberSequence.objects.filter(
                project=self.project,
            ).exists(),
        )
