"""Раннер golden set доменного рантайма (волна 9, шаг 9.1).

Сценарии — данные в ``golden_scenarios.json``: граф, вход, сценарий ответов
LLM (реплики агента), результаты инструментов, решения человека и ожидаемая
траектория/итог. Раннер исполняет сценарий доменным ``RuntimeEngine`` с
fake-LLM и fake-инструментами (только stdlib: без сети, БД и реальных пауз),
сравнивает фактические поля с ожидаемыми и возвращает результат с перечнем
расхождений (``mismatches``), не бросая исключение на несовпадении.

Формат ожиданий (ключи ``expected``; отсутствующий ключ не проверяется):

* ``status``, ``error_code``, ``error_limit`` — терминальный статус, код
  ошибки и лимит из ``StepOutcome.details`` (для ``budget_exceeded``);
* ``llm_calls`` — число вызовов fake-LLM; ``tool_calls`` — последовательность
  имён инструментов (каждая попытка — отдельный вызов), ``tool_attempts`` —
  число попыток в записях ``tool_results``, ``tool_errors`` — коды ошибок;
* ``output``, ``answer`` — итог запуска и ``vars.answer``;
* ``handoffs`` — число передач работы, ``human_decisions`` — решения человека,
  ``guardrail_rules`` — сработавшие правила, ``visited_nodes`` — узлы,
  завершившиеся событием ``node.finished`` (порядок событий).

Если движок запросит реплику LLM или результат инструмента сверх заданных
сценарием, раннер падает с ``AssertionError`` (лишний вызов — не совпадение).
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from types import SimpleNamespace

from agent_builder.domain.runtime import RuntimeEngine, apply_human_decision

SCENARIOS_PATH = Path(__file__).with_name('golden_scenarios.json')
MAX_DRIVER_STEPS = 200

#: Допустимые ключи ожиданий сценария (опечатка в данных — ошибка, не пропуск).
EXPECTED_KEYS = frozenset({
    'status', 'error_code', 'error_limit', 'llm_calls', 'tool_calls',
    'tool_attempts', 'tool_errors', 'output', 'answer', 'handoffs',
    'human_decisions', 'guardrail_rules', 'visited_nodes',
})


class GoldenScenarioError(ValueError):
    """Некорректные данные golden-сценария (неизвестный ключ ожидания и т.п.)."""


class _Clock:
    """Управляемые часы: ``now`` в секундах, ``advance(ms)`` двигает время."""

    def __init__(self, start=0.0):
        self.now = float(start)

    def __call__(self):
        return self.now

    def advance(self, ms):
        self.now += float(ms) / 1000.0


class _FakeLLM:
    """Очередь реплик LLM из данных сценария; двигает часы на latency_ms."""

    def __init__(self, spec, clock):
        self._spec = spec or {}
        self._clock = clock
        self._replies = list(self._spec.get('replies') or [])
        self.tokens = list(self._spec.get('tokens') or [10, 5])
        self.cost = self._spec.get('cost')
        self.latency_ms = int(self._spec.get('latency_ms') or 10)
        self.calls = []

    def __call__(self, messages, *, model, json_mode):
        self.calls.append({'model': model, 'json_mode': json_mode})
        if not self._replies:
            raise AssertionError('golden: очередь ответов LLM исчерпана.')
        reply = self._replies.pop(0)
        if isinstance(reply, str):
            reply = {'text': reply}
        if reply.get('error'):
            error = RuntimeError(reply.get('message') or 'LLM error')
            error.code = reply['error']
            raise error
        self._clock.advance(int(reply.get('latency_ms', self.latency_ms)))
        tokens = reply.get('tokens') or self.tokens
        return SimpleNamespace(
            text=reply.get('text', ''),
            model=reply.get('model') or model or 'fake-model',
            prompt_tokens=int(tokens[0]),
            completion_tokens=int(tokens[1]),
            cost_estimate=reply.get('cost', self.cost),
        )


class _FakeTools:
    """Очереди результатов инструментов из данных сценария."""

    def __init__(self, tool_latency_ms, tools, clock):
        self._results = {
            item['name']: list(item.get('results') or [])
            for item in (tools or [])
        }
        self._tool_latency_ms = int(tool_latency_ms or 0)
        self._clock = clock
        self.calls = []

    def __call__(self, name, arguments, timeout_ms):
        self.calls.append({
            'name': name,
            'arguments': copy.deepcopy(arguments),
            'timeout_ms': timeout_ms,
        })
        queue = self._results.get(name)
        if not queue:
            raise AssertionError(
                f'golden: неожиданный вызов инструмента {name!r}.',
            )
        spec = queue.pop(0)
        if self._tool_latency_ms:
            self._clock.advance(self._tool_latency_ms)
        if spec.get('raise'):
            error_type = {'TimeoutError': TimeoutError}.get(
                spec['raise'], RuntimeError,
            )
            raise error_type(spec.get('message') or spec['raise'])
        return SimpleNamespace(
            ok=bool(spec.get('ok', True)),
            output=spec.get('output'),
            error_code=spec.get('error_code') or '',
            error_message=spec.get('error_message') or '',
            duration_ms=int(spec.get('duration_ms') or 0),
            transient=bool(spec.get('transient', False)),
        )


def load_scenarios(path=None):
    """Загрузить сценарии golden set (JSON-массив)."""
    source = Path(path) if path is not None else SCENARIOS_PATH
    data = json.loads(source.read_text(encoding='utf-8'))
    if isinstance(data, dict):
        data = data.get('scenarios')
    if not isinstance(data, list):
        raise GoldenScenarioError(
            'golden_scenarios.json: ожидается список сценариев (scenarios).',
        )
    return data


def _drive(engine, state, decisions, max_driver_steps):
    """Крутить ``engine.step`` до терминального исхода/решения человека."""
    events = []
    limit = None
    for _ in range(max_driver_steps):
        outcome = engine.step(state)
        events.extend(outcome.events)
        state = outcome.state
        if outcome.kind == 'continue':
            continue
        if outcome.kind == 'paused_human' and decisions:
            limit = None
            state = apply_human_decision(state, decisions.pop(0))
            if state.get('status') == 'running':
                continue
        if outcome.kind != 'paused_human':
            limit = outcome.details.get('limit')
        return state, events, limit
    raise AssertionError('golden: превышен предел шагов драйвера.')


def run_case(scenario, case, *, max_driver_steps=MAX_DRIVER_STEPS):
    """Исполнить один вариант сценария и сравнить с ожиданиями."""
    expected = case.get('expected') or {}
    unknown = sorted(set(expected) - EXPECTED_KEYS)
    if unknown:
        raise GoldenScenarioError(
            f'{scenario.get("id")}/{case.get("id")}: неизвестные ключи '
            f'ожиданий: {", ".join(unknown)}.',
        )
    clock = _Clock()
    llm = _FakeLLM(case.get('llm') or {}, clock)
    tools = _FakeTools(case.get('tool_latency_ms'), case.get('tools'), clock)
    engine = RuntimeEngine(
        copy.deepcopy(scenario['graph']),
        llm_call=llm,
        tool_call=tools,
        clock=clock,
        sleep=lambda seconds: clock.advance(seconds * 1000),
        tool_specs=case.get('tool_specs') or {},
    )
    state = engine.start(copy.deepcopy(case.get('input') or {}))
    state, events, limit = _drive(
        engine, state, list(case.get('decisions') or []), max_driver_steps,
    )
    results = state.get('tool_results') or []
    variables = state.get('vars') or {}
    actual = {
        'status': state.get('status'),
        'error_code': state.get('error_code') or '',
        'error_limit': limit,
        'llm_calls': len(llm.calls),
        'tool_calls': [call['name'] for call in tools.calls],
        'tool_attempts': [item.get('attempts') for item in results],
        'tool_errors': [
            item.get('error_code') for item in results if not item.get('ok')
        ],
        'output': state.get('output'),
        'answer': variables.get('answer'),
        'handoffs': len(state.get('handoffs') or []),
        'human_decisions': [
            item.get('decision') for item in state.get('human_decisions') or []
        ],
        'guardrail_rules': [
            event['payload'].get('rule') for event in events
            if event.get('type') == 'guardrail.triggered'
        ],
        'visited_nodes': [
            event.get('node_id') for event in events
            if event.get('type') == 'node.finished'
        ],
    }
    mismatches = []
    for key in sorted(expected):
        if actual.get(key) != expected[key]:
            mismatches.append({
                'field': key,
                'expected': expected[key],
                'actual': actual.get(key),
            })
    return {
        'scenario': scenario.get('id'),
        'case': case.get('id') or 'default',
        'passed': not mismatches,
        'mismatches': mismatches,
        'actual': actual,
    }


def run_scenario(scenario):
    """Исполнить все варианты сценария; вернуть общий результат."""
    cases = [run_case(scenario, case) for case in scenario.get('cases') or []]
    return {
        'scenario': scenario.get('id'),
        'passed': bool(cases) and all(case['passed'] for case in cases),
        'cases': cases,
    }


def run_golden_set(scenarios=None):
    """Прогнать весь golden set (или переданный список) и вернуть результаты."""
    items = load_scenarios() if scenarios is None else scenarios
    return [run_scenario(scenario) for scenario in items]


def failures(results):
    """Строки-описания расхождений по результатам ``run_golden_set``."""
    lines = []
    for scenario in results:
        for case in scenario['cases']:
            for mismatch in case['mismatches']:
                lines.append(
                    f'{scenario["scenario"]}/{case["case"]}: '
                    f'{mismatch["field"]}: ожидалось '
                    f'{mismatch["expected"]!r}, получено {mismatch["actual"]!r}.',
                )
    return lines
