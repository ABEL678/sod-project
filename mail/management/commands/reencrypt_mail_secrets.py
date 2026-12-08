"""Перешифрование секретов ящиков (P-2; P-7б-fix — Mailbox и ротация).

Сценарии:

1. Дошифровка legacy-секретов, записанных до P-2 открытым текстом
   (в БД — строки, не являющиеся корректным Fernet-токеном).
2. Ротация ключа MAIL_SECRET_KEY для ДВУХ моделей секретов
   (``EmailAccount`` — P-2, ``Mailbox`` — P-7б). Порядок (P-7б-fix №3):
   (1) поставить новый ключ в ``MAIL_SECRET_KEY``; (2) старый ключ
   временно положить в ``MAIL_SECRET_KEY_OLD``; (3) выполнить
   ``manage.py reencrypt_mail_secrets`` — команда читает секреты старым
   ключом и пишет новым; (4) удалить ``MAIL_SECRET_KEY_OLD`` и
   перезапустить worker/beat. Без ``MAIL_SECRET_KEY_OLD`` команда
   работает в режиме «тем же ключом» (дошифровка legacy).

Fail-closed: без корректного нового ключа команда ничего не пишет;
нерасшифровываемый старым ключом токен останавливает команду ДО записи
(двухфазно: сначала проверка всех строк, затем запись). Секреты и ключи
в вывод не печатаются, в сообщениях об ошибках — только модель, pk и
безопасный класс причины.
"""

from __future__ import annotations

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from mail.domain.crypto import (
    MailSecretKeyError,
    decrypt_secret,
    decrypt_secret_with_key,
    encrypt_secret,
    ensure_secret_key,
    is_fernet_token,
)
from mail.domain.models import EmailAccount, Mailbox

# (метка для вывода, модель). Порядок фиксирован — стабильный вывод.
SECRET_MODELS = (
    ('EmailAccount', EmailAccount),
    ('Mailbox', Mailbox),
)


class Command(BaseCommand):
    help = (
        'Перешифровывает секреты ящиков EmailAccount и Mailbox текущим '
        'MAIL_SECRET_KEY (дошифровка legacy / ротация ключа через '
        'MAIL_SECRET_KEY_OLD).'
    )

    def handle(self, *args, **options):
        try:
            ensure_secret_key()
        except MailSecretKeyError as error:
            raise CommandError(str(error)) from error
        old_key = getattr(settings, 'MAIL_SECRET_KEY_OLD', '') or ''

        # Фаза 1 — проверка всех строк без записи: нерасшифровываемый
        # токен должен остановить команду до частичных изменений.
        jobs: list[tuple[str, object, str, bool]] = []
        stats = {
            label: {'total': 0, 'reencrypted': 0, 'legacy': 0}
            for label, _model in SECRET_MODELS
        }
        for label, model in SECRET_MODELS:
            for obj in model.objects.exclude(secret='').order_by('pk').iterator():
                stats[label]['total'] += 1
                if not is_fernet_token(obj.secret):
                    # Legacy-открытый секрет: шифруем текущим ключом.
                    jobs.append((label, obj, obj.secret, True))
                    continue
                try:
                    plain = (
                        decrypt_secret_with_key(obj.secret, old_key)
                        if old_key else decrypt_secret(obj.secret)
                    )
                except MailSecretKeyError as error:
                    # Идемпотентность: при повторном запуске часть строк
                    # могла быть уже перешифрована новым ключом. Пробуем
                    # текущий ключ, и только затем останавливаемся.
                    if old_key:
                        try:
                            plain = decrypt_secret(obj.secret)
                        except MailSecretKeyError:
                            raise CommandError(
                                f'{label} pk={obj.pk}: секрет не '
                                'расшифровывается ни старым, ни текущим '
                                'ключом; команда остановлена, данные не '
                                'изменены',
                            ) from error
                    else:
                        raise CommandError(
                            f'{label} pk={obj.pk}: секрет не '
                            f'расшифровывается текущим ключом ({error}); '
                            'команда остановлена, данные не изменены',
                        ) from error
                jobs.append((label, obj, plain, False))

        # Фаза 2 — запись: новый ключ уже проверен, старый — на этапе
        # расшифровки. Ошибка шифрования здесь означает смену ключа
        # между фазами; fail-closed.
        try:
            for label, obj, plain, legacy in jobs:
                token = encrypt_secret(plain)
                if legacy:
                    stats[label]['legacy'] += 1
                if token != obj.secret:
                    obj.secret = token
                    obj.save(update_fields=['secret', 'updated_at'])
                    stats[label]['reencrypted'] += 1
        except MailSecretKeyError as error:
            raise CommandError(
                f'Шифрование новым ключом не выполнено: {error}',
            ) from error

        for label, _model in SECRET_MODELS:
            row = stats[label]
            self.stdout.write(
                f'{label}: перешифровано {row["reencrypted"]} '
                f'(из них legacy-открытых: {row["legacy"]}); '
                f'всего в БД: {row["total"]}.'
            )
