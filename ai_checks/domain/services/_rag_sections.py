"""Константы и разбор справки ИИ-поиска на блоки (S-21).

Выделено из ai_checks/domain/services.py; публичный API пакета —
ai_checks.domain.services.
"""

from __future__ import annotations

RAG_PROMPT_VERSION = 'rag-answer@4'

# UI-аудит (треб. 6.1): фраза при отсутствии информации в источниках.
RAG_NO_INFO_ANSWER = 'Нет информации в предоставленных источниках'

# Заголовки блоков справки ИИ-поиска (треб. 6.1/6.2) в порядке вывода.
RAG_REPORT_SECTIONS = (
    ('question', 'Вопрос'),
    ('answer', 'Ответ'),
    ('sources', 'Источники'),
    ('conclusions', 'Выводы'),
    ('recommendations', 'Рекомендации'),
)
_RAG_SECTION_HEADER_MAP = {
    'вопрос': 'question',
    'ответ': 'answer',
    'источники': 'sources',
    'выводы': 'conclusions',
    'рекомендации': 'recommendations',
}


def parse_rag_sections(answer: str) -> dict:
    """Разбор справки ИИ-поиска на блоки (треб. 6.1/6.2).

    LLM возвращает текст с заголовками «ВОПРОС:/ОТВЕТ:/ИСТОЧНИКИ:/
    ВЫВОДЫ:/РЕКОМЕНДАЦИИ:». Разбираем построчно (устойчиво к маркдауну —
    срезаем */, # и пробелы); нераспознанный текст до первого заголовка
    относится к блоку «Ответ». Если разбор не удался (старые записи
    истории, сбой LLM), всё уходит в «Ответ» — шаблон покажет как есть.
    """
    sections = {key: '' for key, _label in RAG_REPORT_SECTIONS}
    text = (answer or '').strip()
    if not text:
        return sections
    current = None
    for raw_line in text.splitlines():
        line = raw_line.strip().strip('*/# ').strip()
        header = None
        for prefix, key in _RAG_SECTION_HEADER_MAP.items():
            if line.lower().startswith(prefix + ':'):
                header = key
                line = line[len(prefix) + 1:].strip()
                break
        if header:
            current = header
            line = line.strip().strip('*/# ').strip()
            if line:
                sections[current] = (sections[current] + '\n' + line).strip()
            continue
        if current is None:
            current = 'answer'
        sections[current] = (sections[current] + '\n' + line).strip()
    return sections
