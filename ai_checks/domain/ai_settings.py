"""Доменные правила настроек ИИ компании (план v2, шаги T3–T4).

Модуль не импортирует Django на верхнем уровне: ``embedding_space`` (T3) —
чистая функция, а резолверы конфигурации и сохранение настроек (T4)
импортируют ``django.conf.settings``, ORM и криптообёртку **лениво внутри
функций**. Так модуль остаётся импортируемым без настроенного Django, а
чистые правила проверяются без БД. Резолверы не делают сетевых вызовов, не
создают адаптеры и не логируют секреты (логирования в модуле нет вовсе).

Пространство эмбеддингов (R1, план v2 §2.3): векторы разных моделей
несравнимы даже при одинаковой размерности, поэтому каждый чанк помечается
канонической строкой «модель:размерность», а поиск фильтруется по ней.

Резолверы (план v2 §2.6, матрица §2.10):

- ``company=None`` **или** записи нет → системная конфигурация из
  ``settings.AI_*`` (``source='system'``); обращений к БД нет, поведение
  совпадает с прежними фабриками: LLM без системного ключа — не ошибка
  (адаптер даст заглушку), эмбеддинги падают на своём fail-fast;
- ``*_use_system=True`` → то же системное поведение, поля компании
  игнорируются (сохранённые значения остаются в строке);
- ``*_use_system=False`` → значения компании; **fail-closed**: нет/неверный
  ``AI_SECRET_KEY``, пустой ключ, неизвестный провайдер, пустые
  ``base_url``/модель у ``openai_compatible`` — ``AIProviderConfigError``
  без отката на системный ключ; тексты ошибок не содержат секретов;
- пустые ``model``/``base_url`` компании → системные дефолты провайдера
  (для ``gigachat``/``cloudru``); для ``openai_compatible`` пусто — ошибка;
- ``gigachat``-эмбеддинги компании: пустой ключ эмбеддингов → ключ LLM
  компании; оба пусты → ошибка;
- ``dim`` — всегда ``settings.AI_EMBEDDING_DIM``; ``space`` — результат
  ``embedding_space()`` (в т.ч. для системного пути);
- провайдер ``onnx`` компанией не настраивается — только системный путь.

Правки по аудиту P1 (M-1, m-3, i-2):

- **URL компании (M-1).** Резолвер не делает сетевых вызовов: он лишь
  помечает ``base_url_from_company`` — URL взят из строки компании, а не из
  системных ``settings`` (для ``openai_compatible`` это всегда так; для
  ``gigachat``/``cloudru`` — только если поле компании не пустое). Проверку
  URL (синтаксис/allowlist при создании адаптера и DNS-резолв перед каждым
  HTTP-вызовом) выполняют адаптеры через ``ai_checks.adapters.net_guard``;
  системные URL из ``settings`` не валидируются (обратная совместимость/dev);
- **Таймауты и ``verify_ssl`` — общие (m-3).** Компания их не задаёт:
  LLM (включая ``openai_compatible``) берёт ``AI_GIGACHAT_TIMEOUT``/
  ``AI_GIGACHAT_VERIFY_SSL``, эмбеддинги — ``AI_EMBEDDING_TIMEOUT``,
  ``AI_EMBEDDING_BATCH_SIZE`` и ``AI_EMBEDDING_VERIFY_SSL`` (для
  ``gigachat``-эмбеддингов — ``AI_GIGACHAT_VERIFY_SSL``). Отдельных
  ``AI_LLM_COMPAT_*`` в v1 нет — связь провайдер-агностична и
  задокументирована;
- **``dim`` и инвариант 1024 (i-2).** ``dim`` пробрасывается из
  ``settings.AI_EMBEDDING_DIM`` как есть (никакой подмены); v1 предполагает
  значение 1024, потому что колонки pgvector — ``vector(1024)``. Иное
  значение не поддерживается: резолвер его не отклоняет (тесты проверяют
  проброс), но адаптеры/индексация дадут несовместимость с индексом —
  смена размерности вне v1 требует миграции колонок и переиндексации.

Системная конфигурация LLM (``company=None``) читается из ``AI_GIGACHAT_*``
— ровно те же значения, что использует нынешняя фабрика
(``ai_checks.adapters.llm_http.get_llm_provider``): провайдер ``gigachat``,
``AI_GIGACHAT_MODEL``/``AI_GIGACHAT_TIMEOUT``/``AI_GIGACHAT_VERIFY_SSL``/
``AI_GIGACHAT_API_BASE_URL``/``AI_GIGACHAT_AUTH_KEY``. Настройки
``AI_LLM_PROVIDER``/``AI_LLM_MODEL``/``AI_LLM_TIMEOUT`` в коде не
используются и здесь не подключаются: T4 сохраняет поведение «как сейчас»,
а не вводит новое.

Сохранение (``save_company_ai_settings``, §2.6, §3.2 T4): ``data`` —
нормализованный словарь формы/сервиса. Читаются только ключи
``llm_use_system``, ``llm_provider``, ``llm_model``, ``llm_base_url``,
``llm_api_key`` (открытый ввод), ``llm_clear_key`` и одноимённые
  ``embedding_*``; отсутствие ключа = «поле не менять». Непустой ввод ключа
  шифруется через ``encrypt_ai_secret``, пустой — «не менять», явный флаг
  очистки обнуляет поле (и не требует ``AI_SECRET_KEY``). Явный флаг очистки
  старше введённого ключа в том же запросе. Всё, что может упасть (шифрование,
  провайдер, **синтаксис/allowlist базового URL** — M-1), проверяется **до**
  записи; сама запись — одной транзакцией, ``updated_by`` = ``actor``.
  Синтаксическая проверка URL — чистая функция ``validate_company_base_url``
  доменного модуля ``url_rules`` (без сети); DNS/публичность проверяет
  адаптер перед вызовом.
"""

