"""Режимы доверия конвейера ИИ-задач (шаг 1.1).

Чистый домен (без Django-моделей). Guard режимов fail-closed: автопилот
(``auto``) разрешён только для вспомогательных видов задач из whitelist
``AUTO_ALLOWED_KINDS``; для проектных результатов максимум — ``semi``.
Расширение whitelist — только решением владельца.
"""

from django.core.exceptions import ValidationError

__all__ = [
    'BATCH_MODES',
    'TASK_KINDS',
    'PROJECT_RESULT_KINDS',
    'AUTO_ALLOWED_KINDS',
    'validate_batch_mode',
]

BATCH_MODES = frozenset({'manual', 'semi', 'auto'})
TASK_KINDS = frozenset({'graph_run', 'vor_generation', 'ai_check', 'report'})
PROJECT_RESULT_KINDS = frozenset({'graph_run', 'vor_generation', 'ai_check'})
AUTO_ALLOWED_KINDS = frozenset({'report'})  # расширение — только решением владельца


def validate_batch_mode(mode: str, kinds) -> None:
    """Проверить режим пакета и набор видов его задач.

    Порядок проверок (каждая — отдельный код ошибки):

    1. режим не из ``BATCH_MODES`` → ``batch_mode_invalid``;
    2. ``kinds`` пуст или есть вид вне ``TASK_KINDS`` → ``batch_kind_invalid``;
    3. режим ``auto`` и есть вид вне ``AUTO_ALLOWED_KINDS`` →
       ``batch_auto_kind_not_allowed`` (проектные задачи в автопилоте
       запрещены).
    """
    if mode not in BATCH_MODES:
        raise ValidationError(
            f'Неизвестный режим пакета: {mode!r}',
            code='batch_mode_invalid',
        )
    kinds = () if kinds is None else tuple(kinds)
    unknown = [kind for kind in kinds if kind not in TASK_KINDS]
    if not kinds or unknown:
        raise ValidationError(
            f'Недопустимый набор видов задач: {kinds!r}',
            code='batch_kind_invalid',
        )
    if mode == 'auto':
        disallowed = [kind for kind in kinds if kind not in AUTO_ALLOWED_KINDS]
        if disallowed:
            raise ValidationError(
                f'В автопилоте запрещены виды задач: {disallowed!r}',
                code='batch_auto_kind_not_allowed',
            )
