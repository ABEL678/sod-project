"""К7 «Конструктор агентов»: scopes agent:read/write/run/resume (волна 2.1A).

Только choices: в ``ApiToken.Scope`` (TextChoices) добавлены четыре значения
для внешнего доступа ГИП-Ассистента к конструктору агентов. Поле
``ApiToken.scopes`` — ``JSONField`` без ``choices``, поэтому схема БД не
меняется: миграция фиксирует границу поставки (state-only, ``operations = []``),
накат и откат — no-op. Существующие значения и токены не затрагиваются.

Обратная миграция: удалить файл/откатить запись миграции (БД не менялась).
"""

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('external_api', '0001_api_token'),
    ]

    operations = []
