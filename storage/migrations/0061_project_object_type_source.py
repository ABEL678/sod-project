# Признак «тип объекта задан ГИП» у проекта (контракт спайна
# `docs/SPINE_CONTRACTS_K1_K5.md` ред. 2.5, §3.1/§3.7; пакет С14).
#
# **Зачем поле.** С 2.3 тип объекта проекта — правда СОД: его задаёт человек в
# СОД, ГИП получает значение pull'ом (К0-a) и своего не диктует. Единственное
# исключение — разовое задание сверху (§3.7): когда в СОД значения нет, ГИП
# вправе задать его одним вызовом. После применения значение живёт по правилам
# СОД, но помечается «задано ГИП», чтобы человек видел происхождение и не
# «исправлял» значение, приняв его за ошибку. Пометка видна в снимке К0-a полем
# `object_type_source` (§3.1) и снимается ручной правкой значения в СОД.
#
# **Схема.** Одно nullable-поле `Project.object_type_source`: `sod` — значение
# задано человеком в СОД (норма, значение по умолчанию), `gip` — разовым
# заданием ГИП, `NULL` — значения нет (`object_type IS NULL`). Поля «пара
# признаков задания» из оценки §9 (С14) в модели уже есть — это
# `Section.origin='assigned'` + `Section.assigned_by_label` / `assigned_at`
# (миграция 0058), поэтому здесь их добавлять не нужно: перечень `origin` тоже
# расширен там же.
#
# **Data-шаг.** У проектов без типа объекта признак не имеет смысла (он
# описывает происхождение значения, а не самого себя), поэтому `NULL`
# выставляется и для пустой строки: до С15 пустое значение в модели было
# возможно, а `object_type=''` в снимке запрещён (§3.1.1). Шаг идемпотентен и
# обратим: reverse возвращает `sod` тем строкам, где признак был снят, — то
# есть ровно исходное состояние (у всех существующих строк до этого шага
# действовало значение по умолчанию `sod`).
#
# Ноль изменений в поведении К0/К1–К5: поле только читается снимком К0-a
# (добавлено в его канонический JSON ⇒ меняет `payload_version` снимка, что и
# предусмотрено §3.1.1 «версия на факт»).

from django.db import migrations, models


def clear_source_without_value(apps, schema_editor):
    """Признак без значения — ``NULL`` (значения нет, источник не определён)."""
    Project = apps.get_model('storage', 'Project')
    Project.objects.filter(
        models.Q(object_type__isnull=True) | models.Q(object_type=''),
    ).update(object_type_source=None)


def restore_default_source(apps, schema_editor):
    """Обратный шаг: снятый признак возвращается к значению по умолчанию."""
    Project = apps.get_model('storage', 'Project')
    Project.objects.filter(object_type_source__isnull=True).update(
        object_type_source='sod',
    )


class Migration(migrations.Migration):

    dependencies = [
        ('storage', '0060_ios_subsection_sections'),
    ]

    operations = [
        migrations.AddField(
            model_name='project',
            name='object_type_source',
            field=models.CharField(
                blank=True,
                choices=[
                    ('sod', 'Задано в СОД'),
                    ('gip', 'Задано заданием ГИП'),
                ],
                default='sod',
                help_text='sod — человеком в СОД, gip — разовым заданием ГИП',
                max_length=10,
                null=True,
                verbose_name='Кем задан тип объекта',
            ),
        ),
        migrations.RunPython(
            clear_source_without_value,
            restore_default_source,
        ),
    ]
