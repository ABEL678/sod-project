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
# ``origin='preset'`` (подраздел приходит из предустановки, §3.2),
# ``canonical_mark=NULL`` (марки ГОСТ у подраздела нет). ``full_code`` — по
# общему правилу ``{base}-ИОС{N}``. ``state`` наследуется от раздела-владельца:
# у проекта с архивным ``ИОС`` подраздел не появляется активным (MINOR-1
# аудита 16.12.2026, §3.5 «архив — решение человека»).
#
# **Порядок строк (MAJOR-1 аудита 16.12.2026).** ``order`` — сплошной порядок
# в **плоском составе проекта**: подразделы стоят сразу за строкой своего
# раздела, ровно как в образце пресета К0-b (§3.3: у ПД и ПП ``ИОС`` — пятая
# строка пресета, подразделы — 6…11). Поэтому: ``order`` подраздела =
# ``order`` раздела ``ИОС`` + номер подраздела, а строки верхнего уровня после
# ``ИОС`` перенумеровываются подряд за подразделами (старт — ``order`` ИОС + 7).
# Без этого две области нумерации (1…6 и 6…11) пересекались бы, и плоский
# снимок К0-a (`order asc, code asc`) перемежал бы подразделы с чужими
# разделами. Перенумерация считается от текущего относительного порядка строк,
# а не прибавлением дельты: так шаг идемпотентен и не портит номера, если
# предыдущий прогон делала другая версия шага. Тот же расчёт делает
# развёртывание пресета/шаблона (``services.project_structure`` /
# ``services.project_templates``).
#
# Справочник подразделов **заморожен** ниже: миграция не должна менять
# результат, если справочник в коде пополнится (расширение справочника —
# решение владельца). Равенство замороженного перечня текущему
# ``PD_SECTIONS`` проверяет тест
# ``storage.tests.test_ios_subsection_rows.IosSubsectionMigrationTests``.
#
# **Идемпотентность.** Строка создаётся только если кода ещё нет у проекта:
# повторный прогон даёт «0 новых строк» и не перезаписывает факты существующей
# строки — имя, происхождение, состояние и ``full_code`` остаются как есть
# (переименование подраздела человеком не откатывается). Выравнивается только
# ``order`` подразделов и перенумерация строк верхнего уровня после ``ИОС``:
# это структурные поля, и шаг, запущенный поверх данных другой версии, обязан
# привести их к одному правилу, а не оставить пересечение нумерации.
#
# **Обратимость.** Reverse удаляет только строки подразделов ``ИОС``
# (``parent_code='ИОС'`` и код из замороженного перечня) и **только те, за
# которыми нет фактов**. «Факт» — любая ссылка на строку из других таблиц:
# документы (в том числе из корзины), папки хранения, назначения
# руководителей, правила почты и задания в цикле (``source_section`` /
# ``target_section``). Учитываются все пять, потому что иначе откат либо
# терял бы данные молча (``CASCADE`` у ``MailRule`` и ``Folder``), либо падал
# бы (``PROTECT`` у ``DesignTask`` и ``SectionAssignment``) — BLOCKER-1
# аудита 16.12.2026. Такие строки не удаляются, и миграция **явно** сообщает
# об отказе: в лог пишется ``WARNING`` с кодом строки и перечнем фактов, из-за
# которых строка сохранена (тихого удаления нет). Число удалённых строк теперь
# однозначно: каскадов на этом шаге не остаётся. Если у проекта удалены все
# шесть строк подразделов, порядок строк верхнего уровня возвращается к
# прежнему (перенумерация с ``order`` ИОС + 1); при частично сохранённых
# строках она не делается — в логе остаётся предупреждение (данные важнее
# косметики нумерации).
# Разделы верхнего уровня (``ИОС`` и остальные) не удаляются ни в одну
# сторону.

import logging

from django.db import migrations

logger = logging.getLogger(__name__)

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


def _renumber_top_level(Section, project_id, ios_order, start_order):
    """Перенумеровывает строки верхнего уровня после ``ИОС`` подряд.

    ``start_order`` — первая свободная позиция после строк подразделов
    (при создании подразделов: ``ios_order + 7``; при откате:
    ``ios_order + 1``). Номера выдаются по текущему относительному порядку
    строк, а не прибавлением дельты: так операция идемпотентна и не портит
    нумерацию, если предыдущий прогон делала другая версия шага.
    """
    pks = list(
        Section.objects.filter(
            project_id=project_id,
            parent_code__isnull=True,
            order__gt=ios_order,
        )
        .exclude(code=IOS_CODE)
        .order_by('order', 'code')
        .values_list('pk', flat=True)
    )
    for offset, pk in enumerate(pks):
        target = start_order + offset
        Section.objects.filter(pk=pk).exclude(order=target).update(order=target)
    return len(pks)


