"""Вьюха «ИИ компании» (T7 плана v2, §2.5): настройки LLM и эмбеддингов.

``GET/POST /ai/settings/`` (имя маршрута ``ai_checks:ai_settings``). Отдельный
модуль, а не ``ai_checks/views.py``: тот уже 754 строки (лимит файла 800).
Шаблон — ``ai_checks/templates/ai_checks/ai_settings.html``.

Гейт и права (сервер, GET и POST одинаково):

- ``@login_required`` — аноним уходит на вход (302);
- ``AI_CHECKS_ENABLED=False`` → 404 (как у остальных ИИ-вьюх);
- профиль есть, ``role == 'admin'``, компания из профиля есть → иначе
  ``PermissionDenied`` (403). Роли ``gip``/``manager``/``developer``/``viewer``/
  ``normocontrol`` и прочие — 403; суперпользователь — на тех же условиях,
  в пределах своей компании из профиля (без компании — отказ, а не выбор
  произвольной компании);
- компания берётся **только** из ``request.user.userprofile.company``:
  ``company_id``/``company`` из POST не читаются вовсе — чужую компанию
  нельзя ни прочитать, ни изменить (проверено тестами).

Сохранение — через доменный ``save_company_ai_settings`` (T4): шифрование
ключей, «пусто = не менять», «Очистить ключ», ``updated_by``. Успех →
``messages.success`` (+ предупреждение о смене пространства эмбеддингов) и
PRG-редирект на ту же страницу; ошибки — в форме (ответ 200), ключ обратно
в HTML не возвращается (``PasswordInput(render_value=False)``). Ошибка сервиса
(``AIProviderConfigError``: нет ``AI_SECRET_KEY``, недопустимый URL, провайдер)
показывается общей ошибкой формы, запись при этом не меняется.

Страница не кешируется (``@never_cache``): в ней маска ключей и настройки,
меняющиеся другими администраторами.

Проба «Проверить подключение» (T8 плана v2, §2.9): ``POST`` с
``action=test`` (CSRF) проверяет **сохранённую** конфигурацию компании —
черновик формы не читается, настройки не меняются, ``LLMCallLog`` не
пишется, ``company_id`` из запроса игнорируется. Права и гейт те же, что у
страницы (admin своей компании; иные — 403; аноним — вход;
``AI_CHECKS_ENABLED=False`` — 404). LLM: провайдер по резолверу и один
запрос ``complete([{'role': 'user', 'content': 'ping'}])`` с таймаутом
≤ 12 с на попытку (``retries=1``); для ``openai_compatible`` и
company-URL GigaChat проверку URL (``net_guard``,
``ensure_url_allowed``) выполняет адаптер.
Эмбеддинги: сервис по резолверу и один ``embed_texts(['проверка
подключения'])`` с таймаутом ≤ 10 с на попытку (внутренние ретраи адаптеров
не отключаются, поэтому суммарное время пробы может быть больше), затем
``len(vector) == dim`` (1024);
иная размерность — явный отказ «модель несовместима с индексом». Тексты
ошибок санитизируются: известные открытые ключи и Fernet-токены (в т. ч.
встретившиеся внутри текста исключения) заменяются на ``***``; в ответе и
логах ключа и тела ответа провайдера нет. Системная конфигурация (нет
записи/``use_system=True``) — проба по системным настройкам; у GigaChat
без ключа провайдер-заглушка — статус «подключение не проверялось».
"""

from __future__ import annotations

import logging
import re

import httpx
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from ai_checks.domain.ai_settings import (
    AIProviderConfigError,
    get_company_ai_settings,
    resolve_embedding_config,
    resolve_llm_config,
    save_company_ai_settings,
)
from ai_checks.domain.crypto import AISecretKeyError, decrypt_ai_secret
from ai_checks.forms import CompanyAISettingsForm

logger = logging.getLogger(__name__)

# Бюджет пробы в синхронном обработчике gunicorn (план v2 §2.9, R9):
# один запрос к LLM (таймаут ≤ 12 с на попытку, retries=1 у адаптера) и один
# запрос эмбеддингов (таймаут ≤ 10 с на попытку). Ретраи адаптеров
# эмбеддингов — константа модуля (до 3 попыток с паузами, у GigaChat каждая
# попытка включает получение токена), в пробе не увеличиваются, поэтому
# суммарное время пробы может превышать 10 с (F-2 аудита P2; §8.11
# ARCHITECTURE).
PROBE_LLM_TIMEOUT = 12.0
PROBE_EMBEDDING_TIMEOUT = 10.0
PROBE_LLM_MESSAGES = [{'role': 'user', 'content': 'ping'}]
PROBE_EMBEDDING_TEXTS = ['проверка подключения']

