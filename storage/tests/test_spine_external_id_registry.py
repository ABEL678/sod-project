"""Реестр ``external_id`` спайна (пакет С7, §7.1–7.3 контракта).

Проверяется то, что обещает §7.2/§7.3, а не факт существования таблицы:

* partial unique ``(project, source, external_id) WHERE is_active`` не мешает
  истории версий: две строки одного ``external_id`` с разными
  ``payload_version`` живут, активна ровно одна;
* уникальность версии ``(project, source, external_id, payload_version)`` —
  та же версия дважды не пишется;
* повтор с тем же ``payload_hash`` — идемпотентный ``duplicate`` без новой
  строки; новая версия закрывает прежнюю (``is_active=False``,
  ``superseded_at``), а не удаляет её;
* изоляция проектов: один и тот же ``external_id`` в двух проектах не
  конфликтует и читается раздельно;
* журнал по типу объекта (``object_type="assignment"``, §7.2) читается в
  пределах проекта.

Ограничения проверяются двумя способами: через сервис (поведение §7.3) и
прямой записью в обход сервиса (что ограничение стоит в БД, а не только в
коде сервиса).
"""

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase

from storage.domain.models import Company, Project, UserProfile
from storage.domain.services import (
    STATUS_DUPLICATE,
    STATUS_OK,
    ExternalIdConflict,
    ExternalIdFactInvalid,
    ExternalIdVersionRollback,
    get_external_id,
    list_external_ids,
    register_external_id,
)
from storage.domain.spine_models import SpineExternalId

User = get_user_model()

HASH_A = 'a' * 64
HASH_B = 'b' * 64
HASH_C = 'c' * 64


class RegistryTestBase(TestCase):
    """Два проекта одной компании: изоляция проверяется на них же."""

    def setUp(self):
        self.company = Company.objects.create(name='Spine Co')
        self.user = User.objects.create_user('spine_gip', password='pass')
        UserProfile.objects.update_or_create(
            user=self.user,
            defaults={'role': 'gip', 'company': self.company},
        )
        self.project = Project.objects.create(
            company=self.company,
            code='SPINE-1',
            name='Проект реестра',
            status='active',
            created_by=self.user,
        )
        self.other_project = Project.objects.create(
            company=self.company,
            code='SPINE-2',
            name='Второй проект',
            status='active',
            created_by=self.user,
        )

    def _register(self, project=None, **overrides):
        payload = dict(
            project=project or self.project,
            source='assistant',
            external_id='stage-1',
            object_type='release_stage',
            object_id='42',
            payload_version='k2-stage-v1.aaaa',
            payload_hash=HASH_A,
            call_key='call:abcdef',
        )
        payload.update(overrides)
        return register_external_id(**payload)


class RegistryRegisterTests(RegistryTestBase):
    """Регистрация факта: §7.3 построчно."""

    def test_first_registration_creates_active_row(self):
        result = self._register()

        self.assertEqual(result.status, STATUS_OK)
        self.assertTrue(result.created)
        self.assertTrue(result.row.is_active)
        self.assertIsNone(result.row.superseded_at)
        self.assertEqual(result.row.call_key, 'call:abcdef')
        self.assertEqual(SpineExternalId.objects.count(), 1)

    def test_same_hash_is_idempotent_duplicate_without_new_row(self):
        first = self._register()

        second = self._register()

        self.assertEqual(second.status, STATUS_DUPLICATE)
        self.assertFalse(second.created)
        self.assertEqual(second.row.pk, first.row.pk)
        self.assertEqual(SpineExternalId.objects.count(), 1)

    def test_same_version_other_hash_is_conflict(self):
        self._register()

        with self.assertRaises(ExternalIdConflict):
            self._register(payload_hash=HASH_B)

        self.assertEqual(SpineExternalId.objects.count(), 1)

    def test_new_version_closes_previous_row(self):
        first = self._register()

        second = self._register(
            payload_version='k2-stage-v1.bbbb',
            payload_hash=HASH_B,
            object_id='43',
        )

        self.assertEqual(second.status, STATUS_OK)
        self.assertEqual(SpineExternalId.objects.count(), 2)
        first_row = SpineExternalId.objects.get(pk=first.row.pk)
        self.assertFalse(first_row.is_active)
        self.assertIsNotNone(first_row.superseded_at)
        self.assertTrue(second.row.is_active)
        self.assertEqual(second.row.object_id, '43')
        self.assertEqual(
            SpineExternalId.objects.filter(is_active=True).count(), 1,
        )

    def test_rollback_to_superseded_fact_is_rejected(self):
        self._register()
        self._register(payload_version='k2-stage-v1.bbbb', payload_hash=HASH_B)

        with self.assertRaises(ExternalIdVersionRollback):
            self._register(payload_version='k2-stage-v1.cccc', payload_hash=HASH_A)

        self.assertEqual(SpineExternalId.objects.count(), 2)

    def test_repeat_of_closed_version_is_rollback(self):
        self._register()
        self._register(payload_version='k2-stage-v1.bbbb', payload_hash=HASH_B)

        with self.assertRaises(ExternalIdVersionRollback):
            self._register()

    def test_same_hash_under_other_version_string_is_duplicate(self):
        """Тот же факт уже активен: новая строка не нужна даже при другой версии."""
        first = self._register()

        result = self._register(payload_version='k2-stage-v1.dddd')

        self.assertEqual(result.status, STATUS_DUPLICATE)
        self.assertEqual(result.row.pk, first.row.pk)
        self.assertEqual(SpineExternalId.objects.count(), 1)

    def test_projects_are_isolated(self):
        own = self._register()
        other = self._register(project=self.other_project, object_id='99')

        self.assertEqual(own.status, STATUS_OK)
        self.assertEqual(other.status, STATUS_OK)
        self.assertEqual(SpineExternalId.objects.count(), 2)
        self.assertEqual(
            SpineExternalId.objects.filter(is_active=True).count(), 2,
        )

        own_match = get_external_id(
            project=self.project, source='assistant', external_id='stage-1',
        )
        other_match = get_external_id(
            project=self.other_project,
            source='assistant',
            external_id='stage-1',
        )
        self.assertEqual(own_match.object_id, '42')
        self.assertEqual(other_match.object_id, '99')

    def test_missing_match_returns_none(self):
        self.assertIsNone(
            get_external_id(
                project=self.project,
                source='assistant',
                external_id='unknown',
            )
        )

    def test_invalid_input_is_rejected(self):
        cases = (
            {'object_type': 'unknown_type'},
            {'payload_hash': 'not-a-hash'},
            {'external_id': ''},
            {'external_id': 'x' * 101},
            {'source': ''},
            {'call_key': 'k' * 121},
        )
        for overrides in cases:
            with self.subTest(overrides=overrides):
                with self.assertRaises(ExternalIdFactInvalid):
                    self._register(**overrides)
        self.assertEqual(SpineExternalId.objects.count(), 0)


