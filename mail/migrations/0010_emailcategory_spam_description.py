"""Текст категории SPAM без упоминания удалённой роли «инженер ПДО».

Роль ``pdo`` удалена 10.12.2026 (решение владельца): почтовый контур
ведут сами сотрудники, выделенного оператора почты нет. Описание
категории SPAM в справочнике ``EmailCategory`` (сид — mail/0005) было
единственным пользовательским текстом, где роль названа по имени.
Миграция правит только описание; обновляется и мягко (update по коду),
и в обе стороны (обратная возвращает прежний текст).
"""

from django.db import migrations

OLD_DESCRIPTION = (
    'Нежелательная корреспонденция; скрытие — только человеком (ПДО).'
)
NEW_DESCRIPTION = (
    'Нежелательная корреспонденция; скрытие — только человеком '
    '(оператором почты).'
)


def _set_description(apps, old: str, new: str) -> None:
    EmailCategory = apps.get_model('mail', 'EmailCategory')
    EmailCategory.objects.filter(
        code='SPAM', description=old,
    ).update(description=new)


def forwards(apps, schema_editor):
    _set_description(apps, OLD_DESCRIPTION, NEW_DESCRIPTION)


def backwards(apps, schema_editor):
    _set_description(apps, NEW_DESCRIPTION, OLD_DESCRIPTION)


class Migration(migrations.Migration):

    dependencies = [
        ('mail', '0009_mailbox_imap_connection'),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
