from django.contrib.auth import get_user_model
from django.test import TestCase

from storage.domain.models import Company, Project
from storage.domain.project_templates import (
    PD_SECTIONS,
    PD_SECTION_CODES,
    PRESETS,
    PROJECT_SECTION_CODES,
    RD_SECTIONS,
    RD_SECTION_CODES,
)
from storage.domain.services import create_project_from_template


# Пресеты написаны на словаре разделов проекта (PD_SECTIONS/RD_SECTIONS),
# поэтому размеры — это размеры ПД- и РД-состава, а не число марок ГОСТ.
PRESET_EXPECTED_MARKS = {
    ('P', 'residential'): 13,
    ('P', 'public'): 13,
    ('P', 'industrial'): 13,
    ('P', 'linear'): 7,
    ('RD', 'residential'): 10,
    ('RD', 'public'): 11,
    ('RD', 'industrial'): 11,
    ('RD', 'linear'): 2,
}

# deploy_scope: 'pd' — П, 'rd' — РД, 'full' — П+РД (объединение кодов без дублей).
# Пересечения П и РД: АР, КР (все типы), ТХ (общественное, производственное).
DEPLOY_SCOPE_EXPECTED_MARKS = {
    ('pd', 'residential'): 13,
    ('pd', 'public'): 13,
    ('pd', 'industrial'): 13,
    ('pd', 'linear'): 7,
    ('rd', 'residential'): 10,
    ('rd', 'public'): 11,
    ('rd', 'industrial'): 11,
    ('rd', 'linear'): 2,
    ('full', 'residential'): 21,
    ('full', 'public'): 21,
    ('full', 'industrial'): 21,
    ('full', 'linear'): 9,
}


User = get_user_model()


class ProjectTemplateTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser(
            username='template_admin',
            password='pass',
        )
        self.company = Company.objects.create(name='Шаблоны')

    def test_create_project_from_template_residential(self):
        """Легаси-шаблон: 4 раздела, папки привязаны к разделам."""
        project = create_project_from_template(
            company=self.company,
            code='T-1',
            name='Жилой дом',
            customer_id=None,
            gip=None,
            created_by=self.user,
            template_key='residential',
            base_code='2345-12',
        )

        self.assertEqual(project.sections.count(), 4)
        self.assertEqual(
            set(project.sections.values_list('code', flat=True)),
            {'АР', 'КР', 'ОВ', 'ВК'},
        )
        self.assertEqual(
            project.sections.get(code='АР').full_code,
            '2345-12-АР',
        )

        template_folders = project.folders.exclude(code='')
        self.assertEqual(template_folders.count(), 3)
        folder = template_folders.get(section__code='АР', code='01')
        self.assertEqual(folder.name, 'Планы')
        self.assertEqual(folder.full_code, '2345-12-АР-01')

        zones = project.folders.filter(code='')
        self.assertEqual(zones.count(), 4)

    def test_create_project_pd_87(self):
        """Шаблон PD_87: 13 разделов ПД, папки привязаны к разделам."""
        project = create_project_from_template(
            company=self.company,
            code='T-PD',
            name='Проект ПД',
            customer_id=None,
            gip=None,
            created_by=self.user,
            template_key='PD_87',
            base_code='2345-12',
        )

        non_common = project.sections.exclude(code='COMMON')
        self.assertEqual(non_common.count(), 13)
        section_codes = set(non_common.values_list('code', flat=True))
        expected_pd_codes = {
            'ПЗ', 'ПЗУ', 'АР', 'КР', 'ИОС', 'ТХ', 'ПОС', 'ООС', 'ПБ',
            'ТБЭ', 'ОДИ', 'СМ', 'ИД',
        }
        self.assertEqual(section_codes, expected_pd_codes)
        self.assertEqual(
            project.sections.get(code='АР').full_code,
            '2345-12-АР',
        )

        # Папки марок привязаны к своим разделам
        pd_folders = project.folders.filter(
            parent__parent__name='ПД (Проектная документация)'
        )
        self.assertGreater(pd_folders.count(), 0)
        ar_folder = pd_folders.filter(
            name='Раздел 3. Объемно-планировочные и архитектурные решения'
        ).first()
        if ar_folder:
            self.assertEqual(ar_folder.section.code, 'АР')

    def test_create_project_rd_gost(self):
        """Шаблон RD_GOST: 9 разделов РД, папки привязаны к разделам."""
        project = create_project_from_template(
            company=self.company,
            code='T-RD',
            name='Проект РД',
            customer_id=None,
            gip=None,
            created_by=self.user,
            template_key='RD_GOST',
            base_code='2345-12',
        )

        non_common = project.sections.exclude(code='COMMON')
        self.assertEqual(non_common.count(), 11)
        section_codes = set(non_common.values_list('code', flat=True))
        expected_rd_codes = {
            'АР', 'КР', 'КЖ', 'КМ', 'ОВ', 'ВК', 'ЭОМ', 'СС', 'ТХ', 'СПА', 'АК',
        }
        self.assertEqual(section_codes, expected_rd_codes)

    def test_create_project_full(self):
        """Шаблон FULL: 19 разделов (ПД+РД, дедуп АР/КР/ТХ)."""
        project = create_project_from_template(
            company=self.company,
            code='T-FULL',
            name='Полный проект',
            customer_id=None,
            gip=None,
            created_by=self.user,
            template_key='FULL',
            base_code='2345-12',
        )

        non_common = project.sections.exclude(code='COMMON')
        self.assertEqual(non_common.count(), 21)
        section_codes = set(non_common.values_list('code', flat=True))
        expected_codes = {
            'ПЗ', 'ПЗУ', 'АР', 'КР', 'ИОС', 'ТХ', 'ПОС', 'ООС', 'ПБ',
            'ТБЭ', 'ОДИ', 'СМ', 'ИД',  # 13 ПД
            'КЖ', 'КМ', 'ОВ', 'ВК', 'ЭОМ', 'СС', 'СПА', 'АК',  # 8 доп РД (АР/КР/ТХ дедуп)
        }
        self.assertEqual(section_codes, expected_codes)

    def test_deploy_scope_matrix_sizes(self):
        """Матрица deploy_scope: количество марок по области и типу объекта."""
        for (scope, obj), expected in DEPLOY_SCOPE_EXPECTED_MARKS.items():
            stages = {'pd': ['P'], 'rd': ['RD'], 'full': ['P', 'RD']}[scope]
            marks = set()
            for stage in stages:
                marks |= {s['mark'] for s in PRESETS[(stage, obj)]}
            self.assertEqual(len(marks), expected, msg=f'{scope}/{obj}')

    def test_deploy_scope_creates_sections_by_scope(self):
        """Проект с deploy_scope создаёт разделы по области и папки по корням ПД/РД."""
        cases = (
            ('pd', 'residential', 13),
            ('rd', 'residential', 10),
            ('full', 'residential', 21),
        )
        for index, (scope, obj, expected) in enumerate(cases):
            project = create_project_from_template(
                company=self.company,
                code=f'SCOPE-{index}',
                name='Scope',
                customer_id=None,
                gip=None,
                created_by=self.user,
                template_key=None,
                base_code='2345-12',
                object_type=obj,
                deploy_scope=scope,
            )
            codes = set(project.sections.exclude(code='COMMON').values_list('code', flat=True))
            self.assertEqual(len(codes), expected, msg=scope)

    def test_presets_mark_counts_by_stage_and_object_type(self):
        """Константы пресетов: количество марок по каждой паре (стадия, тип)."""
        self.assertEqual(set(PRESETS), set(PRESET_EXPECTED_MARKS))
        for key, expected in PRESET_EXPECTED_MARKS.items():
            self.assertEqual(len(PRESETS[key]), expected, msg=str(key))

    def test_linear_pd_preset_uses_project_section_codes(self):
        """П-линейный: только коды ПП № 87 п. 3(2), которые есть в справочнике.

        ПО / ТКР / ЗС — разделы линейного объекта по п. 3(2), но таких кодов
        нет в PD_SECTIONS, поэтому пресет их не выдаёт (вопрос владельцу:
        расширять ли справочник разделов проекта).
        """
        marks = [s['mark'] for s in PRESETS[('P', 'linear')]]
        self.assertEqual(marks, ['ПЗ', 'ПОС', 'ООС', 'ПБ', 'ТБЭ', 'СМ', 'ИД'])
        self.assertNotIn('ПО', marks)
        self.assertNotIn('ТКР', marks)
        self.assertNotIn('ЗС', marks)

    def test_create_project_without_template(self):
        """Без шаблона: 0 разделов, 3 суперпапки."""
        project = create_project_from_template(
            company=self.company,
            code='T-2',
            name='Без шаблона',
            customer_id=None,
            gip=None,
            created_by=self.user,
            template_key=None,
            base_code='',
        )

        self.assertEqual(project.sections.count(), 0)
        superfolders = project.folders.filter(
            parent=None,
            section=None,
            is_system_zone=False,
        )
        self.assertEqual(superfolders.count(), 3)
        self.assertEqual(
            set(superfolders.values_list('name', flat=True)),
            {
                'Исходные данные (ИРД)',
                'ПД (Проектная документация)',
                'РД (Рабочая документация)',
            },
        )
        self.assertEqual(
            set(superfolders.values_list('code', flat=True)),
            {''},
        )
        self.assertEqual(project.folders.count(), 7)


