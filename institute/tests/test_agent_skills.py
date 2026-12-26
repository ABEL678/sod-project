"""Матрица навыков института v2, резолвер, реестр и адаптер (волна 1).

Чистые тесты матрицы/резолвера/генератора — ``SimpleTestCase``; совместимость
с ``institute_seed`` (dry-run, откат) и чтение активных выдач — ``TestCase``.
Все коды в БД-тестах — тестовые фикстуры; прод-реестр не затрагивается.
"""

from __future__ import annotations

from types import SimpleNamespace

from django.test import SimpleTestCase

from institute.domain import agent_skills as matrix
from institute.domain.services import agent_skills as adapter


#: Ожидаемая матрица v2: дисциплина → стадии (37 дисциплин, 53 пары).
EXPECTED_STAGES = {
    'ПЗ': ('PP', 'PD'), 'ПЗУ': ('PP', 'PD'),
    'АР': ('PP', 'PD', 'RD'), 'КР': ('PP', 'PD', 'RD'),
    'КЖ': ('RD',), 'КМ': ('RD',),
    'ЭС': ('PP', 'PD'), 'ВС': ('PP', 'PD'), 'ВО': ('PP', 'PD'),
    'ОВ': ('PP', 'PD', 'RD'), 'СС': ('PP', 'PD', 'RD'),
    'ГС': ('PP', 'PD'), 'ГСН': ('RD',), 'ГСВ': ('RD',),
    'ТХ': ('PP', 'PD', 'RD'),
    'ПОС': ('PD',), 'ООС': ('PD',), 'ПБ': ('PD',), 'ТБЭ': ('PD',),
    'ОДИ': ('PD',), 'СМ': ('PD',), 'ИД': ('PD',),
    'ЭОМ': ('RD',), 'ЭВ': ('RD',), 'ЭК': ('RD',), 'ЭН': ('RD',),
    'ВК': ('RD',), 'НВ': ('RD',), 'НК': ('RD',), 'ТС': ('RD',),
    'СПА': ('RD',), 'АК': ('RD',),
    'ПО': ('PD',), 'ТКР': ('PD',), 'ЗС': ('PD',),
    'АД': ('RD',), 'ПЖ': ('RD',),
}

EXPECTED_LEADS = {
    'ПЗ': ('assistant-gip',), 'ПЗУ': ('genplan-engineer',),
    'АР': ('architect',), 'КР': ('structural-engineer',),
    'КЖ': ('structural-engineer',), 'КМ': ('structural-engineer',),
    'ЭС': ('eom-engineer',), 'ВС': ('vk-engineer',),
    'ВО': ('vk-engineer',), 'ОВ': ('ov-engineer',),
    'СС': ('ss-engineer',), 'ГС': ('gs-engineer',),
    'ГСН': ('gs-engineer',), 'ГСВ': ('gs-engineer',),
    'ТХ': ('technologist',), 'ПОС': ('pos-engineer',),
    'ООС': ('oos-engineer',), 'ПБ': ('pb-engineer',),
    'ТБЭ': ('tbe-engineer',), 'ОДИ': ('odi-engineer',),
    'СМ': ('cost-engineer',), 'ИД': ('assistant-gip',),
    'ЭОМ': ('eom-engineer',), 'ЭВ': ('eom-engineer',),
    'ЭК': ('eom-engineer',), 'ЭН': ('eom-engineer',),
    'ВК': ('vk-engineer',), 'НВ': ('vk-engineer',),
    'НК': ('vk-engineer',), 'ТС': ('ov-engineer',),
    'СПА': ('spa-engineer',), 'АК': ('automation-engineer',),
    'ПО': ('genplan-engineer',),
    'ТКР': ('technologist', 'structural-engineer'),
    'ЗС': ('architect', 'structural-engineer'),
    'АД': ('road-engineer',), 'ПЖ': ('rail-engineer',),
}

#: Разделы DEMO-2026 (прод, РД): АР, КР, ОВ, ВК (+ служебный COMMON).
DEMO_RD_SECTIONS = ('АР', 'КР', 'ОВ', 'ВК', 'COMMON')
#: Проект ПП с ТХ: разделы ПП-пресета + подразделы ИОС + ТХ.
PP_WITH_TX_SECTIONS = (
    'ПЗ', 'ПЗУ', 'АР', 'КР',
    'ИОС1', 'ИОС2', 'ИОС3', 'ИОС4', 'ИОС5', 'ИОС6', 'ТХ',
)


