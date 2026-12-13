"""Протокол предъявления (пакет Ф0.3): модели, писатель исходов, реестр, связи.

Источник требований — ``docs/MASTER_SPEC_4.0.md`` §2.2/§7 (модели
``PresentationRecord``/``PresentationOutcome``, сервис ``present_increments``) и
``docs/SPINE_CONTRACTS_K1_K5.md`` §1.2 (``pres:{project_code}:{number}``
присваивает СОД, идентификатор неизменяем и не переиспользуется), §7.2 (реестр
``spine_external_id`` — единственный источник истины о соответствии), §1.1/:510
(К5 отдаёт ``presentation.external_id`` и исход).

Группы:

* ``PresentationServiceTests`` — доменная функция предъявления: протокол,
  статусы, журнал, реестр, права, отказы;
* ``PresentationIdentityTests`` — идентификатор: формат §1.2, регистрация в
  реестре **в той же транзакции**, запрет переиспользования номера;
* ``OutcomeWriterTests`` — единственный путь записи исхода и **невозможность
  обхода**: ``save()``, ``objects.create()``, ``bulk_create()``,
  ``QuerySet.update()`` и сырой ``SQL INSERT`` без разрешения сервиса;
* ``ProtocolImmutabilityTests`` — протокол не переписывается ни моделью, ни
  сырым ``UPDATE``;
* ``IssueLinkTests`` — замечания относятся к протоколу, а через него — к циклу
  и этапу выпуска (фильтр этапа для К5).
"""

from datetime import date
from unittest.mock import patch

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.test import TestCase

from storage.domain.models import Document, Project, Section
from storage.domain.services.spine_external_ids import (
    SOURCE_SOD,
    ExternalIdFactInvalid,
    ExternalIdRegistryError,
)
from storage.domain.spine_models import SpineExternalId

from issues.models import Issue

from waves.domain import increments, presentations
from waves.domain.models import (
    INCREMENT_STATUS_CHANGE_ERROR,
    Increment,
    IncrementStatusLog,
)
from waves.domain.presentation_models import (
    PRESENTATION_OUTCOME_IMMUTABLE_ERROR,
    PRESENTATION_OUTCOME_WRITE_ERROR,
    PRESENTATION_RECORD_IMMUTABLE_ERROR,
    PRESENTATION_RECORD_WRITE_ERROR,
    PresentationOutcome,
    PresentationOutcomeWriteError,
    PresentationRecord,
    PresentationRecordWriteError,
    presentation_external_id,
)
from waves.domain.services import create_wave
from waves.tests.increment_base import TODAY, IncrementTestBase

STAGE_ID = 'gip-stage-f03a1b2c3d4e5f60'
PARTICIPANTS = 'ГИП Петров; заказчик Сидоров'


class PresentationTestBase(IncrementTestBase):
    """Окружение комплекта + готовый к предъявлению комплект."""

    def _ready_increment(self, name='Комплект к предъявлению', versions=None):
        increment = self._increment(name=name, versions=versions)
        self._close_required(increment)
        return increments.mark_ready(self.gip, increment)

    def _present(self, increment, participants=PARTICIPANTS):
        return presentations.present_increments(
            self.gip, self.wave, [increment.pk], TODAY, participants,
        )

    def _issue(self, document=None, text='Штамп не по ГОСТ'):
        return Issue.objects.create(
            document=document or self.doc_ar,
            version=self.version_ar if document is None else None,
            author=self.gip,
            description=text,
        )