class RegistryConstraintTests(RegistryTestBase):
    """Ограничения §7.2 стоят в БД, а не только в сервисе."""

    def _row(self, **overrides):
        payload = dict(
            project=self.project,
            source='assistant',
            external_id='stage-1',
            object_type='release_stage',
            object_id='42',
            payload_version='k2-stage-v1.aaaa',
            payload_hash=HASH_A,
            is_active=True,
        )
        payload.update(overrides)
        return SpineExternalId.objects.create(**payload)

    def test_partial_unique_blocks_second_active_row(self):
        self._row()

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self._row(payload_version='k2-stage-v1.bbbb', payload_hash=HASH_B)

        self.assertEqual(
            SpineExternalId.objects.filter(is_active=True).count(), 1,
        )

    def test_partial_unique_allows_history_of_versions(self):
        self._row()
        self._row(
            payload_version='k2-stage-v1.bbbb',
            payload_hash=HASH_B,
            is_active=False,
        )

        self.assertEqual(SpineExternalId.objects.count(), 2)
        self.assertEqual(
            SpineExternalId.objects.filter(is_active=True).count(), 1,
        )

    def test_version_unique_blocks_repeated_version(self):
        self._row(is_active=False)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self._row(payload_hash=HASH_B, is_active=False)

    def test_same_external_id_allowed_in_two_projects(self):
        self._row()
        self._row(project=self.other_project)

        self.assertEqual(SpineExternalId.objects.count(), 2)

    def test_object_type_index_and_table_name_follow_spec(self):
        """Имя таблицы и составной индекс — дословно §7.2."""
        self.assertEqual(SpineExternalId._meta.db_table, 'spine_external_id')
        index_fields = [
            tuple(index.fields)
            for index in SpineExternalId._meta.indexes
        ]
        self.assertIn(
            ('project', 'object_type', 'external_id'), index_fields,
        )


class RegistryJournalTests(RegistryTestBase):
    """Чтение журнала по типу объекта (§7.2, история заданий)."""

    def test_assignment_journal_is_read_by_type(self):
        for number, payload_hash in ((1, HASH_A), (2, HASH_B)):
            self._register(
                external_id=f'gip-assign-{number:04d}',
                object_type='assignment',
                object_id=str(self.project.pk),
                payload_version=f'k6-assignment-v1.{number:04d}',
                payload_hash=payload_hash,
            )
        self._register(object_type='issue', external_id='VITRO-1')

        journal = list_external_ids(
            project=self.project, object_type='assignment',
        )

        self.assertEqual(len(journal), 2)
        self.assertEqual(
            {row.external_id for row in journal},
            {'gip-assign-0001', 'gip-assign-0002'},
        )
        self.assertEqual(
            list_external_ids(
                project=self.project, object_type='assignment', active_only=True,
            ).count(),
            2,
        )
        self.assertEqual(
            list_external_ids(project=self.other_project, object_type='assignment')
            .count(),
            0,
        )

    def test_history_newest_first_and_active_only_filter(self):
        self._register()
        self._register(payload_version='k2-stage-v1.bbbb', payload_hash=HASH_B)

        history = list(list_external_ids(
            project=self.project, object_type='release_stage',
        ))
        active = list(list_external_ids(
            project=self.project,
            object_type='release_stage',
            active_only=True,
        ))

        self.assertEqual(len(history), 2)
        self.assertEqual(len(active), 1)
        # Журнал — свежие сверху: первая строка активная, закрытая — последняя.
        self.assertTrue(history[0].is_active)
        self.assertEqual(history[0].payload_version, 'k2-stage-v1.bbbb')
        self.assertFalse(history[-1].is_active)
        self.assertIsNotNone(history[-1].superseded_at)

    def test_unknown_object_type_in_read_is_rejected(self):
        with self.assertRaises(ExternalIdFactInvalid):
            list_external_ids(project=self.project, object_type='project')
