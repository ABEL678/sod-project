"""S-33 (MAJOR-3): статус привязки выдачи к аттестации S-35a (grandfathering).

Вынесено из ``institute.domain.models``, чтобы файл моделей оставался ≤800
строк; реэкспортируется из ``institute.domain.models``.
"""

from __future__ import annotations

from django.db import models


class GrantAttestationStatus(models.TextChoices):
    """``required`` — новая выдача: допуск только по EvalRun PASS на пару
    «провайдер + модель»; ``attested`` — выдана/аттестована после S-33
    (действует тот же EvalRun-контроль); ``grandfathered`` — действовавшая
    на момент миграции 0014 выдача: допуск по зафиксированному baseline
    (provider + primary/fallback model) без EvalRun, пока связка не изменилась;
    ``unattested`` — baseline установить нельзя (допуск закрыт до PASS).
    """

    REQUIRED = 'required', 'Требуется PASS S-35a'
    ATTESTED = 'attested', 'Аттестована (S-33)'
    GRANDFATHERED = 'grandfathered', 'Действует по baseline (grandfathering)'
    UNATTESTED = 'unattested', 'Baseline не установлен (допуск закрыт)'
