"""Жизненный цикл раздела проекта: архив вместо удаления (§3.5).

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.5, §3.2 и §3.5:
у раздела есть состояние ``active``/``archived``, а физическое удаление
раздела запрещено при наличии документов и назначений — такое «удаление»
означает перевод в архив. Факты на архивный код остаются валидными: код
существовал, и приёмник спайна видит его в снимке К0-a с
``state="archived"``.

Модуль отдельный от ``projects.py``, чтобы им могли пользоваться и сервисы
структуры проекта (``project_structure``), и адаптеры (админка): обратный
импорт дал бы цикл (``projects`` → ``project_structure``).
"""

from storage.domain.models import Document, Section, SectionAssignment, User

from storage.domain.services.access import _ensure_content_manager
from storage.domain.services.common import logger

# Исход удаления раздела: физическое удаление либо перевод в архив.
SECTION_REMOVED = 'deleted'
SECTION_ARCHIVED = 'archived'


def mark_section_archived(section: Section) -> Section:
    """Переводит раздел в архив (идемпотентно, без проверки прав)."""
    if section.state != Section.STATE_ARCHIVED:
        section.state = Section.STATE_ARCHIVED
        section.save(update_fields=['state', 'updated_at'])
        logger.info("Раздел %s переведён в архив (state=archived)", section.code)
    return section


def archive_section(user: User, section: Section) -> Section:
    """Архивирует раздел проекта вместо удаления (§3.5).

    Раздел не исчезает из модели, а получает ``state='archived'``; снимок
    К0-a отдаёт его приёмнику той же строкой с изменённым состоянием.
    Идемпотентно: повторный вызов ничего не меняет.
    """
    _ensure_content_manager(user, section.project)
    return mark_section_archived(section)


def mark_section_active(section: Section) -> Section:
    """Возвращает раздел в работу (идемпотентно, без проверки прав)."""
    if section.state != Section.STATE_ACTIVE:
        section.state = Section.STATE_ACTIVE
        section.save(update_fields=['state', 'updated_at'])
        logger.info("Раздел %s возвращён из архива (state=active)", section.code)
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

    Возвращает ``SECTION_ARCHIVED`` либо ``SECTION_REMOVED``.
    """
    occupied = (
        Document.objects.filter(section=section).exists()
        or SectionAssignment.objects.filter(section=section).exists()
    )
    if occupied:
        mark_section_archived(section)
        return SECTION_ARCHIVED
    logger.info("Раздел %s удалён физически (документов и назначений нет)", section.code)
    section.delete()
    return SECTION_REMOVED


def delete_section(user: User, section: Section) -> str:
    """Удаляет раздел, соблюдая §3.5 «архив вместо удаления»."""
    _ensure_content_manager(user, section.project)
    return remove_section(section)
