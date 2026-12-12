# Подразделы ИОС становятся настоящими записями раздела проекта
# (решение владельца 14.12.2026; контракт спайна `docs/SPINE_CONTRACTS_K1_K5.md`
# ред. 2.5, §3.2/§3.3).
#
# **Что было.** Образец пресета К0-b отдаёт подразделы раздела ``ИОС``
# отдельными строками (``ИОС1``…``ИОС6``, ``parent_code='ИОС'``), а в проекте
# под них создавались только папки хранения (``{base}-ИОС{N}`` и том
# ``{base}-ИОС{N}.K``) — строк ``Section`` не было, поэтому снимок К0-a этих
# кодов не содержал, и приёмник ГИП по §3.4 обязан был счесть шесть строк
# архивными.
#
# **Что делает этот шаг.** Обратимый data-шаг: для каждого проекта, где есть
# раздел ``ИОС`` и где подразделы ещё не созданы, добавляется шесть строк
# ``Section`` — код по схеме ``subsection_code`` (``ИОС`` + номер подраздела,
# без точки), полное наименование по ПП № 87, ``parent_code='ИОС'``,
# ``order`` — порядок внутри раздела (1…6), ``origin='preset'`` (подраздел
# приходит из предустановки, §3.2), ``canonical_mark=NULL`` (марки ГОСТ у
# подраздела нет). ``full_code`` — по общему правилу ``{base}-ИОС{N}``.
#
# Справочник подразделов **заморожен** ниже: миграция не должна менять
# результат, если справочник в коде пополнится (расширение справочника —
# решение владельца). Равенство замороженного перечня текущему
# ``PD_SECTIONS`` проверяет тест
# ``storage.tests.test_ios_subsection_rows.IosSubsectionMigrationTests``.
#
# **Идемпотентность.** Строка создаётся только если кода ещё нет у проекта:
# повторный прогон даёт «0 новых строк» и ничего не перезаписывает
# (имя/порядок/происхождение существующей строки остаются как есть —
# переименование подраздела человеком не откатывается).
#
# **Обратимость.** Reverse удаляет только строки подразделов ``ИОС``
# (``parent_code='ИОС'`` и код из замороженного перечня) и **только те, за
# которыми нет фактов**: строки с документами (в том числе из корзины) и с
# назначениями руководителей не удаляются — иначе CASCADE унёс бы историю
# документов, а PROTECT уронил бы откат миграции. Разделы верхнего уровня
# (``ИОС`` и остальные) не затрагиваются ни в одну сторону.

from django.db import migrations

IOS_CODE = 'ИОС'

# Замороженная копия справочника подразделов: `PD_SECTIONS`, элемент `ИОС`,
# ключ `subsections` (`storage/domain/project_templates.py`). Код подраздела —
# производная (`ИОС` + номер без точки), но записан явно: миграция не
# импортирует домен и не должна зависеть от его правок.
FROZEN_IOS_SUBSECTIONS = (
    {
        'number': '5.1',
        'code': 'ИОС1',
        'name': 'Подраздел 5.1. Система электроснабжения',
    },
    {
        'number': '5.2',
        'code': 'ИОС2',
        'name': 'Подраздел 5.2. Система водоснабжения',
    },
    {
        'number': '5.3',
        'code': 'ИОС3',
        'name': 'Подраздел 5.3. Система водоотведения',
    },
    {
        'number': '5.4',
        'code': 'ИОС4',
        'name': (
            'Подраздел 5.4. Отопление, вентиляция и кондиционирование '
            'воздуха, тепловые сети'
        ),
    },
    {
        'number': '5.5',
        'code': 'ИОС5',
        'name': 'Подраздел 5.5. Сети связи',
    },
    {
        'number': '5.6',
        'code': 'ИОС6',
        'name': 'Подраздел 5.6. Система газоснабжения',
    },
)

FROZEN_IOS_SUBSECTION_CODES = tuple(
    item['code'] for item in FROZEN_IOS_SUBSECTIONS
)


