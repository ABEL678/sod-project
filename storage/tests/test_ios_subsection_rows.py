"""Подразделы ИОС — настоящие записи раздела проекта (решение владельца 14.12.2026).

До этой правки образец пресета К0-b отдавал подразделы раздела ``ИОС``
строками (``ИОС1``…``ИОС6``, ``parent_code='ИОС'``), а в проекте под них
создавались только папки хранения (``{base}-ИОС{N}`` и том
``{base}-ИОС{N}.K``) — строк ``Section`` не было, поэтому снимок К0-a этих
кодов не содержал и приёмник по §3.4 обязан был счесть их архивными.

Теперь подраздел — **запись раздела проекта**: код по ``subsection_code``,
полное наименование по ПП № 87 (без сокращений вида «ИОС2 — водоснабжение»),
``parent_code='ИОС'``, сплошной порядок в плоском составе проекта
(``order`` раздела + номер подраздела, то есть 6…11 при ``ИОС`` = 5),
``origin='preset'``. Папки и тома остаются как были — это структура
хранения, запись раздела её не заменяет.

Проверяется: (б) развёртывание пресета и шаблона создаёт эти записи,
идемпотентно и без потери папок; (в) backfill миграции ``0060`` идемпотентен
(повторный прогон — «+0 строк», переименование не откатывается);
(г) обратная миграция убирает только подразделы и только те, за которыми нет
фактов — ни одна строка чужих таблиц при откате не теряется (BLOCKER-1
аудита 16.12.2026); (д) архив/удаление раздела ``ИОС`` согласованы с его
подразделами (MAJOR-2 того же аудита). Контрактные проверки К0-a —
``external_api/tests`` (``test_k0_ios_subsections_gap.py``, переписанный под
факт отсутствия расхождения).
"""

from importlib import import_module

from django.apps import apps as global_apps
from django.contrib.auth import get_user_model
from django.db import migrations
from django.test import TestCase

from storage.domain.models import (
    Company,
    DesignTask,
    Document,
    Folder,
    MailRule,
    Project,
    Section,
)
from storage.domain.project_templates import PD_SECTIONS
from storage.domain.services import (
    create_project_from_template,
    reset_project_structure,
)
from storage.domain.services.project_templates import deploy_preset_to_project
from storage.domain.services.section_lifecycle import (
    SECTION_ARCHIVED,
    SECTION_REMOVED,
    archive_section,
    remove_section,
    restore_section,
)
from storage.domain.services.spine_sections import build_preset_snapshot
from storage.domain.stages import STAGE_PD, STAGE_PP, STAGE_RD

User = get_user_model()

