"""Р20-v2: реестр листов — область строки (общий на документ / у версии).

Решение владельца от 16.12.2026 (дословно — в
``storage/domain/services/sheet_registry_policy.py``) требует три режима:

1. «На согласовании» — реестр общий на документ (``version`` пуст);
2. ранее утверждённый документ с изменениями — свой реестр у каждой версии;
3. «В работе» — реестр не ведётся, формы 9 и 10 не формируются.

Миграция: 1) добавляет ``DocumentSheet.version``; 2) заменяет общий
уникальный ключ ``(document, number)`` двумя частичными; 3) **не теряет
данные**: строки без версии остаются общим реестром документа, а история
изменений листов заранее утверждённых документов (только ``approved`` /
``archived``, только версии-изменения с номером больше первого) переносится
в реестр соответствующей версии — форма 10 продолжает читать те же номера.

Миграция **обратима**: обратный ход вливает реестры версий обратно в общий
реестр документа до возврата безусловного ключа ``(document, number)``.
Порядок наката на живой базе всё равно обязателен: **сначала** ``migrate``,
**потом** код (страница листов и форма 10 обращаются к колонке ``version``);
перед накатом — резервная копия БД.

На dev не накатывается — файл передаётся владельцу.
"""

import django.db.models.deletion
from django.db import migrations, models


def forward_per_version_registries(apps, schema_editor):
    """Переносит историю листов утверждённых документов в реестр версии.

    Только там, где по правилу владельца реестр **ведётся**:

    - состояние документа — ``approved``/``archived`` (ранее утверждён), иначе
      реестр общий на документ (``shared``) или не ведётся вовсе (``wip_*``);
    - версия — ``version_number > 1``, то есть версия-изменение: ровно то же
      условие, по которому область реестра выбирает
      ``sheet_registry_policy.version_registry_applies()``. Строки первой
      (утверждённой) версии остаются в общем реестре документа — это история
      согласования.

    Для этих версий строки общего реестра копируются в область версии, а
    записи изменения листа перенаправляются на копии: режим «свой реестр у
    каждой версии-изменения» начинает работать на существующих данных, ничего
    не теряя (общие строки документа не удаляются).
    """
    DocumentSheet = apps.get_model('storage', 'DocumentSheet')
    VersionSheetChange = apps.get_model('storage', 'VersionSheetChange')

    document_ids = set(
        VersionSheetChange.objects
        .filter(
            version__document__state__in=('approved', 'archived'),
            version__version_number__gt=1,
        )
        .values_list('version__document_id', flat=True)
        .distinct()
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
            .filter(
                version__document_id=document_id,
                version__version_number__gt=1,
            )
            .values_list('version_id', flat=True)
            .distinct()
        )
        for version_id in versions:
            # Идемпотентность: номера, уже заведённые в реестре этой версии,
            # переиспользуются, а не дублируются (частичный ключ
            # `uniq_version_sheet_number` иначе дал бы IntegrityError).
            by_number = {
                row.number: row
                for row in DocumentSheet.objects.filter(
                    document_id=document_id, version_id=version_id,
                )
            }
            for sheet in sheets:
                if sheet.number in by_number:
                    continue
                by_number[sheet.number] = DocumentSheet.objects.create(
                    document_id=document_id,
                    version_id=version_id,
                    number=sheet.number,
                    title=sheet.title,
                )
            for change in VersionSheetChange.objects.filter(
                version_id=version_id,
            ).select_related('sheet'):
                target = by_number.get(change.sheet.number)
                if target is None:
                    continue
                if change.sheet_id == target.pk:
                    continue
                change.sheet_id = target.pk
                change.save(update_fields=['sheet'])
        # Снимок «Всего листов в док.» уже стоит на строках формы 10; там, где
        # его нет, читатель возьмёт реестр версии — он только что заполнен.


def backward_document_registries(apps, schema_editor):
    """Обратный ход: реестры версий вливаются обратно в общий реестр.

    Миграция **обратима** (аудит R20-v2, M-2). Порядок важен: ``RunPython``
    откатывается первым, до возврата безусловного уникального ключа
    ``(document, number)``, поэтому:

    1. строки реестров версий возвращаются в общий реестр — та строка, у
       которой уже есть «двойник» без версии, ссылки получает двойник, а
       копия удаляется (сначала перенаправляем ``VersionSheetChange``, потом
       удаляем: FK объявлен ``RESTRICT``);
    2. строка без двойника просто теряет версию (``version_id = NULL``), данные
       листа не теряются;
    3. только после этого безусловный ключ ``(document, number)`` создаётся
       без конфликтов, а поле ``version`` удаляется.
    """
    DocumentSheet = apps.get_model('storage', 'DocumentSheet')
    VersionSheetChange = apps.get_model('storage', 'VersionSheetChange')

    copies = list(
        DocumentSheet.objects.exclude(version__isnull=True).order_by('pk'),
    )
    for copy in copies:
        original = (
            DocumentSheet.objects
            .filter(
                document_id=copy.document_id,
                version__isnull=True,
                number=copy.number,
            )
            .first()
        )
        if original is None:
            copy.version_id = None
            copy.save(update_fields=['version'])
            original = copy
        VersionSheetChange.objects.filter(sheet_id=copy.pk).update(
            sheet_id=original.pk,
        )
        if original.pk != copy.pk:
            copy.delete()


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
            backward_document_registries,
        ),
    ]
