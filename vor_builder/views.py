"""Вьюхи интеграции с Вор-билдером: действие «Сгенерировать ВОР», health-индикатор.

СОД → Вор-билдер: выбор СО документа проекта → передача через API →
показ результата (метрики, ошибки валидации, текстовая ссылка на ВОР).
При недоступности сервиса — понятная ошибка без записи об успешной ВОР.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core import signing
from django.http import HttpResponse, HttpResponseRedirect
from django.shortcuts import get_object_or_404, render
from django.views import View
from django.views.decorators.http import require_http_methods

from storage.domain.models import Document, Project
from storage.domain.services import (
    check_read_permission,
    get_accessible_projects,
)
from vor_builder.adapters import client
from vor_builder.errors import (
    VorBuilderConfigError,
    VorBuilderError,
    VorBuilderTimeoutError,
)

# Типы документов-спецификаций оборудования (СО) — фильтр по коду.
# Нет типового кода «СО» в DOC_TYPE_CHOICES — показываем все документы
# проекта с расширением .xlsx/.xls в названии; матчим по наименованию/шифру.
_SPEC_HINT_RE = re.compile(r'(СО|специф|spec)', re.IGNORECASE)


def _is_spec_like(document: Document) -> bool:
    """Эвристика: документ похож на СО (xlsx или в названии/шифре «СО»)."""
    name = document.name or ''
    code = document.code or ''
    version = document.current_version
    file_name = ''
    if version is not None and version.file:
        file_name = version.file.name or ''
    haystack = f'{name} {code} {file_name}'
    if file_name.lower().endswith(('.xlsx', '.xls')):
        return True
    return bool(_SPEC_HINT_RE.search(haystack))


def _project_documents(user, project: Project) -> list[Document]:
    """Доступные пользователю документы проекта (с проверкой чтения)."""
    docs = project.documents.all() if hasattr(project, 'documents') else Document.objects.filter(project=project)
    return [doc for doc in docs if check_read_permission(user, doc)]


def _spec_documents(user, project: Project) -> list[Document]:
    return [doc for doc in _project_documents(user, project) if _is_spec_like(doc)]


def _company_llm_config(project: Project) -> dict | None:
    """Настройки LLM компании проекта для передачи в Вор-билдер.

    Берутся из ``CompanyAISettings`` компании проекта (``resolve_llm_config``).
    Передаётся только провайдер ``openai_compatible``: Вор-билдер умеет
    OpenAI-совместимый endpoint, для прочих провайдеров (например, GigaChat
    с OAuth) LLM не передаётся — генерируются шаблоны.

    Ошибки конфигурации (``AIProviderConfigError``) не прерывают генерацию —
    возвращается None (шаблонный генератор). Ключ не логируется.
    """
    from ai_checks.domain.ai_settings import (
        AIProviderConfigError,
        resolve_llm_config,
    )

    try:
        cfg = resolve_llm_config(project.company)
    except AIProviderConfigError:
        return None
    if cfg.provider != 'openai_compatible':
        return None
    if not (cfg.api_key and cfg.base_url and cfg.model):
        return None
    return {
        'provider': cfg.provider,
        'base_url': cfg.base_url,
        'model': cfg.model,
        'api_key': cfg.api_key,
    }


class VorBuilderPanelView(LoginRequiredMixin, View):
    """HTMX-фрагмент панели «Сгенерировать ВОР» (вкладка документов проекта)."""

    template_name = 'vor_builder/_vor_panel.html'

    def get(self, request, project_id: int):
        project = get_object_or_404(
            get_accessible_projects(request.user), pk=project_id
        )
        specs = _spec_documents(request.user, project)
        return render(
            request,
            self.template_name,
            {
                'project': project,
                'spec_documents': specs,
                'vor_builder_healthy': client.check_health(),
            },
        )


class VorBuilderGenerateView(LoginRequiredMixin, View):
    """POST: передать выбранную СО в API Вор-билдера и показать результат."""

    template_name = 'vor_builder/_vor_result.html'

    def post(self, request, project_id: int):
        project = get_object_or_404(
            get_accessible_projects(request.user), pk=project_id
        )
        document_id = (request.POST.get('document_id') or '').strip()
        discipline = (request.POST.get('discipline') or '').strip()
        context: dict = {
            'project': project,
            'result': None,
            'error': None,
            'document_id': document_id,
        }

        if not document_id.isdigit():
            context['error'] = 'Выберите документ СО'
            return render(request, self.template_name, context)

        document = get_object_or_404(Document, pk=int(document_id), project=project)
        if not check_read_permission(request.user, document):
            context['error'] = 'Нет прав на чтение документа'
            return render(request, self.template_name, context)
        if not discipline:
            context['error'] = 'Укажите дисциплину (например, ВК)'
            return render(request, self.template_name, context)

        version = document.current_version
        if version is None or not version.file:
            context['error'] = 'У документа нет файла для передачи'
            return render(request, self.template_name, context)

        try:
            with version.file.open('rb') as handle:
                spec_bytes = handle.read()
            filename = (version.file.name or '').rsplit('/', 1)[-1] or 'spec.xlsx'
            llm_config = _company_llm_config(project)
            payload = client.call_vor_generations(
                discipline=discipline,
                spec_bytes=spec_bytes,
                spec_filename=filename,
                generator_type='hybrid' if llm_config else 'template',
                llm_config=llm_config,
            )
        except VorBuilderConfigError as exc:
            context['error'] = str(exc)
        except VorBuilderTimeoutError as exc:
            context['error'] = f'Вор-билдер недоступен: {exc}'
        except VorBuilderError as exc:
            context['error'] = f'Ошибка Вор-билдера: {exc}'
        else:
            context['result'] = payload
            context['output_url'] = (
                f'{client.ui_url()}'.rstrip('/') if client.ui_url() else ''
            )

        return render(request, self.template_name, context)


class VorBuilderHealthView(LoginRequiredMixin, View):
    """Health-индикатор Вор-билдера (HTMX-фрагмент)."""

    template_name = 'vor_builder/_vor_health.html'

    def get(self, request, project_id: int):
        project = get_object_or_404(
            get_accessible_projects(request.user), pk=project_id
        )
        healthy = client.check_health()
        return HttpResponse(
            render(
                request,
                self.template_name,
                {'project': project, 'vor_builder_healthy': healthy},
            ).content,
            content_type='text/html; charset=utf-8',
        )


# ============================================
# SSO ДЛЯ UI ВОР-БИЛДЕРА (nginx auth_request)
# ============================================

# Имя и соль подписанной SSO-cookie (общая с nginx auth_request).
_SSO_COOKIE = 'vor_sso'
_SSO_SALT = 'vor-builder.sso.v1'
_SSO_MAX_AGE = 12 * 3600  # 12 часов


def _sso_signing(salt: str):
    """Сериализатор подписи cookie на секрете Django."""
    return signing.TimestampSigner(key=settings.SECRET_KEY, salt=salt)


def _sso_value(user) -> str:
    """Подписанное значение SSO-cookie: «id|username|role»."""
    role = ''
    profile = getattr(user, 'userprofile', None)
    if profile is not None:
        role = profile.role or ''
    raw = f'{user.pk}|{user.get_username()}|{role}'
    return _sso_signing(_SSO_SALT).sign(raw)


def _sso_verified(request):
    """Проверить SSO-cookie и вернуть пользователя или None."""
    raw = request.COOKIES.get(_SSO_COOKIE)
    if not raw:
        return None
    try:
        value = _sso_signing(_SSO_SALT).unsign(raw, max_age=_SSO_MAX_AGE)
    except signing.BadSignature:
        return None
    user_id = str(value).split('|', 1)[0].strip()
    if not user_id.isdigit():
        return None
    User = get_user_model()
    user = User.objects.filter(pk=int(user_id), is_active=True).first()
    return user


@require_http_methods(['GET'])
def sso_auth(request):
    """Эндпоинт для nginx auth_request: 200 — пустит, 401 — нет.

    Любой активный пользователь СОД с действующей SSO-cookie получает доступ
    к UI Вор-билдера (ограничение по ролям спецификацией не задано).
    """
    user = _sso_verified(request)
    if user is None:
        return HttpResponse(status=401)

    response = HttpResponse(status=200)
    response['X-Vor-User'] = str(user.pk)
    return response


@login_required
def sso_login(request):
    """Выдать SSO-cookie на домен .stream-cad.ru и отправить в Вор-билдер."""
    next_url = (request.GET.get('next') or '').strip() or client.ui_url()
    # Открытый редирект запрещён: только URL Вор-билдера.
    target = next_url
    if not target:
        return HttpResponse(status=400, content='Вор-билдер не настроен')
    ui_origin = urlsplit(client.ui_url() or '')
    tgt_origin = urlsplit(target)
    if (ui_origin.scheme, ui_origin.netloc) != (tgt_origin.scheme, tgt_origin.netloc):
        target = client.ui_url()

    response = HttpResponseRedirect(target)
    cookie_domain = getattr(settings, 'VOR_SSO_COOKIE_DOMAIN', '') or None
    response.set_cookie(
        _SSO_COOKIE,
        _sso_value(request.user),
        max_age=_SSO_MAX_AGE,
        domain=cookie_domain,
        secure=True,
        httponly=True,
        samesite='Lax',
    )
    return response
