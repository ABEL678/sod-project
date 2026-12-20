"""Шаблоны контроля готовности (спека 4.0, §2.2 п. 3 и п. 5).

Покрывает: создание и правку шаблона, единственность активного шаблона
(сервис и частичный уникальный индекс БД), защиту от правки снимка уже
собранного комплекта, валидации набора пунктов, права страницы
шаблонов, сид активного шаблона из миграции и счётчики без N+1.
"""

from datetime import date

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.test import TestCase

from storage.domain.models import (
    Company,
    Document,
    DocumentVersion,
    Project,
    ProjectMembership,
    Section,
    UserProfile,
)

from waves.domain import dod, increments
from waves.domain.models import DoDKind, DoDTemplate
from waves.domain.services import create_wave

User = get_user_model()

SEED_TEMPLATE_NAME = 'Стандартный контроль готовности ПД'

TODAY = date(2026, 12, 16)


class DoDTemplateTestBase(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Компания шаблонов')
        self.gip = self._user('gip_dod', 'gip')
        self.admin = User.objects.create_superuser('admin_dod', 'ad@a.ru', 'pass')
        self.dev = self._user('dev_dod', 'developer')
        self.customer = self._user('customer_dod', 'customer')
        self.leader = self._user('leader_dod', 'group_leader')

        self.project = Project.objects.create(
            company=self.company, code='DOD-1', name='Проект шаблона',
            status='active', created_by=self.gip,
        )
        ProjectMembership.objects.update_or_create(
            project=self.project, user=self.gip,
            defaults={'role_in_project': 'gip'},
        )
        self.section = Section.objects.create(
            project=self.project, code='АР', name='Архитектурные решения',
            order=1,
        )
        self.wave = create_wave(
            self.gip, self.project, 'Предъявить ПД АР', TODAY,
            date(2026, 12, 21),
        )
        self.version = self._version()

    def _user(self, username, role):
        user = User.objects.create_user(username, password='pass')
        UserProfile.objects.update_or_create(
            user=user, defaults={'role': role, 'company': self.company},
        )
        return user

    def _version(self, number=1):
        document = Document.objects.create(
            project=self.project,
            section=self.section,
            code='АР-01',
            name='Документ АР-01',
            doc_type='drawing',
            status='draft',
            created_by=self.gip,
        )
        return DocumentVersion.objects.create(
            document=document,
            version_number=number,
            file=f'documents/dod-{number}.pdf',
            file_size=512,
            uploaded_by=self.gip,
            reason_text='Тестовая версия (фикстура)',
        )

    def _template(self, name='Шаблон ПД', items=None, user=None):
        return dod.create_dod_template(
            user or self.gip,
            name,
            items=items or [
                {'label': 'Нормоконтроль', 'kind': DoDKind.NORMOCONTROL},
                {'label': 'Комплектность', 'kind': DoDKind.COMPLETENESS},
            ],
        )


class SeedTemplateTests(DoDTemplateTestBase):
    """Сид активного шаблона создаётся миграцией 0003."""

    def test_seed_template_exists_with_spec_items(self):
        template = DoDTemplate.objects.filter(name=SEED_TEMPLATE_NAME).first()
        self.assertIsNotNone(
            template, 'Миграция 0003 не создала активный шаблон',
        )
        self.assertEqual(template.scope, 'pd')
        items = list(template.items.order_by('order'))
        self.assertEqual(
            [item.label for item in items],
            ['Нормоконтроль', 'Внутренняя проверка', 'Комплектность',
             'Подпись ГИПа', 'XML-проверка'],
        )
        self.assertEqual(
            [item.kind for item in items],
            ['normocontrol', 'internal_check', 'completeness', 'gip_sign',
             'xml_check'],
        )
        # XML-проверка отключается от обязательных (спека §2.2).
        self.assertFalse(items[-1].is_required)
        self.assertTrue(all(item.is_required for item in items[:-1]))


class DoDTemplateServiceTests(DoDTemplateTestBase):
    def test_created_template_is_inactive(self):
        template = self._template()
        self.assertFalse(template.is_active)
        self.assertEqual(template.created_by_id, self.gip.pk)
        self.assertEqual(
            [item.label for item in dod.template_items(template)],
            ['Нормоконтроль', 'Комплектность'],
        )

    def test_activation_switches_previous_template(self):
        first = self._template('Первый')
        second = self._template('Второй')
        dod.activate_dod_template(self.gip, first)
        self.assertEqual(dod.get_active_template(self.company).pk, first.pk)

        dod.activate_dod_template(self.admin, second)
        self.assertEqual(dod.get_active_template(self.company).pk, second.pk)
        first.refresh_from_db()
        self.assertFalse(first.is_active)

    def test_deactivate_leaves_no_active_template(self):
        template = self._template()
        dod.activate_dod_template(self.gip, template)
        dod.deactivate_dod_template(self.gip, template)
        # M-1: без своего активного компания получает системный резерв.
        fallback = dod.get_active_template(self.company)
        self.assertIsNotNone(fallback)
        self.assertIsNone(fallback.company_id)
        # Системный шаблон гасит только superuser — тогда активного нет.
        dod.deactivate_dod_template(self.admin, fallback)
        self.assertIsNone(dod.get_active_template(self.company))
        with self.assertRaisesMessage(
            ValueError, 'Активный шаблон контроля готовности не задан',
        ):
            dod.require_active_template(self.company)

    def test_single_active_template_enforced_by_db(self):
        first = self._template('Первый')
        second = self._template('Второй')
        dod.activate_dod_template(self.gip, first)
        # Обход сервиса запрещён частичным уникальным индексом.
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                second.is_active = True
                second.save(update_fields=['is_active'])

    def test_update_replaces_items(self):
        template = self._template()
        dod.update_dod_template(
            self.gip,
            template,
            name='Новый шаблон',
            scope='rd',
            items=[
                {'label': 'Подпись ГИПа', 'kind': DoDKind.GIP_SIGN},
                {'label': 'Своя проверка', 'kind': DoDKind.CUSTOM},
            ],
        )
        template.refresh_from_db()
        self.assertEqual((template.name, template.scope),
                         ('Новый шаблон', 'rd'))
        self.assertEqual(
            [item.label for item in dod.template_items(template)],
            ['Подпись ГИПа', 'Своя проверка'],
        )

    def test_edit_does_not_change_collected_increment(self):
        template = self._template()
        dod.activate_dod_template(self.gip, template)
        increment = increments.create_increment(
            self.gip, self.project, self.wave, 'Собранный комплект',
            [self.version.pk],
        )
        before = [
            (item.label, item.kind)
            for item in increments.increment_dod_items(increment)
        ]
        self.assertIn(('Нормоконтроль', 'normocontrol'), before)

        dod.update_dod_template(
            self.gip, template,
            items=[{'label': 'Только комплектность',
                    'kind': DoDKind.COMPLETENESS}],
        )
        after = [
            (item.label, item.kind)
            for item in increments.increment_dod_items(increment)
        ]
        self.assertEqual(before, after)
        self.assertNotIn(('Только комплектность', 'completeness'), after)

    def test_template_permissions(self):
        template = self._template()
        for user in (self.dev, self.customer, self.leader):
            with self.subTest(user=user.username):
                with self.assertRaises(PermissionDenied):
                    self._template('Чужой шаблон', user=user)
                with self.assertRaises(PermissionDenied):
                    dod.activate_dod_template(user, template)
                with self.assertRaises(PermissionDenied):
                    dod.update_dod_template(
                        user, template, name='Переименован',
                    )
        self.assertTrue(dod.can_manage_dod_templates(self.gip))
        self.assertTrue(dod.can_manage_dod_templates(self.admin))
        self.assertFalse(dod.can_manage_dod_templates(self.customer))

    def test_items_validation(self):
        with self.assertRaisesMessage(ValueError, 'Название шаблона обязательно'):
            dod.create_dod_template(self.gip, '  ', items=[
                {'label': 'Пункт', 'kind': DoDKind.CUSTOM},
            ])
        with self.assertRaisesMessage(
            ValueError, 'Шаблон должен содержать хотя бы один пункт',
        ):
            dod.create_dod_template(self.gip, 'Пустой', items=[])
        with self.assertRaisesMessage(ValueError, 'Пункт шаблона без названия'):
            dod.create_dod_template(self.gip, 'Без названий', items=[
                {'label': '   ', 'kind': DoDKind.CUSTOM},
            ])
        with self.assertRaisesMessage(ValueError, 'Неизвестный вид пункта'):
            dod.create_dod_template(self.gip, 'Кривой', items=[
                {'label': 'Пункт', 'kind': 'no-such-kind'},
            ])
        with self.assertRaisesMessage(
            ValueError, 'Неизвестная область применения',
        ):
            dod.create_dod_template(
                self.gip, 'Кривая область', scope='no-such-scope',
                items=[{'label': 'Пункт', 'kind': DoDKind.CUSTOM}],
            )

    def test_section_only_for_readiness_kind(self):
        template = self._template()
        with self.assertRaisesMessage(
            ValueError,
            'Раздел указывается только для пункта «Готовность раздела»',
        ):
            dod.update_dod_template(
                self.gip, template,
                items=[{
                    'label': 'Комплектность с разделом',
                    'kind': DoDKind.COMPLETENESS,
                    'section': self.section,
                }],
            )
        # Отказ не изменил набор пунктов шаблона.
        self.assertEqual(template.items.count(), 2)

    def test_section_items_map(self):
        template = dod.create_dod_template(self.gip, 'С разделами', items=[
            {'label': 'Готовность АР', 'kind': DoDKind.SECTION_READINESS,
             'section': self.section},
            {'label': 'Комплектность', 'kind': DoDKind.COMPLETENESS},
        ])
        mapped = dod.template_section_items(template)
        self.assertEqual(list(mapped.keys()), [self.section.pk])
        self.assertEqual(mapped[self.section.pk].label, 'Готовность АР')
        self.assertEqual(
            dod.section_label(self.section), 'Готовность раздела АР',
        )

    def test_list_templates_counts_without_n_plus_one(self):
        self._template('Первый')
        self._template('Второй')
        with self.assertNumQueries(1):
            rows = {row.name: row.items_count
                    for row in dod.list_dod_templates(self.company)}
        self.assertEqual(rows['Первый'], 2)
        self.assertEqual(rows['Второй'], 2)


class DoDTemplateCompanyScopeTests(DoDTemplateTestBase):
    """M-1 (аудит 2026-12-20): шаблоны контроля готовности — на компанию.

    Раньше шаблон был один на весь SaaS: админ/ГИП любой компании правил
    чек-лист гейта всех остальных. Теперь шаблон принадлежит компании
    (``DoDTemplate.company``), ``company IS NULL`` — системный (сид 0003),
    правится только superuser'ом и служит резервным активным.
    """

    def _other_company_gip(self):
        company = Company.objects.create(name='Компания соседей')
        gip = User.objects.create_user('gip_other_dod', password='pass')
        UserProfile.objects.update_or_create(
            user=gip, defaults={'role': 'gip', 'company': company},
        )
        return company, gip

    def test_created_template_belongs_to_user_company(self):
        template = self._template('Свой шаблон')
        self.assertEqual(template.company_id, self.company.pk)

    def test_active_template_prefers_own_company_over_system(self):
        # Свой активный компании перекрывает системный (компания NULL).
        own = self._template('Свой шаблон')
        dod.activate_dod_template(self.gip, own)
        self.assertEqual(dod.get_active_template(self.company).pk, own.pk)
        # Системный активный при этом не трогается — он резерв для других.
        system_active = dod.get_active_template(None)
        if system_active is not None:
            self.assertIsNone(system_active.company_id)

    def test_company_without_own_template_falls_back_to_system(self):
        # Системный сид активен; компания соседей без своего шаблона
        # собирает комплекты по системному активному.
        other_company, _other_gip = self._other_company_gip()
        own = self._template('Шаблон первой компании')
        dod.activate_dod_template(self.gip, own)
        active = dod.get_active_template(other_company)
        self.assertIsNotNone(active)
        self.assertIsNone(active.company_id)

    def test_foreign_gip_cannot_edit_or_activate_foreign_template(self):
        _other_company, other_gip = self._other_company_gip()
        own = self._template('Шаблон первой компании')
        with self.assertRaisesMessage(
            PermissionDenied, 'другой организации',
        ):
            dod.update_dod_template(other_gip, own, name='Взлом')
        with self.assertRaisesMessage(
            PermissionDenied, 'другой организации',
        ):
            dod.activate_dod_template(other_gip, own)
        own.refresh_from_db()
        self.assertEqual(own.name, 'Шаблон первой компании')
        self.assertFalse(own.is_active)

    def test_foreign_gip_cannot_touch_system_template(self):
        _other_company, other_gip = self._other_company_gip()
        # Системный шаблон создаёт superuser без компании (сигнал профиля
        # привязывает нового superuser к первой компании — снимаем привязку).
        UserProfile.objects.filter(user=self.admin).update(company=None)
        root = User.objects.get(pk=self.admin.pk)
        system_template = dod.create_dod_template(
            root, 'Системный шаблон правки',
            items=[{'label': 'Пункт', 'kind': DoDKind.CUSTOM}],
        )
        # Суперюзер без компании создаёт системный шаблон (company NULL).
        self.assertIsNone(system_template.company_id)
        with self.assertRaises(PermissionDenied):
            dod.update_dod_template(other_gip, system_template, name='Взлом')
        with self.assertRaises(PermissionDenied):
            dod.activate_dod_template(other_gip, system_template)

    def test_list_templates_hides_foreign_companies(self):
        other_company, other_gip = self._other_company_gip()
        self._template('Шаблон первой')
        dod.create_dod_template(
            other_gip, 'Шаблон соседей',
            items=[{'label': 'Пункт', 'kind': DoDKind.CUSTOM}],
        )
        foreign_names = {
            row.name for row in dod.list_dod_templates(other_company)
        }
        self.assertIn('Шаблон соседей', foreign_names)
        self.assertNotIn('Шаблон первой', foreign_names)
