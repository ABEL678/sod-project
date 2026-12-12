"""Подразделы ИОС в пресете (дефект Д7) — К0-b и факт развёртывания.

До решения владельца по Д7 (14.12.2026) ``build_preset_snapshot`` отдавал
``ИОС`` одной строкой,
хотя при развёртывании под разделом создаются папки «Подраздел 5.N». Теперь
подразделы идут строками К0-b с ``parent_code='ИОС'`` и кодами ``ИОС1…ИОС6`` —
ровно теми, какими их разворачивает ``_populate_presets`` (``{base}-ИОС{N}``,
том ``{base}-ИОС{N}.K``). Главное требование шага: пресет и факт развёртывания
не расходятся.

Вынесено из ``test_project_templates.py`` отдельным модулем: правило проекта
``AGENTS.md`` «один файл не более 800 строк».
"""

from django.contrib.auth import get_user_model
from django.test import TestCase

from storage.domain.models import Company
from storage.domain.project_templates import PD_SECTIONS, PP_SECTION_CODES
from storage.domain.services import create_project_from_template
from storage.domain.services.spine_sections import build_preset_snapshot
from storage.domain.stages import STAGE_PD, STAGE_PP, STAGE_RD

User = get_user_model()


class PresetSubsectionsTests(TestCase):
    """Д7: подразделы ИОС входят в пресет и совпадают с развёртыванием."""

    SUBSECTION_CODES = [
        'ИОС1', 'ИОС2', 'ИОС3', 'ИОС4', 'ИОС5', 'ИОС6',
    ]
    BASE_CODE = '2345-12'

    def setUp(self):
        self.user = User.objects.create_superuser(
            username='subsection_admin',
            password='pass',
        )
        self.company = Company.objects.create(name='Подразделы ИОС')

    def _subsection_rows(self, stage, object_type='residential'):
        snapshot = build_preset_snapshot(stage, object_type)
        return [
            row for row in snapshot['sections']
            if row['parent_code'] is not None
        ]

    def _deploy(self, code, stage):
        return create_project_from_template(
            company=self.company,
            code=code,
            name='Подразделы',
            customer_id=None,
            gip=None,
            created_by=self.user,
            template_key=None,
            base_code=self.BASE_CODE,
            stage=stage,
            object_type='residential',
            deploy_scope='pd',
        )

    def test_pd_snapshot_contains_ios_subsections(self):
        """К0-b ПД: шесть строк подразделов под ИОС, порядок и имена — из словаря."""
        rows = self._subsection_rows(STAGE_PD)
        self.assertEqual([row['code'] for row in rows], self.SUBSECTION_CODES)
        for row in rows:
            self.assertEqual(row['parent_code'], 'ИОС')
            # Коды подразделов — марки ГОСТ? Нет: canonical_mark = null, то же
            # правило, что у остальных строк без соответствия в CANONICAL_MARKS.
            self.assertIsNone(row['canonical_mark'])
            self.assertEqual(row['note'], '')

        ios_item = next(
            item for item in PD_SECTIONS if item['mark'] == 'ИОС'
        )
        self.assertEqual(
            [row['name'] for row in rows],
            [subsection['name'] for subsection in ios_item['subsections']],
        )

        # Порядок сплошной, подразделы стоят сразу за своим разделом.
        snapshot = build_preset_snapshot(STAGE_PD, 'residential')
        codes = [row['code'] for row in snapshot['sections']]
        orders = [row['order'] for row in snapshot['sections']]
        self.assertEqual(orders, list(range(1, len(codes) + 1)))
        ios_order = orders[codes.index('ИОС')]
        self.assertEqual(
            [row['order'] for row in rows],
            list(range(ios_order + 1, ios_order + 7)),
        )

    def test_pp_snapshot_contains_ios_subsections(self):
        """К0-b ПП: пять кодов пресета + те же шесть подразделов под ИОС."""
        snapshot = build_preset_snapshot(STAGE_PP, 'residential')
        top_level = [
            row['code'] for row in snapshot['sections']
            if row['parent_code'] is None
        ]
        self.assertEqual(top_level, list(PP_SECTION_CODES))
        rows = self._subsection_rows(STAGE_PP)
        self.assertEqual([row['code'] for row in rows], self.SUBSECTION_CODES)
        self.assertEqual({row['parent_code'] for row in rows}, {'ИОС'})
        self.assertEqual(
            [row['order'] for row in snapshot['sections']],
            list(range(1, len(snapshot['sections']) + 1)),
        )

    def test_deployment_creates_the_same_subsection_codes(self):
        """Пресет и факт развёртывания совпадают по кодам и наименованиям.

        Проверяются обе ПД-ветки — ПД и ПП: подразделы разворачиваются и там,
        и там. Факт проекта: папки подразделов под папкой раздела ИОС, шифр
        тома ``{base}-ИОС{N}.1``; пресет обязан называть те же ``ИОС{N}``.
        """
        for stage in (STAGE_PD, STAGE_PP):
            with self.subTest(stage=stage):
                project = self._deploy(f'SUB-{stage}', stage)
                rows = self._subsection_rows(stage)
                self.assertEqual(
                    [row['code'] for row in rows],
                    self.SUBSECTION_CODES,
                )

                section_folder = project.folders.get(
                    section__code='ИОС',
                    parent__section__isnull=True,
                )
                sub_folders = list(
                    project.folders.filter(parent=section_folder).order_by('pk')
                )
                self.assertEqual(
                    [folder.name for folder in sub_folders],
                    [row['name'] for row in rows],
                    'наименования подразделов в пресете и в проекте разошлись',
                )
                for folder, row in zip(sub_folders, rows):
                    volumes = list(
                        project.folders.filter(parent=folder).order_by('pk')
                    )
                    self.assertEqual(len(volumes), 1, msg=row['code'])
                    self.assertEqual(
                        volumes[0].code,
                        f'{self.BASE_CODE}-{row["code"]}.1',
                        msg=(
                            f'{row["code"]}: шифр тома в проекте не выводится '
                            'из кода подраздела пресета'
                        ),
                    )

    def test_rd_presets_have_no_subsections(self):
        """РД-пресеты подразделов не несут: ИОС-ветки у РД нет."""
        for object_type in ('residential', 'public', 'industrial', 'linear'):
            with self.subTest(object_type=object_type):
                self.assertEqual(
                    self._subsection_rows(STAGE_RD, object_type),
                    [],
                )
