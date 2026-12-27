"""Тесты опционального LLM-judge (волна 9, шаг 9.2).

Без ключа-разрешения ``AGENT_BUILDER_LLM_JUDGE_KEY`` реальный тест на
эталонных ответах помечается skipped (проверено явно, без вызова LLM).
Ветка «с ключом» проверяется только с fake-провайдером (подмена фабрики
``ai_checks``): реальный сетевой вызов в прогоне тестов не выполняется.
"""

import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from agent_builder.services.llm_judge import (
    JUDGE_KEY_ENV,
    JudgeParseError,
    JudgeUnavailableError,
    build_judge_messages,
    judge_answer,
    judge_available,
    parse_verdict,
)

#: Эталонные пары «вопрос — эталон — эквивалентный ответ» для реального judge.
REFERENCE_ANSWERS = (
    {'question': 'Сколько будет 2+2?', 'expected': '4', 'actual': 'Четыре.'},
    {
        'question': 'Назови столицу Франции.',
        'expected': 'Париж',
        'actual': 'Столица Франции — Париж.',
    },
    {
        'question': 'Скажи «готово» одним словом.',
        'expected': 'готово',
        'actual': 'Готово',
    },
)


class FakeProvider:
    """Fake-провайдер LLM: фиксирует вызов и отдаёт заданный текст."""

    name = 'fake'

    def __init__(self, text):
        self.text = text
        self.calls = []

    def complete(self, messages, *, model=None, json_mode=False):
        self.calls.append({
            'messages': [dict(item) for item in messages],
            'model': model,
            'json_mode': json_mode,
        })
        return SimpleNamespace(
            text=self.text, model=model or 'fake',
            prompt_tokens=1, completion_tokens=1,
        )


class StubProvider:
    """Подобие StubLLMProvider: без ключа провайдер не должен вызываться."""

    name = 'stub'

    def complete(self, messages, *, model=None, json_mode=False):
        raise AssertionError('StubLLMProvider не должен вызываться судьёй.')


class ReferenceJudgeTest(SimpleTestCase):
    """Опциональный прогон на эталонных ответах: только при ключе-разрешении."""

    def test_reference_answers_pass_real_judge(self):
        if not judge_available():
            self.skipTest(
                f'LLM-judge пропущен: не задан {JUDGE_KEY_ENV} '
                '(реальный вызов в CI не выполняется).',
            )
        for item in REFERENCE_ANSWERS:
            verdict = judge_answer(
                item['question'], item['expected'], item['actual'],
            )
            self.assertTrue(
                verdict.passed,
                f'{item["question"]}: {verdict.reason}',
            )


class JudgeGateTests(SimpleTestCase):
    def test_without_key_reference_test_is_skipped_and_no_llm_call(self):
        case = ReferenceJudgeTest('test_reference_answers_pass_real_judge')
        result = unittest.TestResult()
        with patch.dict(os.environ, {JUDGE_KEY_ENV: ''}, clear=False), \
                patch('ai_checks.adapters.llm_http.get_llm_provider') as factory:
            case.run(result)
        self.assertEqual(result.testsRun, 1)
        self.assertEqual(len(result.skipped), 1)
        self.assertEqual(result.failures, [])
        self.assertEqual(result.errors, [])
        factory.assert_not_called()

    def test_judge_available_reads_flag(self):
        self.assertFalse(judge_available({}))
        self.assertFalse(judge_available({JUDGE_KEY_ENV: '   '}))
        self.assertTrue(judge_available({JUDGE_KEY_ENV: '1'}))

    def test_with_key_gate_uses_ai_checks_provider_factory(self):
        # Ветка «с ключом» без сети: фабрика ai_checks подменена fake-провайдером.
        fake = FakeProvider(
            '{"verdict": "pass", "score": 1.0, "reason": "эквивалентно"}',
        )
        with patch.dict(os.environ, {JUDGE_KEY_ENV: 'test-key'}, clear=False), \
                patch(
                    'ai_checks.adapters.llm_http.get_llm_provider',
                    return_value=fake,
                ) as factory:
            self.assertTrue(judge_available())
            verdict = judge_answer(
                'Сколько будет 2+2?', '4', 'Четыре.', model='judge-model',
            )
        self.assertTrue(verdict.passed)
        self.assertEqual(verdict.score, 1.0)
        self.assertEqual(verdict.reason, 'эквивалентно')
        factory.assert_called_once_with(model='judge-model', company=None)
        call = fake.calls[0]
        self.assertTrue(call['json_mode'])
        self.assertEqual(call['model'], 'judge-model')
        self.assertEqual(
            [message['role'] for message in call['messages']],
            ['system', 'user'],
        )
        user_text = call['messages'][1]['content']
        self.assertIn('Сколько будет 2+2?', user_text)
        self.assertIn('Эталонный ответ:\n4', user_text)
        self.assertIn('Фактический ответ:\nЧетыре.', user_text)

    def test_real_call_not_possible_without_configured_provider(self):
        # Задан только флаг, но ai_checks вернул заглушку → понятная ошибка,
        # а не парсинг ответа заглушки и не сетевой вызов.
        with patch(
            'ai_checks.adapters.llm_http.get_llm_provider',
            return_value=StubProvider(),
        ):
            with self.assertRaises(JudgeUnavailableError):
                judge_answer('q', 'эталон', 'ответ')


class FakeJudgeTests(SimpleTestCase):
    def test_fake_judge_pass(self):
        fake = FakeProvider('{"verdict": "pass", "score": 1, "reason": "ok"}')
        verdict = judge_answer('q', 'эталон', 'ответ', provider=fake)
        self.assertTrue(verdict.passed)
        self.assertEqual(verdict.score, 1.0)
        self.assertEqual(len(fake.calls), 1)

    def test_fake_judge_fail_in_code_fence(self):
        fake = FakeProvider(
            '```json\n{"verdict": "fail", "score": 0.2, "reason": "неполно"}\n```',
        )
        verdict = judge_answer('q', 'эталон', 'ответ', provider=fake)
        self.assertFalse(verdict.passed)
        self.assertEqual(verdict.score, 0.2)
        self.assertEqual(verdict.reason, 'неполно')

    def test_parse_verdict_accepts_passed_boolean(self):
        verdict = parse_verdict('{"passed": true, "reason": "совпадает"}')
        self.assertTrue(verdict.passed)
        self.assertIsNone(verdict.score)
        self.assertEqual(verdict.reason, 'совпадает')

    def test_parse_verdict_rejects_bad_payloads(self):
        for text in (
            'не json',
            '[]',
            '{"verdict": "maybe"}',
            '{"reason": "нет решения"}',
            '{"verdict": "pass", "score": 2}',
            '{"verdict": "pass", "score": true}',
        ):
            with self.subTest(text=text):
                with self.assertRaises(JudgeParseError):
                    parse_verdict(text)

    def test_build_judge_messages_contains_all_parts(self):
        messages = build_judge_messages('вопрос', 'эталон', 'ответ')
        self.assertEqual(len(messages), 2)
        self.assertEqual(messages[0]['role'], 'system')
        for part in ('вопрос', 'эталон', 'ответ'):
            self.assertIn(part, messages[1]['content'])