# Маска санитизации и максимальная длина текста статуса (ошибка провайдера
# не должна раздувать страницу и не должна нести тело ответа).
MASK = '***'
_MAX_ERROR_LENGTH = 300

# Fernet-токен (префикс версии 0x80 в base64url) внутри произвольного
# текста исключения: defense-in-depth, если токен утёк в сообщение.
_FERNET_TOKEN_RE = re.compile(r'gAAAAA[A-Za-z0-9_\-=]{60,}')


def _ensure_enabled() -> None:
    """Гейт ИИ-контура: при ``AI_CHECKS_ENABLED=False`` — 404."""
    if not getattr(settings, 'AI_CHECKS_ENABLED', False):
        raise Http404('ИИ-контур выключен (AI_CHECKS_ENABLED=False)')


def _company_admin_company(request):
    """Компания администратора из профиля или ``PermissionDenied`` (403).

    Единственный источник компании — ``request.user.userprofile``: параметры
    запроса (``company_id``/``company``) не рассматриваются. Суперпользователь
    исключения не имеет: он управляет ИИ только своей компании из профиля,
    а без привязки получает понятный отказ.
    """
    profile = getattr(request.user, 'userprofile', None)
    if profile is None:
        raise PermissionDenied(
            'Настройки ИИ компании доступны только администратору компании: '
            'профиль пользователя не найден',
        )
    if profile.role != 'admin':
        raise PermissionDenied(
            'Настройки ИИ компании доступны только администратору компании',
        )
    company = profile.company
    if company is None:
        raise PermissionDenied(
            'Администратор не привязан к компании — настраивать ИИ компании '
            'нельзя; привяжитесь к компании в «Панели управления»',
        )
    return company


# --- проба «Проверить подключение» (T8, §2.9) -------------------------------


def _row_secrets(row) -> tuple[str, ...]:
    """Что маскировать в тексте ошибки: токены строки и открытые ключи.

    Открытые ключи получаются расшифровкой токенов строки — best-effort:
    нет/неверный ``AI_SECRET_KEY`` здесь не ошибка пробы (её покажет
    резолвер), санитизация просто остаётся с токенами.
    """
    if row is None:
        return ()
    tokens = [
        token for token in (
            row.llm_api_key_encrypted, row.embedding_api_key_encrypted,
        )
        if token
    ]
    secrets: list[str] = list(tokens)
    for token in tokens:
        try:
            plain = decrypt_ai_secret(token)
        except AISecretKeyError:
            continue
        if plain:
            secrets.append(plain)
    return tuple(secrets)


def _sanitize(text: str, secrets: tuple[str, ...]) -> str:
    """Заменить известные секреты и Fernet-токены на ``***``."""
    result = str(text or '')
    for secret in secrets:
        if secret:
            result = result.replace(secret, MASK)
    return _FERNET_TOKEN_RE.sub(MASK, result)


def _safe_error_text(exc: Exception, secrets: tuple[str, ...]) -> str:
    """Человекопонятный безопасный текст исключения пробы.

    Таймаут httpx — отдельный статус «таймаут» (план §2.9); прочие
    исключения — их текст, санитизированный и обрезанный по длине.
    Тело ответа провайдера в статус не попадает: адаптеры его в тексты
    ошибок не подставляют, а ключи маскируются.
    """
    if isinstance(exc, httpx.TimeoutException):
        text = (
            'таймаут: провайдер не ответил за отведённое время '
            f'(LLM ≤ {PROBE_LLM_TIMEOUT:g} с на попытку, '
            f'эмбеддинги ≤ {PROBE_EMBEDDING_TIMEOUT:g} с на попытку)'
        )
    else:
        text = str(exc).strip() or exc.__class__.__name__
    text = _sanitize(text, secrets)
    if len(text) > _MAX_ERROR_LENGTH:
        text = text[:_MAX_ERROR_LENGTH - 1].rstrip() + '…'
    return text


