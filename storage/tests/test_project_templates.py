from django.contrib.auth import get_user_model
from django.test import TestCase

from storage.domain.models import Company, Project
from storage.domain.project_templates import (
    CANONICAL_MARKS,
    LINEAR_RD_SECTION_CODES,
    PD_SECTIONS,
    PD_SECTION_CODES,
    PRESETS,
    PROJECT_SECTION_CODES,
    RD_LINEAR_SECTIONS,
    RD_SECTIONS,
    RD_SECTION_CODES,
)
from storage.domain.services import create_project_from_template


# Пресеты написаны на словаре разделов проекта (PD_SECTIONS/RD_SECTIONS),
# поэтому размеры — это размеры ПД- и РД-состава, а не число марок ГОСТ.
# После расширения справочника (решение владельца В13, контракт ред. 2.3):
# П — 16 (13 разделов п. 3(1) + ПО/ТКР/ЗС линейного объекта п. 3(2)),
# П-линейный — 10 (ПЗ + ПО/ТКР/ЗС + ПОС/ООС/ПБ/ТБЭ/СМ/ИД),
# РД не изменился: линейные марки — только в справочнике, не в пресетах.
PRESET_EXPECTED_MARKS = {
    ('P', 'residential'): 16,
    ('P', 'public'): 16,
    ('P', 'industrial'): 16,
    ('P', 'linear'): 10,
    ('RD', 'residential'): 10,
    ('RD', 'public'): 11,
    ('RD', 'industrial'): 11,
    ('RD', 'linear'): 2,
}

# deploy_scope: 'pd' — П, 'rd' — РД, 'full' — П+РД (объединение кодов без дублей).
# Пересечения П и РД: АР, КР (все типы), ТХ (общественный, производственный).
DEPLOY_SCOPE_EXPECTED_MARKS = {
    ('pd', 'residential'): 16,
    ('pd', 'public'): 16,
    ('pd', 'industrial'): 16,
    ('pd', 'linear'): 10,
    ('rd', 'residential'): 10,
    ('rd', 'public'): 11,
    ('rd', 'industrial'): 11,
    ('rd', 'linear'): 2,
    ('full', 'residential'): 24,
    ('full', 'public'): 24,
    ('full', 'industrial'): 24,
    ('full', 'linear'): 12,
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
        """Шаблон PD_87: 16 разделов ПД, папки привязаны к разделам."""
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
        self.assertEqual(non_common.count(), 16)
        section_codes = set(non_common.values_list('code', flat=True))
        expected_pd_codes = {
            'ПЗ', 'ПЗУ', 'АР', 'КР', 'ИОС', 'ТХ', 'ПОС', 'ООС', 'ПБ',
            'ТБЭ', 'ОДИ', 'СМ', 'ИД',
            # п. 3(2) ПП № 87 — разделы линейного объекта (В13, ред. 2.3)
            'ПО', 'ТКР', 'ЗС',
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
        """Шаблон FULL: 24 раздела (ПД+РД, дедуп АР/КР/ТХ)."""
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
        self.assertEqual(non_common.count(), 24)
        section_codes = set(non_common.values_list('code', flat=True))
        expected_codes = {
            'ПЗ', 'ПЗУ', 'АР', 'КР', 'ИОС', 'ТХ', 'ПОС', 'ООС', 'ПБ',
            'ТБЭ', 'ОДИ', 'СМ', 'ИД',  # 13 разделов п. 3(1)
            'ПО', 'ТКР', 'ЗС',  # 3 раздела п. 3(2) ПП № 87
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
            ('pd', 'residential', 16),
            ('rd', 'residential', 10),
            ('full', 'residential', 24),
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
        """П-линейный: полный нормативный состав ПП № 87 п. 3(2).

        С расширением справочника (решение владельца В13, контракт ред. 2.3)
        в пресет входят и линейные разделы ПД: ПО, ТКР, ЗС.
        """
        marks = [s['mark'] for s in PRESETS[('P', 'linear')]]
        self.assertEqual(
            marks,
            ['ПЗ', 'ПО', 'ТКР', 'ЗС', 'ПОС', 'ООС', 'ПБ', 'ТБЭ', 'СМ', 'ИД'],
        )
        self.assertTrue(set(marks) <= set(PD_SECTION_CODES))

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

    def test_linear_rd_marks_stay_out_of_presets(self):
        """Линейные РД-марки — только в справочнике, в пресетах их нет.

        Решение владельца В13 (контракт ред. 2.3): пресеты консервативны,
        пока нет реального линейного объекта. Справочник при этом полный.
        """
        linear_marks = {item['mark'] for item in RD_LINEAR_SECTIONS}
        self.assertEqual(len(linear_marks), 10)
        self.assertEqual(set(LINEAR_RD_SECTION_CODES), {'СС', 'АК'})
        for (stage, object_type), preset in PRESETS.items():
            with self.subTest(stage=stage, object_type=object_type):
                self.assertEqual(
                    linear_marks & {item['mark'] for item in preset},
                    set(),
                    msg=f'{stage}:{object_type} — линейная марка в пресете',
                )

    def test_v13_dictionary_extension_matches_owner_decision(self):
        """Справочники содержат нормативные коды, которых раньше не было.

        Решение В13 (ред. 2.3): ПД 13 → 16 (ПО/ТКР/ЗС), РД 11 → 21
        (11 марок шаблона + 10 линейных), шаблон РД не растёт.
        """
        self.assertEqual(len(PD_SECTION_CODES), 16)
        self.assertEqual(len(RD_SECTION_CODES), 21)
        for code in ('ПО', 'ТКР', 'ЗС'):
            self.assertIn(code, PD_SECTION_CODES)
        for code in ('АД', 'ПЖ', 'ЭВ', 'ЭК', 'НВ', 'НК', 'ГСН', 'ГСВ', 'ТС', 'ЭН'):
            self.assertIn(code, RD_SECTION_CODES)
            self.assertIn(code, {item['mark'] for item in CANONICAL_MARKS})
        self.assertEqual(len(RD_SECTIONS), 11)
        self.assertEqual(
            set(PROJECT_SECTION_CODES),
            set(PD_SECTION_CODES) | set(RD_SECTION_CODES),
        )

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

