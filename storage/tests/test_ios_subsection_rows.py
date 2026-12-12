"""Подразделы ИОС — настоящие записи раздела проекта (решение владельца 14.12.2026).

До этой правки образец пресета К0-b отдавал подразделы раздела ``ИОС``
строками (``ИОС1``…``ИОС6``, ``parent_code='ИОС'``), а в проекте под них
создавались только папки хранения (``{base}-ИОС{N}`` и том
``{base}-ИОС{N}.K``) — строк ``Section`` не было, поэтому снимок К0-a этих
кодов не содержал и приёмник по §3.4 обязан был счесть их архивными.

Теперь подраздел — **запись раздела проекта**: код по ``subsection_code``,
полное наименование по ПП № 87 (без сокращений вида «ИОС2 — водоснабжение»),
``parent_code='ИОС'``, порядок внутри раздела, ``origin='preset'``. Папки и
тома остаются как были — это структура хранения, запись раздела её не
заменяет.

Проверяется: (б) развёртывание пресета и шаблона создаёт эти записи,
идемпотентно и без потери папок; (в) backfill миграции ``0060`` идемпотентен
(повторный прогон — «+0 строк», переименование не откатывается);
(г) обратная миграция убирает только подразделы и только те, за которыми нет
фактов. Контрактные проверки К0-a — ``external_api/tests``
(``test_k0_ios_subsections_gap.py``, переписанный под факт отсутствия
расхождения).
"""

from importlib import import_module

from django.apps import apps as global_apps
from django.contrib.auth import get_user_model
from django.db import migrations
from django.test import TestCase

from storage.domain.models import Company, Document, Project, Section
from storage.domain.project_templates import PD_SECTIONS
from storage.domain.services import (
    create_project_from_template,
    reset_project_structure,
)
from storage.domain.services.project_templates import deploy_preset_to_project
from storage.domain.stages import STAGE_PD, STAGE_PP, STAGE_RD

User = get_user_model()

MIGRATION_PATH = 'storage.migrations.0060_ios_subsection_sections'
BASE_CODE = '2345-12'
IOS_SUBSECTIONS = next(
    item for item in PD_SECTIONS if item['mark'] == 'ИОС'
)['subsections']
SUBSECTION_CODES = [f'ИОС{number}' for number in range(1, 7)]


def _migration():
    return import_module(MIGRATION_PATH)


def _run_backfill():
    return _migration().backfill_ios_subsections(global_apps, None)


def _run_reverse():
    return _migration().remove_ios_subsections(global_apps, None)


class SubsectionRowsBase(TestCase):
    """Общая обвязка: компания, администратор, разворачивание проекта."""

    def setUp(self):
        self.user = User.objects.create_superuser(
            username='ios_rows_admin',
            password='pass',
        )
        self.company = Company.objects.create(name='Строки подразделов ИОС')

    def _deploy(
        self,
        code,
        *,
        stage=STAGE_PD,
        scope='pd',
        template_key=None,
        object_type='residential',
    ):
        return create_project_from_template(
            company=self.company,
            code=code,
            name='Подразделы ИОС',
            customer_id=None,
            gip=None,
            created_by=self.user,
            template_key=template_key,
            base_code=BASE_CODE,
            stage=stage,
            object_type=object_type,
            deploy_scope=scope,
        )


