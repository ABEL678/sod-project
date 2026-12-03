"""Перешифрование секретов ящиков (P-2, контракт P-2_стенд.md §2.2
«Ротация»: «в P-2 описать процедуру перешифрования; старый ключ
хранить до завершения миграции»).

Сценарии:

1. Дошифровка legacy-секретов, записанных до P-2 открытым текстом
   (в БД — строки, не начинающиеся с «gAAAAA»).
2. Ротация ключа MAIL_SECRET_KEY: запускается ПОКА старый ключ ещё
   действует (секреты читаются), затем ключ в .env заменяется новым —
   процедура зафиксирована в отчёте P-2/ARCHITECTURE.md.

Порядок ротации: (1) `manage.py reencrypt_mail_secrets` при старом
ключе → (2) заменить ключ в .env на новый → (3) перезапуск worker/beat.
Старый ключ выводится из оборота после сверки чтения.

Fail-closed: без корректного MAIL_SECRET_KEY команда ничего не делает
(секреты не трогаются, открытый текст в БД не появляется). Секреты и
ключ в вывод не печатаются.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError

from mail.domain.crypto import (
    MailSecretKeyError,
    decrypt_secret,
    encrypt_secret,
    is_fernet_token,
)
from mail.domain.models import EmailAccount


class Command(BaseCommand):
    help = (
        'Перешифровывает секреты ящиков текущим MAIL_SECRET_KEY '
        '(дошифровка legacy-открытых секретов / ротация ключа).'
    )

    def handle(self, *args, **options):
        affected = (
            EmailAccount.objects
            .exclude(secret='')
            .order_by('pk')
        )
        total = affected.count()
        reencrypted = 0
        legacy = 0
        try:
            for account in affected:
                if not is_fernet_token(account.secret):
                    # Legacy-открытый секрет: шифруем текущим ключом
                    # (fail-closed — без ключа упадёт до записи).
                    account.secret = encrypt_secret(account.secret)
                    account.save(update_fields=['secret', 'updated_at'])
                    legacy += 1
                    reencrypted += 1
                    continue
                # Готовый токен: перешифровка при ротации — расшифровка
                # текущим ключом и запись заново (токен не меняется,
                # если ключ тот же — запись не выполняется).
                plain = decrypt_secret(account.secret)
                token = encrypt_secret(plain)
                if token != account.secret:
                    account.secret = token
                    account.save(update_fields=['secret', 'updated_at'])
                    reencrypted += 1
        except MailSecretKeyError as error:
            raise CommandError(str(error)) from error

        self.stdout.write(
            f'Перешифровано: {reencrypted} '
            f'(из них legacy-открытых: {legacy}); '
            f'всего в БД: {total}.'
        )
