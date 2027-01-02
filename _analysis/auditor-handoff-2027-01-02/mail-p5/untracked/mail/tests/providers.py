"""Тестовые LLM-провайдеры почтового контура (P-5).

ScriptedProvider — детерминированные ответы без сети: JSON-строки,
dict, «сырой» текст или исключения. Используется тестами
классификации/очереди/дашборда; боевой путь — локальный адаптер
(mail.adapters.classify_llm), fake для команд — mail.adapters.fake_classify.
"""

from __future__ import annotations

import json

from ai_checks.ports.llm import LLMResponse


class ScriptedProvider:
    """Провайдер с заранее заданными ответами (без сети)."""

    name = 'scripted'
    model = 'scripted-1'

    def __init__(self, payloads: list, latency_ms: int = 7):
        self.payloads = list(payloads)
        self.latency_ms = latency_ms
        self.calls: list[dict] = []

    def complete(self, messages, *, model=None, json_mode=False):
        self.calls.append({
            'messages': messages,
            'model': model,
            'json_mode': json_mode,
        })
        payload = self.payloads.pop(0) if self.payloads else {
            'category': None, 'confidence': 0.0,
        }
        if isinstance(payload, Exception):
            raise payload
        text = (
            payload if isinstance(payload, str)
            else json.dumps(payload, ensure_ascii=False)
        )
        return LLMResponse(
            text=text,
            model=self.model,
            prompt_tokens=10,
            completion_tokens=5,
            latency_ms=self.latency_ms,
        )