class PresentationServiceTests(PresentationTestBase):
    """``present_increments`` — предъявление комплектов цикла (спека §2.2)."""

    def test_present_creates_record_status_and_log(self):
        increment = self._ready_increment()

        record = self._present(increment)

        self.assertEqual(record.number, 1)
        self.assertEqual(record.project_id, self.project.pk)
        self.assertEqual(record.wave_id, self.wave.pk)
        self.assertEqual(record.date, TODAY)
        self.assertEqual(record.created_by_id, self.gip.pk)
        increment.refresh_from_db()
        self.assertEqual(increment.status, Increment.Status.PRESENTED)
        self.assertEqual(increment.presentation_record_id, record.pk)
        log = IncrementStatusLog.objects.filter(increment=increment).last()
        self.assertEqual(log.old_status, Increment.Status.READY)
        self.assertEqual(log.new_status, Increment.Status.PRESENTED)
        self.assertEqual(log.changed_by_id, self.gip.pk)

    def test_present_several_increments_in_one_protocol(self):
        first = self._ready_increment('Комплект А')
        second = self._ready_increment('Комплект Б')

        record = presentations.present_increments(
            self.gip, self.wave, [first.pk, second.pk], TODAY, 'Стороны',
        )

        for increment in (first, second):
            increment.refresh_from_db()
            self.assertEqual(increment.status, Increment.Status.PRESENTED)
            self.assertEqual(increment.presentation_record_id, record.pk)

    def test_present_rejects_not_ready_increment(self):
        draft = self._increment(name='Черновик')

        with self.assertRaisesMessage(ValueError, 'не в статусе «Готов»'):
            presentations.present_increments(
                self.gip, self.wave, [draft.pk], TODAY, 'Стороны',
            )
        self.assertFalse(PresentationRecord.objects.exists())
        draft.refresh_from_db()
        self.assertEqual(draft.status, Increment.Status.DRAFT)

    def test_present_requires_gip_or_admin(self):
        increment = self._ready_increment()

        with self.assertRaises(PermissionDenied):
            presentations.present_increments(
                self.dev, self.wave, [increment.pk], TODAY, 'Стороны',
            )
        self.assertFalse(PresentationRecord.objects.exists())

    def test_present_rejects_increment_of_other_wave(self):
        increment = self._ready_increment()
        other_wave = create_wave(
            self.gip, self.project, 'Второй цикл', TODAY, date(2026, 12, 31),
        )

        with self.assertRaisesMessage(ValueError, 'не принадлежит циклу'):
            presentations.present_increments(
                self.gip, other_wave, [increment.pk], TODAY, 'Стороны',
            )

    def test_present_requires_participants_and_date(self):
        increment = self._ready_increment()

        with self.assertRaisesMessage(ValueError, 'без участников'):
            presentations.present_increments(
                self.gip, self.wave, [increment.pk], TODAY, '   ',
            )
        with self.assertRaisesMessage(ValueError, 'дату предъявления'):
            presentations.present_increments(
                self.gip, self.wave, [increment.pk], None, 'Стороны',
            )
        self.assertFalse(PresentationRecord.objects.exists())

    def test_present_requires_increments(self):
        with self.assertRaisesMessage(ValueError, 'хотя бы один'):
            presentations.present_increments(
                self.gip, self.wave, [], TODAY, 'Стороны',
            )

    def test_present_is_rolled_back_when_registry_refuses(self):
        """Реестр §7.2 отказывает — протокола и смены статусов не остаётся."""
        increment = self._ready_increment()

        with patch(
            'waves.domain.presentation_registry.register_external_id',
            side_effect=ExternalIdFactInvalid('реестр отказал'),
        ):
            with self.assertRaises(ExternalIdRegistryError):
                self._present(increment)

        self.assertFalse(PresentationRecord.objects.exists())
        self.assertFalse(
            SpineExternalId.objects.filter(
                object_type=SpineExternalId.ObjectType.PRESENTATION,
            ).exists(),
        )
        increment.refresh_from_db()
        self.assertEqual(increment.status, Increment.Status.READY)
        self.assertIsNone(increment.presentation_record_id)


