"""Fake-провайдер LLM-сортировки (P-5) — без сети, детерминированный.

Назначение (задание P-5): локальный прогон контрольного набора
(``manage.py run_mail_control_set --fake``) и тесты классификации —
без настоящей модели и без сети. Это НЕ замена боевому адаптеру
(``mail.adapters.classify_llm.LocalLLMClassifier``) и не оценка
качества модели: настоящий провайдер запускает владелец своей командой.

Поведение: подсчёт ключевых слов по категориям справочника в тексте
запроса (тема + тело письма), лучшая категория, уверенность из числа
совпадений. Нет совпадений — модель «не уверена» (category=null,
confidence=0.2): домен оставит письмо без подсказки. SPAM — такое же
предложение, как и любая другая категория (применяет только человек).

Контракт — ``ai_checks.ports.llm.LLMProvider``.
"""

from __future__ import annotations

import json

from ai_checks.ports.llm import LLMResponse

# Ключевые слова (нижний регистр, подстроки) — естественная лексика
# деловой переписки. Порядок кортежа — приоритет при равенстве очков.
FAKE_CATEGORY_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        'SPAM',
        (
            'акци', 'реклам', 'кредит', 'выигра', 'розыгрыш', 'рассылк',
            'скидк', 'подписк', 'заработ', 'спам',
        ),
    ),
    (
        'IRD_REQUEST',
        (
            'ирд', 'исходн', 'гпзу', 'разрешительн', 'исходные данные',
            'технические условия', ' тз ',
        ),
    ),
    (
        'REVIEW_REMARK',
        (
            'замечани', 'не согласова', 'экспертиз', 'отклонен',
            'исправ', 'доработ', 'не принято',
        ),
    ),
    (
        'DOC_DELIVERY',
        (
            'накладн', 'переда', 'акт ', 'комплект', 'трансмиттал',
            'передача документ', 'передаём документ',
        ),
    ),
    (
        'CONTRACT',
        (
            'договор', 'соглашени', 'согласован', 'контракт', 'счёт',
            'счет ', 'оплат', 'контрагент',
        ),
    ),
    (
        'INFO',
        (
            'уведомл', 'информац', 'приглаш', 'реквизит', 'напомина',
            'сообщаем', 'для сведения',
        ),
    ),
    (
        'TASK_REQUEST',
        (
            'рз ', 'рз №', 'поручен', 'прошу', 'просим', 'выполнить',
            'подготов', 'задани', 'требуется', 'провести',
        ),
    ),
)


class FakeMailClassifyProvider:
    """Детерминированный fake-провайдер классификации (офлайн, тесты)."""

    name = 'fake'
    model = 'fake-classify-1'

    def __init__(self, latency_ms: int = 5) -> None:
        self.latency_ms = latency_ms
        self.calls: list[dict] = []

    def complete(
        self,
        messages: list[dict],
        *,
        model: str | None = None,
        json_mode: bool = False,
    ) -> LLMResponse:
        self.calls.append({
            'messages': messages,
            'model': model,
            'json_mode': json_mode,
        })
        text = self._last_user_text(messages).lower()
        scores = {
            code: sum(text.count(keyword) for keyword in keywords)
            for code, keywords in FAKE_CATEGORY_KEYWORDS
        }
        best_code = None
        best_score = 0
        for code, _keywords in FAKE_CATEGORY_KEYWORDS:
            if scores.get(code, 0) > best_score:
                best_code, best_score = code, scores[code]
        if best_score == 0:
            payload = {'category': None, 'confidence': 0.2}
        else:
            payload = {
                'category': best_code,
                'confidence': round(min(0.6 + 0.1 * best_score, 0.95), 2),
            }
        return LLMResponse(
            text=json.dumps(payload, ensure_ascii=False),
            model=model or self.model,
            prompt_tokens=sum(
                len(str(message.get('content') or ''))
                for message in messages
            ),
            completion_tokens=len(json.dumps(payload)),
            latency_ms=self.latency_ms,
        )

    @staticmethod
    def _last_user_text(messages: list[dict]) -> str:
        for message in reversed(messages or []):
            if message.get('role') == 'user':
                return str(message.get('content') or '')
        return ''