from __future__ import annotations

from dataclasses import dataclass

# Модели bge-m3, которые Cloud.ru (cloudru) и локальный ONNX (onnx) отдают
# одним и тем же пространством: адаптеры уже заявлены сравнимыми.
BGE_M3_MODELS = frozenset({'bge-m3', 'baai/bge-m3'})

# Провайдеры. Системный путь LLM — только GigaChat (как до T4); эмбеддинги
# системного пути включают офлайн-ONNX, компания его не настраивает.
_SYSTEM_LLM_PROVIDER = 'gigachat'
_LLM_PROVIDERS = frozenset({'gigachat', 'openai_compatible'})
_COMPANY_EMBEDDING_PROVIDERS = frozenset(
    {'cloudru', 'gigachat', 'openai_compatible'},
)
_SYSTEM_EMBEDDING_PROVIDERS = frozenset({'cloudru', 'gigachat', 'onnx'})

# Дефолты моделей провайдеров — те же, что у адаптеров и миграции
# ai_checks.0016 (замороженный маппинг §2.3.8).
_DEFAULT_EMBEDDING_MODELS = {
    'cloudru': 'BAAI/bge-m3',
    'gigachat': 'Embeddings',
    'onnx': 'bge-m3',
}
_FALLBACK_LLM_MODEL = 'GigaChat-2-Max'
_FALLBACK_LLM_BASE_URL = 'https://api.giga.chat/v1'
_FALLBACK_EMBEDDING_BASE_URL = 'https://foundation-models.api.cloud.ru'

__all__ = [
    'AIProviderConfigError',
    'BGE_M3_MODELS',
    'EmbeddingConfig',
    'LLMConfig',
    'embedding_space',
    'get_company_ai_settings',
    'resolve_embedding_config',
    'resolve_llm_config',
    'save_company_ai_settings',
]


class AIProviderConfigError(RuntimeError):
    """Конфигурация ИИ компании неполна или несовместима (fail-closed).

    Ошибку безопасно показывать и логировать: сообщение называет правило и
    провайдера, но не содержит API-ключей, Fernet-токенов и тел ответов.
    """


