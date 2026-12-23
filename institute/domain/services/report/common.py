"""Общие константы и форматирование ведомости сверки (S-34, FR-15).

Ведомость собирается из четырёх обязательных частей (ТЗ §8.6, FR-15):
1) исходные данные; 2) применённый инструмент; 3) результат; 4) список
непроверенного. Пустые состояния отражаются явными фразами (``*_EMPTY``),
недостающие значения — ``NO_DATA`` («нет данных»), без догадок.
"""

from __future__ import annotations

from django.utils import timezone

NO_DATA = 'нет данных'
REPORT_TITLE = 'Ведомость сверки'
REPORT_FORM_VERSION = '1.0'
REPORT_FORMATS = ('docx', 'xlsx', 'pdf')
REPORT_CONTENT_TYPES = {
    'docx': (
        'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
    ),
    'xlsx': (
        'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    ),
    'pdf': 'application/pdf',
}
RESULTS_EMPTY = 'Находок нет — результат сверки не сформирован.'
UNCHECKED_EMPTY = 'Непроверенных позиций нет.'
NO_TASKS = 'Задач сверки нет — исходные данные и инструмент отсутствуют.'
STEPS_EMPTY = 'Шаги скилла не зафиксированы.'
RUNS_EMPTY = (
    'Прогонов скилла нет — фактическая трасса исполнения не зафиксирована.'
)
DECISIONS_EMPTY = 'Решений человека нет.'
NO_ISSUE = 'не указано (задача без замечания-источника)'

#: Часть 1 «Исходные данные»: ключ → заголовок строки (порядок обязателен).
SOURCE_LABELS = (
    ('task', 'Задача сверки'),
    ('project', 'Проект'),
    ('document', 'Документ'),
    ('version', 'Версия'),
    ('issue', 'Замечание-источник'),
    ('issue_author', 'Автор замечания'),
    ('issue_date', 'Дата замечания'),
    ('issue_due', 'Срок ответа'),
    ('issue_answer', 'Ответ разработчика'),
    ('conditions', 'Условия'),
)
#: Часть 2 «Применённый инструмент»: ключ → заголовок строки.
TOOL_LABELS = (
    ('position', 'Должность'),
    ('skill', 'Скилл (версия)'),
    ('model_route', 'Модель (маршрут должности)'),
    ('tools', 'Инструменты (allowlist)'),
    ('policy_abstention', 'Политика абстенции'),
    ('policy_citation', 'Политика цитирования'),
    ('limits', 'Политика лимитов'),
    ('runs', 'Прогоны'),
    ('correlation', 'Корреляция'),
    ('model_actual', 'Модель (факт)'),
    ('provider', 'Провайдер (факт)'),
    ('time', 'Время'),
)

#: Человекочитаемые подписи машинных кодов абстенции/отказа (FR-5).
ABSTENTION_REASON_LABELS = {
    'quote_not_verbatim': 'цитата не дословна',
    'quote_not_in_parsed_version': 'цитата не найдена в разобранной версии',
    'quote_too_short': 'цитата слишком коротка',
    'model_abstained': 'модель воздержалась',
    'model_response_invalid': 'некорректный ответ модели',
    'verifier_unavailable': 'верификатор недоступен',
    'verifier_mismatch': 'расхождение сборщика и верификатора',
    'verifier_model_abstained': 'верификатор воздержался',
    'verifier_quote_not_verbatim': 'верификатор: цитата не дословна',
    'source_conflict': 'конфликт источников',
    'no_text_layer': 'нет текстового слоя',
    'no_text': 'нет текста',
    'no_relevant_fragment': 'релевантный фрагмент не найден',
    'ocr_noisy': 'шумный OCR',
    'citation_incomplete': 'неполная цитата',
    'task_budget_exceeded': 'превышен бюджет задачи',
    'task_time_exceeded': 'превышено время задачи',
    'llm_error': 'ошибка вызова LLM',
    'llm_limit_stopped': 'вызов LLM остановлен лимитом',
    'retrieval_failed': 'ошибка поиска по корпусу',
    'parsed_text_missing': 'текст версии не разобран',
    'manual_review': 'требуется проверка человеком',
}

#: Виды позиций списка непроверенного → подпись (часть 4).
UNCHECKED_KIND_LABELS = {
    'insufficient_data': 'Недостаточно данных',
    'manual_review': 'Ручная проверка',
    'missing_fields': 'Недостающие поля',
    'human_rejected': 'Отклонено человеком',
    'human_rework': 'На доработку',
    'task_not_completed': 'Задача не завершена',
    'task_error': 'Ошибка/отказ исполнения',
    'no_findings': 'Находка отсутствует',
    'unprocessed_issue': 'Замечание не обработано',
}


def fmt_dt(value) -> str:
    """Дата-время в локальной зоне, ``дд.мм.гггг чч:мм``; None → «нет данных»."""
    if value is None:
        return NO_DATA
    if timezone.is_aware(value):
        value = timezone.localtime(value)
    return value.strftime('%d.%m.%Y %H:%M')


def fmt_date(value) -> str:
    if value is None:
        return NO_DATA
    return value.strftime('%d.%m.%Y')


def user_label(user) -> str:
    """Человек для отчёта: полное имя или логин; None → «нет данных»."""
    if user is None:
        return NO_DATA
    name = (user.get_full_name() or user.username or '').strip()
    return name or NO_DATA


def text_or_no_data(value) -> str:
    text = str(value).strip() if value is not None else ''
    return text or NO_DATA


def flatten(value) -> str:
    """JSON-политика скилла → строка «ключ: значение; ...» (без догадок)."""
    if value is None or value == '' or value == [] or value == {}:
        return ''
    if isinstance(value, dict):
        return '; '.join(f'{key}: {flatten(item)}' for key, item in value.items())
    if isinstance(value, (list, tuple)):
        return ', '.join(flatten(item) for item in value)
    return str(value)


def reason_label(code) -> str:
    """Код причины абстенции → подпись с кодом; пустой код — честно «не указана»."""
    code = (code or '').strip()
    if not code:
        return 'причина не указана'
    base = code.split(':', 1)[0]
    label = ABSTENTION_REASON_LABELS.get(base)
    if label is None:
        return code
    if code != base:
        return f'{label} ({code})'
    return f'{label} ({code})'


def fmt_money(value) -> str:
    if value is None:
        return 'не задан'
    return f'{value:.2f}'
