# Правки по вердикту аудита `docs/audit/2026-12-15-outcome-override.md`
# (B-1, B-3). Миграция до этой правки не накатывалась ни на одну базу
# (dev проверен: переопределённых документов 0), поэтому правка внесена в
# файл на месте: нормализация старых строк обязана выполниться ДО
# AddConstraint, иначе на чужой базе с «переопределением без автора/причины»
# накат упал бы посреди релиза.

from django.conf import settings
from django.db import migrations, models


def _normalise_outcome_override(apps, schema_editor):
    """B-3: привести уже существующие строки к новому инварианту.

    Полное переопределение (непустое обоснование, время и автор) —
    дополняем снимком имени автора, чтобы пометка пережила удаление
    пользователя. Неполное (ставилось в обход сервиса через admin/shell) —
    снимаем целиком: переопределение без обоснования/автора/времени не
    является оформленным случаем, и после наката его всё равно нельзя
    было бы сохранить. Обратной функции нет: восстановить нечем, а решение
    «снять, а не выдумывать причину» принято осознанно.
    """
    Document = apps.get_model('storage', 'Document')
    User = apps.get_model(*settings.AUTH_USER_MODEL.split('.'))
    for document in Document.objects.filter(outcome_override=True).iterator():
        author = None
        if document.outcome_override_by_id:
            author = User.objects.filter(
                pk=document.outcome_override_by_id,
            ).first()
        name = (document.outcome_override_by_name or '').strip()
        if author is not None and not name:
            name = (
                '{0} {1}'.format(author.first_name, author.last_name).strip()
                or getattr(author, 'username', '')
                or ''
            )[:255]
        complete = (
            bool((document.outcome_override_text or '').strip())
            and document.outcome_override_at is not None
            and (author is not None or bool(name))
        )
        if complete:
            if name and name != document.outcome_override_by_name:
                document.outcome_override_by_name = name
                document.save(update_fields=['outcome_override_by_name'])
            continue
        document.outcome_override = False
        document.outcome_override_by = None
        document.outcome_override_at = None
        document.outcome_override_text = ''
        document.outcome_override_by_name = ''
        document.save(update_fields=[
            'outcome_override',
            'outcome_override_by',
            'outcome_override_at',
            'outcome_override_text',
            'outcome_override_by_name',
        ])


class Migration(migrations.Migration):

    dependencies = [
        ('storage', '0072_sheet_registry_modes'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='document',
            name='outcome_override_by_name',
            field=models.CharField(
                blank=True,
                default='',
                max_length=255,
                verbose_name='Кто переопределил итог (имя на момент переопределения)',
            ),
        ),
        migrations.RunPython(
            _normalise_outcome_override,
            migrations.RunPython.noop,
        ),
        migrations.AddConstraint(
            model_name='document',
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(outcome_override=False)
                    | (
                        models.Q(outcome_override_text__gt='')
                        & models.Q(outcome_override_at__isnull=False)
                        & (
                            models.Q(outcome_override_by__isnull=False)
                            | ~models.Q(outcome_override_by_name='')
                        )
                    )
                ),
                name='document_outcome_override_requires_reason',
            ),
        ),
    ]
