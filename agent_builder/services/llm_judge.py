"""Опциональная оценка ответов LLM-judge (волна 9, шаг 9.2).

LLM-judge — необязательная проверка качества ответов агента: судья-модель
сравнивает фактический ответ с эталоном по смыслу (формулировки могут
отличаться). В CI не запускается: тест с реальным вызовом выполняется только
при явно заданном ключе-разрешении ``AGENT_BUILDER_LLM_JUDGE_KEY``
(см. :func:`judge_available`); без него тест помечается skipped.

Сам вызов идёт через существующий провайдер ``ai_checks`` — фабрику
``ai_checks.adapters.llm_http.get_llm_provider`` (системная конфигурация:
``AI_GIGACHAT_AUTH_KEY`` и т.п.). Ключ-разрешение в провайдера НЕ
передаётся: он только включает опциональный тест. Если фабрика вернула
заглушку ``StubLLMProvider`` — judge недоступен (:class:`JudgeUnavailableError`).

Ответ судьи — JSON-объект::

    {"verdict": "pass" | "fail", "score": 0..1, "reason": "..."}

Тексты промптов и ответов здесь не журналируются и в БД не пишутся.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass

__all__ = [
    'JUDGE_KEY_ENV',
    'JudgeError',
    'JudgeUnavailableError',
    'JudgeParseError',
    'JudgeVerdict',
    'judge_available',
    'build_judge_messages',
    'parse_verdict',
    'judge_answer',
]

#: Имя env-переменной-разрешения на реальный вызов LLM-judge (в CI не задаётся).
JUDGE_KEY_ENV = 'AGENT_BUILDER_LLM_JUDGE_KEY'

SYSTEM_PROMPT = (
    'Ты — судья качества ответов ИИ-агента. Сравни фактический ответ с эталоном '
    'по смыслу (формулировки могут отличаться; учитывай полноту и отсутствие '
    'фактических ошибок). Верни строго один JSON-объект без пояснений: '
    '{"verdict": "pass" или "fail", "score": число от 0 до 1, "reason": "кратко"}.'
)


class JudgeError(RuntimeError):
    """Базовая ошибка LLM-judge."""


class JudgeUnavailableError(JudgeError):
    """Judge недоступен: провайдер ИИ не настроен (StubLLMProvider)."""


class JudgeParseError(JudgeError):
    """Ответ судьи не соответствует формату JSON-вердикта."""


@dataclass(frozen=True)
class JudgeVerdict:
    """Вердикт судьи: ``passed`` — ответ эквивалентен эталону по смыслу."""

    passed: bool
    score: float | None = None
    reason: str = ''


def judge_available(environ=None):
    """Разрешён ли реальный вызов LLM-judge (задан ``AGENT_BUILDER_LLM_JUDGE_KEY``)."""
    source = os.environ if environ is None else environ
    return bool(str(source.get(JUDGE_KEY_ENV) or '').strip())


def build_judge_messages(question, expected, actual):
    """Сообщения судье: вопрос, эталонный и фактический ответы."""
    user = (
        'Вопрос:\n' + str(question)
        + '\n\nЭталонный ответ:\n' + str(expected)
        + '\n\nФактический ответ:\n' + str(actual)
        + '\n\nОцени, эквивалентен ли фактический ответ эталону по смыслу.'
    )
    return [
        {'role': 'system', 'content': SYSTEM_PROMPT},
        {'role': 'user', 'content': user},
    ]


def _strip_fences(raw):
    text = str(raw or '').strip()
    if text.startswith('```'):
        lines = text.splitlines()
        if lines and lines[0].strip().startswith('```'):
            lines = lines[1:]
        if lines and lines[-1].strip() == '```':
            lines = lines[:-1]
        text = '\n'.join(lines).strip()
    return text


def parse_verdict(text):
    """Разобрать JSON-вердикт судьи; ошибка формата → :class:`JudgeParseError`."""
    raw = _strip_fences(text)
    try:
        data = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise JudgeParseError('LLM-judge вернул не-JSON.') from exc
    if not isinstance(data, dict):
        raise JudgeParseError('LLM-judge вернул JSON не-объект.')
    verdict = data.get('verdict')
    if isinstance(verdict, str):
        normalized = verdict.strip().lower()
        if normalized in ('pass', 'passed', 'ok', 'yes'):
            passed = True
        elif normalized in ('fail', 'failed', 'no'):
            passed = False
        else:
            raise JudgeParseError(f'LLM-judge: неизвестный verdict {verdict!r}.')
    elif isinstance(data.get('passed'), bool):
        passed = data['passed']
    else:
        raise JudgeParseError('LLM-judge: в ответе нет verdict/passed.')
    score = data.get('score')
    if score is not None:
        if (
            isinstance(score, bool)
            or not isinstance(score, (int, float))
            or not 0 <= score <= 1
        ):
            raise JudgeParseError('LLM-judge: score должен быть числом 0..1.')
        score = float(score)
    reason = data.get('reason')
    return JudgeVerdict(
        passed=passed, score=score, reason='' if reason is None else str(reason),
    )


def judge_answer(question, expected, actual, *, provider=None, model=None, company=None):
    """Оценить ответ ``actual`` против эталона ``expected`` через LLM-judge.

    ``provider`` — готовый провайдер (для тестов/повторного использования);
    по умолчанию — фабрика ``ai_checks`` (``get_llm_provider``).
    """
    if provider is None:
        from ai_checks.adapters.llm_http import get_llm_provider

        provider = get_llm_provider(model=model, company=company)
    if getattr(provider, 'name', '') == 'stub':
        raise JudgeUnavailableError(
            'LLM-judge недоступен: ai_checks вернул StubLLMProvider '
            '(не настроен ключ провайдера ИИ).',
        )
    messages = build_judge_messages(question, expected, actual)
    response = provider.complete(messages, model=model, json_mode=True)
    return parse_verdict(getattr(response, 'text', '') or '')
