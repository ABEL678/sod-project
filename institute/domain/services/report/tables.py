"""Табличные строки ведомости сверки, общие для DOCX/XLSX/PDF (S-34).

Экспортёры получают готовые строки из одного места — содержание всех трёх
форматов совпадает (единый ``ReviewReport`` → одни и те же строки).
"""

from __future__ import annotations

SKILL_STEP_HEADERS = ('Шаг', 'Вид', 'Действие', 'Промпт', 'Инструменты', 'Цитаты')
RUN_STEP_HEADERS = ('Шаг', 'Статус', 'Модель', 'Провайдер', 'Время')
UNCHECKED_HEADERS = ('Задача', 'Тип', 'Объект', 'Причина', 'Недостающие поля')
SUMMARY_HEADERS = ('Показатель', 'Значение')


def summary_rows(report) -> list:
    summary = report.summary
    return [
        ('Задач сверки', str(summary.get('tasks', 0))),
        ('Находок всего', str(summary.get('findings', 0))),
        ('Машинный статус «Подтверждено»', str(summary.get('confirmed', 0))),
        ('Машинный статус «Не подтверждено»', str(summary.get('not_confirmed', 0))),
        (
            'Машинный статус «Недостаточно данных»',
            str(summary.get('insufficient_data', 0)),
        ),
        (
            'Находок с решением человека',
            str(summary.get('findings_with_decision', 0)),
        ),
        ('Записей в журнале решений', str(summary.get('decisions_total', 0))),
        ('Решений «Принято»', str(summary.get('accepted', 0))),
        ('Решений «Отклонено»', str(summary.get('rejected', 0))),
        ('Решений «На доработку»', str(summary.get('needs_rework', 0))),
        ('Непроверенных позиций', str(summary.get('unchecked', 0))),
    ]


def skill_step_rows(section) -> list:
    return [
        [
            step['step_id'], step['kind'], step['action'], step['prompt_ref'],
            step['tools'], step['requires_citations'],
        ]
        for step in section.skill_steps
    ]


def run_step_rows(section) -> list:
    return [
        [
            f'№{step["run_id"]} · {step["step_id"]}', step['status_label'],
            step['model'], step['provider'], step['time'],
        ]
        for step in section.run_steps
    ]


def unchecked_rows(report) -> list:
    rows = []
    for item in report.all_unchecked:
        task_cell = f'№{item.task_id}' if item.task_id else '—'
        rows.append([
            task_cell, item.kind_label, item.subject, item.reason,
            ', '.join(item.missing_fields) or '—',
        ])
    return rows


def finding_rows(view) -> list:
    """Часть 3 для одной находки: пары «поле — значение» (текстовые форматы)."""
    rows = [
        (
            'Машинный статус',
            f'{view["candidate_label"]} ({view["candidate_status"]})',
        ),
        (
            'Сигнал сборщика',
            f'{view["collector_label"]} ({view["collector_status"] or "—"})',
        ),
        (
            'Сигнал верификатора',
            f'{view["verifier_label"]} ({view["verifier_status"] or "—"})',
        ),
        ('Цитата', view['quote']),
        ('Документ НТД', view['norm_document']),
        ('Пункт НТД', view['norm_clause']),
        ('Редакция НТД', view['norm_revision']),
        ('Место', view['place']),
        ('SHA-256 фрагмента', view['fragment_hash']),
        ('Уверенность OCR', view['ocr_display']),
        ('Конфликты источников', view['conflicts_display']),
        ('Причина абстенции', view['abstention_label']),
        ('Сборщик', view['collector_text']),
        ('Верификатор', view['verifier_text']),
        ('Создана находка', view['created_at']),
    ]
    latest = view['latest_decision']
    if latest is None:
        rows.extend([
            ('Решение человека', 'решения нет'),
            ('Комментарий', '—'),
            ('Автор решения', '—'),
            ('Время решения', '—'),
        ])
    else:
        rows.extend([
            (
                'Решение человека',
                f'{latest["decision_label"]} ({latest["decision"]})',
            ),
            ('Комментарий', latest['comment'] or '—'),
            (
                'Автор решения',
                f'{latest["author"]} ({latest["author_role"]})',
            ),
            ('Время решения', latest['decided_at']),
        ])
    rows.append(('История решений', view['decision_history']))
    return rows