MIGRATION_PATH = 'storage.migrations.0060_ios_subsection_sections'
# Лог миграции: отказ от удаления строки обязан быть назван, а не тихим.
MIGRATION_LOGGER = MIGRATION_PATH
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
        ios = project.sections.get(code='ИОС')

        self.assertEqual([row.code for row in rows], SUBSECTION_CODES)
        # Наименования — строго из справочника СОД, полные по ПП № 87:
        # сокращения «ИОС2 — водоснабжение» недопустимы (решение владельца).
        self.assertEqual(
            [row.name for row in rows],
            [subsection['name'] for subsection in IOS_SUBSECTIONS],
        )
        self.assertEqual(
            [row.order for row in rows],
            list(range(ios.order + 1, ios.order + 7)),
            'порядок подраздела — сплошной, сразу за строкой раздела ИОС',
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

    def test_flat_order_matches_preset_snapshot(self):
        """MAJOR-1: ``order`` проекта — тот же сплошной порядок, что у К0-b.

        Снимок К0-a сортируется по ``order`` и коду, поэтому расхождение
        нумерации сразу перемешивало бы строки: подраздел вставал бы между
        чужими разделами. ПД-пресет: ``ИОС`` — пятая строка, подразделы 6…11,
        следующие разделы продолжают нумерацию с 12.
        """
        project = self._deploy('IOS-ROWS-ORDER')
        preset = build_preset_snapshot(STAGE_PD, 'residential')

        project_rows = list(
            project.sections.exclude(code='COMMON').order_by('order', 'code')
        )
        self.assertEqual(
            [(row.code, row.order) for row in project_rows],
            [(row['code'], row['order']) for row in preset['sections']],
            'порядок строк проекта обязан совпадать с образцом пресета',
        )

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
        self.assertEqual(
            [row.order for row in rows],
            list(range(6, 12)),
            'order подраздела — продолжение порядка раздела ИОС (5 → 6…11)',
        )
        self.assertEqual({row.origin for row in rows}, {Section.ORIGIN_PRESET})
        self.assertEqual({row.state for row in rows}, {Section.STATE_ACTIVE})
        self.assertEqual(
            [row.full_code for row in rows],
            [f'{BASE_CODE}-{code}' for code in SUBSECTION_CODES],
        )

    def test_backfill_renumbers_top_level_rows_after_ios(self):
        """MAJOR-1: строки верхнего уровня после ``ИОС`` идут подряд за 6…11.

        Иначе две области нумерации (1…6 подразделов и 6…13 разделов)
        пересекались бы, и плоский снимок К0-a перемешивал бы строки.
        """
        project = self._legacy_project('MIG-IOS-SHIFT')
        Section.objects.create(
            project=project, code='ТХ', name='Технологические решения', order=6,
        )

        _run_backfill()

        orders = dict(project.sections.values_list('code', 'order'))
        self.assertEqual(orders['АР'], 3, 'строки до ИОС не сдвигаются')
        self.assertEqual(orders['ИОС'], 5)
        self.assertEqual(orders['ИОС1'], 6)
        self.assertEqual(orders['ИОС6'], 11)
        self.assertEqual(orders['ТХ'], 12, 'сразу за строкой ИОС6 (11)')

        _run_reverse()

        self.assertEqual(
            dict(project.sections.values_list('code', 'order')),
            {'АР': 3, 'ИОС': 5, 'ТХ': 6},
            'откат возвращает прежний порядок строк верхнего уровня',
        )

    def test_backfill_inherits_archived_parent_state(self):
        """MINOR-1: подраздел не появляется активным под архивным ``ИОС``."""
        project = self._legacy_project('MIG-IOS-ARCH')
        Section.objects.filter(project=project, code='ИОС').update(
            state=Section.STATE_ARCHIVED,
        )

        _run_backfill()

        self.assertEqual(
            set(
                project.sections.filter(parent_code='ИОС')
                .values_list('state', flat=True)
            ),
            {Section.STATE_ARCHIVED},
            'состояние подраздела наследуется от раздела-владельца',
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

        with self.assertLogs(MIGRATION_LOGGER, level='WARNING') as captured:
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
        self.assertIn('документы', '\n'.join(captured.output))

    def test_reverse_keeps_row_and_task_of_design_task(self):
        """BLOCKER-1: ``DesignTask`` держит раздел ``PROTECT`` — откат не падает.

        До правки обратный шаг смотрел только документы и назначения, поэтому
        задание на подразделе роняло ``migrate storage 0059`` исключением
        ``ProtectedError``. Теперь строка сохраняется, задание цело, а отказ
        от удаления назван в логе.
        """
        project = self._legacy_project('MIG-IOS-TASK')
        _run_backfill()
        ios2 = project.sections.get(code='ИОС2')
        ar = project.sections.get(code='АР')
        task = DesignTask.objects.create(
            project=project,
            source_section=ios2,
            target_section=ar,
            author=self.user,
            title='Раздел задания',
            description='Суть задания',
        )

        with self.assertLogs(MIGRATION_LOGGER, level='WARNING') as captured:
            _run_reverse()

        self.assertTrue(
            Section.objects.filter(pk=ios2.pk).exists(),
            'строка подраздела с заданием не удаляется',
        )
        self.assertTrue(
            DesignTask.objects.filter(pk=task.pk).exists(),
            'ни одно задание не потеряно',
        )
        self.assertEqual(
            DesignTask.objects.get(pk=task.pk).source_section_id,
            ios2.pk,
            'задание по-прежнему ссылается на свой раздел',
        )
        self.assertIn('задания цикла', '\n'.join(captured.output))
        self.assertEqual(
            sorted(
                project.sections.filter(parent_code='ИОС')
                .values_list('code', flat=True)
            ),
            ['ИОС2'],
        )

    def test_reverse_keeps_mail_rule_of_subsection(self):
        """BLOCKER-1: ``MailRule`` — ``CASCADE``, откат не вправе его удалять.

        До правки удаление строки подраздела молча уносило правило почты
        (``Section`` → ``MailRule`` CASCADE), хотя докстринг миграции обещал
        «только те строки, за которыми нет фактов».
        """
        project = self._legacy_project('MIG-IOS-MAIL')
        _run_backfill()
        ios1 = project.sections.get(code='ИОС1')
        rule = MailRule.objects.create(
            project=project,
            section=ios1,
            email_filter='Тема: ИОС1',
        )

        with self.assertLogs(MIGRATION_LOGGER, level='WARNING') as captured:
            _run_reverse()

        self.assertTrue(
            MailRule.objects.filter(pk=rule.pk).exists(),
            'ни одно правило почты не удалено',
        )
        self.assertEqual(MailRule.objects.count(), 1)
        self.assertTrue(Section.objects.filter(pk=ios1.pk).exists())
        self.assertIn('правила почты', '\n'.join(captured.output))
        self.assertEqual(
            sorted(
                project.sections.filter(parent_code='ИОС')
                .values_list('code', flat=True)
            ),
            ['ИОС1'],
        )

    def test_reverse_keeps_folder_and_its_documents(self):
        """``Folder`` — тоже ``CASCADE``: папка на подразделе сохраняет строку."""
        project = self._legacy_project('MIG-IOS-FOLDER')
        _run_backfill()
        ios3 = project.sections.get(code='ИОС3')
        folder = Folder.objects.create(
            project=project,
            section=ios3,
            name='Папка подраздела',
            created_by=self.user,
        )

        with self.assertLogs(MIGRATION_LOGGER, level='WARNING') as captured:
            _run_reverse()

        self.assertTrue(Folder.objects.filter(pk=folder.pk).exists())
        self.assertTrue(Section.objects.filter(pk=ios3.pk).exists())
        self.assertIn('папки', '\n'.join(captured.output))


class IosSubsectionLifecycleTests(SubsectionRowsBase):
    """(д) Архив и удаление раздела ``ИОС`` согласованы с подразделами.

    MAJOR-2 аудита 16.12.2026: раньше архив/удаление раздела-владельца не
    трогали строки подразделов — после архивации ``ИОС`` дочерние строки
    оставались активными, а после физического удаления ``ИОС`` висели с
    ``parent_code`` в пустоту (§3.2 такого состояния не описывает).
    """

    def _subsection_states(self, project):
        return set(
            project.sections.filter(parent_code='ИОС')
            .values_list('state', flat=True)
        )

    def test_archive_of_ios_archives_subsections(self):
        project = self._deploy('IOS-LIFE-ARCH')
        ios = project.sections.get(code='ИОС')

        archive_section(self.user, ios)

        self.assertEqual(
            self._subsection_states(project),
            {Section.STATE_ARCHIVED},
            'подразделы уходят в архив вместе с родителем',
        )

    def test_restore_of_ios_returns_subsections_to_work(self):
        project = self._deploy('IOS-LIFE-RESTORE')
        ios = project.sections.get(code='ИОС')
        archive_section(self.user, ios)

        restore_section(self.user, ios)

        self.assertEqual(
            self._subsection_states(project),
            {Section.STATE_ACTIVE},
            'возврат раздела в работу возвращает и его подразделы',
        )

    def test_delete_of_ios_does_not_leave_orphan_subsections(self):
        """Физического удаления не происходит: строка с подразделами → архив."""
        project = self._deploy('IOS-LIFE-DELETE')
        ios = project.sections.get(code='ИОС')

        outcome = remove_section(ios)

        self.assertEqual(outcome, SECTION_ARCHIVED)
        self.assertTrue(
            Section.objects.filter(pk=ios.pk).exists(),
            'раздел с подразделами физически не удаляется',
        )
        self.assertEqual(
            project.sections.filter(parent_code='ИОС').count(),
            6,
            'подразделы остаются: висячих parent_code не появляется',
        )
        self.assertEqual(
            self._subsection_states(project),
            {Section.STATE_ARCHIVED},
        )

    def test_deleting_archived_subsection_keeps_parent_archived(self):
        """Подраздел без фактов удаляется физически, архив родителя не снимается."""
        project = self._deploy('IOS-LIFE-CHILD')
        ios = project.sections.get(code='ИОС')
        archive_section(self.user, ios)
        child = project.sections.get(code='ИОС4')

        self.assertEqual(remove_section(child), SECTION_REMOVED)
        self.assertFalse(Section.objects.filter(pk=child.pk).exists())
        ios.refresh_from_db()
        self.assertEqual(ios.state, Section.STATE_ARCHIVED)

    def test_redeploy_creates_subsections_in_parent_state(self):
        """MINOR-1: подраздел, созданный развёртыванием, не активен под архивом."""
        project = self._deploy('IOS-LIFE-REDEPLOY')
        ios = project.sections.get(code='ИОС')
        archive_section(self.user, ios)
        project.sections.filter(parent_code='ИОС').delete()

        deploy_preset_to_project(self.user, project, 'pd')

        self.assertEqual(
            self._subsection_states(project),
            {Section.STATE_ARCHIVED},
            'новые строки наследуют состояние раздела-владельца',
        )

