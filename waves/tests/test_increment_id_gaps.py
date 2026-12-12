"""Отчёт «есть ли комплекты без ``external_id``» и предохранитель снимка К3.

Дополнение 2.6 контракта спайна (`К3-6`): §4 требует непустого ``external_id``
в строке ``increments[]``, §2.3 — честного отказа (`409 state_conflict`) при
комплекте без идентификатора. Здесь проверяется **отчётная** часть и доменное
правило «реестр, затем денормализация»; HTTP-отказ — в
``external_api/tests/test_k3_sets_api.py`` (там же — конверт §2.2).

Ключевой сценарий строится явно: ``Increment.save()`` присваивает идентификатор
на любой вставке, поэтому состояние «комплекта без ``external_id``» достижимо
только мимо ORM-пути `save()` — ``QuerySet.update()`` и снятие строки реестра
(легаси-данные, ручная правка в админке, импорт). Тест фиксирует именно этот
дрейф, а не штатное поведение.
"""

from io import StringIO

from django.core.management import call_command
from django.utils import timezone

from storage.domain.spine_models import SpineExternalId

from waves.domain.increment_id_gaps import (
    MISSING_EXTERNAL_ID_REASON,
    collect_gaps,
    registry_external_ids,
    snapshot_gaps,
)
from waves.domain.models import Increment
from waves.tests.increment_base import IncrementTestBase

COMMAND = 'report_increment_external_id_gaps'


class IncrementIdGapsTestBase(IncrementTestBase):
    """Комплект плюс два способа снять идентификатор (данные мимо `save`)."""

    def _drop_registry(self, increment):
        """Снять строки реестра комплекта — «строки нет» (§7.2)."""
        SpineExternalId.objects.filter(
            project=self.project,
            object_type='increment',
            object_id=str(increment.pk),
        ).delete()

    def _close_registry(self, increment):
        """Закрыть активную строку реестра — «запись закрыта» (§7.2, K-3)."""
        SpineExternalId.objects.filter(
            project=self.project,
            object_type='increment',
            object_id=str(increment.pk),
            is_active=True,
        ).update(is_active=False, superseded_at=timezone.now())

    def _blank_external_id(self, increment):
        """Обнулить денормализацию мимо `save()` — легаси/ручная правка."""
        Increment.objects.filter(pk=increment.pk).update(external_id=None)


class CollectGapsTests(IncrementIdGapsTestBase):
    """Отчётный запрос: «есть ли такие комплекты сейчас» — ожидается 0."""

    def test_no_gaps_for_data_created_by_service(self):
        self._increment()

        self.assertEqual(collect_gaps(), [])
        self.assertEqual(collect_gaps(self.project), [])

    def test_no_gaps_for_project_without_increments(self):
        self.assertEqual(collect_gaps(self.project), [])

    def test_gap_found_when_registry_and_field_empty(self):
        increment = self._increment()
        self._drop_registry(increment)
        self._blank_external_id(increment)

        gaps = collect_gaps()

        self.assertEqual(
            gaps,
            [{
                'increment_id': increment.pk,
                'number': increment.number,
                'project_code': self.project.code,
            }],
        )

    def test_blank_string_counts_as_gap(self):
        """Пустая строка — тоже отсутствие: схема строки требует непустой (§4)."""
        increment = self._increment()
        self._drop_registry(increment)
        Increment.objects.filter(pk=increment.pk).update(external_id='')

        self.assertEqual(len(collect_gaps()), 1)

    def test_denormalized_field_alone_is_enough(self):
        """Строка реестра снята, но денормализация непуста — это не дефект."""
        increment = self._increment()
        self._drop_registry(increment)

        self.assertEqual(collect_gaps(), [])
        self.assertEqual(
            snapshot_gaps([increment], {}),
            [],
        )

    def test_closed_registry_row_is_not_an_identifier(self):
        """Закрытая строка реестра идентификатором не является (§7.2).

        Реестр append-only: закрытая строка — история версий, а не действующее
        соответствие. Поэтому снимок возвращается к денормализации, а отказом
        становится только пустое значение в **обоих** источниках.
        """
        increment = self._increment()
        self._close_registry(increment)

        self.assertEqual(registry_external_ids(self.project, [increment]), {})
        self.assertEqual(collect_gaps(), [])

        self._blank_external_id(increment)
        self.assertEqual(len(collect_gaps()), 1)

    def test_reason_is_stable_contract_token(self):
        """`details.reason` — машинный признак §2.3/§4, а не текст ошибки."""
        self.assertEqual(
            MISSING_EXTERNAL_ID_REASON, 'increment_external_id_missing',
        )


class ReportCommandTests(IncrementIdGapsTestBase):
    """`manage.py report_increment_external_id_gaps` — только чтение, ноль."""

    def _run(self, *args):
        out = StringIO()
        call_command(COMMAND, *args, stdout=out)
        return out.getvalue()

    def test_command_reports_zero_for_clean_data(self):
        self._increment()

        output = self._run()

        self.assertIn('Итого комплектов без external_id: 0', output)
        self.assertIn('снимок К3 отказывать не будет', output)

    def test_command_lists_offender_and_explains_refusal(self):
        increment = self._increment()
        self._drop_registry(increment)
        self._blank_external_id(increment)

        output = self._run()

        self.assertIn(f'комплект pk={increment.pk}', output)
        self.assertIn('Итого комплектов без external_id: 1', output)
        self.assertIn('409 state_conflict', output)

    def test_command_scope_by_project(self):
        self._increment()

        output = self._run('--project', self.project.code)

        self.assertIn(f'проект {self.project.code}', output)
        self.assertIn('Итого комплектов без external_id: 0', output)

    def test_command_unknown_project_reads_nothing(self):
        output = self._run('--project', 'NO-SUCH-PROJECT')

        self.assertIn('не найден', output)
        self.assertNotIn('Итого', output)

    def test_command_writes_nothing(self):
        increment = self._increment()
        self._drop_registry(increment)
        self._blank_external_id(increment)

        self._run()

        stored = Increment.objects.get(pk=increment.pk)
        self.assertIsNone(stored.external_id)
        self.assertFalse(
            SpineExternalId.objects.filter(
                object_id=str(increment.pk),
            ).exists(),
        )
