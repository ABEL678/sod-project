"""Завоз письма ``.eml`` в почтовый реестр — P-6a.

Команда ручного завоза для случаев, когда файл письма есть на диске:
парсинг (stdlib), дедуп по Message-ID в компании, источник — рабочий
ящик владельца, синхронная классификация существующим провайдером
(В12: только подсказка). IMAP-поллер в P-6a отсутствует — это следующий
этап (P-6б).

Примеры::

    manage.py import_eml C:\\mail\\письмо.eml --user gip
    manage.py import_eml письмо.eml --user gip --object СЕВ-01
    manage.py import_eml письмо.eml --user gip --mailbox gip@example.ru --no-classify

Коды возврата: 0 — завезено/дубль, 1 — файл не найден/битый/доступ.
"""

from __future__ import annotations

from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from mail.domain.eml import EmlParseError
from mail.domain.models import Mailbox
from mail.domain.services import (
    MAIL_IMPORT_MAX_BYTES,
    get_mail_company,
    import_eml,
)
from storage.domain.models import Project


class Command(BaseCommand):
    help = (
        'Завозит письмо .eml в почтовый реестр (P-6a): парсинг, дедуп по '
        'Message-ID, классификация, подсказка объекта.'
    )

    def add_arguments(self, parser):
        parser.add_argument('path', help='Путь к файлу .eml')
        parser.add_argument(
            '--user',
            required=True,
            help='Логин сотрудника — владельца ящика (кто завозит письмо)',
        )
        parser.add_argument(
            '--mailbox',
            default='',
            help='Адрес рабочего ящика (по умолчанию — первый активный)',
        )
        parser.add_argument(
            '--object',
            default='',
            help='Шифр объекта (storage.Project) — подсказка привязки',
        )
        parser.add_argument(
            '--no-classify',
            action='store_true',
            help='Не вызывать LLM-сортировку при завозе',
        )

    def handle(self, *args, **options):
        path = Path(options['path'])
        if not path.is_file():
            raise CommandError(f'Файл не найден: {path}')
        size = path.stat().st_size
        if size > MAIL_IMPORT_MAX_BYTES:
            raise CommandError(
                'Файл больше '
                f'{MAIL_IMPORT_MAX_BYTES // (1024 * 1024)} МБ — завоз невозможен',
            )

        user = (
            get_user_model().objects
            .filter(username=options['user'])
            .first()
        )
        if user is None:
            raise CommandError(f'Пользователь не найден: {options["user"]}')

        mailbox = None
        mailbox_address = (options['mailbox'] or '').strip().lower()
        if mailbox_address:
            company = get_mail_company(user)
            mailbox = Mailbox.objects.filter(
                company=company, email=mailbox_address,
            ).first()
            if mailbox is None:
                raise CommandError(
                    f'Рабочий ящик не найден: {mailbox_address}. '
                    'Заведите его в админке или запустите завоз без --mailbox '
                    '(ящик создастся автоматически по e-mail пользователя).',
                )

        object_hint = None
        object_code = (options['object'] or '').strip()
        if object_code:
            company = get_mail_company(user)
            object_hint = Project.objects.filter(
                company=company, code=object_code, is_deleted=False,
            ).first()
            if object_hint is None:
                raise CommandError(
                    f'Объект с шифром {object_code} не найден в компании пользователя',
                )

        try:
            data = path.read_bytes()
            result = import_eml(
                data,
                user=user,
                mailbox=mailbox,
                classify=not options['no_classify'],
                object_hint=object_hint,
            )
        except EmlParseError as error:
            raise CommandError(f'Не удалось разобрать письмо: {error}') from None
        except (PermissionError, ValueError) as error:
            raise CommandError(str(error)) from None

        email = result.email
        if result.duplicate:
            if result.duplicate_foreign:
                self.stdout.write(self.style.WARNING(
                    'Дубль по Message-ID: письмо уже зарегистрировано.',
                ))
            else:
                self.stdout.write(self.style.WARNING(
                    f'Дубль по Message-ID: письмо уже в вашем ящике — '
                    f'{email.registered_no} (pk={email.pk})',
                ))
            return
        hint = getattr(result.outcome, 'category', None) if result.outcome else None
        self.stdout.write(self.style.SUCCESS(
            f'Письмо завезено: {email.registered_no} (pk={email.pk}), '
            f'Message-ID {email.message_id}',
        ))
        self.stdout.write(
            f'  Тема: {email.subject or "(без темы)"}\n'
            f'  От: {email.sender_name} <{email.sender_email}>\n'
            f'  Ящик: {email.mailbox.email if email.mailbox else "—"}\n'
            f'  Подсказка категории: {hint or "нет"}\n'
            f'  Подсказка объекта: '
            f'{email.suggested_object.code if email.suggested_object else "нет"}\n'
            f'  Очередь подтверждения: /mail/queue/',
        )
