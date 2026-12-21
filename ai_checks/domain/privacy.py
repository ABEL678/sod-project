"""Приватность ответов LLM в БД (ТЗ FR-9, волна 0 S-03; решение D-10).

Сырые тексты ответов/резюме модели не хранятся ни в новых записях, ни в
уже сохранённых: RagQuery.answer удалён, GeneratedReport.payload не
содержит ключей summary/llm_summary. Допустимые метаданные — вопрос,
источники/цитаты, модель/провайдер, время, correlation_id, статус и
ссылка на LLMCallLog. Письменного исключения владельца по D-10 нет,
поэтому действует консервативный дефолт по ТЗ.

Резюме отчёта — транзиентный результат текущего запроса: показывается
пользователю в момент формирования, но в БД/логи не пишется (вариант A
исправления S-03). В истории, при повторном просмотре и в экспорте из БД
вместо текста — честная пометка REPORT_SUMMARY_NOT_STORED_NOTICE.
"""

from __future__ import annotations

# Единые честные тексты для UI/истории/экспорта: пользователь видит
# объяснение вместо пустоты, но не сырой ответ модели.
RAG_ANSWER_NOT_STORED_NOTICE = (
    'Текст ответа модели не хранится (FR-9). '
    'Сформируйте новый запрос, чтобы получить новый ответ.'
)
REPORT_SUMMARY_NOT_STORED_NOTICE = (
    'Текст резюме модели не хранится (FR-9); резюме доступно только '
    'в момент формирования отчёта.'
)

# Ключи payload отчёта, в которых ранее мог лежать сырой текст резюме.
# Это early-warning для тестов: миграция 0019_stop_storing_raw_llm_text
# держит СВОЮ замороженную копию кортежа (миграции не должны зависеть от
# изменяемого кода приложения); тест test_llm_privacy сверяет копию с этой
# константой, поэтому новый ключ сырого текста нельзя добавить, не
# обновив очистку в миграции.
REPORT_LLM_TEXT_KEYS = ('summary', 'llm_summary')

# Безопасные для UI подписи статуса вызова LLM (FR-9: только метаданные,
# без сырого error_message провайдера — как в истории RAG).
REPORT_LLM_STATUS_LABELS = {
    'ok': 'успешно',
    'error': 'ошибка вызова LLM',
    'stopped': 'остановлено лимитом',
}

# Коды LLMCallLog.stop_reason (llm_limits.*) → человекочитаемая причина.
REPORT_LLM_STOP_REASON_LABELS = {
    'cost_call': 'превышен лимит стоимости вызова',
    'cost_company': 'превышен суточный лимит стоимости компании',
    'cost_unknown': 'тариф модели неизвестен при заданном лимите стоимости',
    'duration_call': 'превышен лимит длительности вызова',
    'duration_company': 'превышен суточный лимит длительности компании',
    'invalid_limit': 'некорректный лимит в настройках',
}


def report_llm_display(llm_call) -> dict:
    """Безопасное представление статуса вызова отчёта для UI/истории.

    Возвращает ``{'code', 'label', 'reason', 'failed_reason'}``:

    - ``code`` — ``ok`` / ``error`` / ``stopped`` / ``invalid_limit``
      (для ``stopped`` с причиной ``invalid_limit`` показываем сам код);
    - ``label`` — человекочитаемый статус;
    - ``reason`` — причина останова из белого списка кодов ``stop_reason``;
    - ``failed_reason`` — почему резюме не сформировано (только для
      ``error``/``stopped``).

    Сырой ``error_message`` (у ``error`` это текст исключения провайдера)
    в представление не попадает — только коды и безопасные подписи.
    """
    if llm_call is None:
        return {
            'code': 'unknown',
            'label': 'вызов не записан',
            'reason': '',
            'failed_reason': '',
        }
    status = llm_call.status or ''
    stop_reason = llm_call.stop_reason or ''
    code = status or 'unknown'
    reason = REPORT_LLM_STOP_REASON_LABELS.get(stop_reason, '')
    if status == 'stopped':
        if stop_reason == 'invalid_limit':
            code = 'invalid_limit'
        if not reason:
            reason = 'вызов остановлен лимитом'
    if status == 'error':
        failed_reason = 'ошибка вызова LLM'
    elif status == 'stopped':
        failed_reason = reason
    else:
        failed_reason = ''
    return {
        'code': code,
        'label': REPORT_LLM_STATUS_LABELS.get(status, 'статус неизвестен'),
        'reason': reason,
        'failed_reason': failed_reason,
    }
