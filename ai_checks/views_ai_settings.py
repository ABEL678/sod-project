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
"""

from __future__ import annotations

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
    save_company_ai_settings,
)
from ai_checks.forms import CompanyAISettingsForm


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


@login_required
@require_http_methods(['GET', 'POST'])
@never_cache
def ai_settings(request):
    """Настройки ИИ компании (LLM + эмбеддинги): форма, маска ключей, PRG."""
    _ensure_enabled()
    company = _company_admin_company(request)
    row = get_company_ai_settings(company)

    if request.method == 'POST':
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
    })
