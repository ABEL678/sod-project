"""S-01: архитектурный линтер-тест — прямые вызовы LLM только через адаптеры.

Сканирует исходники репозитория (без тестов/миграций/виртуальных окружений):

- прямые HTTP-вызовы (httpx/requests/urllib/SDK провайдеров) допустимы
  только в слое адаптеров (``*/adapters/*``); LLM-трафик идёт через порт
  ``ai_checks.ports.llm.LLMProvider`` и реализующие его адаптеры;
- вызов ``.complete(`` допустим только в известных точках-потребителях
  порта (RAG/отчёт, классификация почты через адаптер, проба настроек);
- запись ``LLMCallLog`` — только через единый журнал
  ``ai_checks/domain/llm_journal.py``.
"""

from __future__ import annotations

import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

SKIP_PARTS = {
    'tests', 'migrations', '__pycache__', '.venv', 'venv', 'node_modules',
    '.worktree', '_analysis', 'ml_models', 'static', 'media', 'logs', '.git',
}

# Прямые HTTP-клиенты/конструкторы провайдеров/LLM SDK.
DIRECT_HTTP_CALL_PATTERNS = (
    re.compile(
        r'\bhttpx\.(?:Client|AsyncClient|post|get|request|stream|put|delete)'
        r'\s*\(',
    ),
    re.compile(
        r'\brequests\.(?:get|post|put|delete|patch|request|Session|session)'
        r'\s*\(',
    ),
    re.compile(r'\burlopen\s*\('),
    re.compile(
        r'\b(?:openai|anthropic)\.'
        r'(?:OpenAI|AzureOpenAI|Anthropic|Client)\s*\(',
    ),
    re.compile(r'\bChatOpenAI\s*\('),
    re.compile(r'\bgigachat\.GigaChat\s*\('),
)

# Импорт LLM-SDK вне адаптеров (сеть мимо порта).
LLM_SDK_IMPORT_PATTERNS = (
    re.compile(r'^\s*(?:import|from)\s+(?:openai|anthropic|gigachat)\b'),
    re.compile(r'^\s*(?:import|from)\s+langchain\w*\b'),
)

# Известные точки вызова порта LLM (домен/адаптер/проба настроек).
ALLOWED_COMPLETE_FILES = {
    'ai_checks/domain/llm_journal.py',
    'mail/adapters/classify_llm.py',
    'ai_checks/views_ai_settings.py',
    # Рантайм конструктора агентов: порт + запись LLMCallLog через record_call.
    'agent_builder/adapters/llm.py',
    # Опциональный LLM-judge (только при AGENT_BUILDER_LLM_JUDGE_KEY):
    # вызывает порт ai_checks, без прямого HTTP и SDK.
    'agent_builder/services/llm_judge.py',
}


def _is_skipped_part(part: str) -> bool:
    """Служебные каталоги и локальные worktree-копии не участвуют в линтере."""
    return part in SKIP_PARTS or part == '.dsh' or part.startswith('.dsh-')


def _repo_python_files():
    base = Path(settings.BASE_DIR)
    for path in sorted(base.rglob('*.py')):
        parts = path.relative_to(base).parts[:-1]
        if any(_is_skipped_part(part) for part in parts):
            continue
        yield path, path.relative_to(base).as_posix()


class LLMArchitectureTests(SimpleTestCase):
    def test_no_direct_http_llm_calls_outside_adapters(self):
        violations = []
        adapter_calls = 0
        for path, rel in _repo_python_files():
            text = path.read_text(encoding='utf-8')
            is_adapter = 'adapters' in rel.split('/')
            if is_adapter:
                if any(p.search(text) for p in DIRECT_HTTP_CALL_PATTERNS):
                    adapter_calls += 1
                continue
            for pattern in DIRECT_HTTP_CALL_PATTERNS:
                for match in pattern.finditer(text):
                    line = text.count('\n', 0, match.start()) + 1
                    violations.append(f'{rel}:{line}: {match.group(0)}')
            for pattern in LLM_SDK_IMPORT_PATTERNS:
                for match in pattern.finditer(text):
                    line = text.count('\n', 0, match.start()) + 1
                    violations.append(f'{rel}:{line}: {match.group(0).strip()}')
        self.assertEqual(
            violations, [],
            'Прямой HTTP/LLM-SDK вне адаптеров:\n' + '\n'.join(violations),
        )
        # Санити: сканер действительно видит HTTP-клиенты адаптеров.
        self.assertGreater(adapter_calls, 0)

    def test_complete_calls_only_in_known_port_consumers(self):
        found = set()
        for path, rel in _repo_python_files():
            text = path.read_text(encoding='utf-8')
            if re.search(r'\.complete\s*\(', text):
                found.add(rel)
        self.assertTrue(
            found <= ALLOWED_COMPLETE_FILES,
            f'Новые вызовы .complete( вне журнала/порта: '
            f'{sorted(found - ALLOWED_COMPLETE_FILES)}',
        )
        # RAG/отчёт идут через единый журнал; почта — через адаптер ретраев.
        self.assertIn('ai_checks/domain/llm_journal.py', found)
        self.assertIn('mail/adapters/classify_llm.py', found)

    def test_llm_call_log_written_only_via_journal_module(self):
        found = []
        for path, rel in _repo_python_files():
            text = path.read_text(encoding='utf-8')
            if 'LLMCallLog.objects.create(' in text:
                found.append(rel)
        self.assertEqual(found, ['ai_checks/domain/llm_journal.py'])