@dataclass(frozen=True)
class LLMConfig:
    """Разрешённая конфигурация LLM (``source``: ``system`` | ``company``).

    ``base_url_from_company`` (M-1): ``True`` — ``base_url`` взят из строки
    компании и обязан пройти ``net_guard`` в адаптере; ``False`` — URL из
    системных ``settings``/константы (не валидируется, обратная
    совместимость/dev). Резолвер сетевых проверок не делает.
    """

    provider: str
    model: str
    api_key: str
    base_url: str
    timeout: float
    verify_ssl: bool
    source: str
    base_url_from_company: bool = False


@dataclass(frozen=True)
class EmbeddingConfig:
    """Разрешённая конфигурация эмбеддингов (``dim``/``space`` — план §2.3).

    ``base_url_from_company`` — то же, что у ``LLMConfig`` (M-1). ``dim`` —
    всегда ``settings.AI_EMBEDDING_DIM``; v1 предполагает 1024 (колонки
    pgvector ``vector(1024)``), иная размерность не поддерживается (i-2).
    """

    provider: str
    model: str
    api_key: str
    base_url: str
    dim: int
    timeout: float
    batch_size: int
    verify_ssl: bool
    source: str
    space: str
    base_url_from_company: bool = False


def embedding_space(provider: str, model: str, dim: int) -> str:
    """Канонический идентификатор векторного пространства (план v2 §2.3.1).

    Правила:
    - ``cloudru``/``onnx`` с bge-m3 → ``bge-m3:<dim>`` (один индекс);
    - ``gigachat`` → ``gigachat-embeddings:<model>:<dim>``;
    - ``openai_compatible`` → ``openai-embeddings:<model>:<dim>``
      (консервативно: даже bge-m3 у клиента — отдельное пространство);
    - иначе → ``<provider>:<model>:<dim>``.

    Функция детерминирована: одинаковые аргументы всегда дают одну строку.
    """
    provider_key = (provider or '').strip().lower()
    model_key = (model or '').strip()
    size = int(dim)
    if provider_key in {'cloudru', 'onnx'} and model_key.lower() in BGE_M3_MODELS:
        return f'bge-m3:{size}'
    if provider_key == 'gigachat':
        return f'gigachat-embeddings:{model_key}:{size}'
    if provider_key == 'openai_compatible':
        return f'openai-embeddings:{model_key}:{size}'
    return f'{provider_key}:{model_key}:{size}'


# --- чтение settings (ленивый импорт) --------------------------------------


def _text_setting(name: str, default: str = '') -> str:
    """Строковое значение настройки (пробелы обрезаны, ``None`` → default)."""
    from django.conf import settings

    value = getattr(settings, name, default)
    if value is None:
        return default
    return str(value).strip()


def _value_setting(name: str, default):
    """Сырое значение настройки; ``None``/пустая строка → default."""
    from django.conf import settings

    value = getattr(settings, name, default)
    if value is None or value == '':
        return default
    return value


# --- системная конфигурация -------------------------------------------------


def _system_llm_config() -> LLMConfig:
    """Системная конфигурация LLM — те же значения, что у фабрики сейчас.

    Ключ может быть пустым: это не ошибка, адаптер отдаёт заглушку.
    """
    return LLMConfig(
        provider=_SYSTEM_LLM_PROVIDER,
        model=_text_setting('AI_GIGACHAT_MODEL') or _FALLBACK_LLM_MODEL,
        api_key=_text_setting('AI_GIGACHAT_AUTH_KEY'),
        base_url=(
            _text_setting('AI_GIGACHAT_API_BASE_URL') or _FALLBACK_LLM_BASE_URL
        ),
        timeout=float(_value_setting('AI_GIGACHAT_TIMEOUT', 60)),
        verify_ssl=bool(_value_setting('AI_GIGACHAT_VERIFY_SSL', True)),
        source='system',
    )