class DeploymentCreatesSubsectionRowsTests(SubsectionRowsBase):
    """(б) Развёртывание создаёт строки подразделов — пресет и шаблон."""

    def _assert_rows(self, project):
        rows = list(
            project.sections.filter(parent_code='ИОС').order_by('order')
        )

        self.assertEqual([row.code for row in rows], SUBSECTION_CODES)
        # Наименования — строго из справочника СОД, полные по ПП № 87:
        # сокращения «ИОС2 — водоснабжение» недопустимы (решение владельца).
        self.assertEqual(
            [row.name for row in rows],
            [subsection['name'] for subsection in IOS_SUBSECTIONS],
        )
        self.assertEqual(
            [row.order for row in rows],
            list(range(1, 7)),
            'порядок подраздела — его позиция внутри раздела',
        )
        self.assertEqual({row.origin for row in rows}, {Section.ORIGIN_PRESET})
        self.assertEqual({row.state for row in rows}, {Section.STATE_ACTIVE})
        self.assertIsNone(
            {row.canonical_mark for row in rows}.pop(),
            'подраздел маркой ГОСТ не является',
        )
        self.assertEqual(
            [row.full_code for row in rows],
            [f'{BASE_CODE}-{code}' for code in SUBSECTION_CODES],
        )

    def test_pd_preset_creates_subsection_rows(self):
        project = self._deploy('IOS-ROWS-PD')

        self._assert_rows(project)
        self.assertTrue(
            project.sections.filter(code='ИОС', parent_code__isnull=True).exists(),
            'раздел-владелец остаётся верхним уровнем',
        )
        # Полное наименование 5.4 — проверка на самом длинном из шести.
        self.assertEqual(
            project.sections.get(code='ИОС4').name,
            'Подраздел 5.4. Отопление, вентиляция и кондиционирование '
            'воздуха, тепловые сети',
        )

    def test_pd_preset_keeps_subsection_folders(self):
        """Папки и тома подразделов создаются как прежде — структура хранения."""
        project = self._deploy('IOS-ROWS-FOLDERS')

        ios_section = project.sections.get(code='ИОС')
        section_folder = project.folders.get(
            section=ios_section,
            parent__section__isnull=True,
        )
        sub_folders = list(
            project.folders.filter(parent=section_folder).order_by('pk')
        )
        self.assertEqual(
            [folder.name for folder in sub_folders],
            [subsection['name'] for subsection in IOS_SUBSECTIONS],
            'папки подразделов не созданы или переименованы',
        )
        volume_codes = set(
            project.folders.exclude(code='').values_list('code', flat=True)
        )
        for number in range(1, 7):
            self.assertIn(f'{BASE_CODE}-ИОС{number}.1', volume_codes)

    def test_pp_preset_creates_subsection_rows(self):
        """ПП-пресет (в него входит ``ИОС``) — те же шесть строк."""
        project = self._deploy('IOS-ROWS-PP', stage=STAGE_PP)

        self._assert_rows(project)

    def test_template_path_creates_subsection_rows(self):
        """Шаблонный путь (FULL/PD_87) — тоже строки, а не только папки."""
        project = self._deploy('IOS-ROWS-FULL', template_key='FULL')

        self._assert_rows(project)

    def test_rd_preset_creates_no_subsection_rows(self):
        """У РД-пресета ИОС-ветки нет: подразделов не появляется."""
        project = self._deploy(
            'IOS-ROWS-RD',
            stage=STAGE_RD,
            scope='rd',
        )

        self.assertFalse(
            project.sections.filter(parent_code='ИОС').exists(),
        )

    def test_redeploy_does_not_duplicate_rows(self):
        """Повторное развёртывание — no-op: строки и папки не дублируются."""
        project = self._deploy('IOS-ROWS-AGAIN')
        before = (
            project.sections.count(),
            project.folders.count(),
        )

        created = deploy_preset_to_project(self.user, project, 'pd')

        self.assertEqual(created, [], 'повторное развёртывание ничего не создаёт')
        self.assertEqual(
            (project.sections.count(), project.folders.count()),
            before,
        )
        self.assertEqual(len(SUBSECTION_CODES), project.sections.filter(
            parent_code='ИОС',
        ).count())

    def test_reset_structure_keeps_subsection_rows(self):
        """«Пересоздать структуру» не теряет подразделы (шаблонный путь)."""
        project = self._deploy('IOS-ROWS-RESET')

        reset_project_structure(self.user, project)

        self.assertEqual(
            sorted(
                project.sections.filter(parent_code='ИОС')
                .values_list('code', flat=True)
            ),
            SUBSECTION_CODES,
        )


