"""Общая фикстура тестов почтового контура P-1/P-2.

Конвенции — по образцу storage/tests/test_w5_originals.py:
MEDIA_ROOT в temp-каталог (файлы вложений не пишутся в репо),
пользователи через UserProfile.update_or_create.

P-2: MAIL_SECRET_KEY — dev-ключ Fernet, сгенерированный при старте
тестовой сессии (в файлы не пишется, в патч не попадает). Тестовые
кейсы fail-closed переопределяют его пустым значением локально.
"""

import re
import tempfile
from datetime import timedelta

from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.test import override_settings, TestCase
from django.utils import timezone

from mail.domain.models import EmailAccount
from mail.ports.mail_transport import RawAttachment, RawEmail
from storage.domain.models import Company, DesignTask, Project, Section, UserProfile

MEDIA_ROOT = tempfile.mkdtemp()

# Dev-ключ песочницы тестов: 44 символа, генерируется на каждый запуск.
MAIL_TEST_SECRET_KEY = Fernet.generate_key().decode()


@override_settings(MEDIA_ROOT=MEDIA_ROOT, MAIL_SECRET_KEY=MAIL_TEST_SECRET_KEY)
class MailTestBase(TestCase):
    """Компания A (основная) + компания B (чужая) и штатные пользователи."""

    def setUp(self):
        self.company = Company.objects.create(name='Почта A')
        self.other_company = Company.objects.create(name='Почта B')
        self.gip = self._user('mail-gip', 'gip', self.company)
        self.manager = self._user('mail-rov', 'manager', self.company)
        self.developer = self._user('mail-dev', 'developer', self.company)
        self.admin_user = self._user('mail-admin', 'admin', self.company)
        self.customer = self._user('mail-cust', 'customer', self.company)
        self.viewer = self._user('mail-view', 'viewer', self.company)
        # Оператор почты: выделенной роли в системе нет (роль pdo удалена
        # 10.12.2026), контур ведут ГИП/руководитель/админ. Отдельная
        # учётка нужна, чтобы не путать её с self.manager в проверках.
        self.mail_operator = self._user('mail-operator', 'manager', self.company)
        self.other_gip = self._user('mail-b-gip', 'gip', self.other_company)

        self.account = EmailAccount.objects.create(
            company=self.company,
            name='Ящик заказчика',
            host='imap.a.example.ru',
            login='inbox@a.example.ru',
            secret='s3cret',
            port=993,
            # P-2: SMTP-реквизиты исходящей отправки (отличаются от IMAP).
            smtp_host='smtp.a.example.ru',
            smtp_port=587,
        )
        self.other_account = EmailAccount.objects.create(
            company=self.other_company,
            name='Ящик B',
            host='imap.b.example.ru',
            login='inbox@b.example.ru',
        )
        self.project = Project.objects.create(
            company=self.company,
            code='MAIL-01',
            name='Проект почты',
            status='active',
            created_by=self.gip,
        )
        self.other_project = Project.objects.create(
            company=self.other_company,
            code='MAIL-B1',
            name='Проект B',
            status='active',
            created_by=self.other_gip,
        )
        self.section = Section.objects.create(
            project=self.project, code='АР', name='АР', order=1,
        )

    def _user(self, username: str, role: str, company):
        user = get_user_model().objects.create_user(username, password='pass')
        UserProfile.objects.update_or_create(
            user=user, defaults={'role': role, 'company': company},
        )
        return user

    def _raw(self, message_id: str = 'mid-1@example.ru', **overrides) -> RawEmail:
        """Сырое письмо транспорта с одним PDF-вложением по умолчанию."""
        defaults = dict(
            message_id=message_id,
            received_at=timezone.now(),
            uid='1',
            subject='Запрос исходных данных',
            sender_name='Заказчик ООО',
            sender_email='zakaz@example.ru',
            body_text='Прошу предоставить ГПЗУ по адресу…',
            body_html='<p>Прошу предоставить ГПЗУ</p>',
            raw_bytes=b'From: zakaz@example.ru\r\n\r\nbody',
            attachments=[RawAttachment('gpzu_scan.pdf', b'%PDF-1.4 mail-attachment')],
        )
        defaults.update(overrides)
        return RawEmail(**defaults)

    def _create_email(self, message_id: str = 'mid-1@example.ru', **raw_overrides):
        """Письмо компании A через сервис создания из RawEmail."""
        from mail.domain.services import create_incoming_email

        raw = self._raw(message_id, **raw_overrides)
        email, created = create_incoming_email(self.account, raw)
        return email, created

    def _make_task(self, title: str = 'Задание из письма') -> DesignTask:
        return DesignTask.objects.create(
            project=self.project,
            source_section=self.section,
            target_section=self.section,
            author=self.gip,
            title=title,
            description='Описание задания',
        )

    def assert_reg_no(self, registered_no: str) -> re.Match:
        """«П-YY-N»: префикс П, две цифры года, порядковый номер."""
        return re.fullmatch(r'П-\d{2}-\d+', registered_no)

    def assert_ish_no(self, registered_no: str) -> re.Match:
        return re.fullmatch(r'ИСХ-\d{2}-\d+', registered_no)

    def tomorrow(self):
        return timezone.localdate() + timedelta(days=1)

    def yesterday(self):
        return timezone.localdate() - timedelta(days=1)