def _system_embedding_model(provider: str) -> str:
    """Системная модель провайдера: ``AI_EMBEDDING_MODEL`` или дефолт.

    ``AI_EMBEDDING_MODEL`` учитывается только для системного провайдера —
    чтобы настройка одного провайдера не «протекала» в компанию с другим.
    """
    configured = _text_setting('AI_EMBEDDING_MODEL')
    system_provider = _text_setting('AI_EMBEDDING_PROVIDER').lower()
    if configured and provider == system_provider:
        return configured
    return _DEFAULT_EMBEDDING_MODELS.get(provider, '')


def _system_embedding_api_key(provider: str) -> str:
    """Системный ключ эмбеддингов (у ONNX его нет; пусто — fail-fast адаптера)."""
    if provider == 'gigachat':
        return _text_setting('AI_GIGACHAT_AUTH_KEY')
    if provider == 'cloudru':
        return _text_setting('AI_EMBEDDING_API_KEY')
    return ''


def _system_embedding_base_url(provider: str) -> str:
    """Системный базовый URL эмбеддингов (у GigaChat — свой контур)."""
    if provider == 'gigachat':
        return (
            _text_setting('AI_GIGACHAT_API_BASE_URL') or _FALLBACK_LLM_BASE_URL
        )
    return (
        _text_setting('AI_EMBEDDING_API_BASE_URL')
        or _FALLBACK_EMBEDDING_BASE_URL
    )


def _embedding_verify_ssl(provider: str) -> bool:
    """``verify_ssl`` эмбеддингов: компанией не отключается (план §2.7)."""
    if provider == 'gigachat':
        return bool(_value_setting('AI_GIGACHAT_VERIFY_SSL', True))
    return bool(_value_setting('AI_EMBEDDING_VERIFY_SSL', True))


def _system_embedding_config() -> EmbeddingConfig:
    """Системная конфигурация эмбеддингов (``company=None``/нет записи).

    Неизвестный/пустой ``AI_EMBEDDING_PROVIDER`` — ``AIProviderConfigError``
    (раньше это был ``RuntimeError`` фабрики; класс тот же по смыслу —
    потомок ``RuntimeError``, текст тоже называет провайдера).
    """
    provider = _text_setting('AI_EMBEDDING_PROVIDER').lower()
    if provider not in _SYSTEM_EMBEDDING_PROVIDERS:
        raise AIProviderConfigError(
            f'AI_EMBEDDING_PROVIDER={provider!r} не поддерживается: '
            "системный путь принимает 'cloudru', 'gigachat' или 'onnx'",
        )
    dim = int(_value_setting('AI_EMBEDDING_DIM', 1024))
    model = _system_embedding_model(provider)
    return EmbeddingConfig(
        provider=provider,
        model=model,
        api_key=_system_embedding_api_key(provider),
        base_url=_system_embedding_base_url(provider),
        dim=dim,
        timeout=float(_value_setting('AI_EMBEDDING_TIMEOUT', 60)),
        batch_size=int(_value_setting('AI_EMBEDDING_BATCH_SIZE', 8)),
        verify_ssl=_embedding_verify_ssl(provider),
        source='system',
        space=embedding_space(provider, model, dim),
    )


# --- конфигурация компании (fail-closed) -----------------------------------


def _decrypt_key(token: str, label: str) -> str:
    """Расшифровать ключ компании; нет/неверный ``AI_SECRET_KEY`` — ошибка.

    ``AIProviderConfigError`` поднимается вместо ``AISecretKeyError``, чтобы
    у потребителя (фабрики, проба) была одна доменная ошибка конфигурации;
    ни токен, ни открытый ключ в текст не попадают.
    """
    from ai_checks.domain.crypto import AISecretKeyError, decrypt_ai_secret

    try:
        return decrypt_ai_secret(token)
    except AISecretKeyError as exc:
        raise AIProviderConfigError(
            f'Ключ {label} компании не расшифрован: проверьте AI_SECRET_KEY '
            '(fail-closed, системный ключ не подставляется)',
        ) from exc


