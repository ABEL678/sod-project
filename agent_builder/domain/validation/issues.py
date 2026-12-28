"""Замечания валидации: severity, коды, сериализуемые dataclass'ы."""

from __future__ import annotations

from dataclasses import dataclass

__all__ = [
    'ERROR', 'WARNING', 'ISSUE_CODES', 'ValidationIssue', 'ValidationResult',
    'error', 'warning',
]

ERROR = 'error'
WARNING = 'warning'

ISSUE_CODES = {
    'invalid_json': ERROR,
    'invalid_graph': ERROR,
    'unsupported_schema_version': ERROR,
    'unknown_node_type': ERROR,
    'unknown_mode': ERROR,
    'duplicate_node_id': ERROR,
    'invalid_edge': ERROR,
    'missing_start': ERROR,
    'multiple_start': ERROR,
    'missing_end': ERROR,
    'unreachable_node': ERROR,
    'edge_unknown_node': ERROR,
    'duplicate_edge': ERROR,
    'unbounded_cycle': ERROR,
    'missing_required_field': ERROR,
    'invalid_field': ERROR,
    'invalid_limit': ERROR,
    'secret_in_graph': ERROR,
    'missing_guardrail': ERROR,
    'missing_limit': WARNING,
    'token_budget_exceeded': WARNING,
    'unknown_key': WARNING,
}


@dataclass(frozen=True)
class ValidationIssue:
    """Одно замечание валидации (сериализуемое, неизменяемое)."""

    severity: str
    code: str
    message: str
    node_id: str | None = None
    path: str = ''
    edge_id: str | None = None
    nodes: tuple[str, ...] = ()
    suggestion: str | None = None

    def to_dict(self):
        data = {
            'severity': self.severity,
            'code': self.code,
            'message': self.message,
            'node_id': self.node_id,
            'path': self.path,
        }
        if self.edge_id is not None:
            data['edge_id'] = self.edge_id
        if self.nodes:
            data['nodes'] = list(self.nodes)
        if self.suggestion is not None:
            data['suggestion'] = self.suggestion
        return data


@dataclass(frozen=True)
class ValidationResult:
    """Результат валидации: замечания + блокирующие/неблокирующие срезы."""

    issues: tuple[ValidationIssue, ...] = ()

    @property
    def errors(self):
        return tuple(item for item in self.issues if item.severity == ERROR)

    @property
    def warnings(self):
        return tuple(item for item in self.issues if item.severity == WARNING)

    @property
    def is_valid(self):
        """Запуск разрешён: нет ни одной ошибки (предупреждения не блокируют)."""
        return not self.errors

    def to_dict(self):
        return {
            'is_valid': self.is_valid,
            'issues': [item.to_dict() for item in self.issues],
        }


def error(code, message, *, node_id=None, path='', edge_id=None, nodes=(),
          suggestion=None):
    return ValidationIssue(
        ERROR, code, message, node_id, path, edge_id, tuple(nodes), suggestion,
    )


def warning(code, message, *, node_id=None, path='', edge_id=None, nodes=(),
            suggestion=None):
    return ValidationIssue(
        WARNING, code, message, node_id, path, edge_id, tuple(nodes), suggestion,
    )