def backfill_ios_subsections(apps, schema_editor):
    """Добавляет строки подразделов ``ИОС`` в проекты, где их ещё нет.

    Идемпотентно: у проекта с уже созданными подразделами не появляется
    ни одной строки, факты существующих строк (``name``, ``origin``, ``state``,
    ``full_code``) не перезаписываются. Проекты без раздела ``ИОС`` (например,
    РД-пресеты) не затрагиваются: подразделы — часть раздела ``ИОС``, а не
    самостоятельный состав.

    ``order`` подраздела — продолжение порядка раздела-владельца (сплошной
    плоский порядок, §3.3); ``order`` существующих строк подразделов
    выравнивается по тому же правилу (это структурное поле, а не факт
    человека), а строки верхнего уровня после ``ИОС`` перенумеровываются
    подряд за подразделами. ``state`` новой строки — как у родителя.
    """
    Section = apps.get_model('storage', 'Section')
    Project = apps.get_model('storage', 'Project')

    # Родительские строки ``ИОС``: {project_id: (order, state)}.
    parents = {}
    for project_id, order, state in Section.objects.filter(
        code=IOS_CODE,
    ).values_list('project_id', 'order', 'state'):
        parents.setdefault(project_id, (order, state))
    project_ids = list(parents)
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
    touched = {}
    for project_id in project_ids:
        if project_id not in base_codes:
            # Раздел ссылается на несуществующий проект — не наш случай и не
            # повод падать: строку такого проекта создавать некуда.
            continue
        codes = existing_codes.get(project_id, set())
        parent_order, parent_state = parents[project_id]
        parent_order = int(parent_order or 0)
        created = 0
        for position, item in enumerate(FROZEN_IOS_SUBSECTIONS, start=1):
            if item['code'] in codes:
                continue
            created += 1
            pending.append(
                Section(
                    project_id=project_id,
                    code=item['code'],
                    full_code=_full_code(base_codes[project_id], item['code']),
                    name=item['name'],
                    order=parent_order + position,
                    parent_code=IOS_CODE,
                    origin='preset',
                    state=parent_state or 'active',
                    canonical_mark=None,
                )
            )
        touched[project_id] = (parent_order, created)

    if pending:
        Section.objects.bulk_create(pending)
    # Порядок существующих строк подразделов — по тому же правилу: строка,
    # созданная другой версией шага или вручную, встаёт на своё место.
    for project_id, (parent_order, created) in touched.items():
        aligned = 0
        for position, item in enumerate(FROZEN_IOS_SUBSECTIONS, start=1):
            target = parent_order + position
            aligned += Section.objects.filter(
                project_id=project_id,
                code=item['code'],
                parent_code=IOS_CODE,
            ).exclude(order=target).update(order=target)
        if created or aligned:
            # Строки верхнего уровня после ``ИОС`` — подряд за подразделами:
            # у самой строки ``ИОС`` порядок не меняется, пересечения областей
            # нумерации не остаётся.
            start_order = parent_order + len(FROZEN_IOS_SUBSECTIONS) + 1
            renumbered = _renumber_top_level(
                Section,
                project_id,
                parent_order,
                start_order,
            )
            logger.info(
                'Подразделы ИОС проекта %s: создано строк %s, порядок '
                'подразделов выровнен: %s, строк верхнего уровня после ИОС '
                'перенумеровано: %s (с %s)',
                project_id,
                created,
                aligned,
                renumbered,
                start_order,
            )
    return len(pending)


