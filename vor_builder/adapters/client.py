"""Сервис-клиент СОД к REST API Вор-билдера (vor-builder).

Контракт Вор-билдера: GET /api/v1/health, POST /api/v1/generations
(см. openspec/changes/vor-builder-integration/design.md, D4).
Аутентификация — shared-токен в заголовке Authorization: Bearer.
Конфигурация — settings.VOR_BUILDER_* (env VOR_BUILDER_*).

Правила: HTTP-вызов только через httpx (как в ai_checks/agent_builder),
таймаут явный (30–60 с), fail-closed обработка 5xx/таймаут/ошибки сети,
токен не попадает в ошибки и логи.
"""

from __future__ import annotations

import json

import httpx
from django.conf import settings

from vor_builder.errors import (
    VorBuilderConfigError,
    VorBuilderError,
    VorBuilderTimeoutError,
)


def _api_url() -> str:
    """Базовый URL API Вор-билдера (fail-closed, без завершающего слэша)."""
    url = (getattr(settings, 'VOR_BUILDER_API_URL', '') or '').strip()
    if not url:
        raise VorBuilderConfigError(
            'Не настроен VOR_BUILDER_API_URL — интеграция с Вор-билдером недоступна'
        )
    return url.rstrip('/')


def _api_token() -> str:
    """Токен интеграции (fail-closed: пустой токен — конфигурационная ошибка)."""
    token = (getattr(settings, 'VOR_BUILDER_API_TOKEN', '') or '').strip()
    if not token:
        raise VorBuilderConfigError(
            'Не настроен VOR_BUILDER_API_TOKEN — интеграция с Вор-билдером недоступна'
        )
    return token


def _timeout() -> float:
    return float(getattr(settings, 'VOR_BUILDER_TIMEOUT', 60))


def ui_url() -> str:
    """URL интерфейса Вор-билдера для ссылки в навигации (пусто — не показывать)."""
    return (getattr(settings, 'VOR_BUILDER_UI_URL', '') or '').strip()


def _headers() -> dict[str, str]:
    return {'Authorization': f'Bearer {_api_token()}'}


def _error_detail(response: httpx.Response) -> str:
    """Краткий текст ошибки из ответа Вор-билдера (без токена)."""
    try:
        payload = response.json()
    except (ValueError, json.JSONDecodeError):
        return f'HTTP {response.status_code}'
    detail = payload.get('detail') if isinstance(payload, dict) else None
    return str(detail) if detail else f'HTTP {response.status_code}'


def check_health() -> bool:
    """Проверить доступность Вор-билдера. True — сервис отвечает 200.

    Не поднимает исключений: False при любом сбое (fail-closed).
    """
    try:
        url = _api_url()
        token = _api_token()
    except VorBuilderConfigError:
        return False
    try:
        response = httpx.get(
            f'{url}/api/v1/health',
            headers={'Authorization': f'Bearer {token}'},
            timeout=_timeout(),
        )
    except httpx.HTTPError:
        return False
    if response.status_code != 200:
        return False
    try:
        data = response.json()
    except (ValueError, json.JSONDecodeError):
        return False
    return isinstance(data, dict) and data.get('status') == 'ok'