def _company_llm_config(row) -> LLMConfig:
    """LLM компании (``llm_use_system=False``): значения компании, без отката."""
    provider = (row.llm_provider or '').strip().lower()
    if provider not in _LLM_PROVIDERS:
        raise AIProviderConfigError(
            f'Провайдер LLM {provider!r} не поддерживается: '
            "доступны 'gigachat' и 'openai_compatible'",
        )
    base_url = (row.llm_base_url or '').strip()
    model = (row.llm_model or '').strip()
    # M-1: флаг для адаптера — URL задан компанией (а не системным settings).
    base_url_from_company = bool(base_url)
    if provider == 'gigachat':
        base_url = (
            base_url
            or _text_setting('AI_GIGACHAT_API_BASE_URL')
            or _FALLBACK_LLM_BASE_URL
        )
        model = (
            model
            or _text_setting('AI_GIGACHAT_MODEL')
            or _FALLBACK_LLM_MODEL
        )
    else:
        if not base_url:
            raise AIProviderConfigError(
                'Для провайдера openai_compatible укажите базовый URL LLM '
                '(base_url): пустое значение недопустимо',
            )
        if not model:
            raise AIProviderConfigError(
                'Для провайдера openai_compatible укажите модель LLM '
                '(model): пустое значение недопустимо',
            )
    api_key = _decrypt_key(row.llm_api_key_encrypted, 'LLM')
    if not api_key:
        raise AIProviderConfigError(
            'Ключ LLM компании не задан — системный ключ не подставляется '
            '(fail-closed)',
        )
    return LLMConfig(
        provider=provider,
        model=model,
        api_key=api_key,
        base_url=base_url,
        timeout=float(_value_setting('AI_GIGACHAT_TIMEOUT', 60)),
        verify_ssl=bool(_value_setting('AI_GIGACHAT_VERIFY_SSL', True)),
        source='company',
        base_url_from_company=base_url_from_company,
    )


def _company_embedding_config(row) -> EmbeddingConfig:
    """Эмбеддинги компании (``embedding_use_system=False``), fail-closed."""
    provider = (row.embedding_provider or '').strip().lower()
    if provider == 'onnx':
        raise AIProviderConfigError(
            'Провайдер эмбеддингов onnx компанией не настраивается: '
            'он доступен только системному пути',
        )
    if provider not in _COMPANY_EMBEDDING_PROVIDERS:
        raise AIProviderConfigError(
            f'Провайдер эмбеддингов {provider!r} не поддерживается: '
            "доступны 'cloudru', 'gigachat' и 'openai_compatible'",
        )
    base_url = (row.embedding_base_url or '').strip()
    model = (row.embedding_model or '').strip()
    # M-1: флаг для адаптера — URL задан компанией (а не системным settings).
    base_url_from_company = bool(base_url)
    if provider == 'openai_compatible':
        if not base_url:
            raise AIProviderConfigError(
                'Для провайдера openai_compatible укажите базовый URL '
                'эмбеддингов (base_url): пустое значение недопустимо',
            )
        if not model:
            raise AIProviderConfigError(
                'Для провайдера openai_compatible укажите модель '
                'эмбеддингов (model): пустое значение недопустимо',
            )
    else:
        base_url = base_url or _system_embedding_base_url(provider)
        model = model or _system_embedding_model(provider)
    api_key = _decrypt_key(row.embedding_api_key_encrypted, 'эмбеддингов')
    if not api_key and provider == 'gigachat':
        # GigaChat: один ключ на LLM и эмбеддинги (план §2.6).
        api_key = _decrypt_key(row.llm_api_key_encrypted, 'LLM')
    if not api_key:
        if provider == 'gigachat':
            raise AIProviderConfigError(
                'Ключ эмбеддингов GigaChat компании не задан ни в секции '
                'эмбеддингов, ни в секции LLM — системный ключ не '
                'подставляется (fail-closed)',
            )
        raise AIProviderConfigError(
            'Ключ эмбеддингов компании не задан — системный ключ не '
            'подставляется (fail-closed)',
        )
    dim = int(_value_setting('AI_EMBEDDING_DIM', 1024))
    return EmbeddingConfig(
        provider=provider,
        model=model,
        api_key=api_key,
        base_url=base_url,
        dim=dim,
        timeout=float(_value_setting('AI_EMBEDDING_TIMEOUT', 60)),
        batch_size=int(_value_setting('AI_EMBEDDING_BATCH_SIZE', 8)),
        verify_ssl=_embedding_verify_ssl(provider),
        source='company',
        space=embedding_space(provider, model, dim),
        base_url_from_company=base_url_from_company,
    )


