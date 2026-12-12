"""Область этапа выпуска: нормализация и сверка с составом проекта (С12).

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.5, §5.2 (поле
``section_scope``), §5.2.1 (правила валидации и выбранные коды ответа), §3.2
(``section.code`` — единственный допустимый код области), §3.5 (архив вместо
удаления: архивный код остаётся кодом проекта), §9 строка С12. Модуль вынесен
из ``spine_release_stages`` правилом репозитория «файл ≤ 800 строк»: правила
области — отдельная тема с своими кодами ответа, и держать их рядом с приёмом
этапа не обязательно.

Что такое область этапа. Этап может **сузить** свою область до части разделов
проекта, передав список кодов из К0-a (§5.2). Сужается область, а не словарь:
разделы по-прежнему создаются, переименовываются и архивируются только в СОД
(П1), ГИП лишь **ссылается** — отсюда и то, что в записи этапа лежит список
кодов, а не FK на ``Section`` (§9).

Ответы по §5.2.1 (каждый — про весь конверт, не про элемент):

===========================================  ===========================
ситуация                                      ответ
===========================================  ===========================
поля нет / ``null``                           ``None`` — этап по всем
                                             разделам (поведение ред. 2)
``[]``                                       :class:`ReleaseStageEmptyScope`
                                             → ``422``, ``empty_section_scope``
не строка / код >20 / список >200            :class:`ReleaseStageRejected`
                                             → ``422 payload_rejected``
кода нет в актуальном составе проекта         :class:`ReleaseStageUnknownSections`
                                             → ``409 state_conflict`` со списком
код есть, раздел в архиве                     ``200`` + замечание
                                             ``archived_section_in_scope``
дубли кодов                                  молчаливая дедупликация
===========================================  ===========================

Почему неизвестный код — ``409``, а не ``422``: тело синтаксически корректно,
строки ≤20 символов — валидные ``section.code``, а конфликт не в форме, а в
**факте** (в этом проекте такого раздела сейчас нет). ``422`` в контракте
занят необратимыми смыслами («схема не поддержана», «версия старее активной»),
а отсутствующий раздел — состояние **обратимое**: после добавления раздела в
СОД тот же самый конверт пройдёт. Молчаливое выбрасывание неизвестного кода
запрещено: ГИП считал бы ограничение применённым, а СОД его выбросил.
"""

from storage.domain.models import Section


class ReleaseStageRejected(ValueError):
    """Вход не соответствует схеме §5.2 → ``422 payload_rejected``."""


class ReleaseStageEmptyScope(ReleaseStageRejected):
    """``section_scope: []`` → ``422``, ``details.reason="empty_section_scope"``.

    Пустой список неотличим от «выпускаем ничего» и от «забыли передать»
    (§5.2.1); трактовка «как все разделы» опаснее — ГИП решил бы, что
    ограничение применено.
    """


class ReleaseStageUnknownSections(ValueError):
    """Кода нет в актуальном составе К0-a → ``409``, ``unknown_section_codes``.

    Доменное противоречие (§2.3): тело корректно, конфликт в факте. Держит
    **все** неизвестные коды, а не первый найденный, — заявка чинится одним
    шагом (§5.2.1).
    """

    def __init__(self, message, *, unknown_codes):
        super().__init__(message)
        self.unknown_codes = list(unknown_codes)


# Границы поля §5.2 дословно: коды ≤20 символов, элементов ≤200.
SECTION_CODE_MAX_LENGTH = 20
SECTION_SCOPE_MAX_ITEMS = 200

# ``details.reason`` конверта ошибок (§2.3, значение зафиксировано §5.2.1).
REASON_EMPTY_SECTION_SCOPE = 'empty_section_scope'

# Код замечания успешного ответа (§5.2.1): архивный раздел в области.
WARNING_ARCHIVED_SECTION = 'archived_section_in_scope'


