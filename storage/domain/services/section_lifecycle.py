"""Жизненный цикл раздела проекта: архив вместо удаления (§3.5).

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.5, §3.2 и §3.5:
у раздела есть состояние ``active``/``archived``, а физическое удаление
раздела запрещено при наличии документов и назначений — такое «удаление»
означает перевод в архив. Факты на архивный код остаются валидными: код
существовал, и приёмник спайна видит его в снимке К0-a с
``state="archived"``.

**Подразделы разделяются судьбу своего раздела-владельца** (правка по
аудиту 16.12.2026, MAJOR-2). Подраздел — строка того же проекта с
``parent_code``, указывающим на код верхнего уровня, поэтому «архив раздела
``ИОС`` без подразделов» давал бы в К0-a дочерние строки под архивным
родителем, а «физическое удаление ``ИОС``» — висячие ``parent_code``. Правило:

* архивация раздела верхнего уровня архивирует и его подразделы;
* возврат раздела в работу возвращает и его подразделы (подраздел —
  структурная строка, отдельного решения об архиве у неё нет);
* физическое удаление раздела с подразделами не выполняется — операция
  переводится в архив (иначе ``parent_code`` стал бы ссылкой в пустоту);
* раздел-подраздел (у самого ``parent_code`` не пуст) вложенных строк не
  имеет, поэтому каскад глубже одного уровня не идёт.

Модуль отдельный от ``projects.py``, чтобы им могли пользоваться и сервисы
структуры проекта (``project_structure``), и адаптеры (админка): обратный
импорт дал бы цикл (``projects`` → ``project_structure``).
"""

from django.utils import timezone

from storage.domain.models import Document, Section, SectionAssignment, User

from storage.domain.services.access import _ensure_content_manager
from storage.domain.services.common import logger

# Исход удаления раздела: физическое удаление либо перевод в архив.
SECTION_REMOVED = 'deleted'
SECTION_ARCHIVED = 'archived'


def subsection_rows(section: Section):
    """Строки подразделов раздела-владельца (пусто для самого подраздела)."""
    if section.parent_code:
        return Section.objects.none()
    return Section.objects.filter(
        project_id=section.project_id,
        parent_code=section.code,
    )


def _set_subsection_states(section: Section, state: str) -> int:
    """Переводит подразделы раздела в ``state`` (каскад одного уровня).

    Возвращает число изменённых строк: 0 — у раздела нет подразделов или они
    уже в нужном состоянии (идемпотентность, как у самого раздела).
    """
    if section.parent_code:
        return 0
    changed = subsection_rows(section).exclude(state=state).update(
        state=state,
        updated_at=timezone.now(),
    )
    if changed:
        logger.info(
            "Подразделы раздела %s переведены в состояние %s: строк %s",
            section.code,
            state,
            changed,
        )
    return changed


def mark_section_archived(section: Section) -> Section:
    """Переводит раздел в архив (идемпотентно, без проверки прав)."""
    if section.state != Section.STATE_ARCHIVED:
        section.state = Section.STATE_ARCHIVED
        section.save(update_fields=['state', 'updated_at'])
        logger.info("Раздел %s переведён в архив (state=archived)", section.code)
    _set_subsection_states(section, Section.STATE_ARCHIVED)
    return section


def archive_section(user: User, section: Section) -> Section:
    """Архивирует раздел проекта вместо удаления (§3.5).

    Раздел не исчезает из модели, а получает ``state='archived'``; снимок
    К0-a отдаёт его приёмнику той же строкой с изменённым состоянием.
    Идемпотентно: повторный вызов ничего не меняет. Подразделы раздела
    уходят в архив вместе с ним (MAJOR-2 аудита 16.12.2026).
    """
    _ensure_content_manager(user, section.project)
    return mark_section_archived(section)


def mark_section_active(section: Section) -> Section:
    """Возвращает раздел в работу (идемпотентно, без проверки прав)."""
    if section.state != Section.STATE_ACTIVE:
        section.state = Section.STATE_ACTIVE
        section.save(update_fields=['state', 'updated_at'])
        logger.info("Раздел %s возвращён из архива (state=active)", section.code)
    _set_subsection_states(section, Section.STATE_ACTIVE)
    return section


def restore_section(user: User, section: Section) -> Section:
    """Возвращает архивный раздел в работу (обратный к ``archive_section``)."""
    _ensure_content_manager(user, section.project)
    return mark_section_active(section)


def remove_section(section: Section) -> str:
    """Удаление раздела с правилом §3.5 (без проверки прав).

    Контракт: «физическое удаление раздела запрещено при наличии документов и
    назначений — удаление = ``state='archived'``». Документы учитываются вместе
    с корзиной: ``Section`` → ``Document`` — `CASCADE`, поэтому физическое
    удаление раздела уничтожило бы и историю удалённых документов. Назначения
    держит `PROTECT` — удаление упало бы `ProtectedError`. Раздел без фактов
    удаляется физически: это законное удаление, его не ломаем.

    Раздел с подразделами (``parent_code`` указывает на его код) физически не
    удаляется: ``parent_code`` дочерних строк стал бы ссылкой в пустоту, а
    §3.2 такого состояния не описывает. Такое «удаление» тоже переводится в
    архив — вместе с подразделами (MAJOR-2 аудита 16.12.2026).

    Возвращает ``SECTION_ARCHIVED`` либо ``SECTION_REMOVED``.
    """
    occupied = (
        Document.objects.filter(section=section).exists()
        or SectionAssignment.objects.filter(section=section).exists()
    )
    if occupied:
        mark_section_archived(section)
        return SECTION_ARCHIVED
    if subsection_rows(section).exists():
        logger.info(
            "Раздел %s не удалён физически: у него есть подразделы — "
            "переведён в архив вместе с ними",
            section.code,
        )
        mark_section_archived(section)
        return SECTION_ARCHIVED
    logger.info("Раздел %s удалён физически (документов и назначений нет)", section.code)
    section.delete()
    return SECTION_REMOVED


def delete_section(user: User, section: Section) -> str:
    """Удаляет раздел, соблюдая §3.5 «архив вместо удаления»."""
    _ensure_content_manager(user, section.project)
    return remove_section(section)