class _FakeSections:
    """Мини-менеджер разделов проекта для адаптера (без БД)."""

    def __init__(self, rows):
        self.rows = list(rows)

    def filter(self, **kwargs):
        return _FakeSections([
            row for row in self.rows
            if all(getattr(row, key, None) == value for key, value in kwargs.items())
        ])

    def __iter__(self):
        return iter(self.rows)


class MatrixTests(SimpleTestCase):
    def test_matrix_is_internally_consistent(self):
        self.assertEqual(matrix.validate_matrix(), [])

    def test_positions_v2_count_and_single_agent_per_position(self):
        self.assertEqual(len(matrix.POSITIONS), 28)
        self.assertEqual(len(matrix.POSITION_CODES), 28)
        self.assertEqual(len(set(matrix.POSITION_CODES)), 28)
        self.assertEqual(
            len(matrix.POSITIONS),
            sum(1 for p in matrix.POSITIONS if p.origin == matrix.POSITION_KEPT)
            + sum(1 for p in matrix.POSITIONS if p.origin == matrix.POSITION_RENAMED)
            + sum(1 for p in matrix.POSITIONS if p.origin == matrix.POSITION_MERGED)
            + sum(1 for p in matrix.POSITIONS if p.origin == matrix.POSITION_NEW),
        )

    def test_kept_positions_are_preserved(self):
        titles = {p.title for p in matrix.POSITIONS if p.origin == matrix.POSITION_KEPT}
        self.assertEqual(titles, {
            'Ассистент ГИП', 'Диспетчер бригады', 'Архитектор', 'Инженер ВК',
            'Инженер генплана', 'Контроль лимитов и квот', 'Нормоконтроль',
            'Инженер ОВ', 'Инженер СС', 'Экспертиза чужих проектов',
            'Инженер ЭОМ', 'Независимый верификатор',
        })

    def test_merges_and_rename(self):
        by_code = matrix.POSITION_BY_CODE
        self.assertEqual(by_code['drafter'].title, 'Чертёжник')
        self.assertEqual(by_code['drafter'].replaces, ('Чертёжник АР',))
        self.assertEqual(by_code['calculator'].title, 'Расчётчик')
        self.assertEqual(
            by_code['calculator'].replaces, ('Расчётчик КР', 'Расчётчик ОВ'),
        )
        self.assertEqual(by_code['reviewer'].title, 'Проверяющий')
        self.assertEqual(
            by_code['reviewer'].replaces,
            ('Проверяющий решений', 'Проверяющий расчётов'),
        )
        self.assertEqual(
            by_code['structural-engineer'].title, 'Конструктор КР/КЖ/КМ',
        )
        self.assertEqual(
            by_code['structural-engineer'].replaces, ('Конструктор ЖБК',),
        )

    def test_new_positions(self):
        new_titles = {
            p.title for p in matrix.POSITIONS if p.origin == matrix.POSITION_NEW
        }
        self.assertEqual(new_titles, {
            'Технолог', 'Инженер автоматизации и диспетчеризации',
            'Инженер СПА', 'Инженер ПОС', 'Инженер ООС', 'Инженер ПБ',
            'Инженер ТБЭ', 'Инженер ОДИ', 'Инженер-сметчик', 'Инженер ГС',
            'Инженер автомобильных дорог', 'Инженер железнодорожных путей',
        })
        self.assertEqual(len(new_titles), 12)

    def test_forbidden_positions_absent(self):
        titles = {p.title for p in matrix.POSITIONS}
        for forbidden in ('Инженер линейных объектов', 'Инженер ИД'):
            self.assertNotIn(forbidden, titles)
            self.assertIn(forbidden, matrix.FORBIDDEN_POSITION_TITLES)

    def test_single_agent_holds_many_skills(self):
        # Один агент должности держит много навыков (дисциплины × стадии × функции).
        self.assertGreater(len(matrix.resolve_skills(
            'normcontrol', 'RD', ['АР', 'КР', 'ОВ', 'ВК'],
        )), 1)
        self.assertEqual(len(matrix.resolve_skills(
            'normcontrol', 'RD', ['АР', 'КР', 'ОВ', 'ВК'],
        )), 4)

    def test_disciplines_and_stages_match_matrix_v2(self):
        actual = {d.code: tuple(d.stages) for d in matrix.DISCIPLINES}
        self.assertEqual(actual, EXPECTED_STAGES)
        self.assertEqual(len(matrix.DISCIPLINES), 37)
        self.assertEqual(
            sum(len(d.stages) for d in matrix.DISCIPLINES), 53,
        )

    def test_leads_match_matrix_v2(self):
        actual = {d.code: tuple(d.leads) for d in matrix.DISCIPLINES}
        self.assertEqual(actual, EXPECTED_LEADS)

    def test_applicability_matrix(self):
        by_code = matrix.DISCIPLINE_BY_CODE

        def app(code, stage):
            d = by_code[code]
            return tuple(
                matrix.APPLICABILITY_MARKS[d.applicability(fn)]
                for fn in ('drawing', 'calculation', 'review')
            )

        # ПЗ — (—, п/п, ✔) на ПП и ПД.
        self.assertEqual(app('ПЗ', 'PP'), ('—', 'п/п', '✔'))
        self.assertEqual(app('ПЗ', 'PD'), ('—', 'п/п', '✔'))
        # ООС и ТБЭ — (п/п, п/п, ✔).
        self.assertEqual(app('ООС', 'PD'), ('п/п', 'п/п', '✔'))
        self.assertEqual(app('ТБЭ', 'PD'), ('п/п', 'п/п', '✔'))
        # ОДИ и ИД — (—, —, ✔).
        self.assertEqual(app('ОДИ', 'PD'), ('—', '—', '✔'))
        self.assertEqual(app('ИД', 'PD'), ('—', '—', '✔'))
        # СМ — (—, ✔, ✔).
        self.assertEqual(app('СМ', 'PD'), ('—', '✔', '✔'))
        # ПО — (✔, п/п, ✔).
        self.assertEqual(app('ПО', 'PD'), ('✔', 'п/п', '✔'))
        # Остальные — ✔✔✔.
        for code in ('АР', 'КР', 'КЖ', 'КМ', 'ЭС', 'ВС', 'ВО', 'ОВ', 'СС',
                     'ГС', 'ГСН', 'ГСВ', 'ТХ', 'ПОС', 'ПБ', 'ЭОМ', 'ЭВ',
                     'ЭК', 'ЭН', 'ВК', 'НВ', 'НК', 'ТС', 'СПА', 'АК',
                     'ТКР', 'ЗС', 'АД', 'ПЖ'):
            for stage in by_code[code].stages:
                self.assertEqual(app(code, stage), ('✔', '✔', '✔'), code)
        self.assertEqual(app('ПЗУ', 'PP'), ('✔', '✔', '✔'))

    def test_skill_codes_and_counts(self):
        codes = list(matrix.SKILL_CODES)
        self.assertEqual(len(codes), 258)
        self.assertEqual(len(set(codes)), 258)
        for code, spec in matrix.SKILL_BY_CODE.items():
            self.assertRegex(
                code,
                r'^[А-ЯЁA-Z0-9]+-(PP|PD|RD)-'
                r'(development|calculation|drawing|normcontrol|review)$',
            )
            self.assertEqual(
                code, matrix.skill_code(spec.discipline, spec.stage, spec.function),
            )
            self.assertLessEqual(len(code), 64)
        by_stage = {}
        by_function = {}
        for spec in matrix.SKILLS:
            by_stage[spec.stage] = by_stage.get(spec.stage, 0) + 1
            by_function[spec.function] = by_function.get(spec.function, 0) + 1
        self.assertEqual(by_stage, {'PP': 54, 'PD': 99, 'RD': 105})
        self.assertEqual(by_function, {
            'development': 53, 'calculation': 51, 'drawing': 48,
            'normcontrol': 53, 'review': 53,
        })

    def test_development_skills_assigned_to_leads(self):
        self.assertEqual(
            matrix.SKILL_BY_CODE['АР-RD-development'].positions, ('architect',),
        )
        self.assertEqual(
            matrix.SKILL_BY_CODE['ТКР-PD-development'].positions,
            ('technologist', 'structural-engineer'),
        )
        self.assertEqual(
            matrix.SKILL_BY_CODE['ЗС-PD-development'].positions,
            ('architect', 'structural-engineer'),
        )
        self.assertEqual(
            matrix.SKILL_BY_CODE['АД-RD-development'].positions,
            ('road-engineer',),
        )
        self.assertEqual(
            matrix.SKILL_BY_CODE['ПЖ-RD-development'].positions,
            ('rail-engineer',),
        )
        self.assertEqual(
            matrix.SKILL_BY_CODE['ПЗ-PP-development'].positions,
            ('assistant-gip',),
        )
        self.assertEqual(
            matrix.SKILL_BY_CODE['ИД-PD-development'].positions,
            ('assistant-gip',),
        )

    def test_function_role_skills(self):
        self.assertEqual(
            matrix.SKILL_BY_CODE['АР-RD-drawing'].positions, ('drafter',),
        )
        self.assertEqual(
            matrix.SKILL_BY_CODE['АР-RD-calculation'].positions, ('calculator',),
        )
        self.assertEqual(
            matrix.SKILL_BY_CODE['АР-RD-review'].positions, ('reviewer',),
        )
        self.assertEqual(
            matrix.SKILL_BY_CODE['АР-RD-normcontrol'].positions, ('normcontrol',),
        )

    def test_normcontrol_exists_for_every_discipline_stage(self):
        for discipline in matrix.DISCIPLINES:
            for stage in discipline.stages:
                code = matrix.skill_code(discipline.code, stage, 'normcontrol')
                self.assertIn(code, matrix.SKILL_BY_CODE, code)
                self.assertEqual(
                    matrix.SKILL_BY_CODE[code].positions, ('normcontrol',),
                )

    def test_non_applicable_functions_have_no_skill(self):
        for code in ('ПЗ-PD-drawing', 'ПЗ-PP-drawing', 'ОДИ-PD-calculation',
                     'ОДИ-PD-drawing', 'СМ-PD-drawing', 'ИД-PD-calculation',
                     'ИД-PD-drawing'):
            self.assertNotIn(code, matrix.SKILL_BY_CODE, code)
        # П/п — навык есть.
        for code in ('ПЗ-PD-calculation', 'ООС-PD-drawing', 'ТБЭ-PD-calculation',
                     'ПО-PD-calculation'):
            self.assertIn(code, matrix.SKILL_BY_CODE, code)
            self.assertEqual(
                matrix.SKILL_BY_CODE[code].applicability,
                matrix.APPLICABILITY_PARTIAL,
            )
        # СМ — (—, ✔, ✔): расчёт есть полностью, чертежа нет.
        self.assertEqual(
            matrix.SKILL_BY_CODE['СМ-PD-calculation'].applicability,
            matrix.APPLICABILITY_YES,
        )

    def test_pp_tx_exists_in_matrix(self):
        for function in ('development', 'calculation', 'drawing',
                         'normcontrol', 'review'):
            code = matrix.skill_code('ТХ', 'PP', function)
            self.assertIn(code, matrix.SKILL_BY_CODE, code)
        self.assertEqual(
            matrix.SKILL_BY_CODE['ТХ-PP-development'].positions,
            ('technologist',),
        )


