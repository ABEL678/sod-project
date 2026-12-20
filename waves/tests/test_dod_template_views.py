"""Страница «Шаблоны контроля готовности»: форма, пункты, активация.

Спека 4.0 §2.2 п. 5: список шаблонов с пунктами, создание, правка,
включение активного шаблона. Права страницы — ГИП/админ; заказчик и
остальные роли получают 403 по прямому URL. Разделы в форме ограничены
проектами компании пользователя (граница «чужая компания — не видна»).
"""

from django.urls import reverse

from storage.domain.models import Project, Section

from waves.domain import dod
from waves.domain.models import DoDKind, DoDTemplate
from waves.tests.increment_ui_base import IncrementUiTestBase


class DoDTemplatePageTests(IncrementUiTestBase):

    def _list_url(self):
        return reverse('waves:dod_template_list')

    def _foreign_section(self):
        """Раздел проекта чужой компании (для границы видимости)."""
        foreign_project = Project.objects.create(
            company=self.other_company,
            code='FOREIGN-1',
            name='Чужой проект',
            status='active',
            created_by=self.outsider,
        )
        return Section.objects.create(
            project=foreign_project,
            code='ЧУЖ',
            name='Чужой раздел',
            order=1,
        )

    def test_gip_sees_templates_page_with_items(self):
        self._login(self.gip)
        response = self.client.get(self._list_url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-role="dod-templates-page"')
        self.assertContains(response, 'data-role="dod-templates-list"')
        self.assertContains(response, 'Шаблон испытаний')
        self.assertContains(response, 'data-role="dod-template-active"')
        self.assertContains(response, 'data-role="dod-template-item"')
        self.assertContains(response, 'data-role="dod-template-edit"')
        self.assertContains(response, 'data-role="dod-template-create"')

    def test_page_forbidden_to_developer_and_customer(self):
        for user in (self.dev, self.customer, self.checker):
            self._login(user)
            response = self.client.get(self._list_url())
            self.assertEqual(response.status_code, 403, user.username)

    def test_section_select_limited_to_user_projects(self):
        """В форме шаблона нет разделов чужих компаний (граница проекта)."""
        foreign = self._foreign_section()
        self._login(self.gip)
        response = self.client.get(reverse('waves:dod_template_create'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'value="{self.section_ar.pk}"')
        self.assertNotContains(response, f'value="{foreign.pk}"')
        self.assertNotContains(response, 'FOREIGN-1')

    def test_posted_foreign_section_is_ignored(self):
        """Подставленный раздел чужой компании не привязывается к пункту."""
        foreign = self._foreign_section()
        self._login(self.gip)
        response = self.client.post(
            reverse('waves:dod_template_create'),
            {
                'name': 'Шаблон с разделом',
                'scope': 'pd',
                'label_1': 'Готовность АР',
                'kind_1': DoDKind.SECTION_READINESS,
                'section_1': str(self.section_ar.pk),
                'is_required_1': 'on',
                'label_2': 'Готовность чужого раздела',
                'kind_2': DoDKind.SECTION_READINESS,
                'section_2': str(foreign.pk),
                'is_required_2': 'on',
            },
        )
        self.assertEqual(response.status_code, 302)
        template = DoDTemplate.objects.get(name='Шаблон с разделом')
        self.assertEqual(
            template.items.get(label='Готовность АР').section_id,
            self.section_ar.pk,
        )
        self.assertIsNone(
            template.items.get(label='Готовность чужого раздела').section_id,
        )

    def test_create_template_from_form(self):
        self._login(self.gip)
        response = self.client.post(
            reverse('waves:dod_template_create'),
            {
                'name': 'Новый шаблон ПД',
                'scope': 'pd',
                'label_1': 'Нормоконтроль',
                'kind_1': DoDKind.NORMOCONTROL,
                'is_required_1': 'on',
                'label_2': 'XML-проверка',
                'kind_2': DoDKind.XML_CHECK,
            },
        )
        self.assertEqual(response.status_code, 302)
        template = DoDTemplate.objects.get(name='Новый шаблон ПД')
        self.assertFalse(template.is_active)
        self.assertEqual(template.items.count(), 2)
        required = template.items.get(kind=DoDKind.NORMOCONTROL)
        self.assertTrue(required.is_required)
        optional = template.items.get(kind=DoDKind.XML_CHECK)
        self.assertFalse(optional.is_required)

    def test_create_without_items_returns_form_error(self):
        self._login(self.gip)
        response = self.client.post(
            reverse('waves:dod_template_create'),
            {'name': 'Пустой шаблон', 'scope': 'pd'},
        )
        self.assertEqual(response.status_code, 400)
        self.assertContains(
            response, 'Шаблон должен содержать хотя бы один пункт',
            status_code=400,
        )
        self.assertFalse(DoDTemplate.objects.filter(name='Пустой шаблон').exists())

    def test_activate_and_deactivate_template(self):
        other = dod.create_dod_template(
            self.gip, 'Второй шаблон',
            items=[{'label': 'Пункт', 'kind': DoDKind.CUSTOM}],
        )
        self._login(self.gip)
        response = self.client.post(
            reverse('waves:dod_template_activate', args=[other.pk]),
        )
        self.assertEqual(response.status_code, 302)
        other.refresh_from_db()
        self.template.refresh_from_db()
        self.assertTrue(other.is_active)
        self.assertFalse(self.template.is_active)

        self.client.post(
            reverse('waves:dod_template_deactivate', args=[other.pk]),
        )
        other.refresh_from_db()
        self.assertFalse(other.is_active)
        # M-1: после выключения своего активного действует системный резерв.
        fallback = dod.get_active_template(self.company)
        self.assertIsNotNone(fallback)
        self.assertIsNone(fallback.company_id)

    def test_edit_template_changes_items(self):
        self._login(self.gip)
        response = self.client.post(
            reverse('waves:dod_template_edit', args=[self.template.pk]),
            {
                'name': 'Шаблон испытаний v2',
                'scope': 'pd',
                'label_1': 'Нормоконтроль',
                'kind_1': DoDKind.NORMOCONTROL,
                'is_required_1': 'on',
                'label_2': 'Особый пункт',
                'kind_2': DoDKind.CUSTOM,
            },
        )
        self.assertEqual(response.status_code, 302)
        self.template.refresh_from_db()
        self.assertEqual(self.template.name, 'Шаблон испытаний v2')
        self.assertEqual(self.template.items.count(), 2)

    def test_template_edit_does_not_touch_existing_increment(self):
        increment = self._increment()
        before = increment.dod_items.count()
        self._login(self.gip)
        self.client.post(
            reverse('waves:dod_template_edit', args=[self.template.pk]),
            {
                'name': self.template.name,
                'scope': 'pd',
                'label_1': 'Единственный пункт',
                'kind_1': DoDKind.CUSTOM,
                'is_required_1': 'on',
            },
        )
        increment.refresh_from_db()
        self.assertEqual(increment.dod_items.count(), before)
        self.assertFalse(
            increment.dod_items.filter(label='Единственный пункт').exists(),
        )

    def test_create_forbidden_to_developer(self):
        self._login(self.dev)
        response = self.client.post(
            reverse('waves:dod_template_create'),
            {'name': 'Хак', 'scope': 'pd', 'label_1': 'Пункт',
             'kind_1': DoDKind.CUSTOM, 'is_required_1': 'on'},
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(DoDTemplate.objects.filter(name='Хак').exists())