class PresentationIdentityTests(PresentationTestBase):
    """Идентификатор протокола: формат §1.2, реестр §7.2, запрет переиспользования."""

    def test_record_registered_with_presentation_object_type(self):
        increment = self._ready_increment()

        record = self._present(increment)

        self.assertEqual(
            record.external_id,
            presentation_external_id(self.project.code, record.number),
        )
        self.assertTrue(record.external_id.startswith('pres:'))
        row = SpineExternalId.objects.get(
            project=self.project,
            source=SOURCE_SOD,
            external_id=record.external_id,
        )
        self.assertEqual(
            row.object_type, SpineExternalId.ObjectType.PRESENTATION,
        )
        self.assertEqual(row.object_id, str(record.pk))
        self.assertTrue(row.is_active)

    def test_record_created_outside_service_still_registered(self):
        """Путь мимо сервиса (фикстура, импорт) тоже пишет строку реестра."""
        record = PresentationRecord(
            project=self.project,
            wave=self.wave,
            date=TODAY,
            participants='Стороны',
            created_by=self.gip,
        )
        record.save()

        self.assertEqual(record.number, 1)
        self.assertEqual(record.external_id, 'pres:INC-1:1')
        self.assertTrue(
            SpineExternalId.objects.filter(
                project=self.project,
                external_id='pres:INC-1:1',
                object_type=SpineExternalId.ObjectType.PRESENTATION,
                is_active=True,
            ).exists(),
        )

    def test_number_not_reused_after_delete(self):
        record = self._present(self._ready_increment())
        self.assertEqual(record.number, 1)
        record.delete()

        second = PresentationRecord(
            project=self.project,
            wave=self.wave,
            date=TODAY,
            participants='Стороны',
            created_by=self.gip,
        )
        second.save()

        self.assertEqual(second.number, 2)
        self.assertEqual(second.external_id, 'pres:INC-1:2')
        # Строка удалённого протокола закрыта, а не удалена: история реестра
        # держит занятость номера (§1.2, §7.2).
        self.assertFalse(
            SpineExternalId.objects.filter(
                project=self.project, external_id='pres:INC-1:1', is_active=True,
            ).exists(),
        )
        self.assertTrue(
            SpineExternalId.objects.filter(
                project=self.project, external_id='pres:INC-1:1',
            ).exists(),
        )

    def test_explicit_reused_number_rejected(self):
        record = self._present(self._ready_increment())
        record.delete()

        with self.assertRaisesMessage(ValidationError, 'не переиспользуются'):
            PresentationRecord(
                project=self.project,
                wave=self.wave,
                number=1,
                date=TODAY,
                participants='Стороны',
                created_by=self.gip,
            ).save()


