"""Запись активного факта этапа и прежняя рамка (§5.3 шаг 2, §5.4).

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.5: §5.3 шаг 2
(upsert записи этапа: ``external_id``, ``name``, ``stage``, ``status``,
границы, ``section_scope``, версия и хеш факта) и §5.4 (переименование, смена
границ, статуса и области — версия **одной** записи, а не новый этап).

Модуль вынесен из ``spine_release_stages`` правилом репозитория «файл ≤ 800
строк» (AGENTS.md 1.4): правки по вердикту аудита С5 (M-1, диагностика «рамка
изменена после группировки») потребовали строк в приёме, а перезапись
реквизитов — отдельная тема: один ``save()``, ни запросов, ни решений.
"""


def apply_record(record, *, attributes, payload_version, payload_hash):
    """Записать активный факт этапа в тонкую запись (§5.3 шаг 2).

    Пишутся все реквизиты: переименование, смена границ, статуса и области —
    штатные версии одной записи (§5.4), а не новый этап. История версий
    остаётся в реестре (§7.2), здесь — только активный факт. Вех здесь нет:
    они живут строками (``spine_release_stage_milestones``), снимок удалён
    миграцией ``0063``.

    Возвращаются **прежние** плановые даты ``(start, end)`` — до перезаписи,
    то есть единственный момент, когда их ещё видно. По ним приём этапа
    отличает смену границ после группировки (§5.4): привязки циклов при этом
    не переотносится, но ГИП обязан увидеть замечание, а не тишину (M-1).
    ``None`` в элементах — дата в записи не была задана (этап без рамки, В1).
    """
    previous_frame = (record.planned_start_date, record.planned_end_date)
    record.name = attributes['name']
    record.stage = attributes['stage']
    record.status = attributes['status']
    record.planned_start_date = attributes['planned_start_date']
    record.planned_end_date = attributes['planned_end_date']
    record.actual_start_date = attributes['actual_start_date']
    record.actual_end_date = attributes['actual_end_date']
    record.created_by_label = attributes['created_by_label']
    record.approved_at = attributes['approved_at']
    record.section_scope = attributes['section_scope']
    record.goal_candidate = attributes['goal_candidate']
    record.notified_by_owner = attributes['notified_by_owner']
    record.payload_version = payload_version
    record.payload_hash = payload_hash
    record.save()
    return previous_frame


__all__ = ['apply_record']
