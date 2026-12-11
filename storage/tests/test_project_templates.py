from django.contrib.auth import get_user_model
from django.test import TestCase

from storage.domain.models import Company, Project
from storage.domain.project_templates import (
    CANONICAL_MARKS,
    LINEAR_RD_SECTION_CODES,
    PD_SECTIONS,
    PD_SECTION_CODES,
    PP_SECTION_CODES,
    PRESETS,
    PROJECT_SECTION_CODES,
    RD_LINEAR_SECTIONS,
    RD_SECTIONS,
    RD_SECTION_CODES,
)
from storage.domain.services import (
    create_project_from_template,
    deploy_preset_to_project,
)
from storage.domain.services.spine_sections import (
    TEMPLATE_BY_STAGE,
    build_preset_snapshot,
    build_sections_snapshot,
)
from storage.domain.stages import (
    STAGE_PD,
    STAGE_PP,
    STAGE_RD,
    normalize_stage,
)


# Пресеты написаны на словаре разделов проекта (PD_SECTIONS/RD_SECTIONS),
# поэтому размеры — это размеры ПД- и РД-состава, а не число марок ГОСТ.
# После правки Д6 (15.12.2026): ПД — 13 / 13 / 13 / 10. Нелинейные типы
# получают только 13 разделов п. 3(1) ПП № 87; линейные ПО/ТКР/ЗС (п. 3(2))
# выдаются пресетом **линейного** объекта, в справочнике `PD_SECTION_CODES`
# они остаются (16 кодов). П-линейный — 10 (ПЗ + ПО/ТКР/ЗС + ПОС/ООС/ПБ/ТБЭ/СМ/ИД),
# РД не изменился: линейные марки — только в справочнике, не в пресетах.
# ПП (пакет С15, §1.3.1) — 5 кодов на каждый тип объекта: собственных
# разделов у стадии нет, состав — ПП № 87 в облегчённом объёме.
PRESET_EXPECTED_MARKS = {
    (STAGE_PP, 'residential'): 5,
    (STAGE_PP, 'public'): 5,
    (STAGE_PP, 'industrial'): 5,
    (STAGE_PP, 'linear'): 5,
    (STAGE_PD, 'residential'): 13,
    (STAGE_PD, 'public'): 13,
    (STAGE_PD, 'industrial'): 13,
    (STAGE_PD, 'linear'): 10,
    (STAGE_RD, 'residential'): 10,
    (STAGE_RD, 'public'): 11,
    (STAGE_RD, 'industrial'): 11,
    (STAGE_RD, 'linear'): 2,
}