class OutcomeWriterTests(PresentationTestBase):
    """``record_outcome`` — единственный писатель исхода (спека §2.2, §7)."""

    def setUp(self):
        super().setUp()
        self.increment = self._ready_increment()
        self.record = self._present(self.increment)

    def _reload(self):
        self.increment.refresh_from_db()
        return self.increment

    def test_outcome_sets_increment_status_and_log(self):
        outcome = presentations.record_outcome(
            self.gip, self.record, self._reload(),
            PresentationOutcome.Outcome.ACCEPTED_WITH_REMARKS, 'Замечания в К5',
        )

        self.assertEqual(outcome.record_id, self.record.pk)
        self.assertEqual(
            outcome.outcome, PresentationOutcome.Outcome.ACCEPTED_WITH_REMARKS,
        )
        self.assertEqual(outcome.created_by_id, self.gip.pk)
        increment = self._reload()
        self.assertEqual(
            increment.status, Increment.Status.ACCEPTED_WITH_REMARKS,
        )
        log = IncrementStatusLog.objects.filter(increment=increment).last()
        self.assertEqual(log.old_status, Increment.Status.PRESENTED)
        self.assertEqual(
            log.new_status, Increment.Status.ACCEPTED_WITH_REMARKS,
        )

    def test_contract_outcome_set_is_exactly_three(self):
        """Перечень исходов — из спеки §7, не расширяется молча."""
        self.assertEqual(
            {value for value in PresentationOutcome.Outcome.values},
            {'accepted', 'accepted_with_remarks', 'rejected'},
        )
        self.assertEqual(
            set(presentations.INCREMENT_STATUS_BY_OUTCOME),
            set(PresentationOutcome.Outcome.values),
        )

    def test_each_outcome_moves_increment_to_its_status(self):
        second = self._ready_increment('Комплект Б')
        third = self._ready_increment('Комплект В')
        record = presentations.present_increments(
            self.gip, self.wave, [second.pk, third.pk], TODAY, 'Стороны',
        )
        cases = (
            (self._reload(), self.record,
             PresentationOutcome.Outcome.ACCEPTED,
             Increment.Status.ACCEPTED),
            (second, record,
             PresentationOutcome.Outcome.ACCEPTED_WITH_REMARKS,
             Increment.Status.ACCEPTED_WITH_REMARKS),
            (third, record,
             PresentationOutcome.Outcome.REJECTED,
             Increment.Status.REJECTED),
        )
        for increment, protocol, outcome, status in cases:
            increment.refresh_from_db()
            written = presentations.record_outcome(
                self.gip, protocol, increment, outcome,
            )
            self.assertEqual(written.outcome, outcome)
            increment.refresh_from_db()
            self.assertEqual(increment.status, status)

    def test_apply_outcomes_writes_batch_atomically(self):
        """``apply_outcomes`` из спеки §7 — пачка исходов через того же писателя."""
        first = self._ready_increment('Комплект Б')
        second = self._ready_increment('Комплект В')
        record = presentations.present_increments(
            self.gip, self.wave, [first.pk, second.pk], TODAY, 'Стороны',
        )

        written = presentations.apply_outcomes(
            self.gip, record, [
                (first, PresentationOutcome.Outcome.ACCEPTED),
                {'increment': second.pk, 'outcome': 'rejected',
                 'comment': 'Брак крепления'},
            ],
        )

        self.assertEqual(
            [item.outcome for item in written], ['accepted', 'rejected'],
        )
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.status, Increment.Status.ACCEPTED)
        self.assertEqual(second.status, Increment.Status.REJECTED)
        self.assertEqual(written[1].comment, 'Брак крепления')

    def test_apply_outcomes_rolls_back_whole_batch(self):
        """Частичного применения исходов не бывает."""
        first = self._ready_increment('Комплект Б')
        second = self._ready_increment('Комплект В')
        record = presentations.present_increments(
            self.gip, self.wave, [first.pk, second.pk], TODAY, 'Стороны',
        )

        with self.assertRaisesMessage(ValueError, 'Неизвестный исход'):
            presentations.apply_outcomes(
                self.gip, record, [
                    (first, PresentationOutcome.Outcome.ACCEPTED),
                    (second, 'nonsense'),
                ],
            )

        self.assertFalse(
            PresentationOutcome.objects.filter(record=record).exists(),
        )
        first.refresh_from_db()
        self.assertEqual(first.status, Increment.Status.PRESENTED)

    def test_outcome_rejects_unknown_value(self):
        with self.assertRaisesMessage(ValueError, 'Неизвестный исход'):
            presentations.record_outcome(
                self.gip, self.record, self._reload(), 'presented',
            )
        self.assertFalse(PresentationOutcome.objects.exists())

    def test_outcome_requires_presented_increment(self):
        increment = self._reload()
        increment.status = Increment.Status.READY
        increment.save(update_fields=['status'], allow_status_change=True)

        with self.assertRaisesMessage(ValueError, 'не в статусе «Предъявлен»'):
            presentations.record_outcome(
                self.gip, self.record, increment,
                PresentationOutcome.Outcome.ACCEPTED,
            )

    def test_outcome_written_once_per_increment(self):
        presentations.record_outcome(
            self.gip, self.record, self._reload(),
            PresentationOutcome.Outcome.ACCEPTED,
        )

        with self.assertRaisesMessage(ValueError, 'уже записан'):
            presentations.record_outcome(
                self.gip, self.record, self._reload(),
                PresentationOutcome.Outcome.REJECTED,
            )
        self.assertEqual(PresentationOutcome.objects.count(), 1)

    def test_outcome_requires_rights(self):
        with self.assertRaises(PermissionDenied):
            presentations.record_outcome(
                self.customer, self.record, self._reload(),
                PresentationOutcome.Outcome.ACCEPTED,
            )

    def test_direct_save_is_refused(self):
        """Обход через ``save()`` — отказ доменного уровня."""
        with self.assertRaisesMessage(
            PresentationOutcomeWriteError, PRESENTATION_OUTCOME_WRITE_ERROR,
        ):
            PresentationOutcome(
                record=self.record,
                increment=self._reload(),
                outcome=PresentationOutcome.Outcome.ACCEPTED,
            ).save()
        self.assertFalse(PresentationOutcome.objects.exists())

    def test_objects_create_is_refused(self):
        """``objects.create()`` идёт через ``save()`` — тоже отказ."""
        with self.assertRaises(PresentationOutcomeWriteError):
            PresentationOutcome.objects.create(
                record=self.record,
                increment=self._reload(),
                outcome=PresentationOutcome.Outcome.ACCEPTED,
            )
        self.assertFalse(PresentationOutcome.objects.exists())

    def test_bulk_create_is_refused(self):
        with self.assertRaisesMessage(
            PresentationOutcomeWriteError, PRESENTATION_OUTCOME_WRITE_ERROR,
        ):
            PresentationOutcome.objects.bulk_create([
                PresentationOutcome(
                    record=self.record,
                    increment=self._reload(),
                    outcome=PresentationOutcome.Outcome.ACCEPTED,
                ),
            ])
        self.assertFalse(PresentationOutcome.objects.exists())

    def test_queryset_update_does_not_create_outcome(self):
        """``QuerySet.update()`` исход не создаёт и не меняет — отказ."""
        with self.assertRaisesMessage(
            PresentationOutcomeWriteError, PRESENTATION_OUTCOME_IMMUTABLE_ERROR,
        ):
            PresentationOutcome.objects.filter(
                record=self.record,
            ).update(outcome=PresentationOutcome.Outcome.REJECTED)
        self.assertFalse(PresentationOutcome.objects.exists())

        presentations.record_outcome(
            self.gip, self.record, self._reload(),
            PresentationOutcome.Outcome.ACCEPTED,
        )
        with self.assertRaises(PresentationOutcomeWriteError):
            PresentationOutcome.objects.filter(
                record=self.record,
            ).update(outcome=PresentationOutcome.Outcome.REJECTED)
        self.assertEqual(
            PresentationOutcome.objects.get().outcome,
            PresentationOutcome.Outcome.ACCEPTED,
        )

    def test_raw_insert_without_service_is_refused_by_database(self):
        """Триггер БД: ``INSERT`` мимо сервиса отбивается и сырым SQL."""
        increment = self._reload()
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(
                        'INSERT INTO waves_presentationoutcome '
                        '(record_id, increment_id, outcome, comment, created_at) '
                        "VALUES (%s, %s, 'accepted', '', now())",
                        [self.record.pk, increment.pk],
                    )
        self.assertFalse(PresentationOutcome.objects.exists())

    def test_base_manager_delete_of_outcome_is_refused_by_database(self):
        """M-1: ``DELETE`` исхода отбит БД, а не только перекрытым QuerySet.

        Проба аудита Ф0.3 A: ``PresentationOutcome._base_manager.all().delete()``
        стирал решение аттестации молча — ни модель, ни QuerySet, ни БД не
        отбивали. Теперь ``DELETE`` исхода запрещён триггером (``waves.0009``).
        """
        presentations.record_outcome(
            self.gip, self.record, self._reload(),
            PresentationOutcome.Outcome.ACCEPTED,
        )

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                PresentationOutcome._base_manager.all().delete()

        self.assertEqual(PresentationOutcome.objects.count(), 1)

    def test_outcomes_still_deleted_with_their_protocol(self):
        """Каскад от протокола не сломан защитой ``DELETE`` исхода."""
        presentations.record_outcome(
            self.gip, self.record, self._reload(),
            PresentationOutcome.Outcome.ACCEPTED,
        )
        self.assertEqual(PresentationOutcome.objects.count(), 1)

        self.record.delete()

        self.assertFalse(PresentationOutcome.objects.exists())
        self.assertFalse(
            PresentationRecord.objects.filter(pk=self.record.pk).exists(),
        )
        # Разрешение на удаление исходов узкое: после удаления протокола снято.
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT current_setting('sod.presentation_record_delete', true)",
            )
            self.assertNotEqual(cursor.fetchone()[0], 'on')

    def test_race_on_same_increment_gives_domain_error_not_500(self):
        """M-3: гонка двух записей даёт доменный отказ, а не сбой транзакции.

        Проба аудита Ф0.3 H: конкурентная вставка внутри ``record_outcome``
        давала ``TransactionManagementError`` (снятие разрешения в ``finally``
        падало на прерванной транзакции), из-за чего ``except IntegrityError``
        был недостижим. Теперь вставка идёт под savepoint, разрешение снимается
        на живой транзакции, и наружу уходит ``ValueError``.
        """
        increment = self._reload()
        original_save = PresentationOutcome.save

        def racing_save(instance, *args, **kwargs):
            # Конкурент успел записать исход между проверкой и вставкой: строка
            # появляется «извне», затем сервис пытается вставить свою.
            with connection.cursor() as cursor:
                cursor.execute(
                    'INSERT INTO waves_presentationoutcome '
                    '(record_id, increment_id, outcome, comment, created_at) '
                    "VALUES (%s, %s, 'rejected', '', now())",
                    [instance.record_id, instance.increment_id],
                )
            return original_save(instance, *args, **kwargs)

        with patch.object(PresentationOutcome, 'save', racing_save):
            with self.assertRaisesMessage(ValueError, 'уже записан'):
                presentations.record_outcome(
                    self.gip, self.record, increment,
                    PresentationOutcome.Outcome.ACCEPTED,
                )

        self.assertFalse(PresentationOutcome.objects.exists())

    def test_service_clears_writer_permission_after_write(self):
        """Разрешение транзакционное и снимается: иначе запрет был бы фиктивен."""
        presentations.record_outcome(
            self.gip, self.record, self._reload(),
            PresentationOutcome.Outcome.ACCEPTED,
        )
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT current_setting('sod.presentation_outcome_writer', true)",
            )
            self.assertNotEqual(cursor.fetchone()[0], 'on')