class SectionMappingTests(SimpleTestCase):
    def test_ioc_subsection_codes(self):
        expected = {
            'ИОС1': ('ЭС',), 'ИОС2': ('ВС',), 'ИОС3': ('ВО',),
            'ИОС4': ('ОВ',), 'ИОС5': ('СС',), 'ИОС6': ('ГС',),
            '5.1': ('ЭС',), '5.2': ('ВС',), '5.3': ('ВО',),
            '5.4': ('ОВ',), '5.5': ('СС',), '5.6': ('ГС',),
        }
        for code, disciplines in expected.items():
            self.assertEqual(
                matrix.resolve_section_disciplines(code), disciplines, code,
            )

    def test_aliases(self):
        self.assertEqual(matrix.resolve_section_disciplines('НВК'), ('НВ', 'НК'))
        self.assertEqual(matrix.resolve_section_disciplines('АС'), ('АР',))
        self.assertEqual(matrix.resolve_section_disciplines('ЭО'), ('ЭОМ',))
        self.assertEqual(matrix.resolve_section_disciplines('ЭМ'), ('ЭОМ',))
        self.assertEqual(matrix.resolve_section_disciplines('COMMON'), ())
        self.assertEqual(matrix.resolve_section_disciplines(''), ())

    def test_canonical_mark_has_priority(self):
        self.assertEqual(
            matrix.resolve_section_disciplines('X-01', 'ВК'), ('ВК',),
        )
        self.assertEqual(
            matrix.resolve_section_disciplines('X-01', 'НВК'), ('НВ', 'НК'),
        )
        # Неизвестная марка откатывает к коду раздела; неизвестны оба — пусто.
        self.assertEqual(
            matrix.resolve_section_disciplines('X-01', 'неизвестно'), (),
        )
        self.assertEqual(
            matrix.resolve_section_disciplines('АР', 'неизвестно'), ('АР',),
        )

    def test_demo_rd_disciplines(self):
        self.assertEqual(
            matrix.resolve_project_disciplines(DEMO_RD_SECTIONS),
            ('АР', 'КР', 'ОВ', 'ВК'),
        )

    def test_ioc_parent_without_children_expands(self):
        self.assertEqual(
            matrix.resolve_project_disciplines(['ИОС']),
            ('ЭС', 'ВС', 'ВО', 'ОВ', 'СС', 'ГС'),
        )

    def test_ioc_parent_with_children_uses_children(self):
        refs = ['ИОС', 'ИОС1', 'ИОС4']
        self.assertEqual(
            matrix.resolve_project_disciplines(refs), ('ЭС', 'ОВ'),
        )

    def test_archived_sections_ignored(self):
        refs = [
            matrix.SectionRef(code='АР', state='active'),
            matrix.SectionRef(code='КР', state='archived'),
            {'code': 'ОВ', 'state': 'archived'},
            SimpleNamespace(code='ВК', canonical_mark='ВК', parent_code=None,
                            state='active'),
        ]
        self.assertEqual(
            matrix.resolve_project_disciplines(refs), ('АР', 'ВК'),
        )

    def test_ref_forms(self):
        refs = [
            matrix.SectionRef(code='АР'),
            {'code': 'X', 'canonical_mark': 'КР'},
            SimpleNamespace(code='ОВ', canonical_mark=None, parent_code=None),
        ]
        self.assertEqual(
            matrix.resolve_project_disciplines(refs), ('АР', 'КР', 'ОВ'),
        )


