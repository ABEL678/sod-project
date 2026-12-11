"""Общие фикстуры тестов комплекта (пакет Ф0.2).

Не тестовый модуль: имя не начинается с ``test``, поэтому сборщиком
Django не подхватывается — это общая база для
``test_increment_services`` и ``test_increment_gate_rights``.
"""

from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase

from storage.domain.models import (
    Company,
    Document,
    DocumentVersion,
    Project,
    ProjectMembership,
    Section,
    SectionAssignment,
    UserProfile,
)

from waves.domain import dod, increments
from waves.domain.models import DoDKind
from waves.domain.services import assign_section_leader, create_wave

User = get_user_model()

TODAY = date(2026, 12, 15)


class IncrementTestBase(TestCase):
    """Фикстуры: проект, разделы АР/КР, документы с версиями, роли, цикл.

    Шаблон контроля готовности тестовый (шесть пунктов, XML-проверка
    необязательная) плюс два пункта «Готовность раздела» по составу —
    всего восемь пунктов гейта, из них семь обязательных.
    """

    def setUp(self):
        self.company = Company.objects.create(name='Компания комплектов')
        self.other_company = Company.objects.create(name='Чужая компания')

        self.gip = self._user('gip_inc', 'gip')
        self.admin = User.objects.create_superuser('admin_inc', 'ai@a.ru', 'pass')
        self.dev = self._user('dev_inc', 'developer')
        self.customer = self._user('customer_inc', 'customer')
        self.checker = self._user('checker_inc', 'checker')
        self.normocontrol = self._user('norm_inc', 'normocontrol')
        self.viewer = self._user('viewer_inc', 'viewer')
        self.leader_ar = self._user('leader_ar', 'group_leader')
        self.leader_kr = self._user('leader_kr', 'group_leader')
        self.outsider = self._user(
            'outsider_inc', 'gip', company=self.other_company,
        )

        self.project = Project.objects.create(
            company=self.company,
            code='INC-1',
            name='Проект комплектов',
            status='active',
            created_by=self.gip,
        )
        for user, role in (
            (self.gip, 'gip'),
            (self.dev, 'developer'),
            (self.customer, 'customer'),
            (self.checker, 'checker'),
            (self.normocontrol, 'normocontrol'),
            (self.viewer, 'viewer'),
            (self.leader_ar, 'developer'),
            (self.leader_kr, 'developer'),
        ):
            ProjectMembership.objects.update_or_create(
                project=self.project, user=user,
                defaults={'role_in_project': role},
            )

        self.section_ar = Section.objects.create(
            project=self.project, code='АР', name='Архитектурные решения',
            order=1,
        )
        self.section_kr = Section.objects.create(
            project=self.project, code='КР', name='Конструкции', order=2,
        )
        assign_section_leader(self.gip, self.project, self.section_ar,
                              self.leader_ar)
        assign_section_leader(self.gip, self.project, self.section_kr,
                              self.leader_kr)

        self.doc_ar = self._document(self.section_ar, 'АР-01')
        self.doc_kr = self._document(self.section_kr, 'КР-01')
        self.version_ar = self._version(self.doc_ar, 1)
        self.version_ar2 = self._version(self.doc_ar, 2)
        self.version_kr = self._version(self.doc_kr, 1)

        self.wave = create_wave(
            self.gip, self.project,
            'Предъявить ПД АР: шифровка и штампы',
            TODAY, date(2026, 12, 21),
        )

        self.template = dod.create_dod_template(
            self.gip,
            'Шаблон испытаний',
            items=[
                {'label': 'Нормоконтроль', 'kind': DoDKind.NORMOCONTROL},
                {'label': 'Внутренняя проверка', 'kind': DoDKind.INTERNAL_CHECK},
                {'label': 'Комплектность', 'kind': DoDKind.COMPLETENESS},
                {'label': 'Подпись ГИПа', 'kind': DoDKind.GIP_SIGN},
                {
                    'label': 'XML-проверка',
                    'kind': DoDKind.XML_CHECK,
                    'is_required': False,
                },
                {'label': 'Особый пункт', 'kind': DoDKind.CUSTOM},
            ],
        )
        dod.activate_dod_template(self.gip, self.template)

    # --- хелперы -----------------------------------------------------

    def _user(self, username, role, company=None):
        user = User.objects.create_user(username, password='pass')
        UserProfile.objects.update_or_create(
            user=user,
            defaults={'role': role, 'company': company or self.company},
        )
        return user

    def _document(self, section, code):
        return Document.objects.create(
            project=self.project,
            section=section,
            code=code,
            name=f'Документ {code}',
            doc_type='drawing',
            status='draft',
            created_by=self.gip,
        )

    def _version(self, document, number, uploader=None):
        return DocumentVersion.objects.create(
            document=document,
            version_number=number,
            # Строковый путь: файл в media/ тестами не пишется (песочница).
            file=f'documents/test-{document.code}-v{number}.pdf',
            file_size=1024,
            uploaded_by=uploader or self.gip,
            reason_text='Тестовая версия (фикстура)',
        )

    def _increment(self, name='ПД АР — предъявление №1', versions=None,
                   user=None):
        return increments.create_increment(
            user or self.gip,
            self.project,
            self.wave,
            name,
            [v.pk for v in (versions or [self.version_ar, self.version_kr])],
        )

    def _close_required(self, increment, close_optional=False):
        """Закрыть обязательные пункты гейта подходящими ролями."""
        closures = {
            DoDKind.NORMOCONTROL: self.normocontrol,
            DoDKind.INTERNAL_CHECK: self.checker,
            DoDKind.COMPLETENESS: self.checker,
            DoDKind.XML_CHECK: self.checker,
            DoDKind.CUSTOM: self.checker,
        }
        for item in increment.dod_items.order_by('order'):
            if item.is_done:
                continue
            if not item.is_required and not close_optional:
                continue
            if item.kind == DoDKind.SECTION_READINESS:
                actor = (
                    self.leader_ar
                    if item.section_id == self.section_ar.pk
                    else self.leader_kr
                )
            elif item.kind == DoDKind.GIP_SIGN:
                actor = self.gip
            else:
                actor = closures[item.kind]
            increments.set_dod_item(actor, increment.dod_items.get(pk=item.pk))

    def _item(self, increment, kind, section=None):
        queryset = increment.dod_items.filter(kind=kind)
        if section is not None:
            queryset = queryset.filter(section=section)
        return queryset.first()

    def _leader_section_ids(self, user):
        return set(
            SectionAssignment.objects.filter(user=user)
            .values_list('section_id', flat=True)
        )