class ProtocolImmutabilityTests(PresentationTestBase):
    """Протокол — факт: реквизиты не переписываются."""

    def test_model_save_on_existing_record_is_refused(self):
        record = self._present(self._ready_increment())

        record.participants = 'Другие стороны'
        with self.assertRaisesMessage(
            ValidationError, PRESENTATION_RECORD_IMMUTABLE_ERROR,
        ):
            record.save()

    def test_raw_update_is_refused_by_database(self):
        record = self._present(self._ready_increment())

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(
                        'UPDATE waves_presentationrecord '
                        "SET participants = 'другие' WHERE id = %s",
                        [record.pk],
                    )
        record.refresh_from_db()
        self.assertEqual(record.participants, PARTICIPANTS)

    def test_bulk_create_of_record_is_refused(self):
        """M-2: ``bulk_create`` протокола отклоняется — нет ни номера, ни реестра.

        Проба аудита Ф0.3 C: ``bulk_create`` создавал протокол с
        ``external_id = None`` и без строки реестра. Теперь путь закрыт
        QuerySet-ом (``bulk_create`` не вызывает ``save()``, а значит не может
        ни занять номер, ни зарегистрировать идентификатор).
        """
        record = self._present(self._ready_increment())

        with self.assertRaisesMessage(
            PresentationRecordWriteError, PRESENTATION_RECORD_WRITE_ERROR,
        ):
            PresentationRecord.objects.bulk_create([
                PresentationRecord(
                    project=self.project,
                    wave=self.wave,
                    number=90,
                    date=TODAY,
                    participants=PARTICIPANTS,
                    created_by=self.gip,
                ),
            ])
        self.assertEqual(list(PresentationRecord.objects.all()), [record])
        self.assertEqual(SpineExternalId.objects.filter(
            object_type='presentation',
        ).count(), 1)

    def test_raw_insert_of_record_without_service_is_refused_by_database(self):
        """M-2: сырой ``INSERT`` протокола отбит БД (``NOT NULL`` + триггер).

        Проба аудита Ф0.3 D: сырой ``INSERT`` проходил. Теперь он падает и с
        пустым ``external_id`` (``NOT NULL``, миграция ``waves.0009``), и с
        заполненным (нет транзакционного разрешения
        ``sod.presentation_record_writer``, которое ставит только ``save()``).
        """
        self._present(self._ready_increment())

        insert_sql = (
            'INSERT INTO waves_presentationrecord '
            '(project_id, wave_id, number, external_id, date, participants, '
            'created_by_id, created_at) '
            "VALUES (%s, %s, %s, %s, CURRENT_DATE, 'Стороны', %s, now())"
        )
        for number, external_id in ((90, None), (91, 'pres:manual:91')):
            with self.assertRaises(IntegrityError):
                with transaction.atomic():
                    with connection.cursor() as cursor:
                        cursor.execute(
                            insert_sql,
                            [self.project.pk, self.wave.pk, number,
                             external_id, self.gip.pk],
                        )
        self.assertEqual(PresentationRecord.objects.count(), 1)

    def test_increment_status_change_guard_still_blocks_direct_save(self):
        """Смена статуса комплекта по-прежнему только сервисом (Ф0.2)."""
        increment = self._ready_increment()
        increment.status = Increment.Status.PRESENTED

        with self.assertRaisesMessage(
            ValidationError, INCREMENT_STATUS_CHANGE_ERROR,
        ):
            increment.save()