def _facts_by_section(apps, candidate_ids):
    """Ссылки на строки подразделов из других таблиц: {id: [вид факта, ...]}.

    Перечень полный: пять моделей ссылаются на ``Section``, и каждая по-своему
    реагирует на удаление строки (``Document``, ``Folder`` и ``MailRule`` —
    ``CASCADE`` с потерей данных; ``SectionAssignment`` и ``DesignTask`` —
    ``PROTECT`` с падением отката). ``DesignTaskTemplate`` ссылается через
    ``SET_NULL`` и данные не теряет, поэтому в перечень не входит.

    В результат попадают только сами кандидаты (строки подразделов): у задания
    второе поле ссылки — обычный раздел проекта, его роль в откате не важна.
    """
    facts = {}
    candidates = set(candidate_ids)

    def add(section_ids, label):
        for section_id in section_ids:
            if section_id in candidates:
                facts.setdefault(section_id, []).append(label)

    models = {name: apps.get_model('storage', name) for name in (
        'Document',
        'Folder',
        'SectionAssignment',
        'MailRule',
        'DesignTask',
    )}
    add(
        models['Document'].objects
        .filter(section_id__in=candidate_ids)
        .values_list('section_id', flat=True),
        'документы',
    )
    add(
        models['Folder'].objects
        .filter(section_id__in=candidate_ids)
        .values_list('section_id', flat=True),
        'папки',
    )
    add(
        models['SectionAssignment'].objects
        .filter(section_id__in=candidate_ids)
        .values_list('section_id', flat=True),
        'назначения руководителей',
    )
    add(
        models['MailRule'].objects
        .filter(section_id__in=candidate_ids)
        .values_list('section_id', flat=True),
        'правила почты',
    )
    # Задание цикла держится двумя полями: строка может быть как источником,
    # так и целью — проверяются оба.
    tasks = models['DesignTask'].objects.filter(
        source_section_id__in=candidate_ids,
    ).values_list('source_section_id', 'target_section_id')
    for source_id, target_id in tasks:
        add([source_id], 'задания цикла (раздел-источник)')
        add([target_id], 'задания цикла (раздел-цель)')
    add(
        models['DesignTask'].objects
        .filter(target_section_id__in=candidate_ids)
        .values_list('target_section_id', flat=True),
        'задания цикла (раздел-цель)',
    )
    return facts


def remove_ios_subsections(apps, schema_editor):
    """Убирает строки подразделов ``ИОС``, за которыми нет фактов.

    Удаляются только строки подразделов (``parent_code='ИОС'`` и код из
    замороженного перечня). Строки, на которые ссылаются документы, папки,
    назначения руководителей, правила почты или задания цикла, остаются:
    откат миграции не вправе стирать чужие данные (``CASCADE``) и не может
    снять ``PROTECT``. Отказ от удаления не тихий — по каждой сохранённой
    строке пишется ``WARNING`` с кодом и перечнем фактов, из-за которых она
    осталась. Разделы верхнего уровня и строки других кодов откат не трогает.

    Возвращает число удалённых строк самого раздела (без каскадов: у
    удаляемых строк фактов нет).
    """
    Section = apps.get_model('storage', 'Section')

    candidates = Section.objects.filter(
        parent_code=IOS_CODE,
        code__in=FROZEN_IOS_SUBSECTION_CODES,
    )
    candidate_ids = list(candidates.values_list('pk', flat=True))
    if not candidate_ids:
        return 0

    facts = _facts_by_section(apps, candidate_ids)
    deletable = [pk for pk in candidate_ids if pk not in facts]
    codes = dict(candidates.values_list('pk', 'code'))
    for section_id, labels in facts.items():
        logger.warning(
            'Откат 0060: строка подраздела %s (id=%s) сохранена — на неё '
            'ссылаются: %s. Удаление строки потеряло бы эти данные '
            '(CASCADE) или уронило бы откат (PROTECT)',
            codes.get(section_id),
            section_id,
            ', '.join(sorted(set(labels))),
        )
    if not deletable:
        return 0

    # Плоский порядок возвращается, только если у проекта ушли все шесть
    # строк: при частично сохранённых строках сдвиг дал бы пересечение с
    # оставшимися подразделами.
    by_project = {}
    for project_id, section_id in candidates.values_list('project_id', 'pk'):
        by_project.setdefault(project_id, {'total': 0, 'deleted': 0})
        by_project[project_id]['total'] += 1
        if section_id in deletable:
            by_project[project_id]['deleted'] += 1

    Section.objects.filter(pk__in=deletable).delete()
    for project_id, counts in by_project.items():
        parent_order = Section.objects.filter(
            project_id=project_id,
            code=IOS_CODE,
        ).values_list('order', flat=True).first()
        if parent_order is None:
            continue
        parent_order = int(parent_order or 0)
        if counts['deleted'] != counts['total']:
            logger.warning(
                'Откат 0060: порядок разделов проекта %s не возвращён — '
                'часть строк подразделов осталась (есть факты)',
                project_id,
            )
            continue
        _renumber_top_level(Section, project_id, parent_order, parent_order + 1)
    return len(deletable)


class Migration(migrations.Migration):

    dependencies = [
        ('storage', '0059_spine_external_id_registry'),
    ]

    operations = [
        migrations.RunPython(backfill_ios_subsections, remove_ios_subsections),
    ]
