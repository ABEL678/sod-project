"""Дрейф хранимой области этапа и снимок К3 — §5.8, §5.2.1 (пункт К3-5).

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.5: §5.2.1
(пустой ``section_scope`` отвергается при приёме К2 кодом
``422 empty_section_scope``), §5.8 (``coverage_applied``/``section_scope``/
``section_coverage``/``uncovered_sections``/``out_of_scope_waves``).

Через контракт состояние «этап принят с пустой областью» недостижимо. Значит
пустой либо обессмысленный (только пробелы) хранимый список — дрейф данных
мимо приёма, и трактовка его как «область не задана» обязана быть **видимой**:
иначе «объявлено ничего» молча читается как «объявлено всё» (§2.3, честное
отсутствие). Матрица:

* пустой хранимый список → ``coverage_applied=false`` и WARNING в лог;
* список из одних пробелов → то же (кодов после нормализации нет);
* ``NULL`` (штатное «этап по всем разделам») → WARNING нет, поведение прежнее.
"""

from django.contrib.auth import get_user_model
from django.test import TestCase

from storage.domain.models import Company, Project
from storage.domain.spine_models import SpineReleaseStage
from waves.domain.k3_sets import section_coverage

User = get_user_model()

STAGE = 'gip-stage-cccccccccccccccc'
LOGGER_NAME = 'waves.domain.k3_sets'


class K3ScopeDriftTest(TestCase):
    """Хранимая область этапа: пусто ≠ NULL, и разница не теряется молча."""

    def setUp(self):
        self.company = Company.objects.create(name='Компания К3-5')
        self.user = User.objects.create_user('k3-5-user', password='pass')
        self.project = Project.objects.create(
            company=self.company,
            code='K35-01',
            name='Проект К3-5',
            status='active',
            created_by=self.user,
        )
        self.stage = self._stage(section_scope=None)

    def _stage(self, section_scope):
        return SpineReleaseStage.objects.create(
            project=self.project,
            external_id=STAGE,
            name='Этап К3-5',
            stage='PD',
            status=SpineReleaseStage.STATUS_IN_PROGRESS,
            section_scope=section_scope,
        )

    def _drift(self, stored_scope):
        """Пишем в БД состояние, недостижимое приёмом К2 (§5.2.1).

        ``QuerySet.update`` в обход приёма — ровно то, что ищет пункт К3-5;
        сервис приёма такого значения не сохранит.
        """
        SpineReleaseStage.objects.filter(pk=self.stage.pk).update(
            section_scope=stored_scope,
        )
        self.stage.refresh_from_db()
        return self.stage

    def test_empty_stored_scope_warns_and_reads_as_not_set(self):
        """Пустой список в БД: снимок прежний, но дрейф попадает в лог."""
        stage = self._drift([])

        with self.assertLogs(LOGGER_NAME, level='WARNING') as logs:
            coverage = section_coverage(self.project, stage, [], [])

        self.assertFalse(coverage['coverage_applied'])
        self.assertIsNone(coverage['section_scope'])
        self.assertIsNone(coverage['section_coverage'])
        self.assertEqual(coverage['uncovered_sections'], [])
        self.assertEqual(coverage['out_of_scope_waves'], 0)
        self.assertIn(STAGE, logs.output[0])
        self.assertIn('дрейф', logs.output[0])

    def test_blank_only_stored_scope_warns(self):
        """Коды из одних пробелов: нормализация даёт пусто — это тот же дрейф."""
        stage = self._drift(['   ', ''])

        with self.assertLogs(LOGGER_NAME, level='WARNING') as logs:
            coverage = section_coverage(self.project, stage, [], [])

        self.assertFalse(coverage['coverage_applied'])
        self.assertIn(STAGE, logs.output[0])

    def test_null_scope_does_not_warn(self):
        """``NULL`` — штатное «этап по всем разделам», предупреждать не о чем."""
        with self.assertNoLogs(LOGGER_NAME, level='WARNING'):
            coverage = section_coverage(self.project, self.stage, [], [])

        self.assertFalse(coverage['coverage_applied'])
        self.assertIsNone(coverage['section_scope'])