def _full_code(base_code, code):
    """Шифр раздела по общему правилу ``generate_gost_code`` (без домена)."""
    parts = [
        (value or '').strip()
        for value in (base_code, code)
        if (value or '').strip()
    ]
    return '-'.join(parts)


def backfill_ios_subsections(apps, schema_editor):
    """Добавляет строки подразделов ``ИОС`` в проекты, где их ещё нет.

    Идемпотентно: у проекта с уже созданными подразделами не появляется
    ни одной строки, существующие строки не перезаписываются. Проекты без
    раздела ``ИОС`` (например, РД-пресеты) не затрагиваются: подразделы —
    часть раздела ``ИОС``, а не самостоятельный состав.
    """
    Section = apps.get_model('storage', 'Section')
    Project = apps.get_model('storage', 'Project')

    # Проекты с разделом ИОС: только у них есть подразделы, которые
    # отсутствуют. `distinct` — на случай дублей строки ИОС (уникальность
    # (project, code) это и так исключает, но выборка не должна зависеть от неё).
    project_ids = list(
        Section.objects.filter(code=IOS_CODE)
        .values_list('project_id', flat=True)
        .distinct()
    )
    if not project_ids:
        return 0

    base_codes = {
        row['pk']: row['base_code']
        for row in Project.objects.filter(pk__in=project_ids).values(
            'pk', 'base_code',
        )
    }
    existing_codes = {}
    for project_id, code in Section.objects.filter(
        project_id__in=project_ids,
    ).values_list('project_id', 'code'):
        existing_codes.setdefault(project_id, set()).add(code)

    pending = []
    for project_id in project_ids:
        if project_id not in base_codes:
            # Раздел ссылается на несуществующий проект — не наш случай и не
            # повод падать: строку такого проекта создавать некуда.
            continue
        codes = existing_codes.get(project_id, set())
        for position, item in enumerate(FROZEN_IOS_SUBSECTIONS, start=1):
            if item['code'] in codes:
                continue
            pending.append(
                Section(
                    project_id=project_id,
                    code=item['code'],
                    full_code=_full_code(base_codes[project_id], item['code']),
                    name=item['name'],
                    order=position,
                    parent_code=IOS_CODE,
                    origin='preset',
                    state='active',
                    canonical_mark=None,
                )
            )
    if not pending:
        return 0
    Section.objects.bulk_create(pending)
    return len(pending)


def remove_ios_subsections(apps, schema_editor):
    """Убирает строки подразделов ``ИОС``, за которыми нет фактов.

    Удаляются только строки подразделов (``parent_code='ИОС'`` и код из
    замороженного перечня). Строки, на которые ссылаются документы или
    назначения руководителей, остаются: откат миграции не вправе стирать
    историю документов (CASCADE) и не может снять PROTECT. Разделы верхнего
    уровня и строки других кодов откат не трогает.
    """
    Section = apps.get_model('storage', 'Section')
    Document = apps.get_model('storage', 'Document')
    SectionAssignment = apps.get_model('storage', 'SectionAssignment')

    candidates = Section.objects.filter(
        parent_code=IOS_CODE,
        code__in=FROZEN_IOS_SUBSECTION_CODES,
    )
    candidate_ids = list(candidates.values_list('pk', flat=True))
    if not candidate_ids:
        return 0

    busy = set(
        Document.objects.filter(section_id__in=candidate_ids)
        .values_list('section_id', flat=True)
    )
    busy |= set(
        SectionAssignment.objects.filter(section_id__in=candidate_ids)
        .values_list('section_id', flat=True)
    )
    deletable = [pk for pk in candidate_ids if pk not in busy]
    if not deletable:
        return 0
    deleted = Section.objects.filter(pk__in=deletable).delete()[0]
    return deleted


class Migration(migrations.Migration):

    dependencies = [
        ('storage', '0059_spine_external_id_registry'),
    ]

    operations = [
        migrations.RunPython(backfill_ios_subsections, remove_ios_subsections),
    ]