class ResolverTests(SimpleTestCase):
    def _codes(self, position, stage, sections, **kwargs):
        return tuple(
            m.code for m in matrix.resolve_skills(
                position, stage, sections, **kwargs,
            )
        )

    def test_demo_2026_rd_available_skill_codes(self):
        codes = matrix.available_skill_codes('RD', DEMO_RD_SECTIONS)
        self.assertEqual(len(codes), 20)
        for discipline in ('АР', 'КР', 'ОВ', 'ВК'):
            for function in matrix.FUNCTIONS:
                self.assertIn(
                    matrix.skill_code(discipline, 'RD', function), codes,
                )
        self.assertNotIn('ТХ-RD-development', codes)
        self.assertNotIn('КЖ-RD-development', codes)
        self.assertNotIn('АР-PD-development', codes)

    def test_demo_2026_rd_by_position(self):
        self.assertEqual(
            self._codes('architect', 'RD', DEMO_RD_SECTIONS),
            ('АР-RD-development',),
        )
        self.assertEqual(
            self._codes('structural-engineer', 'RD', DEMO_RD_SECTIONS),
            ('КР-RD-development',),
        )
        self.assertEqual(
            self._codes('ov-engineer', 'RD', DEMO_RD_SECTIONS),
            ('ОВ-RD-development',),
        )
        self.assertEqual(
            self._codes('vk-engineer', 'RD', DEMO_RD_SECTIONS),
            ('ВК-RD-development',),
        )
        self.assertEqual(
            self._codes('drafter', 'RD', DEMO_RD_SECTIONS),
            ('АР-RD-drawing', 'КР-RD-drawing', 'ОВ-RD-drawing', 'ВК-RD-drawing'),
        )
        self.assertEqual(
            self._codes('calculator', 'RD', DEMO_RD_SECTIONS),
            ('АР-RD-calculation', 'КР-RD-calculation',
             'ОВ-RD-calculation', 'ВК-RD-calculation'),
        )
        self.assertEqual(
            self._codes('reviewer', 'RD', DEMO_RD_SECTIONS),
            ('АР-RD-review', 'КР-RD-review', 'ОВ-RD-review', 'ВК-RD-review'),
        )
        self.assertEqual(
            self._codes('normcontrol', 'RD', DEMO_RD_SECTIONS),
            ('АР-RD-normcontrol', 'КР-RD-normcontrol',
             'ОВ-RD-normcontrol', 'ВК-RD-normcontrol'),
        )

    def test_demo_2026_rd_other_positions_get_nothing(self):
        for position in ('technologist', 'eom-engineer', 'ss-engineer',
                         'gs-engineer', 'assistant-gip', 'road-engineer',
                         'brigade-dispatcher', 'unknown-position'):
            self.assertEqual(
                self._codes(position, 'RD', DEMO_RD_SECTIONS), (), position,
            )

    def test_demo_2026_sections_at_wrong_stage(self):
        # АР/КР есть и на ПП/ПД, но разделы проекта DEMO — РД-состав;
        # стадия проекта РД даёт только РД-навыки.
        self.assertEqual(
            self._codes('architect', 'RD', ['АР']), ('АР-RD-development',),
        )
        self.assertEqual(
            self._codes('architect', 'PP', ['АР']), ('АР-PP-development',),
        )
        self.assertEqual(
            self._codes('architect', 'PD', ['АР']), ('АР-PD-development',),
        )
        # ВК существует только в РД.
        self.assertEqual(self._codes('vk-engineer', 'PD', ['ВК']), ())
        self.assertEqual(self._codes('vk-engineer', 'PP', ['ВК']), ())

    def test_pp_with_tx(self):
        disciplines = matrix.resolve_project_disciplines(PP_WITH_TX_SECTIONS)
        self.assertEqual(disciplines, (
            'ПЗ', 'ПЗУ', 'АР', 'КР', 'ЭС', 'ВС', 'ВО', 'ОВ', 'СС', 'ГС', 'ТХ',
        ))
        self.assertEqual(
            self._codes('technologist', 'PP', PP_WITH_TX_SECTIONS),
            ('ТХ-PP-development',),
        )
        self.assertEqual(
            self._codes('assistant-gip', 'PP', PP_WITH_TX_SECTIONS),
            ('ПЗ-PP-development',),
        )
        self.assertEqual(
            self._codes('genplan-engineer', 'PP', PP_WITH_TX_SECTIONS),
            ('ПЗУ-PP-development',),
        )
        self.assertEqual(
            self._codes('eom-engineer', 'PP', PP_WITH_TX_SECTIONS),
            ('ЭС-PP-development',),
        )
        self.assertEqual(
            self._codes('vk-engineer', 'PP', PP_WITH_TX_SECTIONS),
            ('ВС-PP-development', 'ВО-PP-development'),
        )
        self.assertEqual(
            self._codes('ov-engineer', 'PP', PP_WITH_TX_SECTIONS),
            ('ОВ-PP-development',),
        )
        self.assertEqual(
            self._codes('ss-engineer', 'PP', PP_WITH_TX_SECTIONS),
            ('СС-PP-development',),
        )
        self.assertEqual(
            self._codes('gs-engineer', 'PP', PP_WITH_TX_SECTIONS),
            ('ГС-PP-development',),
        )
        self.assertEqual(
            self._codes('gs-engineer', 'PD', PP_WITH_TX_SECTIONS),
            ('ГС-PD-development',),
        )
        self.assertEqual(
            self._codes('gs-engineer', 'RD', ['ГСН', 'ГСВ']),
            ('ГСН-RD-development', 'ГСВ-RD-development'),
        )

    def test_pp_with_tx_function_skills(self):
        expected_drafter = (
            'ПЗУ-PP-drawing', 'АР-PP-drawing', 'КР-PP-drawing',
            'ЭС-PP-drawing', 'ВС-PP-drawing', 'ВО-PP-drawing',
            'ОВ-PP-drawing', 'СС-PP-drawing', 'ГС-PP-drawing',
            'ТХ-PP-drawing',
        )
        self.assertEqual(
            self._codes('drafter', 'PP', PP_WITH_TX_SECTIONS), expected_drafter,
        )
        self.assertEqual(
            len(self._codes('calculator', 'PP', PP_WITH_TX_SECTIONS)), 11,
        )
        self.assertEqual(
            len(self._codes('reviewer', 'PP', PP_WITH_TX_SECTIONS)), 11,
        )
        self.assertEqual(
            len(self._codes('normcontrol', 'PP', PP_WITH_TX_SECTIONS)), 11,
        )

    def test_pp_without_tx_has_no_tx_skills(self):
        sections = [s for s in PP_WITH_TX_SECTIONS if s != 'ТХ']
        self.assertEqual(self._codes('technologist', 'PP', sections), ())
        self.assertNotIn(
            'ТХ-PP-development', matrix.available_skill_codes('PP', sections),
        )

    def test_linear_pd(self):
        sections = ['ПО', 'ТКР', 'ЗС']
        self.assertEqual(
            matrix.resolve_project_disciplines(sections), ('ПО', 'ТКР', 'ЗС'),
        )
        self.assertEqual(
            len(matrix.available_skill_codes('PD', sections)), 15,
        )
        self.assertEqual(
            self._codes('genplan-engineer', 'PD', sections),
            ('ПО-PD-development',),
        )
        self.assertEqual(
            self._codes('technologist', 'PD', sections),
            ('ТКР-PD-development',),
        )
        self.assertEqual(
            self._codes('structural-engineer', 'PD', sections),
            ('ТКР-PD-development', 'ЗС-PD-development'),
        )
        self.assertEqual(
            self._codes('architect', 'PD', sections),
            ('ЗС-PD-development',),
        )
        self.assertEqual(
            self._codes('drafter', 'PD', sections),
            ('ПО-PD-drawing', 'ТКР-PD-drawing', 'ЗС-PD-drawing'),
        )
        self.assertEqual(
            self._codes('calculator', 'PD', sections),
            ('ПО-PD-calculation', 'ТКР-PD-calculation', 'ЗС-PD-calculation'),
        )
        # На РД линейные разделы ПД не дают навыков.
        self.assertEqual(
            matrix.available_skill_codes('RD', sections), (),
        )

    def test_linear_rd_handbook_marks(self):
        sections = ['АД', 'ПЖ', 'ЭВ', 'ЭК', 'НВ', 'НК', 'ГСН', 'ГСВ', 'ТС', 'ЭН']
        self.assertEqual(
            self._codes('road-engineer', 'RD', sections),
            ('АД-RD-development',),
        )
        self.assertEqual(
            self._codes('rail-engineer', 'RD', sections),
            ('ПЖ-RD-development',),
        )
        self.assertEqual(
            self._codes('eom-engineer', 'RD', sections),
            ('ЭВ-RD-development', 'ЭК-RD-development', 'ЭН-RD-development'),
        )
        self.assertEqual(
            self._codes('vk-engineer', 'RD', sections),
            ('НВ-RD-development', 'НК-RD-development'),
        )
        self.assertEqual(
            self._codes('gs-engineer', 'RD', sections),
            ('ГСН-RD-development', 'ГСВ-RD-development'),
        )
        self.assertEqual(
            self._codes('ov-engineer', 'RD', sections),
            ('ТС-RD-development',),
        )
        # Эти же марки не входят в РД-пресет: без фактических разделов — пусто.
        self.assertEqual(
            matrix.available_skill_codes('RD', ['АР', 'КР', 'ОВ', 'ВК']),
            matrix.available_skill_codes('RD', DEMO_RD_SECTIONS),
        )
        self.assertNotIn(
            'АД-RD-development',
            matrix.available_skill_codes('RD', ['АР', 'КР', 'ОВ', 'ВК']),
        )

    def test_tkr_and_zs_co_leads(self):
        self.assertEqual(
            self._codes('technologist', 'PD', ['ТКР']),
            ('ТКР-PD-development',),
        )
        self.assertEqual(
            self._codes('structural-engineer', 'PD', ['ТКР']),
            ('ТКР-PD-development',),
        )
        self.assertEqual(
            self._codes('architect', 'PD', ['ЗС']),
            ('ЗС-PD-development',),
        )
        self.assertEqual(
            self._codes('structural-engineer', 'PD', ['ЗС']),
            ('ЗС-PD-development',),
        )

    def test_single_discipline_positions_do_not_leak(self):
        # Конструктор КР ведёт КР; КЖ/КМ — только РД и только у него же.
        self.assertEqual(
            self._codes('structural-engineer', 'PD', ['КР']),
            ('КР-PD-development',),
        )
        self.assertEqual(
            self._codes('structural-engineer', 'RD', ['КР', 'КЖ', 'КМ']),
            ('КР-RD-development', 'КЖ-RD-development', 'КМ-RD-development'),
        )
        # Инженер ОВ не ведёт ТС вне РД-состава и не получает ОВ на ПП без ОВ.
        self.assertEqual(self._codes('ov-engineer', 'PD', ['ОВ']), ('ОВ-PD-development',))
        self.assertEqual(self._codes('ov-engineer', 'PD', ['ТС']), ())
        self.assertEqual(self._codes('ov-engineer', 'RD', ['ТС']), ('ТС-RD-development',))

    def test_legacy_stage_alias_and_unknown_stage(self):
        self.assertEqual(
            self._codes('architect', 'P', ['АР']), ('АР-PD-development',),
        )
        self.assertEqual(
            self._codes('architect', 'пд', ['АР']), ('АР-PD-development',),
        )
        with self.assertRaises(ValueError):
            matrix.resolve_skills('architect', 'ЭП', ['АР'])
        with self.assertRaises(ValueError):
            matrix.resolve_skills('architect', '', ['АР'])
        with self.assertRaises(ValueError):
            matrix.normalize_stage('XX')

    def test_empty_sections_give_nothing(self):
        self.assertEqual(
            matrix.resolve_skills('architect', 'RD', []), (),
        )
        self.assertEqual(
            matrix.resolve_skills('architect', 'RD', ['COMMON', 'НЕИЗВЕСТНЫЙ']), (),
        )

    def test_grant_filter(self):
        all_drafter = self._codes('drafter', 'RD', DEMO_RD_SECTIONS)
        self.assertEqual(len(all_drafter), 4)
        self.assertEqual(
            self._codes(
                'drafter', 'RD', DEMO_RD_SECTIONS,
                granted_skill_codes={'АР-RD-drawing'},
            ),
            ('АР-RD-drawing',),
        )
        self.assertEqual(
            self._codes(
                'drafter', 'RD', DEMO_RD_SECTIONS, granted_skill_codes=set(),
            ),
            (),
        )
        # Выдача на чужой/нерелевантный навык не даёт доступа.
        self.assertEqual(
            self._codes(
                'drafter', 'RD', DEMO_RD_SECTIONS,
                granted_skill_codes={'АР-RD-development', 'ТХ-RD-drawing'},
            ),
            (),
        )
        # None — без фильтра по выдачам (матричный резолвер).
        self.assertEqual(
            self._codes('drafter', 'RD', DEMO_RD_SECTIONS,
                        granted_skill_codes=None),
            all_drafter,
        )

    def test_match_flags(self):
        dev = matrix.resolve_skills('architect', 'RD', DEMO_RD_SECTIONS)[0]
        self.assertTrue(dev.leading)
        self.assertEqual(dev.discipline, 'АР')
        self.assertEqual(dev.stage, 'RD')
        self.assertEqual(dev.function, 'development')
        review = matrix.resolve_skills('reviewer', 'RD', DEMO_RD_SECTIONS)[0]
        self.assertFalse(review.leading)
        self.assertEqual(review.title, 'Проверка — АР (РД)')
        partial = [
            m.code for m in matrix.resolve_skills('calculator', 'PD', ['ПО'])
        ]
        self.assertEqual(partial, ['ПО-PD-calculation'])
        self.assertEqual(
            matrix.SKILL_BY_CODE['ПО-PD-calculation'].applicability,
            matrix.APPLICABILITY_PARTIAL,
        )


