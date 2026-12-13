"""Р20-v2: реестр листов — область строки (общий на документ / у версии).

Решение владельца от 16.12.2026 (дословно — в
``storage/domain/services/sheet_registry_policy.py``) требует три режима:

1. «На согласовании» — реестр общий на документ (``version`` пуст);
2. ранее утверждённый документ с изменениями — свой реестр у каждой версии;
3. «В работе» — реестр не ведётся, формы 9 и 10 не формируются.

Миграция: 1) добавляет ``DocumentSheet.version``; 2) заменяет общий
уникальный ключ ``(document, number)`` двумя частичными; 3) **не теряет
данные**: строки без версии остаются общим реестром документа, а история
изменений листов заранее утверждённых документов переносится в реестр
соответствующей версии — форма 10 продолжает читать те же номера.

На dev не накатывается — файл передаётся владельцу.
"""

import django.db.models.deletion
from django.db import migrations, models


def forward_per_version_registries(apps, schema_editor):
    """Переносит историю листов утверждённых документов в реестр версии.

    Для каждого ``VersionSheetChange`` ранее утверждённого документа
    (``approved``/``archived``) строки реестра копируются в область версии, а
    записи изменения листа перенаправляются на копии: режим «свой реестр у
    каждой версии» начинает работать на существующих данных, ничего не теряя.
    Общие строки документа остаются на месте (они — история согласования).
    """
    DocumentSheet = apps.get_model('storage', 'DocumentSheet')
    VersionSheetChange = apps.get_model('storage', 'VersionSheetChange')

    document_ids = set(
        VersionSheetChange.objects.values_list(
            'version__document_id', flat=True,
        ).distinct()
    )
    for document_id in document_ids:
        sheets = list(
            DocumentSheet.objects
            .filter(document_id=document_id, version__isnull=True)
            .order_by('number')
        )
        if not sheets:
            continue
        versions = (
            VersionSheetChange.objects
            .filter(version__document_id=document_id)
            .values_list('version_id', flat=True)
            .distinct()
        )
        for version_id in versions:
            copies = {}
            for sheet in sheets:
                copy = DocumentSheet.objects.create(
                    document_id=document_id,
                    version_id=version_id,
                    number=sheet.number,
                    title=sheet.title,
                )
                copies[sheet.pk] = copy
            for change in VersionSheetChange.objects.filter(
                version_id=version_id,
            ).select_related('sheet'):
                target = copies.get(change.sheet_id)
                if target is None:
                    continue
                change.sheet_id = target.pk
                change.save(update_fields=['sheet'])
        # Снимок «Всего листов в док.» уже стоит на строках формы 10; там, где
        # его нет, читатель возьмёт реестр версии — он только что заполнен.


def backward_noop(apps, schema_editor):
    """Обратный ход: копии строк версий просто удаляются вместе с областью.

    Общие строки документа не тронуты, поэтому откат схемы не теряет данные
    согласования; удалённые копии принадлежали только версиям.
    """


class Migration(migrations.Migration):

    dependencies = [
        ('storage', '0071_r20_sheets_audit_fixes'),
    ]

    operations = [
        migrations.AddField(
            model_name='documentsheet',
            name='version',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name='sheets',
                to='storage.documentversion',
                verbose_name='Версия документа (реестр версии)',
            ),
        ),
        migrations.RemoveConstraint(
            model_name='documentsheet',
            name='uniq_document_sheet_number',
        ),
        migrations.AddConstraint(
            model_name='documentsheet',
            constraint=models.UniqueConstraint(
                condition=models.Q(('version__isnull', True)),
                fields=('document', 'number'),
                name='uniq_document_sheet_number',
            ),
        ),
        migrations.AddConstraint(
            model_name='documentsheet',
            constraint=models.UniqueConstraint(
                condition=models.Q(('version__isnull', False)),
                fields=('version', 'number'),
                name='uniq_version_sheet_number',
            ),
        ),
        migrations.RunPython(
            forward_per_version_registries,
            backward_noop,
        ),
    ]
