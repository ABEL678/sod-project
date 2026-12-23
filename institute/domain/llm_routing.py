"""S-33 (FR-13/FR-22): маршрутизация LLM по задаче и классу данных (чистая политика).

Модуль декларативен и не обращается к БД/сети: на входе факты (Position
primary/fallback, провайдер из CompanyAISettings/системной конфигурации,
класс данных, свидетельства аттестации S-35a), на выходе — единственное
допустимое (провайдер, модель) либо явный отказ ``RouteDenied``.

Классы данных — тот же светофор, что у ``Project.data_security_level`` в
ГИП-Ассистенте (``DataSecurityLevel``: ``green``/``yellow``/``red``); второго
светофора нет, ``DataClass.from_gip_level`` — явный маппинг один-в-один.
Консервативный дефолт для неразмеченных данных — ``red``.

Политика РФ-only: допустимы только эндпоинты с ``residency`` ``rf`` или
``local``; ``foreign`` и неизвестная резидентность отвергаются для любого
класса. Для ``red`` дополнительно запрещены любые внешние (не-ru/local)
эндпоинты. Реестр (``settings.AI_LLM_ROUTING_REGISTRY``) — единственный
источник допустимых пар «провайдер + модель + резидентность + классы +
назначения»; неизвестный провайдер/модель/класс/назначение — deny
(fail-closed), реестр не расширяет выбор за пределы Position.

Fallback: только если основная модель отвергнута политикой/недоступна по
конфигурации; резерв обязан пройти те же проверки (тот же класс данных,
РФ-only, тот же настроенный провайдер, аттестация S-35a). Решение о резерве
явное (``via='fallback'``), с причиной отказа основной модели; тихого выбора
нет. Понижение класса данных относительно заявленного источника запрещено
(``data_class_downgrade``).

Аттестация S-35a: для маршрута скилла (``require_attestation=True``) нужен
действующий ``EvalRun`` PASS с ``access_allowed=True`` на ту же версию
скилла, ``eval_ref`` и выбранную модель (свидетельство готовит сервисный
слой ``llm_routing_gate`` через ``admission_status``/``verify_eval_run``).
Нет/провал/invalid/stale/чужая модель — отказ до вызова провайдера. Полный
кадровый контур (найм/перевод/архивация/реаттестация) — S-35, здесь только
gate.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import StrEnum

logger = logging.getLogger(__name__)

__all__ = [
    'ALLOWED_RESIDENCY',
    'AttestationEvidence',
    'DataClass',
    'DEFAULT_PURPOSES',
    'ModelEndpoint',
    'RED_ALLOWED_RESIDENCY',
    'Residency',
    'RouteDecision',
    'RouteDenied',
    'RouteRequest',
    'RoutingRegistry',
    'build_registry',
    'select_route',
]


class DataClass(StrEnum):
    """Класс данных (светофор ГИП: green/yellow/red)."""

    GREEN = 'green'
    YELLOW = 'yellow'
    RED = 'red'

    @property
    def rank(self) -> int:
        return _CLASS_RANK[self]

    @classmethod
    def parse(cls, value) -> 'DataClass | None':
        if isinstance(value, cls):
            return value
        if value is None:
            return None
        try:
            return cls(str(value).strip().lower())
        except ValueError:
            return None

    @classmethod
    def from_gip_level(cls, value) -> 'DataClass | None':
        """Маппинг ``Project.data_security_level`` ГИП → класс СОД (1:1)."""
        raw = getattr(value, 'value', value)
        return cls.parse(raw)


_CLASS_RANK = {DataClass.GREEN: 0, DataClass.YELLOW: 1, DataClass.RED: 2}


class Residency(StrEnum):
    """Контур провайдера: РФ-резидент, локальный или зарубежный."""

    RF = 'rf'
    LOCAL = 'local'
    FOREIGN = 'foreign'


#: РФ-only: допустимые контуры для любого класса данных.
ALLOWED_RESIDENCY = frozenset({Residency.RF, Residency.LOCAL})
#: Для red — только РФ/локальный контур (внешние/зарубежные недоступны).
RED_ALLOWED_RESIDENCY = frozenset({Residency.RF, Residency.LOCAL})

#: Объявленные назначения (purpose) по умолчанию; неизвестное — deny.
DEFAULT_PURPOSES = frozenset({
    'skill_step',
    'finding_collector',
    'finding_verifier',
    'rag_answer',
    'report_generation',
    'mail_classification',
})

_FALLBACK = 'fallback'
_PRIMARY = 'primary'


class RouteDenied(Exception):
    """Маршрут не разрешён: вызов провайдера не выполняется, нужна ручная проверка."""

    def __init__(self, code: str, message: str, reasons: tuple[str, ...] = ()):
        self.code = (code or 'llm_route_denied')[:64]
        self.message = message
        self.reasons = tuple(reasons)
        self.manual_review = True
        super().__init__(message)


@dataclass(frozen=True)
class ModelEndpoint:
    """Запись реестра: модель, её провайдер, контур и допустимые классы/задачи."""

    provider: str
    model: str
    residency: Residency
    data_classes: frozenset = frozenset()
    purposes: frozenset = frozenset()

    def allows_class(self, data_class: DataClass) -> bool:
        return data_class in self.data_classes

    def allows_residency(self, data_class: DataClass) -> bool:
        if self.residency not in ALLOWED_RESIDENCY:
            return False
        if data_class == DataClass.RED:
            return self.residency in RED_ALLOWED_RESIDENCY
        return True

    def allows_purpose(self, purpose: str) -> bool:
        return not self.purposes or purpose in self.purposes


@dataclass(frozen=True)
class RoutingRegistry:
    """Разобранный реестр допустимых эндпоинтов (только валидные записи)."""

    endpoints: tuple = ()
    purposes: frozenset = DEFAULT_PURPOSES
    rejected: tuple = ()

    def providers(self) -> frozenset:
        return frozenset(ep.provider for ep in self.endpoints)

    def matching(self, provider: str, model: str) -> tuple:
        return tuple(
            ep for ep in self.endpoints
            if ep.provider == provider and ep.model == model
        )

    def model_providers(self, model: str) -> frozenset:
        return frozenset(ep.provider for ep in self.endpoints if ep.model == model)


def _parse_entry(entry, purposes: frozenset):
    """(ModelEndpoint | None, причина отказа)."""
    if not isinstance(entry, dict):
        return None, 'entry_not_mapping'
    provider = str(entry.get('provider') or '').strip().lower()
    model = str(entry.get('model') or '').strip()
    if not provider or not model:
        return None, 'provider_or_model_empty'
    residency = Residency(entry['residency']) if entry.get('residency') in tuple(
        r.value for r in Residency
    ) else None
    if residency is None:
        return None, 'residency_unknown'
    raw_classes = entry.get('data_classes')
    if not isinstance(raw_classes, (list, tuple, set, frozenset)) or not raw_classes:
        return None, 'data_classes_empty'
    classes = set()
    for item in raw_classes:
        parsed = DataClass.parse(item)
        if parsed is None:
            return None, 'data_class_unknown'
        classes.add(parsed)
    raw_purposes = entry.get('purposes')
    entry_purposes = set()
    if raw_purposes:
        if not isinstance(raw_purposes, (list, tuple, set, frozenset)):
            return None, 'purposes_invalid'
        for item in raw_purposes:
            name = str(item or '').strip()
            if name not in purposes:
                return None, 'purpose_unknown'
            entry_purposes.add(name)
    return ModelEndpoint(
        provider=provider, model=model, residency=residency,
        data_classes=frozenset(classes), purposes=frozenset(entry_purposes),
    ), ''


def build_registry(entries, purposes=None) -> RoutingRegistry:
    """Разобрать реестр строго: невалидные/дублирующие записи отбрасываются."""
    declared = frozenset(
        str(p).strip() for p in (purposes if purposes is not None else DEFAULT_PURPOSES)
        if str(p or '').strip()
    )
    valid: list = []
    rejected: list = []
    seen: dict = {}
    if not isinstance(entries, (list, tuple)):
        return RoutingRegistry(endpoints=(), purposes=declared,
                               rejected=('registry_not_list',))
    for entry in entries:
        endpoint, reason = _parse_entry(entry, declared)
        if endpoint is None:
            rejected.append(f'rejected:{reason}')
            continue
        key = (endpoint.provider, endpoint.model)
        seen[key] = seen.get(key, 0) + 1
        valid.append(endpoint)
    unique = tuple(
        ep for ep in valid if seen[(ep.provider, ep.model)] == 1
    )
    duplicates = tuple(
        f'duplicate:{provider}/{model}'
        for (provider, model), count in seen.items() if count > 1
    )
    if rejected or duplicates:
        logger.warning(
            'S-33: реестр LLM-маршрутизации содержит невалидные записи: %s',
            ', '.join(rejected + list(duplicates)),
        )
    return RoutingRegistry(
        endpoints=unique, purposes=declared,
        rejected=tuple(rejected) + duplicates,
    )


@dataclass(frozen=True)
class AttestationEvidence:
    """Свидетельство S-35a для конкретной модели (готовит сервисный слой)."""

    model: str
    attested: bool
    ref: str = ''
    reason: str = 'not_attested'
    provider: str = ''
    provider_bound: bool = True


@dataclass(frozen=True)
class RouteRequest:
    """Факты для выбора модели: задача, класс данных, Position, провайдер."""

    purpose: str
    data_class: object
    primary_model: str
    fallback_model: str = ''
    provider: str = ''
    requested_data_class: object | None = None
    primary_attestation: AttestationEvidence | None = None
    fallback_attestation: AttestationEvidence | None = None
    require_attestation: bool = True


@dataclass(frozen=True)
class RouteDecision:
    """Единственный допустимый маршрут; ``via`` — primary или fallback."""

    model: str
    provider: str
    residency: Residency
    via: str
    purpose: str
    data_class: DataClass
    fallback_reason: str = ''
    attestation_ref: str = ''
    _notes: tuple = field(default_factory=tuple, repr=False)

    def describe(self) -> str:
        return (
            f'{self.provider}/{self.model} ({self.via}, class={self.data_class.value}, '
            f'residency={self.residency.value})'
        )


def _evaluate_candidate(
    request: RouteRequest,
    registry: RoutingRegistry,
    data_class: DataClass,
    purpose: str,
    provider: str,
    model: str,
    evidence: AttestationEvidence | None,
):
    """Вернуть (RouteDecision | None, код отказа)."""
    if not model:
        return None, 'model_missing'
    matches = registry.matching(provider, model)
    if not matches:
        if registry.model_providers(model):
            return None, 'provider_model_mismatch'
        return None, 'model_not_registered'
    endpoint = matches[0]
    if not endpoint.allows_class(data_class):
        return None, 'data_class_not_allowed'
    if not endpoint.allows_residency(data_class):
        return None, 'residency_not_allowed'
    if not endpoint.allows_purpose(purpose):
        return None, 'purpose_not_allowed'
    if request.require_attestation:
        if evidence is None:
            return None, 'not_attested'
        if (evidence.model or '').strip() != model:
            return None, 'attestation_model_mismatch'
        if not evidence.attested:
            return None, (evidence.reason or 'not_attested')
        if evidence.provider and evidence.provider != provider:
            return None, 'attestation_provider_mismatch'
        if not evidence.provider_bound:
            return None, 'attestation_provider_unbound'
    return RouteDecision(
        model=model, provider=provider, residency=endpoint.residency,
        via=_PRIMARY, purpose=purpose, data_class=data_class,
        attestation_ref=(evidence.ref if evidence is not None else ''),
    ), ''


def select_route(request: RouteRequest, registry: RoutingRegistry) -> RouteDecision:
    """Чистая функция выбора модели; при отказе — ``RouteDenied``."""
    purpose = str(getattr(request, 'purpose', '') or '').strip()
    if not purpose or purpose not in registry.purposes:
        raise RouteDenied(
            'unknown_purpose',
            f'Назначение {purpose!r} не объявлено в политике маршрутизации — deny.',
            (f'purpose:{purpose}',),
        )
    data_class = DataClass.parse(request.data_class)
    if data_class is None:
        raise RouteDenied(
            'unknown_data_class',
            f'Класс данных {request.data_class!r} неизвестен — deny (fail-closed).',
            ('data_class:unknown',),
        )
    if request.requested_data_class is not None:
        requested = DataClass.parse(request.requested_data_class)
        if requested is None:
            raise RouteDenied(
                'unknown_data_class',
                'Запрошенный класс данных неизвестен — deny (fail-closed).',
                ('requested_data_class:unknown',),
            )
        if requested.rank < data_class.rank:
            raise RouteDenied(
                'data_class_downgrade',
                f'Попытка понизить класс данных {data_class.value!r} → '
                f'{requested.value!r} ради резерва/выбора модели запрещена.',
                (f'downgrade:{data_class.value}->{requested.value}',),
            )
    provider = str(request.provider or '').strip().lower()
    if not provider or provider not in registry.providers():
        raise RouteDenied(
            'provider_not_registered',
            f'Провайдер {provider!r} (CompanyAISettings/системная конфигурация) '
            'не входит в реестр допустимых для РФ — deny.',
            (f'provider:{provider}',),
        )
    primary_model = str(request.primary_model or '').strip()
    if not primary_model:
        raise RouteDenied(
            'model_missing',
            'У должности не задана основная модель — deny.',
            ('primary:model_missing',),
        )
    primary, primary_reason = _evaluate_candidate(
        request, registry, data_class, purpose, provider, primary_model,
        request.primary_attestation,
    )
    if primary is not None:
        return primary

    fallback_model = str(request.fallback_model or '').strip()
    if not fallback_model:
        raise RouteDenied(
            primary_reason or 'primary_rejected',
            f'Основная модель {primary_model!r} отвергнута ({primary_reason}); '
            'резервная модель не задана — стоп, ручная проверка.',
            (f'primary:{primary_reason}',),
        )
    if fallback_model == primary_model:
        raise RouteDenied(
            primary_reason or 'primary_rejected',
            f'Резервная модель совпадает с основной {primary_model!r} и '
            f'отвергнута по той же причине ({primary_reason}) — стоп.',
            (f'primary:{primary_reason}', 'fallback:same_as_primary'),
        )
    fallback, fallback_reason = _evaluate_candidate(
        request, registry, data_class, purpose, provider, fallback_model,
        request.fallback_attestation,
    )
    if fallback is not None:
        return RouteDecision(
            model=fallback.model, provider=fallback.provider,
            residency=fallback.residency, via=_FALLBACK, purpose=purpose,
            data_class=data_class, fallback_reason=primary_reason,
            attestation_ref=fallback.attestation_ref,
        )
    raise RouteDenied(
        'fallback_rejected',
        f'Основная модель {primary_model!r} отвергнута ({primary_reason}), '
        f'резервная {fallback_model!r} — тоже ({fallback_reason}); тихий обход '
        'политики и недопустимый резерв запрещены — требуется ручная проверка.',
        (f'primary:{primary_reason}', f'fallback:{fallback_reason}'),
    )
