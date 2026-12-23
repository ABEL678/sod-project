"""S-33 тестовые фикстуры: реестр маршрутизации для синтетических моделей и
аттестация S-35a (валидный ``EvalRun`` PASS на замороженном синтетическом
наборе ``eval-routing-fixture.v1``).

Только тестовые вымышленные модели/набор; реальные данные S-43a и тарифы
не создаются. Каталог набора строится в %TEMP% один раз на процесс.
"""

from __future__ import annotations

import os
from pathlib import Path

from django.conf import settings

from institute.domain.eval_models import EvalRun
from institute.tests import eval_fixtures as fx

ROUTING_EVAL_REF = 'eval-routing-fixture.v1'
TEST_PROVIDER = 'gigachat'
TEST_MODELS = (
    'test-model-primary',
    'test-model-fallback',
    'test-model-verify',
    'test-model-primary-v2',
    'test-model-fallback-v2',
    'test-model-strong',
    'test-model-cheap',
    'test-model-fallback-foreign',
)
ACCURACY_METRICS = [
    {'id': 'ACC', 'metric': 'accuracy', 'comparator': 'gte', 'threshold': 0.8},
]

_CATALOG_DIR: str | None = None


def real_registry_entries() -> list[dict]:
    """Штатные записи реестра из settings (до override тестовыми моделями)."""
    return [
        dict(entry) for entry in getattr(settings, 'AI_LLM_ROUTING_REGISTRY', [])
        if not str(entry.get('model', '')).startswith('test-model-')
    ]


def routing_registry() -> list[dict]:
    """Реестр с тестовыми моделями (только для тестов)."""
    entries = real_registry_entries()
    for model in TEST_MODELS:
        entries.append({
            'provider': TEST_PROVIDER, 'model': model, 'residency': 'rf',
            'data_classes': ['green', 'yellow', 'red'],
        })
    return entries


def ensure_catalog() -> str:
    """Создать замороженный синтетический набор (в gitignored ``.cache`` воркера)."""
    global _CATALOG_DIR
    if _CATALOG_DIR is None:
        base = Path(settings.BASE_DIR) / '.cache' / 'institute-routing-eval-fixture'
        root = str(base / str(os.getpid()))
        Path(root).mkdir(parents=True, exist_ok=True)
        fx.build_catalog(
            root, eval_ref=ROUTING_EVAL_REF, cases=fx.ACCURACY_CASES,
            reference=fx.ACCURACY_REFERENCE, holdout_ids=fx.ACCURACY_IDS,
            metrics=ACCURACY_METRICS,
        )
        _CATALOG_DIR = root
    return _CATALOG_DIR


def attest_model(skill, model: str, provider: str = TEST_PROVIDER) -> EvalRun | None:
    """Создать валидный EvalRun PASS (S-35a) на синтетическом наборе.

    S-33 MAJOR-2: прогон привязан к фактическому провайдеру (``TEST_PROVIDER``
    = gigachat), как его пишет штатный ``run_eval``.
    """
    model = (model or '').strip()
    provider = (provider or '').strip().lower()
    if skill is None or not model:
        return None
    if (skill.eval_ref or '') != ROUTING_EVAL_REF:
        return None
    ensure_catalog()
    existing = EvalRun.objects.filter(
        eval_ref=ROUTING_EVAL_REF, skill=skill, model_name=model,
        provider=provider,
        status='pass', access_allowed=True,
    ).order_by('-pk').first()
    if existing is not None:
        return existing
    from institute.domain.services.eval_harness import run_eval

    outcome = run_eval(
        ROUTING_EVAL_REF, evaluator=fx.accuracy_evaluator(model=model),
        skill=skill, model=model, provider=provider, persist=True,
    )
    return outcome.run


def attest_position_models(position, skill) -> list:
    """Аттестовать модели должности (primary/fallback) для выданного скилла."""
    runs = []
    if skill is None or position is None:
        return runs
    for model in dict.fromkeys(
        m.strip() for m in (position.primary_model, position.fallback_model)
        if (m or '').strip()
    ):
        run = attest_model(skill, model)
        if run is not None:
            runs.append(run)
    return runs