class IosSubsectionMigrationTests(SubsectionRowsBase):
    """(в, г) backfill ``0060`` идемпотентен и обратим."""

    def _legacy_project(self, code, *, with_ios=True):
        """Проект в состоянии «до 0060»: разделы есть, подразделов нет."""
        project = Project.objects.create(
            company=self.company,
            code=code,
            name='Проект до backfill',
            status='active',
            stage=STAGE_PD,
            object_type='residential',
            base_code=BASE_CODE,
            created_by=self.user,
        )
        Section.objects.create(
            project=project, code='АР', name='Архитектурные решения', order=3,
        )
        if with_ios:
            Section.objects.create(
                project=project,
                code='ИОС',
                name=(
                    'Раздел 5. Сведения об инженерном оборудовании, о сетях '
                    'и системах инженерно-технического обеспечения'
                ),
                order=5,
            )
        return project

    def test_migration_is_the_leaf_of_storage(self):
        migration = _migration().Migration
        self.assertEqual(
            migration.dependencies,
            [('storage', '0059_spine_external_id_registry')],
        )

    def test_migration_has_reversible_runpython(self):
        migration = _migration().Migration
        runners = [
            operation for operation in migration.operations
            if isinstance(operation, migrations.RunPython)
        ]
        self.assertEqual(len(runners), 1, 'ожидается один data-шаг backfill')
        self.assertIsNotNone(
            runners[0].reverse_code,
            'обратный код обязателен: миграция должна откатываться',
        )

    def test_frozen_dictionary_matches_current_reference(self):
        """Замороженный в миграции справочник подразделов не разошёлся с кодом."""
        frozen = _migration().FROZEN_IOS_SUBSECTIONS
        self.assertEqual(
            [(item['number'], item['code'], item['name']) for item in frozen],
            [
                (
                    subsection['number'],
                    f"ИОС{subsection['number'].split('.')[-1]}",
                    subsection['name'],
                )
                for subsection in IOS_SUBSECTIONS
            ],
        )
        self.assertEqual(_migration().IOS_CODE, 'ИОС')

    def test_backfill_creates_six_rows_per_project(self):
        project = self._legacy_project('MIG-IOS-1')
        self.assertFalse(project.sections.filter(parent_code='ИОС').exists())

        created = _run_backfill()

        self.assertEqual(created, 6)
        rows = list(
            project.sections.filter(parent_code='ИОС').order_by('order')
        )
        self.assertEqual([row.code for row in rows], SUBSECTION_CODES)
        self.assertEqual(
            [row.name for row in rows],
            [subsection['name'] for subsection in IOS_SUBSECTIONS],
        )
        self.assertEqual([row.order for row in rows], list(range(1, 7)))
        self.assertEqual({row.origin for row in rows}, {Section.ORIGIN_PRESET})
        self.assertEqual({row.state for row in rows}, {Section.STATE_ACTIVE})
        self.assertEqual(
            [row.full_code for row in rows],
            [f'{BASE_CODE}-{code}' for code in SUBSECTION_CODES],
        )

    def test_backfill_skips_projects_without_ios(self):
        project = self._legacy_project('MIG-IOS-2', with_ios=False)

        self.assertEqual(_run_backfill(), 0)
        self.assertEqual(project.sections.filter(parent_code__isnull=False).count(), 0)

    def test_backfill_is_idempotent(self):
        """Повторный прогон — «+0 строк», существующие строки не перезаписаны."""
        project = self._legacy_project('MIG-IOS-3')
        self.assertEqual(_run_backfill(), 6)
        # Переименование подраздела человеком не откатывается прогоном.
        Section.objects.filter(project=project, code='ИОС3').update(
            name='Система водоотведения (уточнено ГИП)',
        )

        self.assertEqual(_run_backfill(), 0, 'второй прогон ничего не добавляет')
        self.assertEqual(project.sections.filter(parent_code='ИОС').count(), 6)
        self.assertEqual(
            project.sections.get(code='ИОС3').name,
            'Система водоотведения (уточнено ГИП)',
        )

    def test_reverse_removes_only_subsection_rows(self):
        project = self._legacy_project('MIG-IOS-4')
        _run_backfill()
        self.assertEqual(project.sections.filter(parent_code='ИОС').count(), 6)

        _run_reverse()

        self.assertEqual(project.sections.filter(parent_code='ИОС').count(), 0)
        self.assertEqual(
            set(project.sections.values_list('code', flat=True)),
            {'АР', 'ИОС'},
            'разделы верхнего уровня откат не трогает',
        )

    def test_reverse_keeps_subsection_rows_with_facts(self):
        """Строка подраздела с документом откатом не удаляется (нет потери фактов)."""
        project = self._legacy_project('MIG-IOS-5')
        _run_backfill()
        ios2 = project.sections.get(code='ИОС2')
        document = Document.objects.create(
            project=project,
            section=ios2,
            code=f'{BASE_CODE}-ИОС2-Д1',
            name='Документ подраздела',
            doc_type='drawing',
            created_by=self.user,
        )

        _run_reverse()

        self.assertTrue(Section.objects.filter(pk=ios2.pk).exists())
        self.assertTrue(Document.objects.filter(pk=document.pk).exists())
        self.assertEqual(
            sorted(
                project.sections.filter(parent_code='ИОС')
                .values_list('code', flat=True)
            ),
            ['ИОС2'],
            'остальные пять строк удалены',
        )