class AdapterTests(SimpleTestCase):
    @staticmethod
    def _project(stage, rows):
        return SimpleNamespace(
            stage=stage,
            sections=_FakeSections([
                SimpleNamespace(
                    pk=index + 1, code=code, canonical_mark=mark,
                    parent_code=parent, state='active',
                )
                for index, (code, mark, parent) in enumerate(rows)
            ]),
        )

    def test_project_section_refs_skip_archived(self):
        project = self._project('RD', [
            ('АР', 'АР', None),
            ('COMMON', None, None),
        ])
        refs = adapter.project_section_refs(project)
        self.assertEqual([r.code for r in refs], ['АР', 'COMMON'])
        self.assertEqual(
            adapter.project_skill_catalog(project)[0].discipline, 'АР',
        )

    def test_section_code_and_folder_filter(self):
        project = self._project('RD', [
            ('АР', 'АР', None), ('КР', 'КР', None), ('ОВ', 'ОВ', None),
        ])
        self.assertEqual(
            [m.code for m in matrix.resolve_skills(
                'architect', 'RD',
                adapter.project_section_refs(project, section_code='КР'),
            )],
            [],
        )
        section_row = next(iter(project.sections.rows))
        folder = SimpleNamespace(section_id=section_row.pk)
        refs = adapter.project_section_refs(project, folder=folder)
        self.assertEqual([r.code for r in refs], ['АР'])
        self.assertEqual(
            [m.code for m in matrix.resolve_skills(
                'architect', 'RD', refs,
            )],
            ['АР-RD-development'],
        )
        empty_folder = SimpleNamespace(section_id=None)
        self.assertEqual(
            adapter.project_section_refs(project, folder=empty_folder), (),
        )

    def test_require_grant_with_unsaved_position_is_closed(self):
        project = self._project('RD', [('АР', 'АР', None)])
        position = SimpleNamespace(code='architect', pk=None)
        self.assertEqual(
            adapter.resolve_available_skills(project, position), (),
        )
        self.assertEqual(
            [m.code for m in adapter.resolve_available_skills(
                project, position, require_grant=False,
            )],
            ['АР-RD-development'],
        )

    def test_project_catalog_unknown_stage_raises(self):
        project = self._project('', [('АР', 'АР', None)])
        with self.assertRaises(ValueError):
            adapter.project_skill_catalog(project)