# --- публичный API резолверов и сохранения ---------------------------------


def get_company_ai_settings(company):
    """Запись настроек ИИ компании или ``None``.

    ``company=None`` → ``None`` без обращения к БД (системный путь).
    Принимает и экземпляр ``Company``, и его PK.
    """
    if company is None:
        return None
    from ai_checks.domain.models import CompanyAISettings

    return CompanyAISettings.objects.filter(company=company).first()


def resolve_llm_config(company=None) -> LLMConfig:
    """Разрешить конфигурацию LLM: системную (по умолчанию) или компании.

    ``company=None`` или записи нет — системные значения, запросов к БД нет;
    ``llm_use_system=True`` — тоже системные (поля компании игнорируются);
    ``llm_use_system=False`` — значения компании, fail-closed.
    """
    row = get_company_ai_settings(company)
    if row is None or row.llm_use_system:
        return _system_llm_config()
    return _company_llm_config(row)


def resolve_embedding_config(company=None) -> EmbeddingConfig:
    """Разрешить конфигурацию эмбеддингов: системную или компании.

    Правила те же, что у ``resolve_llm_config``; ``dim`` всегда из
    ``settings.AI_EMBEDDING_DIM`` (v1 рассчитан на 1024 — колонки pgvector
    ``vector(1024)``; иное значение не поддерживается, i-2), ``space`` —
    через ``embedding_space()``. URL компании помечается
    ``base_url_from_company`` для адаптера (M-1), сам резолвер сеть не
    трогает.
    """
    row = get_company_ai_settings(company)
    if row is None or row.embedding_use_system:
        return _system_embedding_config()
    return _company_embedding_config(row)


def _key_value(data, *, clear_key: str, plain_key: str):
    """Значение поля ключа или ``None`` («ключ не менять»).

    Явный флаг очистки обнуляет поле (и старше введённого ключа);
    непустой ввод шифруется ``encrypt_ai_secret`` (нужен ``AI_SECRET_KEY``,
    иначе ``AIProviderConfigError`` — до любой записи в БД); пустой ввод
    без флага — «не менять».
    """
    if bool(data.get(clear_key)):
        return ''
    plain = str(data.get(plain_key) or '').strip()
    if not plain:
        return None
    from ai_checks.domain.crypto import AISecretKeyError, encrypt_ai_secret

    try:
        return encrypt_ai_secret(plain)
    except AISecretKeyError as exc:
        raise AIProviderConfigError(
            'Не удалось зашифровать ключ ИИ компании: AI_SECRET_KEY не '
            'задан или не подходит — настройки не изменены (fail-closed)',
        ) from exc


def _validate_company_base_url(value: str, label: str) -> str:
    """Синтаксис и allowlist базового URL компании (M-1) — без сети.

    Возвращает нормализованный URL. Нарушение — ``AIProviderConfigError``
    (fail-closed, до любой записи); текст безопасен: хост и причина, без
    URL целиком, ключей и тел ответов. DNS-резолв и запрет непубличных
    адресов выполнит адаптер (``net_guard``) перед HTTP-вызовом.
    """
    from ai_checks.domain.url_rules import UnsafeURL, validate_company_base_url

    try:
        return validate_company_base_url(value)
    except UnsafeURL as exc:
        raise AIProviderConfigError(
            f'Базовый URL {label} компании отклонён: {exc}',
        ) from exc


