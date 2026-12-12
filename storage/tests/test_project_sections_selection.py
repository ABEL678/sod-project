"""Выбор разделов набора при старте проекта (решение владельца 14.12.2026).

Проверяем требование: при создании проекта набор разделов показывается
галочками, снятые разделы не создаются, пустой выбор и посторонний код —
отказ, повторная отправка формы не дублирует разделы.
"""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from storage.domain.models import Company, Folder, Project
from storage.domain.project_templates import PRESETS
from storage.domain.services import (
    create_project_from_template,
    scope_section_choices,
)
from storage.domain.stages import STAGE_PD, STAGE_RD

User = get_user_model()

# Ожидаемые размеры набора по области и типу объекта: ПД 13/13/13/10,
# РД 10/11/11/2, ПД+РД 21/21/21/12 (АР/КР/ТХ схлопываются по коду).
# ПД-размеры — после решения владельца по Д6 (14.12.2026): нелинейные типы получают 13
# разделов п. 3(1) ПП № 87, линейные ПО/ТКР/ЗС (п. 3(2)) — только линейный
# объект; справочник `PD_SECTION_CODES` при этом остаётся 16 кодов.
SELECTION_SIZES = {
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


def expected_codes(deploy_scope, object_type):
    """Коды набора из пресетов: ПД-пресет, затем новые коды РД-пресета."""
    stages = {
        'pd': [STAGE_PD],
        'rd': [STAGE_RD],
        'full': [STAGE_PD, STAGE_RD],
    }[deploy_scope]
    codes = []
    for stage in stages:
        for item in PRESETS[(stage, object_type)]:
            if item['mark'] not in codes:
                codes.append(item['mark'])
    return codes


class ScopeSectionChoicesTests(TestCase):
    """Набор для формы: коды и размеры совпадают с пресетами."""

    def test_choices_match_presets_for_every_scope_and_type(self):
        for (deploy_scope, object_type), size in SELECTION_SIZES.items():
            with self.subTest(scope=deploy_scope, object_type=object_type):
                choices = scope_section_choices(object_type, deploy_scope)
                codes = [item['code'] for item in choices]
                self.assertEqual(codes, expected_codes(deploy_scope, object_type))
                self.assertEqual(len(codes), size)
                self.assertEqual(len(codes), len(set(codes)), 'повтор кода')

    def test_no_object_type_means_empty_list(self):
        self.assertEqual(scope_section_choices(None, 'rd'), ())

    def test_unknown_object_type_rejected(self):
        with self.assertRaises(ValueError):
            scope_section_choices('bogus', 'rd')

    def test_unknown_scope_rejected(self):
        with self.assertRaises(ValueError):
            scope_section_choices('residential', 'bogus')


class CreateProjectWithSelectionTests(TestCase):
    """Сервис: создаются только отмеченные разделы, выбор валидируется."""

    def setUp(self):
        self.user = User.objects.create_superuser(username='sel_admin', password='pass')
        self.company = Company.objects.create(name='Выбор разделов')

    def _create(self, code, **kwargs):
        params = {
            'company': self.company,
            'code': code,
            'name': 'Проект с выбором',
            'customer_id': None,
            'gip': None,
            'created_by': self.user,
            'base_code': '2345-12',
            'object_type': 'residential',
            'deploy_scope': 'rd',
        }
        params.update(kwargs)
        return create_project_from_template(**params)

    def _section_codes(self, project):
        return set(
            project.sections.exclude(code='COMMON').values_list('code', flat=True)
        )

    def test_only_checked_sections_created(self):
        project = self._create('SEL-1', section_codes=['АР', 'ОВ'])
        self.assertEqual(self._section_codes(project), {'АР', 'ОВ'})
        self.assertFalse(
            Folder.objects.filter(
                project=project, name='Конструкции железобетонные',
            ).exists(),
            'папки снятой марки создаваться не должны',
        )
        self.assertTrue(
            Folder.objects.filter(project=project, name='Архитектурные решения').exists(),
        )

    def test_checked_sections_keep_preset_order(self):
        project = self._create(
            'SEL-2',
            section_codes=['АК', 'АР', 'ЭОМ'],
        )
        ordered = list(
            project.sections.exclude(code='COMMON')
            .order_by('order')
            .values_list('code', flat=True)
        )
        self.assertEqual(
            ordered,
            [item for item in expected_codes('rd', 'residential')
             if item in {'АК', 'АР', 'ЭОМ'}],
        )

    def test_default_call_creates_whole_set(self):
        project = self._create('SEL-3')
        self.assertEqual(
            self._section_codes(project),
            set(expected_codes('rd', 'residential')),
        )

    def test_none_selection_means_whole_set(self):
        project = self._create('SEL-4', section_codes=None)
        self.assertEqual(
            self._section_codes(project),
            set(expected_codes('rd', 'residential')),
        )

    def test_empty_selection_rejected(self):
        with self.assertRaises(ValueError) as caught:
            self._create('SEL-5', section_codes=[])
        self.assertIn('хотя бы один раздел', str(caught.exception))
        self.assertFalse(Project.objects.filter(code='SEL-5').exists())

    def test_foreign_code_rejected(self):
        with self.assertRaises(ValueError) as caught:
            self._create('SEL-6', section_codes=['АР', 'КМД'])
        self.assertIn('вне набора', str(caught.exception))
        self.assertFalse(Project.objects.filter(code='SEL-6').exists())

    def test_code_of_another_stage_rejected(self):
        with self.assertRaises(ValueError):
            self._create('SEL-7', section_codes=['ПЗ'])

    def test_selection_without_object_type_rejected(self):
        with self.assertRaises(ValueError) as caught:
            self._create('SEL-8', object_type=None, section_codes=['АР'])
        self.assertIn('тип объекта', str(caught.exception))
        self.assertFalse(Project.objects.filter(code='SEL-8').exists())

    def test_template_path_filters_sections_and_folders(self):
        """Шаблонный путь (_ensure_project_sections) тоже уважает выбор."""
        project = self._create(
            'SEL-9',
            template_key='FULL',
            object_type=None,
            deploy_scope='rd',
            section_codes=['ПЗ', 'АР'],
        )
        self.assertEqual(self._section_codes(project), {'ПЗ', 'АР'})
        self.assertTrue(
            Folder.objects.filter(
                project=project,
                name='Архитектурные решения',
                parent__name='РД (Рабочая документация)',
            ).exists(),
            'папка отмеченной марки РД должна быть создана',
        )
        self.assertFalse(
            Folder.objects.filter(
                project=project, name__startswith='Раздел 2.',
            ).exists(),
            'папка снятого раздела ПД создаваться не должна',
        )

    def test_template_selection_rejects_foreign_code(self):
        with self.assertRaises(ValueError):
            self._create(
                'SEL-10',
                template_key='PD_87',
                object_type=None,
                section_codes=['КЖ'],
            )


class ProjectSectionsFormTests(TestCase):
    """HTMX-фрагмент чекбоксов: список перерисовывается под новый набор."""

    def setUp(self):
        self.user = User.objects.create_superuser(
            username='fragment_admin', password='pass',
        )
        self.client.force_login(self.user)
        self.url = reverse('storage:project_sections_form')

    def test_fragment_lists_checked_sections_of_preset(self):
        response = self.client.get(
            self.url, {'object_type': 'linear', 'deploy_scope': 'full'},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="sections_submitted"')
        for code in ('ПЗ', 'ПОС', 'СС', 'АК'):
            self.assertContains(response, f'value="{code}"')
        self.assertContains(response, 'checked')
        self.assertNotContains(response, 'value="ПЗУ"')
        self.assertContains(response, 'aria-labelledby')

    def test_fragment_changes_with_object_type(self):
        response = self.client.get(
            self.url, {'object_type': 'residential', 'deploy_scope': 'full'},
        )
        self.assertContains(response, 'value="ПЗУ"')
        self.assertContains(response, 'value="КЖ"')

    def test_fragment_without_object_type_has_no_checkboxes(self):
        response = self.client.get(self.url, {'deploy_scope': 'rd'})
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'name="sections"')
        self.assertContains(response, 'Выберите тип объекта')

    def test_fragment_unknown_object_type_reports_error(self):
        response = self.client.get(self.url, {'object_type': 'bogus'})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Неизвестный тип объекта')

    def test_fragment_refuses_full_scope_for_pp_stage(self):
        """ПП + ``full`` в фрагменте формы — отказ домена, чекбоксов нет (M4).

        ``full`` означает ПД+РД, а РД-части у ПП-проекта нет: тот же
        ``ensure_scope_allowed``, что и на записи, не даёт форме предложить
        недопустимый набор.
        """
        response = self.client.get(
            self.url,
            {'object_type': 'residential', 'deploy_scope': 'full', 'stage': 'PP'},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'full')
        self.assertNotContains(response, 'name="sections"')

    def test_fragment_pp_stage_lists_pp_preset(self):
        """Стадия ``PP`` в фрагменте: набор — пять кодов ПП-пресета (§1.3.1)."""
        response = self.client.get(
            self.url,
            {'object_type': 'residential', 'deploy_scope': 'pd', 'stage': 'PP'},
        )
        self.assertEqual(response.status_code, 200)
        for code in ('ПЗ', 'ПЗУ', 'АР', 'КР', 'ИОС'):
            self.assertContains(response, f'value="{code}"')
        self.assertNotContains(response, 'value="ПОС"')


class ProjectCreateFormSelectionTests(TestCase):
    """Форма создания проекта: галочки, отказы и идемпотентность."""

    def setUp(self):
        self.user = User.objects.create_superuser(username='form_admin', password='pass')
        self.company = Company.objects.create(name='Форма создания')
        self.client.force_login(self.user)

    def _post(self, code, sections=('АР', 'КР'), marker=True):
        data = {
            'code': code,
            'name': 'Проект из формы',
            'object_type': 'residential',
            'deploy_scope': 'rd',
            'sections': list(sections),
        }
        if marker:
            data['sections_submitted'] = '1'
        response = self.client.post(reverse('storage:project_create'), data)
        self.assertEqual(response.status_code, 302)
        return response

    def _section_codes(self, code):
        project = Project.objects.get(code=code)
        return set(
            project.sections.exclude(code='COMMON').values_list('code', flat=True)
        )

    def test_partial_selection_creates_only_checked_sections(self):
        self._post('FORM-1')
        self.assertEqual(self._section_codes('FORM-1'), {'АР', 'КР'})

    def test_empty_selection_refused(self):
        self._post('FORM-2', sections=())
        self.assertFalse(Project.objects.filter(code='FORM-2').exists())
        follow = self.client.get(reverse('storage:project_list'))
        self.assertContains(follow, 'хотя бы один раздел')

    def test_foreign_code_refused(self):
        self._post('FORM-3', sections=['АР', 'КМД'])
        self.assertFalse(Project.objects.filter(code='FORM-3').exists())
        follow = self.client.get(reverse('storage:project_list'))
        self.assertContains(follow, 'вне набора')

    def test_form_without_marker_keeps_whole_set(self):
        self._post('FORM-4', sections=(), marker=False)
        self.assertEqual(
            self._section_codes('FORM-4'),
            set(expected_codes('rd', 'residential')),
        )

    def test_repeat_submit_does_not_duplicate_sections(self):
        self._post('FORM-5')
        codes_before = self._section_codes('FORM-5')
        self._post('FORM-5')
        self.assertEqual(Project.objects.filter(code='FORM-5').count(), 1)
        self.assertEqual(self._section_codes('FORM-5'), codes_before)