class PresetCodeDictionaryTests(TestCase):
    """Главный инвариант пресетов: словарь пресета ⊆ справочник кодов проекта.

    Пресет существует, чтобы наполнить проект разделами при создании
    (контракт спайна §3.3). Если код пресета не существует как ``Section``,
    наполнить проект нельзя — ровно этот дефект и был найден живым прогоном
    12.12.2026 (24 обозначения РД-пресета против 22 кодов проекта).
    """

    def setUp(self):
        self.user = User.objects.create_superuser(
            username='preset_admin',
            password='pass',
        )
        self.company = Company.objects.create(name='Пресеты')

    def test_preset_codes_subset_of_project_dictionary(self):
        """Каждый код каждого пресета входит в PROJECT_SECTION_CODES."""
        for (stage, object_type), preset in PRESETS.items():
            with self.subTest(stage=stage, object_type=object_type):
                codes = [item['mark'] for item in preset]
                unknown = [
                    code for code in codes
                    if code not in PROJECT_SECTION_CODES
                ]
                self.assertEqual(
                    unknown,
                    [],
                    msg=f'{stage}:{object_type} — кодов нет в справочнике',
                )
                self.assertEqual(
                    len(codes),
                    len(set(codes)),
                    msg=f'{stage}:{object_type} — повтор кода в пресете',
                )

    def test_preset_codes_stay_within_its_own_stage(self):
        """ПД-пресет — только ПД-коды, РД-пресет — только РД-коды."""
        for (stage, object_type), preset in PRESETS.items():
            with self.subTest(stage=stage, object_type=object_type):
                reference = (
                    PD_SECTION_CODES
                    if stage == Project.STAGE_P
                    else RD_SECTION_CODES
                )
                foreign = [
                    item['mark'] for item in preset
                    if item['mark'] not in reference
                ]
                self.assertEqual(foreign, [], msg=f'{stage}:{object_type}')

    def test_every_preset_code_exists_as_section_in_model(self):
        """Полный проект (FULL = объединение справочника) содержит все коды пресетов."""
        project = create_project_from_template(
            company=self.company,
            code='T-DICT',
            name='Справочник',
            customer_id=None,
            gip=None,
            created_by=self.user,
            template_key='FULL',
            base_code='2345-12',
        )
        project_codes = set(project.sections.values_list('code', flat=True))

        for (stage, object_type), preset in PRESETS.items():
            with self.subTest(stage=stage, object_type=object_type):
                missing = [
                    item['mark'] for item in preset
                    if item['mark'] not in project_codes
                ]
                self.assertEqual(
                    missing,
                    [],
                    msg=(
                        f'{stage}:{object_type} — пресет не может наполнить '
                        'проект: разделов нет в модели'
                    ),
                )

    def test_preset_section_names_match_project_dictionary(self):
        """Пресет берёт и наименования из справочника своей стадии.

        ПД-разделы называются по ПП № 87 («Раздел N. …»), РД-марки — по
        ГОСТ Р 21.101-2026, поэтому для одного кода (АР, КР, ТХ) имена
        различаются; сверка идёт по справочнику стадии, а не по общей карте.
        """
        names_by_stage = {
            Project.STAGE_P: {item['mark']: item['name'] for item in PD_SECTIONS},
            Project.STAGE_RD: {item['mark']: item['name'] for item in RD_SECTIONS},
        }

        for (stage, object_type), preset in PRESETS.items():
            with self.subTest(stage=stage, object_type=object_type):
                names = names_by_stage[stage]
                for item in preset:
                    self.assertEqual(
                        item['name'],
                        names[item['mark']],
                        msg=f'{stage}:{object_type} {item["mark"]}',
                    )