def save_company_ai_settings(company, *, data, actor):
    """Сохранить настройки ИИ компании (одна запись на компанию).

    ``data`` — нормализованный словарь формы/сервиса; читаются только
    ключи полей модели (``llm_*``/``embedding_*``), отсутствие ключа =
    «поле не менять», открытые ключи — ``llm_api_key``/``embedding_api_key``,
    флаги очистки — ``llm_clear_key``/``embedding_clear_key``. Непустой
    ввод ключа шифруется; очистка обнуляет поле без ``AI_SECRET_KEY``.
    Непустые ``llm_base_url``/``embedding_base_url`` проверяются до записи
    (только https, без userinfo/query/fragment/пути эндпоинта, allowlist
    ``AI_COMPANY_AI_ALLOWED_HOSTS`` — M-1); DNS/публичность — в адаптере.
    Все проверки и шифрование — до записи; запись одной транзакцией,
    ``updated_by`` = ``actor`` (может быть ``None``).
    """
    if company is None:
        raise ValueError(
            'save_company_ai_settings: не указана компания',
        )
    if data is None:
        raise ValueError('save_company_ai_settings: не переданы данные')

    defaults: dict = {}
    if 'llm_use_system' in data:
        defaults['llm_use_system'] = bool(data['llm_use_system'])
    if 'llm_provider' in data:
        provider = str(data['llm_provider'] or '').strip().lower()
        if provider not in _LLM_PROVIDERS:
            raise AIProviderConfigError(
                f'Провайдер LLM {provider!r} не поддерживается: '
                "доступны 'gigachat' и 'openai_compatible'",
            )
        defaults['llm_provider'] = provider
    if 'llm_model' in data:
        defaults['llm_model'] = str(data['llm_model'] or '').strip()
    if 'llm_base_url' in data:
        base_url = str(data['llm_base_url'] or '').strip()
        if base_url:
            base_url = _validate_company_base_url(base_url, 'LLM')
        defaults['llm_base_url'] = base_url
    llm_key = _key_value(
        data, clear_key='llm_clear_key', plain_key='llm_api_key',
    )
    if llm_key is not None:
        defaults['llm_api_key_encrypted'] = llm_key

    if 'embedding_use_system' in data:
        defaults['embedding_use_system'] = bool(data['embedding_use_system'])
    if 'embedding_provider' in data:
        provider = str(data['embedding_provider'] or '').strip().lower()
        if provider == 'onnx':
            raise AIProviderConfigError(
                'Провайдер эмбеддингов onnx компанией не настраивается: '
                'он доступен только системному пути',
            )
        if provider not in _COMPANY_EMBEDDING_PROVIDERS:
            raise AIProviderConfigError(
                f'Провайдер эмбеддингов {provider!r} не поддерживается: '
                "доступны 'cloudru', 'gigachat' и 'openai_compatible'",
            )
        defaults['embedding_provider'] = provider
    if 'embedding_model' in data:
        defaults['embedding_model'] = str(data['embedding_model'] or '').strip()
    if 'embedding_base_url' in data:
        base_url = str(
            data['embedding_base_url'] or '',
        ).strip()
        if base_url:
            base_url = _validate_company_base_url(base_url, 'эмбеддингов')
        defaults['embedding_base_url'] = base_url
    embedding_key = _key_value(
        data,
        clear_key='embedding_clear_key',
        plain_key='embedding_api_key',
    )
    if embedding_key is not None:
        defaults['embedding_api_key_encrypted'] = embedding_key

    defaults['updated_by'] = actor

    from django.db import transaction

    from ai_checks.domain.models import CompanyAISettings

    with transaction.atomic():
        row, _created = CompanyAISettings.objects.update_or_create(
            company=company, defaults=defaults,
        )
    return row