def _build_probe_llm(cfg):
    """Провайдер LLM для пробы: таймаут ≤ 12 с, один запрос (``retries=1``).

    Конфигурация — из резолвера (сохранённая, не черновик формы). URL
    компании (``openai_compatible`` всегда, ``gigachat`` при
    ``base_url_from_company``) проверяет сам адаптер через ``net_guard``
    (``ensure_url_allowed`` — до HTTP-вызова). GigaChat без ключа —
    системная заглушка (``name == 'stub'``), её проба не вызывает.
    """
    timeout = min(float(cfg.timeout), PROBE_LLM_TIMEOUT)
    if cfg.provider == 'openai_compatible':
        from ai_checks.adapters.llm_openai import OpenAICompatibleProvider

        return OpenAICompatibleProvider(
            api_key=cfg.api_key,
            model=cfg.model,
            base_url=cfg.base_url,
            timeout=timeout,
            verify_ssl=cfg.verify_ssl,
            retries=1,
        )
    if cfg.provider == 'gigachat':
        if not cfg.api_key:
            from ai_checks.adapters.llm_http import StubLLMProvider

            return StubLLMProvider()
        from ai_checks.adapters.llm_http import GigaChatProvider

        return GigaChatProvider(
            cfg.api_key,
            model=cfg.model,
            timeout=timeout,
            retries=1,
            verify_ssl=cfg.verify_ssl,
            api_base_url=cfg.base_url,
            base_url_from_company=cfg.base_url_from_company,
        )
    raise AIProviderConfigError(
        f'Провайдер LLM {cfg.provider!r} пробой не поддерживается',
    )


def _build_probe_embeddings(cfg):
    """Сервис эмбеддингов для пробы: таймаут ≤ 10 с, параметры из резолвера.

    Ретраи адаптеров не настраиваются конструктором и не увеличиваются;
    ограничен таймаут каждой попытки. Провайдер ``onnx`` — только системный
    путь (локальная модель, без сети).
    """
    timeout = min(float(cfg.timeout), PROBE_EMBEDDING_TIMEOUT)
    if cfg.provider == 'cloudru':
        from ai_checks.adapters.embedding_onnx import CloudRuEmbedding

        return CloudRuEmbedding(
            api_key=cfg.api_key,
            base_url=cfg.base_url,
            model=cfg.model,
            dim=cfg.dim,
            timeout=timeout,
            verify_ssl=cfg.verify_ssl,
            base_url_from_company=cfg.base_url_from_company,
        )
    if cfg.provider == 'gigachat':
        from ai_checks.adapters.embedding_gigachat import GigaChatEmbedding

        return GigaChatEmbedding(
            authorization_key=cfg.api_key,
            model=cfg.model,
            dim=cfg.dim,
            timeout=timeout,
            batch_size=cfg.batch_size,
            verify_ssl=cfg.verify_ssl,
            api_base_url=cfg.base_url,
            base_url_from_company=cfg.base_url_from_company,
        )
    if cfg.provider == 'openai_compatible':
        from ai_checks.adapters.embedding_openai import (
            OpenAICompatibleEmbedding,
        )

        return OpenAICompatibleEmbedding(
            api_key=cfg.api_key,
            base_url=cfg.base_url,
            model=cfg.model,
            dim=cfg.dim,
            timeout=timeout,
            batch_size=cfg.batch_size,
            verify_ssl=cfg.verify_ssl,
        )
    if cfg.provider == 'onnx':
        from ai_checks.adapters.embedding_onnx import BgeM3OnnxEmbedding

        return BgeM3OnnxEmbedding(dim=cfg.dim)
    raise AIProviderConfigError(
        f'Провайдер эмбеддингов {cfg.provider!r} пробой не поддерживается',
    )


def _probe_llm(company, secrets: tuple[str, ...]) -> dict:
    """Проба LLM: один ``ping`` и безопасный статус (успех/ошибка)."""
    try:
        cfg = resolve_llm_config(company)
        secrets = secrets + (cfg.api_key,)
        provider = _build_probe_llm(cfg)
        if getattr(provider, 'name', '') == 'stub':
            # Системный путь без ключа GigaChat: сетевого вызова нет.
            return {
                'section': 'llm',
                'level': 'info',
                'text': (
                    'LLM: системные настройки — API-ключ не задан, '
                    'используется заглушка; подключение не проверялось'
                ),
            }
        provider.complete(PROBE_LLM_MESSAGES)
    except Exception as exc:  # noqa: BLE001 — проба не должна ронять страницу
        text = _safe_error_text(exc, secrets)
        logger.warning('Проба ИИ компании (LLM) не удалась: %s', text)
        return {
            'section': 'llm',
            'level': 'error',
            'text': f'LLM: ошибка — {text}',
        }
    logger.info(
        'Проба ИИ компании (LLM): подключение OK (%s, %s)',
        cfg.provider, cfg.model,
    )
    return {
        'section': 'llm',
        'level': 'ok',
        'text': f'LLM: подключение OK ({cfg.provider}, {cfg.model})',
    }


