"""Data-миграция 0057: переименование стадии ПД ``P`` → ``PD``.

Проверяется не только применение миграции целиком (его делает тестовая БД),
а именно **перенос значений** и его обратимость: на живой dev-базе строк со
стадией ``P`` нет (только ``RD``), поэтому forward на ней меняет 0 строк и сам
по себе ничего не доказывает. Тест создаёт строки со старым кодом, вызывает
функции миграции напрямую (``RunPython``-функции через исторические модели,
как это делает Django) и сверяет результат в обе стороны.
"""

from importlib import import_module

from django.apps import apps as global_apps
from django.contrib.auth import get_user_model
from django.test import TestCase

from storage.domain.models import Company, Project
from storage.domain.stages import STAGE_PD, STAGE_PP, STAGE_RD

MIGRATION = import_module('storage.migrations.0057_rename_project_stage_p_to_pd')
User = get_user_model()


class StageRenameMigrationTests(TestCase):
    """``RunPython`` 0057: forward ``P`` → ``PD``, reverse ``PD`` → ``P``."""

    def setUp(self):
        self.user = User.objects.create_superuser(
            username='mig_admin',
            password='pass',
        )
        self.company = Company.objects.create(name='Migration Co')
        # Значения пишутся queryset'ом: сервис нормализует стадию на записи,
        # а тест воспроизводит состояние базы до миграции.
        self.pd_project = self._project('MIG-P', STAGE_PD)
        Project.objects.filter(pk=self.pd_project.pk).update(stage='P')
        self.pp_project = self._project('MIG-PP', STAGE_PP)
        self.rd_project = self._project('MIG-RD', STAGE_RD)

    def _project(self, code, stage):
        return Project.objects.create(
            company=self.company,
            code=code,
            name=code,
            status='active',
            stage=stage,
            created_by=self.user,
        )

    def _stage(self, code):
        return Project.objects.get(code=code).stage

    def test_forward_renames_only_pd(self):
        """Forward: ``P`` → ``PD``; ``PP`` и ``RD`` не трогаются."""
        self.assertEqual(self._stage('MIG-P'), 'P')

        MIGRATION.forward_rename_p_to_pd(global_apps, None)

        self.assertEqual(self._stage('MIG-P'), STAGE_PD)
        self.assertEqual(self._stage('MIG-PP'), STAGE_PP)
        self.assertEqual(self._stage('MIG-RD'), STAGE_RD)

    def test_reverse_renames_only_pd(self):
        """Reverse: ``PD`` → ``P``; ``PP`` без до-миграционного эквивалента.

        ``PP`` в перечне до миграции не существовал, поэтому reverse оставляет
        его как есть (откат в «нет стадии» уничтожил бы факт стадии проекта).
        """
        MIGRATION.forward_rename_p_to_pd(global_apps, None)
        MIGRATION.reverse_rename_pd_to_p(global_apps, None)

        self.assertEqual(self._stage('MIG-P'), 'P')
        self.assertEqual(self._stage('MIG-PP'), STAGE_PP)
        self.assertEqual(self._stage('MIG-RD'), STAGE_RD)

    def test_forward_is_idempotent(self):
        """Повторный forward ничего не ломает (0 строк с ``P``)."""
        MIGRATION.forward_rename_p_to_pd(global_apps, None)
        MIGRATION.forward_rename_p_to_pd(global_apps, None)
        self.assertEqual(self._stage('MIG-P'), STAGE_PD)

    def test_null_stage_stays_null(self):
        """``NULL`` («стадия не заполнена») миграция не трогает."""
        project = Project.objects.create(
            company=self.company,
            code='MIG-NULL',
            name='MIG-NULL',
            status='active',
            stage=None,
            created_by=self.user,
        )
        MIGRATION.forward_rename_p_to_pd(global_apps, None)
        self.assertIsNone(Project.objects.get(pk=project.pk).stage)

    def test_migration_is_declared_reversible(self):
        """У операции есть ``reverse_code`` — миграция обратима по объявлению."""
        from django.db.migrations import RunPython

        run_python = [
            operation
            for operation in MIGRATION.Migration.operations
            if isinstance(operation, RunPython)
        ]
        self.assertEqual(len(run_python), 1)
        self.assertIs(
            run_python[0].reverse_code,
            MIGRATION.reverse_rename_pd_to_p,
        )
        self.assertFalse(run_python[0].elidable)