def normalize_section_scope(value):
    """Нормализованная область этапа (§5.2, §5.2.1).

    ``None`` (поля нет или ``null``) — этап по **всем** разделам проекта, так
    что возвращается ``None``, а не ``[]``: «не объявил область» и «объявил
    пустую» — разные состояния, и второе запрещено.

    Проверки формы повторяют §5.2.1 дословно: не список, элемент не строка,
    код длиннее 20, список длиннее 200 — отказ ``422``; ``[]`` — отказ с
    ``details.reason="empty_section_scope"``. Дубли дедуплицируются молча, а
    результат **сортируется**: версия факта (§7.1) обязана зависеть от
    содержания области, а не от порядка, в котором ГИП перечислил коды
    («сортировка не значима», §5.2).
    """
    if value is None:
        return None
    if not isinstance(value, (list, tuple)):
        raise ReleaseStageRejected('section_scope: ожидался список кодов')
    if len(value) > SECTION_SCOPE_MAX_ITEMS:
        raise ReleaseStageRejected(
            f'section_scope: элементов {len(value)} больше '
            f'{SECTION_SCOPE_MAX_ITEMS} (§5.2)'
        )
    codes = set()
    for item in value:
        if not isinstance(item, str):
            raise ReleaseStageRejected(
                'section_scope: код раздела должен быть строкой (§5.2.1)'
            )
        code = item.strip()
        if not code:
            raise ReleaseStageRejected(
                'section_scope: пустая строка не является кодом раздела'
            )
        if len(code) > SECTION_CODE_MAX_LENGTH:
            raise ReleaseStageRejected(
                f'section_scope: код {code!r} длиннее '
                f'{SECTION_CODE_MAX_LENGTH} символов (§5.2.1)'
            )
        codes.add(code)
    if not codes:
        raise ReleaseStageEmptyScope(
            'section_scope: пустой список запрещён (§5.2.1) — не объявил '
            'область, передай null или не передавай поле'
        )
    return sorted(codes)


def validate_section_scope(project, scope):
    """Сверка области с актуальным составом К0-a — пакет С12 (§5.2.1).

    Возвращает список кодов, которые есть в проекте, но лежат в архиве, — для
    ``details.warnings[]`` успешного ответа. Неизвестные коды дают
    :class:`ReleaseStageUnknownSections` со **всем** списком.

    Сверка идёт по строкам ``Section`` проекта **без фильтра по ``state``**:
    архивный раздел код в проекте сохраняет (§3.5), поэтому он не «неизвестен»,
    а «в архиве» — разные ответы по §5.2.1 (``200`` + замечание против ``409``).
    Справочники ``PD_SECTION_CODES``/``RD_SECTION_CODES`` здесь не источник
    истины: они про пресеты и шире любого проекта (§3.3.1).
    """
    if scope is None:
        return []
    rows = dict(
        Section.objects
        .filter(project=project, code__in=scope)
        .values_list('code', 'state')
    )
    unknown = [code for code in scope if code not in rows]
    if unknown:
        raise ReleaseStageUnknownSections(
            'section_scope: кодов нет в актуальном составе проекта '
            f'{project.code}: {", ".join(unknown)} (§5.2.1)',
            unknown_codes=unknown,
        )
    return [
        code for code in scope
        if rows[code] == Section.STATE_ARCHIVED
    ]


def scope_warnings(archived_codes):
    """``details.warnings[]`` успешного ответа (§5.2.1).

    Единственное замечание контракта — ``archived_section_in_scope``: код в
    проекте есть (поэтому не ``409``), но раздел в архиве, и это почти
    наверняка ошибка планирования. Сами коды идут отдельным полем
    ``archived_section_codes``: по §5.2.1 замечание — строка перечня.
    """
    if not archived_codes:
        return []
    return [WARNING_ARCHIVED_SECTION]


__all__ = [
    'REASON_EMPTY_SECTION_SCOPE',
    'SECTION_CODE_MAX_LENGTH',
    'SECTION_SCOPE_MAX_ITEMS',
    'WARNING_ARCHIVED_SECTION',
    'ReleaseStageEmptyScope',
    'ReleaseStageRejected',
    'ReleaseStageUnknownSections',
    'normalize_section_scope',
    'scope_warnings',
    'validate_section_scope',
]
