# С3 контракта спайна (docs/SPINE_CONTRACTS_K1_K5.md ред. 2.5, §3.2, §3.5):
# у раздела появляются поля факта, которые до этого снимок К0-a подставлял.
#
# Backfill обратим: forward заполняет ``state``/``origin`` и восстанавливает
# ``canonical_mark`` (по справочнику марок) и ``parent_code`` (для подразделов),
# reverse возвращает поля к состоянию «до С3» — признаков нет, связей нет.
#
# **Идемпотентность (MAJOR-4 аудита).** Data-шаг не затирает уже установленные
# значения: ``state``/``origin`` заполняются только там, где пусто, ``assigned_*``
# не трогаются вовсе. Повторный прогон backfill архив не снимает и провенанс не
# переписывает — «обнуление истории» прежней безусловной строкой
# ``Section.objects.update(state='active', origin='preset')`` устранено.
# Замечание о цикле: ``downgrade`` этой миграции УДАЛЯЕТ столбцы (обратный
# RunPython выполняется перед RemoveField), поэтому сам цикл 0058 → 0057 → 0058
# теряет архив и провенанс по определению откатa — на боевой базе такой цикл
# не выполняется.

from collections import defaultdict

from django.db import migrations, models
from django.db.models import Q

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
    обязан быть разделом **того же проекта** и сам быть **верхним уровнем**
    (MINOR-3 аудита: раньше параметр получал все коды проекта, и ``ИОС123``
    получал родителем подраздел ``ИОС12``). Точка и прочие нецифровые символы
    в хвосте исключены: ``ИОС1.1`` — это шифр тома (``Folder.code``), а не код
    подраздела, и связывать его с ``ИОС1`` нельзя. Берётся самый длинный
    подходящий родитель (при корректном ``top_level_codes`` он один).
    """
    if not code:
        return None
    for cut in range(len(code) - 1, 0, -1):
        parent, suffix = code[:cut], code[cut:]
        if parent in top_level_codes and all('0' <= char <= '9' for char in suffix):
            return parent
    return None


def _is_subsection_code(code, codes):
    """``code`` — подраздел другого кода того же проекта."""
    for other in codes:
        if other == code or not code.startswith(other):
            continue
        suffix = code[len(other):]
        if suffix and all('0' <= char <= '9' for char in suffix):
            return True
    return False


def backfill_sections(apps, schema_editor):
    """Заполняет поля факта для уже существующих разделов (идемпотентно).

    ``state``/``origin`` — признаки, которых до С3 не было: заполняются только
    пустые значения, уже установленные (архив, ручное происхождение) остаются
    как есть. ``assigned_by_label``/``assigned_at`` не трогаются вовсе: это
    признак задания ГИП (§3.7), восстанавливать его нечем, а стирать нельзя.
    """
    Section = apps.get_model('storage', 'Section')
    Section.objects.filter(Q(state__isnull=True) | Q(state='')).update(
        state='active',
    )
    Section.objects.filter(Q(origin__isnull=True) | Q(origin='')).update(
        origin='preset',
    )

    # Марка по справочнику: соответствие ищется по коду раздела; заполняется
    # только пустое поле — установленное значение не переписывается.
    for mark in FROZEN_CANONICAL_MARKS:
        Section.objects.filter(code=mark).filter(
            Q(canonical_mark__isnull=True) | Q(canonical_mark=''),
        ).update(canonical_mark=mark)

    rows = list(
        Section.objects.values('pk', 'project_id', 'code', 'parent_code'),
    )
    codes_by_project = defaultdict(set)
    for row in rows:
        codes_by_project[row['project_id']].add(row['code'])

    # Верхний уровень — коды, которые сами не являются подразделом другого
    # кода проекта: родителем подраздела может быть только он (MINOR-3).
    top_level_by_project = {
        project_id: {
            code for code in codes
            if not _is_subsection_code(code, codes)
        }
        for project_id, codes in codes_by_project.items()
    }

    pending = []
    for row in rows:
        if row.get('parent_code'):
            continue
        parent = subsection_parent(
            row['code'],
            top_level_by_project[row['project_id']],
        )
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
    """Откат backfill: поля возвращаются к состоянию «до С3».

    Выполняется перед ``RemoveField`` (обратный порядок операций), поэтому
    очистка столбцов всё равно следует сразу за ним: историю архива и
    провенанса цикл ``downgrade`` сохранить не может по определению откатa
    (см. шапку миграции). Возврат значений здесь — приведение строки к форме
    «до С3», а не обещание сохранить данные.
    """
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
