# С3 контракта спайна (docs/SPINE_CONTRACTS_K1_K5.md ред. 2.5, §3.2, §3.5):
# у раздела появляются поля факта, которые до этого снимок К0-a подставлял.
#
# Backfill обратим: forward заполняет ``state``/``origin`` и восстанавливает
# ``canonical_mark`` (по справочнику марок) и ``parent_code`` (для подразделов),
# reverse возвращает поля к состоянию «до С3» — признаков нет, связей нет.

from collections import defaultdict

from django.db import migrations, models

# Замороженная копия марок ``CANONICAL_MARKS`` (storage/domain/project_templates.py)
# на редакцию 2.5 контракта: миграция не должна меняться, если справочник
# пополнится (расширение справочника — отдельное решение владельца). Равенство
# замороженного перечня текущему справочнику проверяет тест
# storage.tests.test_section_state.MigrationBackfillTests.
FROZEN_CANONICAL_MARKS = (
    'ГТ', 'ГП', 'АД', 'ПЖ', 'ТР', 'АС', 'АР', 'АИ', 'КЖ', 'КМ', 'КМД', 'КД',
    'КДД', 'ГР', 'АЗ', 'ЭС', 'ЭН', 'ЭМ', 'ЭО', 'ЭОМ', 'ЭВ', 'ЭК', 'НВ', 'НК',
    'НВК', 'ВК', 'СПО', 'ОВ', 'ВС', 'ПУ', 'ХС', 'ТМ', 'ТС', 'РТ', 'ПС', 'ОС',
    'ГСН', 'ГСВ', 'ТХ', 'ТК',
)


def subsection_parent(code, top_level_codes):
    """Код раздела-владельца для подраздела либо ``None``.

    Подраздел — это код вида ``<код родителя><номер>`` (``ИОС`` → ``ИОС1``,
    ``subsection_code`` в ``storage/domain/project_templates.py``). Родитель
    обязан быть разделом **того же проекта** и сам быть верхним уровнем.
    Точка и прочие нецифровые символы в хвосте исключены: ``ИОС1.1`` — это
    шифр тома (``Folder.code``), а не код подраздела, и связывать его с
    ``ИОС1`` нельзя. Берётся самый длинный подходящий родитель.
    """
    if not code:
        return None
    for cut in range(len(code) - 1, 0, -1):
        parent, suffix = code[:cut], code[cut:]
        if parent in top_level_codes and all('0' <= char <= '9' for char in suffix):
            return parent
    return None


def backfill_sections(apps, schema_editor):
    """Заполняет поля факта для уже существующих разделов.

    ``state``/``origin`` — признаки, которых до С3 не было: любая существующая
    строка активна, а провенанс «из предустановки» — единственный
    восстановимый факт (истории создания модель не хранила).
    """
    Section = apps.get_model('storage', 'Section')
    Section.objects.update(state='active', origin='preset')

    # Марка по справочнику: соответствие ищется по коду раздела.
    for mark in FROZEN_CANONICAL_MARKS:
        Section.objects.filter(code=mark).update(canonical_mark=mark)

    rows = list(Section.objects.values('pk', 'project_id', 'code'))
    codes_by_project = defaultdict(set)
    for row in rows:
        codes_by_project[row['project_id']].add(row['code'])

    pending = []
    for row in rows:
        parent = subsection_parent(row['code'], codes_by_project[row['project_id']])
        if parent is not None:
            row['parent_code'] = parent
            pending.append(row)
    if pending:
        # bulk_update не работает по values()-словарям: берём объекты по pk.
        objects = list(Section.objects.filter(pk__in=[row['pk'] for row in pending]))
        parents = {row['pk']: row['parent_code'] for row in pending}
        for section in objects:
            section.parent_code = parents[section.pk]
        Section.objects.bulk_update(objects, ['parent_code'])


def restore_sections(apps, schema_editor):
    """Откат backfill: поля возвращаются к состоянию «до С3»."""
    Section = apps.get_model('storage', 'Section')
    Section.objects.update(
        state='active',
        origin='preset',
        parent_code=None,
        canonical_mark=None,
        assigned_by_label=None,
        assigned_at=None,
    )


class Migration(migrations.Migration):

    dependencies = [
        ('storage', '0057_rename_project_stage_p_to_pd'),
    ]

    operations = [
        migrations.AddField(
            model_name='section',
            name='assigned_at',
            field=models.DateTimeField(blank=True, help_text="Только для origin='assigned'", null=True, verbose_name='Момент задания'),
        ),
        migrations.AddField(
            model_name='section',
            name='assigned_by_label',
            field=models.CharField(blank=True, help_text="Только для origin='assigned'", max_length=255, null=True, verbose_name='Кем задано (отображаемое имя)'),
        ),
        migrations.AddField(
            model_name='section',
            name='canonical_mark',
            field=models.CharField(blank=True, help_text='null — соответствия в CANONICAL_MARKS нет', max_length=10, null=True, verbose_name='Марка по ГОСТ Р 21.101-2026'),
        ),
        migrations.AddField(
            model_name='section',
            name='origin',
            field=models.CharField(choices=[('preset', 'Из предустановки'), ('manual', 'Добавлен в СОД вручную'), ('assigned', 'Заведён заданием ГИП')], default='preset', max_length=10, verbose_name='Происхождение'),
        ),
        migrations.AddField(
            model_name='section',
            name='parent_code',
            field=models.CharField(blank=True, help_text='Для подраздела — код раздела, внутри которого он лежит', max_length=20, null=True, verbose_name='Код раздела-владельца'),
        ),
        migrations.AddField(
            model_name='section',
            name='state',
            field=models.CharField(choices=[('active', 'Активен'), ('archived', 'В архиве')], default='active', max_length=10, verbose_name='Состояние'),
        ),
        migrations.AddField(
            model_name='section',
            name='updated_at',
            field=models.DateTimeField(auto_now=True, verbose_name='Изменён'),
        ),
        migrations.RunPython(backfill_sections, restore_sections),
    ]