def _probe_embeddings(company, secrets: tuple[str, ...]) -> dict:
    """Проба эмбеддингов: вектор, ``len == dim`` и пространство (R1)."""
    try:
        cfg = resolve_embedding_config(company)
        secrets = secrets + (cfg.api_key,)
        service = _build_probe_embeddings(cfg)
        vectors = service.embed_texts(PROBE_EMBEDDING_TEXTS)
    except Exception as exc:  # noqa: BLE001 — проба не должна ронять страницу
        text = _safe_error_text(exc, secrets)
        logger.warning('Проба ИИ компании (эмбеддинги) не удалась: %s', text)
        return {
            'section': 'embeddings',
            'level': 'error',
            'text': f'Эмбеддинги: ошибка — {text}',
        }
    if not vectors:
        logger.warning('Проба ИИ компании (эмбеддинги): пустой ответ')
        return {
            'section': 'embeddings',
            'level': 'error',
            'text': 'Эмбеддинги: ошибка — провайдер не вернул вектор',
        }
    actual = len(vectors[0])
    if actual != cfg.dim:
        # Явный отказ (план §2.9, §2.10): иная размерность несовместима с
        # индексом; старые чанки не портятся, векторы не подменяются.
        logger.warning(
            'Проба ИИ компании (эмбеддинги): размерность %d вместо %d',
            actual, cfg.dim,
        )
        return {
            'section': 'embeddings',
            'level': 'error',
            'text': (
                f'Эмбеддинги: получена размерность {actual} вместо '
                f'{cfg.dim} — модель несовместима с индексом'
            ),
        }
    logger.info(
        'Проба ИИ компании (эмбеддинги): OK, пространство %s', cfg.space,
    )
    return {
        'section': 'embeddings',
        'level': 'ok',
        'text': (
            f'Эмбеддинги: подключение OK, пространство {cfg.space}, '
            f'размерность {cfg.dim}'
        ),
    }


def run_connection_probe(company, row=None) -> list[dict]:
    """Проба сохранённой конфигурации компании (T8 плана v2, §2.9).

    Ничего не пишет: настройки не меняются, ``LLMCallLog`` не пополняется.
    Возвращает два статуса (LLM и эмбеддинги) для HTML-блока результата:
    ``{'section', 'level', 'text'}``, где ``level`` — ``ok``/``error``/
    ``info``. Ключи и тела ответов в текст не попадают (санитизация).
    """
    if row is None:
        row = get_company_ai_settings(company)
    secrets = _row_secrets(row)
    return [
        _probe_llm(company, secrets),
        _probe_embeddings(company, secrets),
    ]


# --- страница настроек ------------------------------------------------------


def _render_page(request, company, row, form, probe_results=None):
    """Отрисовать страницу «ИИ компании» (форма, маска ключей, проба)."""
    return render(request, 'ai_checks/ai_settings.html', {
        'company': company,
        'form': form,
        'settings_row': row,
        'llm_key_set': form.llm_key_set,
        'embedding_key_set': form.embedding_key_set,
        'available_models': [
            code for code, _label in getattr(
                settings, 'AI_AVAILABLE_MODELS', [],
            )
        ],
        'probe_results': probe_results or [],
    })


@login_required
@require_http_methods(['GET', 'POST'])
@never_cache
def ai_settings(request):
    """Настройки ИИ компании: форма, маска ключей, PRG и проба (T8)."""
    _ensure_enabled()
    company = _company_admin_company(request)
    row = get_company_ai_settings(company)

    if request.method == 'POST':
        if request.POST.get('action') == 'test':
            # Проба (T8): только чтение сохранённой конфигурации. Форму не
            # валидируем и ничего не сохраняем — даже если в том же POST
            # пришли поля формы или чужой company_id.
            form = CompanyAISettingsForm(company=company, ai_settings=row)
            return _render_page(
                request, company, row, form,
                probe_results=run_connection_probe(company, row),
            )
        form = CompanyAISettingsForm(
            request.POST, company=company, ai_settings=row,
        )
        if form.is_valid():
            try:
                save_company_ai_settings(
                    company, data=form.save_data(), actor=request.user,
                )
            except AIProviderConfigError as exc:
                # Текст ошибки сервиса безопасен (без ключей/токенов);
                # запись при ошибке не меняется (проверки до записи).
                form.add_error(None, str(exc))
            else:
                messages.success(request, 'Настройки ИИ компании сохранены.')
                if form.space_change_warning:
                    messages.warning(request, form.space_change_warning)
                return redirect('ai_checks:ai_settings')
    else:
        form = CompanyAISettingsForm(company=company, ai_settings=row)

    return _render_page(request, company, row, form)