# deploy_scope: 'pd' — ПД, 'rd' — РД, 'full' — ПД+РД (объединение кодов без дублей).
# Пересечения ПД и РД: АР, КР (все типы), ТХ (общественный, производственный).
DEPLOY_SCOPE_EXPECTED_MARKS = {
    ('pd', 'residential'): 13,
    ('pd', 'public'): 13,
    ('pd', 'industrial'): 13,
    ('pd', 'linear'): 10,
    ('rd', 'residential'): 10,
    ('rd', 'public'): 11,
    ('rd', 'industrial'): 11,
    ('rd', 'linear'): 2,
    ('full', 'residential'): 21,
    ('full', 'public'): 21,
    ('full', 'industrial'): 21,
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
        stages_by_scope = {
            'pd': [STAGE_PD],
            'rd': [STAGE_RD],
            'full': [STAGE_PD, STAGE_RD],
        }
        for (scope, obj), expected in DEPLOY_SCOPE_EXPECTED_MARKS.items():
            marks = set()
            for stage in stages_by_scope[scope]:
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
        """П-линейный: полный нормативный состав ПП № 87 п. 3(2).

        С расширением справочника (решение владельца В13, контракт ред. 2.3)
        в пресет входят и линейные разделы ПД: ПО, ТКР, ЗС.
        """
        marks = [s['mark'] for s in PRESETS[(STAGE_PD, 'linear')]]
        self.assertEqual(
            marks,
            ['ПЗ', 'ПО', 'ТКР', 'ЗС', 'ПОС', 'ООС', 'ПБ', 'ТБЭ', 'СМ', 'ИД'],
        )
        self.assertTrue(set(marks) <= set(PD_SECTION_CODES))

    def test_non_linear_pd_presets_have_no_linear_sections(self):
        """Д6: ПО/ТКР/ЗС — только у линейного объекта, не у всех типов.

        Разделы ПП № 87 п. 3(2) — нормативный состав ПД **линейного** объекта.
        До правки 15.12.2026 нелинейные ПД-пресеты строились из всего
        ``PD_SECTIONS`` (линейные разделы дописаны в его конец) и содержали 16
        кодов вместо 13 — пересортица по типу объекта. Справочник при этом
        остаётся полным: коды не удаляются, проект может завести их вручную.
        """
        expected = [
            'ПЗ', 'ПЗУ', 'АР', 'КР', 'ИОС', 'ТХ', 'ПОС', 'ООС', 'ПБ',
            'ТБЭ', 'ОДИ', 'СМ', 'ИД',
        ]
        for object_type in ('residential', 'public', 'industrial'):
            with self.subTest(object_type=object_type):
                marks = [
                    s['mark'] for s in PRESETS[(STAGE_PD, object_type)]
                ]
                self.assertEqual(len(marks), 13, msg=object_type)
                self.assertEqual(marks, expected, msg=object_type)
                for code in ('ПО', 'ТКР', 'ЗС'):
                    self.assertNotIn(code, marks, msg=object_type)

        # Коды остаются в справочнике ПД — пресет их не выдаёт, словарь цел.
        self.assertEqual(len(PD_SECTION_CODES), 16)
        for code in ('ПО', 'ТКР', 'ЗС'):
            self.assertIn(code, PD_SECTION_CODES)

        # Линейный пресет их по-прежнему выдаёт (10 кодов, без изменений).
        linear = [s['mark'] for s in PRESETS[(STAGE_PD, 'linear')]]
        self.assertEqual(len(linear), 10)
        for code in ('ПО', 'ТКР', 'ЗС'):
            self.assertIn(code, linear)

    def test_pp_preset_is_exactly_five_codes(self):
        """ПП-пресет: ровно ``{ПЗ, ПЗУ, АР, КР, ИОС}`` у каждого типа (§1.3.1).

        Состав ПП — ПП № 87 в облегчённом объёме и ничего сверх пяти кодов:
        расширение пресета — решение владельца (§3.3.1), а не правка кода.
        """
        self.assertEqual(
            PP_SECTION_CODES,
            ('ПЗ', 'ПЗУ', 'АР', 'КР', 'ИОС'),
        )
        for object_type in ('residential', 'public', 'industrial', 'linear'):
            with self.subTest(object_type=object_type):
                marks = [s['mark'] for s in PRESETS[(STAGE_PP, object_type)]]
                self.assertEqual(set(marks), set(PP_SECTION_CODES))
                # нормативный порядок справочника ПД, а не порядок литерала
                self.assertEqual(marks, list(PP_SECTION_CODES))
                self.assertTrue(set(marks) <= set(PD_SECTION_CODES))
                # Подразделы ИОС — не коды пресета: они лежат в элементе ИОС
                # (``subsections``) и отдаются К0-b отдельными строками (Д7),
                # поэтому пять кодов остаются пятью.
                ios_item = PRESETS[(STAGE_PP, object_type)][-1]
                self.assertEqual(ios_item['mark'], 'ИОС')
                self.assertEqual(len(ios_item['subsections']), 6)

    def test_pp_project_deploys_pp_preset_by_pd_branch(self):
        """Развёртывание ПП = ПД-ветка шаблона ``PD_87`` с ПП-пресетом.

        Проект стадии ПП получает 5 разделов ПП-пресета в корне «ПД» (не 16
        разделов ПД и не пустую структуру), подразделы ИОС разворачиваются по
        ПД-ветке (папки «Часть 1 …»), РД-часть не создаётся.
        """
        project = create_project_from_template(
            company=self.company,
            code='T-PP-DEPLOY',
            name='ПП',
            customer_id=None,
            gip=None,
            created_by=self.user,
            template_key=None,
            base_code='2345-12',
            stage=STAGE_PP,
            object_type='residential',
            deploy_scope='pd',
        )

        self.assertEqual(project.stage, STAGE_PP)
        codes = set(
            project.sections.exclude(code='COMMON').values_list('code', flat=True)
        )
        self.assertEqual(codes, set(PP_SECTION_CODES))

        pd_root = project.folders.get(
            parent=None, section=None, name='ПД (Проектная документация)',
        )
        section_folders = project.folders.filter(parent=pd_root, section__isnull=False)
        self.assertTrue(section_folders.exists(), 'разделы не развёрнуты в корень ПД')
        # ИОС-ветка ПД: у раздела ИОС есть подразделы (5.1 ЭС …) папками.
        ios_section = project.sections.get(code='ИОС')
        self.assertTrue(
            project.folders.filter(parent=pd_root, section=ios_section).exists(),
            'ИОС не развёрнут по ПД-ветке',
        )
        self.assertFalse(
            project.folders.filter(parent=None, name='РД (Рабочая документация)')
            .exclude(section=None)
            .exists(),
            'в ПП-проекте РД-часть не разворачивается',
        )

    def test_pp_project_rejects_full_deploy_scope(self):
        """ПП + ``deploy_scope='full'`` — отказ домена (решение владельца, M4).

        Область ``'full'`` (ПД+РД) у проекта стадии ПП запрещена: РД-структура
        у проекта, не дошедшего до ПД, противоречит порядку жизненного цикла
        ПП → ПД → РД (§1.3). Отказ приходит до создания проекта; части ``'pd'``
        и ``'rd'`` по отдельности остаются доступными.
        """
        with self.assertRaises(ValueError) as caught:
            create_project_from_template(
                company=self.company,
                code='T-PP-FULL',
                name='ПП + full',
                customer_id=None,
                gip=None,
                created_by=self.user,
                template_key=None,
                base_code='2345-12',
                stage=STAGE_PP,
                object_type='residential',
                deploy_scope='full',
            )
        self.assertIn('full', str(caught.exception))
        self.assertIn(STAGE_PP, str(caught.exception))
        self.assertFalse(
            Project.objects.filter(code='T-PP-FULL').exists(),
            'отказ области не должен создавать проект',
        )

        rd_project = create_project_from_template(
            company=self.company,
            code='T-PP-RD',
            name='ПП + rd',
            customer_id=None,
            gip=None,
            created_by=self.user,
            template_key=None,
            base_code='2345-12',
            stage=STAGE_PP,
            object_type='residential',
            deploy_scope='rd',
        )
        self.assertEqual(rd_project.stage, STAGE_PP)
        self.assertEqual(
            set(
                rd_project.sections.exclude(code='COMMON')
                .values_list('code', flat=True)
            ),
            {item['mark'] for item in PRESETS[(STAGE_RD, 'residential')]},
            'у ПП доступна РД-часть как отдельная область',
        )

    def test_unknown_stage_rejected_on_create_from_template(self):
        """Стадия вне перечня на пути создания — ``ValueError`` (M2).

        ``create_project_from_template`` нормализовал стадию, но не проверял
        перечень; теперь проверка одна — ``stages.ensure_known_stage`` внутри
        ``create_project``, поэтому проект не создаётся.
        """
        for stage in ('EP', 'ЭП', 'p', 'XX'):
            with self.subTest(stage=stage):
                with self.assertRaises(ValueError) as caught:
                    create_project_from_template(
                        company=self.company,
                        code=f'T-BAD-STAGE-{stage}',
                        name='Плохая стадия',
                        customer_id=None,
                        gip=None,
                        created_by=self.user,
                        template_key=None,
                        base_code='2345-12',
                        stage=stage,
                        object_type='residential',
                        deploy_scope='rd',
                    )
                self.assertIn(stage, str(caught.exception))
                self.assertFalse(
                    Project.objects.filter(code=f'T-BAD-STAGE-{stage}').exists()
                )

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
        """Пресет — подмножество справочника **своей** стадии (§3.3.1).

        Проверяются все три стадии перечня ред. 2.3: ПП и ПД опираются на
        ``PD_SECTION_CODES`` (у ПП собственных разделов нет — облегчённый
        объём ПП № 87, §1.3.1), РД — на ``RD_SECTION_CODES``.
        """
        reference_by_stage = {
            STAGE_PP: PD_SECTION_CODES,
            STAGE_PD: PD_SECTION_CODES,
            STAGE_RD: RD_SECTION_CODES,
        }
        self.assertEqual(set(reference_by_stage), {STAGE_PP, STAGE_PD, STAGE_RD})
        for (stage, object_type), preset in PRESETS.items():
            with self.subTest(stage=stage, object_type=object_type):
                reference = reference_by_stage[stage]
                foreign = [
                    item['mark'] for item in preset
                    if item['mark'] not in reference
                ]
                self.assertEqual(foreign, [], msg=f'{stage}:{object_type}')

    def test_preset_snapshot_stays_within_its_own_stage(self):
        """§3.3.1 для К0-b: строки снимка пресета ≠ новые коды справочника.

        С Д7 в ``sections[]`` К0-b появились подразделы ИОС. Это не расширение
        справочника и не «свой» код пресета: у подраздела ``parent_code`` —
        код раздела из справочника стадии, а сам код выводится из справочника
        подразделов этого раздела (``subsection['number']``), то есть повторить
        схему развёртывания. Поэтому проверка идёт в два уровня и обходит все
        12 пар, включая четыре пары ПП (собственного справочника у ПП нет).
        """
        reference_by_stage = {
            STAGE_PP: PD_SECTION_CODES,
            STAGE_PD: PD_SECTION_CODES,
            STAGE_RD: RD_SECTION_CODES,
        }
        dictionary_by_stage = {
            STAGE_PP: {item['mark']: item for item in PD_SECTIONS},
            STAGE_PD: {item['mark']: item for item in PD_SECTIONS},
            STAGE_RD: {item['mark']: item for item in RD_SECTIONS},
        }
        sub_rows_total = 0
        for (stage, object_type) in PRESETS:
            with self.subTest(stage=stage, object_type=object_type):
                snapshot = build_preset_snapshot(stage, object_type)
                reference = reference_by_stage[stage]
                dictionary = dictionary_by_stage[stage]
                codes = [row['code'] for row in snapshot['sections']]
                self.assertEqual(
                    len(codes), len(set(codes)),
                    msg=f'{stage}:{object_type} — повтор кода в снимке',
                )
                for row in snapshot['sections']:
                    if row['parent_code'] is None:
                        self.assertIn(
                            row['code'], reference,
                            msg=f'{stage}:{object_type} — код вне справочника',
                        )
                        continue
                    sub_rows_total += 1
                    self.assertIn(
                        row['parent_code'], reference,
                        msg=f'{stage}:{object_type} — родитель вне справочника',
                    )
                    parent = dictionary[row['parent_code']]
                    allowed = [
                        f"{row['parent_code']}"
                        f"{subsection['number'].split('.')[-1]}"
                        for subsection in parent.get('subsections', ())
                    ]
                    self.assertIn(
                        row['code'], allowed,
                        msg=(
                            f'{stage}:{object_type} — подраздел '
                            f'{row["code"]!r} не из справочника подразделов'
                        ),
                    )
                    # Код подраздела не содержит точки: точка живёт только в
                    # шифре тома ({base}-ИОС{N}.K, Folder.code), а не в коде
                    # раздела (§1.2 — допустимые символы без точки).
                    self.assertNotIn('.', row['code'])
        # Подразделы реально попали в снимки (иначе проверка выше — no-op):
        # 7 пар с ИОС (3 нелинейных ПД + 4 ПП) × 6 подразделов.
        self.assertEqual(sub_rows_total, 7 * 6)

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
        ПП берёт наименования из того же справочника ПД (§1.3.1).
        """
        pd_names = {item['mark']: item['name'] for item in PD_SECTIONS}
        names_by_stage = {
            STAGE_PP: pd_names,
            STAGE_PD: pd_names,
            STAGE_RD: {item['mark']: item['name'] for item in RD_SECTIONS},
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


class LegacyStageAliasTests(TestCase):
    """Legacy-код ПД ``P``: хранится ``PD``, читается как ``PD`` (§1.3, п. 4).

    До переименования пакетом С15 код ПД в модели был ``P``. Переименование
    значений — data-миграция 0057, но чтение обязано работать и до неё:
    ``P`` — единственный допустимый алиас ПД, наружу отдаётся только ``PD``.
    """

    def setUp(self):
        self.user = User.objects.create_superuser(
            username='legacy_stage_admin',
            password='pass',
        )
        self.company = Company.objects.create(name='LegacyStage Co')

    def _legacy_project(self, code='LEGACY-P'):
        """Проект с ``stage='P'`` в базе — как до миграции 0057.

        Пишем через queryset, а не через сервис: сервис нормализует стадию на
        записи (``P`` в базу больше не попадает), а проверяется именно чтение
        уже существующего legacy-значения.
        """
        project = Project.objects.create(
            company=self.company,
            code=code,
            name='Старый проект ПД',
            status='active',
            stage=STAGE_PD,
            object_type='residential',
            created_by=self.user,
        )
        Project.objects.filter(pk=project.pk).update(stage='P')
        project.refresh_from_db()
        self.assertEqual(project.stage, 'P')
        return project

    def test_legacy_value_normalized_to_pd(self):
        """``normalize_stage``: ``P`` → ``PD``, канонические коды не меняются."""
        self.assertEqual(normalize_stage('P'), STAGE_PD)
        self.assertEqual(normalize_stage(STAGE_PP), STAGE_PP)
        self.assertEqual(normalize_stage(STAGE_PD), STAGE_PD)
        self.assertEqual(normalize_stage(STAGE_RD), STAGE_RD)
        self.assertEqual(normalize_stage(None), '')
        self.assertEqual(normalize_stage(''), '')

    def test_legacy_alias_normalized_on_create_from_template(self):
        """``create_project_from_template(stage='P')`` пишет в базу ``PD``.

        M2 аудита С15: нормализация была, проверки перечня не было; теперь
        оба шага делает ``stages.ensure_known_stage`` в ``create_project``.
        """
        project = create_project_from_template(
            company=self.company,
            code='LEGACY-WRITE',
            name='Запись legacy-кода',
            customer_id=None,
            gip=None,
            created_by=self.user,
            template_key=None,
            base_code='2345-12',
            stage='P',
            object_type='residential',
            deploy_scope='pd',
        )
        project.refresh_from_db()
        self.assertEqual(project.stage, STAGE_PD)
        self.assertNotEqual(project.stage, 'P')

    def test_legacy_stage_uses_pd_template(self):
        """``TEMPLATE_BY_STAGE`` отвечает ПД-шаблоном и для legacy ``P``."""
        self.assertEqual(TEMPLATE_BY_STAGE[normalize_stage('P')], 'PD_87')
        self.assertEqual(TEMPLATE_BY_STAGE[STAGE_PP], 'PD_87')
        self.assertEqual(TEMPLATE_BY_STAGE[STAGE_PD], 'PD_87')
        self.assertEqual(TEMPLATE_BY_STAGE[STAGE_RD], 'RD_GOST')

    def test_legacy_stage_expands_pd_preset(self):
        """Проект с ``stage='P'`` разворачивается ПД-набором (13 кодов, Д6)."""
        from storage.domain.services.section_selection import scope_section_codes

        project = self._legacy_project()
        pd_codes = [item['mark'] for item in PRESETS[(STAGE_PD, 'residential')]]
        legacy_codes = list(
            scope_section_codes(project.object_type, 'pd', project.stage)
        )
        self.assertEqual(legacy_codes, pd_codes)
        self.assertEqual(len(legacy_codes), 13)

        created = deploy_preset_to_project(self.user, project, 'pd')
        self.assertTrue(created, 'ПД-набор не развернулся в legacy-проект')
        codes = set(
            project.sections.exclude(code='COMMON').values_list('code', flat=True)
        )
        self.assertEqual(codes, set(pd_codes))

    def test_legacy_stage_snapshot_reports_pd(self):
        """К0-a для legacy-строки отдаёт ``PD`` — не ``P`` и не ошибку."""
        project = self._legacy_project('LEGACY-K0')
        snapshot = build_sections_snapshot(project)
        self.assertEqual(snapshot['project_stage'], STAGE_PD)
        self.assertEqual(snapshot['preset_key'], 'PD:residential')
        self.assertNotIn('P:', snapshot['preset_key'])

