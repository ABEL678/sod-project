"""Тест полноты матрицы покрытия требований (волна 9, шаг 9.4).

Парсит ``openspec/changes/visual-agent-builder/specs/*/spec.md`` (все
``Requirement``/``Scenario`` пяти спек) и ``REQUIREMENTS_COVERAGE.md``: каждая
пара (спека, Requirement, Scenario) обязана иметь ровно одну строку матрицы с
допустимым статусом и непустым обоснованием; строк со статусом ``gap`` нет
(список непокрытых пуст), сводка в шапке матрицы совпадает с фактическим
подсчётом.
"""

import re
from collections import Counter
from pathlib import Path

from django.test import SimpleTestCase

BASE_DIR = Path(__file__).resolve().parents[2]
# Change архивирован 25.12.2026 (openspec/changes/archive/2026-12-25-visual-agent-builder);
# активного каталога больше нет — читаем спеки из архива.
_ACTIVE_SPECS_DIR = BASE_DIR / 'openspec' / 'changes' / 'visual-agent-builder' / 'specs'
_ARCHIVE_SPECS_DIR = (
    BASE_DIR / 'openspec' / 'changes' / 'archive' / '2026-12-25-visual-agent-builder' / 'specs'
)
SPECS_DIR = _ACTIVE_SPECS_DIR if _ACTIVE_SPECS_DIR.is_dir() else _ARCHIVE_SPECS_DIR
MATRIX_PATH = Path(__file__).resolve().with_name('REQUIREMENTS_COVERAGE.md')

SPEC_NAMES = (
    'agent-graph-model',
    'graph-runtime',
    'graph-validation',
    'run-observability',
    'visual-graph-editor',
)
STATUSES = ('covered', 'partial', 'manual', 'gap')
#: Ожидаемые итоги (меняются вместе со спеками и матрицей).
REQUIREMENT_TOTAL = 44
SCENARIO_TOTAL = 89

_REQUIREMENT_RE = re.compile(r'^### Requirement:\s*(.+?)\s*$')
_SCENARIO_RE = re.compile(r'^#### Scenario:\s*(.+?)\s*$')
_SUMMARY_RE = re.compile(
    r'\*\*(\d+) Requirement, (\d+) Scenario: covered — (\d+), partial — (\d+), '
    r'manual — (\d+), gap — (\d+)\.\*\*',
)
#: Признаки автоматического теста в колонке «Тест(ы) / сценарий».
_TEST_MARKERS = ('test_', '.test.', 'e2e/')


def parse_specs():
    """Вернуть список (спека, Requirement, Scenario) в порядке спек/файлов."""
    rows = []
    for spec_name in SPEC_NAMES:
        path = SPECS_DIR / spec_name / 'spec.md'
        requirement = None
        for line in path.read_text(encoding='utf-8').splitlines():
            match = _REQUIREMENT_RE.match(line)
            if match:
                requirement = match.group(1)
                continue
            match = _SCENARIO_RE.match(line)
            if match:
                if requirement is None:
                    raise AssertionError(
                        f'{spec_name}: Scenario без Requirement: {match.group(1)}',
                    )
                rows.append((spec_name, requirement, match.group(1)))
    return rows


def parse_matrix():
    """Вернуть строки матрицы (5 колонок) без шапки и разделителя."""
    rows = []
    for number, line in enumerate(
        MATRIX_PATH.read_text(encoding='utf-8').splitlines(), start=1,
    ):
        if not line.startswith('|'):
            continue
        cells = [cell.strip() for cell in line.strip().strip('|').split('|')]
        if cells[0] == 'Спека':
            continue
        if all(set(cell) <= {'-', ':'} for cell in cells):
            continue
        if len(cells) != 5:
            raise AssertionError(
                f'{MATRIX_PATH.name}:{number}: ожидается 5 колонок, '
                f'получено {len(cells)}.',
            )
        rows.append(cells)
    return rows


class RequirementsCoverageTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.spec_rows = parse_specs()
        cls.matrix_rows = parse_matrix()
        cls.spec_keys = [tuple(row) for row in cls.spec_rows]
        cls.matrix_keys = [(spec, req, scen) for spec, req, scen, _st, _ev in cls.matrix_rows]

    def test_spec_totals(self):
        requirements = {(spec, req) for spec, req, _scen in self.spec_rows}
        self.assertEqual(len(requirements), REQUIREMENT_TOTAL)
        self.assertEqual(len(self.spec_rows), SCENARIO_TOTAL)
        self.assertEqual({spec for spec, _req, _scen in self.spec_rows}, set(SPEC_NAMES))

    def test_matrix_has_exactly_one_row_per_scenario(self):
        self.assertEqual(len(self.matrix_keys), len(set(self.matrix_keys)), 'дубли строк матрицы')
        missing = [key for key in self.spec_keys if key not in set(self.matrix_keys)]
        extra = [key for key in self.matrix_keys if key not in set(self.spec_keys)]
        self.assertEqual(missing, [], f'сценарии спек без строки матрицы: {missing[:5]}')
        self.assertEqual(extra, [], f'строки матрицы вне спек: {extra[:5]}')
        self.assertEqual(len(self.matrix_keys), len(self.spec_rows))

    def test_every_requirement_is_covered(self):
        spec_requirements = {(spec, req) for spec, req, _scen in self.spec_rows}
        matrix_requirements = {(spec, req) for spec, req, _scen, _st, _ev in self.matrix_rows}
        self.assertEqual(matrix_requirements, spec_requirements)

    def test_statuses_and_evidence_are_valid(self):
        for spec, req, scen, status, evidence in self.matrix_rows:
            where = f'{spec} / {req} / {scen}'
            self.assertIn(status, STATUSES, where)
            self.assertTrue(evidence, f'{where}: пустое обоснование')
            if status in ('covered', 'partial'):
                self.assertTrue(
                    any(marker in evidence for marker in _TEST_MARKERS),
                    f'{where}: статус {status} без ссылки на тест',
                )
            if status in ('partial', 'manual'):
                self.assertIn('ручн', evidence.lower(), where)
            self.assertNotEqual(status, 'gap', f'{where}: непокрытый сценарий')

    def test_uncovered_list_is_empty(self):
        gaps = [
            (spec, req, scen)
            for spec, req, scen, status, _ev in self.matrix_rows
            if status == 'gap'
        ]
        self.assertEqual(gaps, [], f'непокрытые сценарии: {gaps}')
        counts = Counter(status for *_rest, status, _ev in self.matrix_rows)
        self.assertEqual(counts.get('gap', 0), 0)

    def test_summary_in_header_matches_actual_counts(self):
        text = MATRIX_PATH.read_text(encoding='utf-8')
        match = _SUMMARY_RE.search(text)
        self.assertIsNotNone(match, 'в шапке матрицы нет строки «Сводка: …»')
        requirements = {(spec, req) for spec, req, _scen in self.spec_rows}
        counts = Counter(status for *_rest, status, _ev in self.matrix_rows)
        self.assertEqual(
            tuple(int(value) for value in match.groups()),
            (
                len(requirements), len(self.spec_rows),
                counts.get('covered', 0), counts.get('partial', 0),
                counts.get('manual', 0), counts.get('gap', 0),
            ),
        )