class IssueLinkTests(PresentationTestBase):
    """``Issue`` ↔ протокол: замечания предъявления относятся к этапу (§1.1)."""

    def test_issue_assigned_to_record(self):
        record = self._present(self._ready_increment())
        issue = self._issue()

        presentations.assign_issue_to_presentation(self.gip, issue, record)

        issue.refresh_from_db()
        self.assertEqual(issue.presentation_id, record.pk)
        self.assertEqual(
            list(presentations.presentation_issues(record)), [issue],
        )

    def test_issue_of_foreign_project_rejected(self):
        record = self._present(self._ready_increment())
        foreign_project = Project.objects.create(
            company=self.other_company,
            code='OTHER-1',
            name='Чужой проект',
            status='active',
            created_by=self.outsider,
        )
        foreign_section = Section.objects.create(
            project=foreign_project, code='АР', name='АР', order=1,
        )
        foreign_doc = Document.objects.create(
            project=foreign_project,
            section=foreign_section,
            code='АР-01',
            name='Документ чужого проекта',
            doc_type='drawing',
            status='draft',
            created_by=self.outsider,
        )
        issue = self._issue(document=foreign_doc)

        with self.assertRaisesMessage(ValueError, 'одному проекту'):
            presentations.assign_issue_to_presentation(self.gip, issue, record)
        issue.refresh_from_db()
        self.assertIsNone(issue.presentation_id)

    def test_stage_records_filtered_through_wave(self):
        """К5 фильтруется по этапу через цикл — второго правила нет (§5.3)."""
        record = self._present(self._ready_increment())
        self.wave.release_stage_external_id = STAGE_ID
        self.wave.save()

        found = presentations.stage_presentation_records(self.project, STAGE_ID)
        self.assertEqual(list(found), [record])
        self.assertEqual(
            list(
                presentations.stage_presentation_records(
                    self.project, 'gip-stage-other',
                ),
            ),
            [],
        )

    def test_issue_reaches_stage_through_protocol_and_wave(self):
        record = self._present(self._ready_increment())
        self.wave.release_stage_external_id = STAGE_ID
        self.wave.save()
        issue = self._issue()
        presentations.assign_issue_to_presentation(self.gip, issue, record)

        issue.refresh_from_db()

        self.assertEqual(
            issue.presentation.wave.release_stage_external_id, STAGE_ID,
        )