def call_vor_generations(
    *,
    discipline: str,
    spec_path: str | None = None,
    spec_bytes: bytes | None = None,
    spec_filename: str = 'spec.xlsx',
    revision: str = '',
    revision_date: str = '',
    generator_type: str = 'template',
    llm_config: dict | None = None,
) -> dict:
    """Вызвать POST /api/v1/generations (СО → ВОР).

    Args:
        discipline: Код дисциплины (ВК, ОВ1, …).
        spec_path: Имя файла СО в data/input Вор-билдера (JSON-вариант).
        spec_bytes: Содержимое xlsx СО (multipart-вариант).
        spec_filename: Имя файла для multipart.
        revision: Ревизия (опционально).
        revision_date: ISO-дата (опционально).
        generator_type: template|hybrid.
        llm_config: Настройки LLM компании (provider, base_url, model,
            api_key). Не логируются; при None LLM не передаётся.

    Returns:
        JSON-тело ответа 201: {spec_id, vor_id, metrics,
        validation_errors, output_reference, status}.

    Raises:
        VorBuilderConfigError: не заданы URL/токен.
        VorBuilderTimeoutError: таймаут/сетевая ошибка.
        VorBuilderError: 4xx/5xx или неожиданный ответ.
    """
    url = f'{_api_url()}/api/v1/generations'
    headers = _headers()
    data: dict[str, str] = {'discipline': discipline}
    if revision:
        data['revision'] = revision
    if revision_date:
        data['revision_date'] = revision_date
    if generator_type:
        data['generator_type'] = generator_type
    if llm_config:
        data['llm_provider'] = str(llm_config.get('provider') or 'openai_compatible')
        data['llm_base_url'] = str(llm_config.get('base_url') or '')
        data['llm_model'] = str(llm_config.get('model') or '')
        data['llm_api_key'] = str(llm_config.get('api_key') or '')

    try:
        if spec_bytes is not None:
            response = httpx.post(
                url,
                headers=headers,
                data=data,
                files={
                    'spec': (
                        spec_filename,
                        spec_bytes,
                        'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    )
                },
                timeout=_timeout(),
            )
        else:
            if not spec_path:
                raise VorBuilderError('не указан файл СО')
            data['spec_path'] = spec_path
            response = httpx.post(
                url, headers=headers, json=data, timeout=_timeout()
            )
    except httpx.TimeoutException as exc:
        raise VorBuilderTimeoutError(
            'Вор-билдер не ответил вовремя (таймаут)'
        ) from exc
    except httpx.HTTPError as exc:
        raise VorBuilderTimeoutError(
            'Вор-билдер недоступен (сеть)'
        ) from exc

    if response.status_code == 201:
        try:
            payload = response.json()
        except (ValueError, json.JSONDecodeError) as exc:
            raise VorBuilderError(
                'Вор-билдер вернул некорректный JSON'
            ) from exc
        if not isinstance(payload, dict):
            raise VorBuilderError('Вор-билдер вернул неожиданный ответ')
        return payload

    if response.status_code == 401:
        raise VorBuilderError('Вор-билдер отклонил токен (401)')
    detail = _error_detail(response)
    raise VorBuilderError(
        f'Вор-билдер вернул ошибку {response.status_code}: {detail}'
    )


def download_vor_file(vor_id: int) -> bytes:
    """Скачать xlsx сформированной ВОР из Вор-билдера.

    Args:
        vor_id: ID ВОР в БД Вор-билдера (из ответа генерации).

    Returns:
        Содержимое xlsx-файла ВОР.

    Raises:
        VorBuilderConfigError: не заданы URL/токен.
        VorBuilderTimeoutError: таймаут/сетевая ошибка.
        VorBuilderError: 4xx/5xx, пустой файл или неожиданный ответ.
    """
    url = f'{_api_url()}/api/v1/generations/{int(vor_id)}/file'
    headers = _headers()
    try:
        response = httpx.get(url, headers=headers, timeout=_timeout())
    except httpx.TimeoutException as exc:
        raise VorBuilderTimeoutError(
            'Вор-билдер не ответил вовремя (таймаут)'
        ) from exc
    except httpx.HTTPError as exc:
        raise VorBuilderTimeoutError(
            'Вор-билдер недоступен (сеть)'
        ) from exc

    if response.status_code == 200:
        content = response.content
        if not content:
            raise VorBuilderError('Вор-билдер вернул пустой файл ВОР')
        return content

    if response.status_code == 401:
        raise VorBuilderError('Вор-билдер отклонил токен (401)')
    detail = _error_detail(response)
    raise VorBuilderError(
        f'Вор-билдер вернул ошибку {response.status_code}: {detail}'
    )
