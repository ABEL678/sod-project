"""Вьюхи страницы «Почта» (P-1, Спека P1) — тонкие, HTMX-фрагменты.

Правила: бизнес-логика — только в mail.domain.services; здесь состав
контекста, права и редиректы. Действия P-3 («Создать задание»,
«Зарегистрировать документ», «Перенаправить») — вьюхи-заглушки 501
с явной пометкой этапа; панель и маршруты присутствуют (правило 3
Спеки «НЕТ UI — НЕТ ФИЧИ» соблюдено на уровне реестра и карточки).
"""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.models import User  # type: ignore[attr-defined]
from django.core.exceptions import PermissionDenied
from django.http import FileResponse, HttpResponse, Http404
from django.shortcuts import redirect
from django.urls import reverse
from django.views import View
from django.views.generic import TemplateView

from mail.adapters.filters import IncomingEmailFilter
from mail.domain.models import EmailAttachment, IncomingEmail
from mail.domain.services import (
    EMAIL_CATEGORY_CODES,
    assign_email,
    can_assign_email,
    can_change_category,
    can_mark_spam,
    can_view_mail_registry,
    get_mail_company,
    mark_email_as_spam,
    restore_email_from_spam,
    set_email_category,
    visible_emails,
)
from storage.domain.models import Project, UserProfile


class MailAccessMixin(LoginRequiredMixin):
    """Доступ к почтовому контуру: вход, затем штатные роли компании."""

    def dispatch(self, request, *args, **kwargs):
        # Аноним — редирект на вход (LoginRequiredMixin); вошедшему без
        # штатной роли — 403 по конвенции ядра (PermissionDenied).
        if request.user.is_authenticated and not can_view_mail_registry(request.user):
            raise PermissionDenied('Нет доступа к разделу «Почта»')
        return super().dispatch(request, *args, **kwargs)


def _mail_context_flags(user) -> dict:
    return {
        'can_assign_email': can_assign_email(user),
        'can_change_category': can_change_category(user),
        'can_mark_spam': can_mark_spam(user),
    }


def _get_visible_email(user, email_id: int) -> IncomingEmail:
    """Письмо из видимого реестра или 404 (чужие письма не видны)."""
    email = (
        visible_emails(user)
        .filter(pk=email_id)
        .first()
    )
    if email is None:
        # Для пользователя с правом «спам» письмо-спам тоже видно.
        if can_mark_spam(user):
            company = get_mail_company(user)
            email = IncomingEmail.objects.filter(pk=email_id, company=company).first()
        if email is None:
            raise Http404('Письмо не найдено')
    return email


class MailInboxView(MailAccessMixin, TemplateView):
    """Страница «Почта»: реестр с фильтрами (HTMX-перегрузка списка)."""

    template_name = 'mail/inbox.html'
    partial_template_name = 'mail/_inbox_table.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        company = get_mail_company(self.request.user)
        filter_set = IncomingEmailFilter(
            self.request.GET or None,
            queryset=visible_emails(self.request.user),
        )
        # Скоупы справочников фильтров — только своя компания.
        filter_set.filters['project'].queryset = Project.objects.filter(
            company=company,
            is_deleted=False,
        ).order_by('code')
        # assigned_to модели — FK на User: queryset фильтра обязан быть
        # User, иначе ModelChoiceField падает с ValueError «Cannot query
        # "UserProfile"» (регрессия P-1.1). Скоуп — штатные пользователи
        # своей компании (внешние роли заказчик/смежник — исключены).
        filter_set.filters['assigned_to'].queryset = (
            User.objects
            .filter(userprofile__company=company)
            .exclude(userprofile__role__in=('customer', 'contractor'))
        )
        emails = filter_set.qs
        context.update({
            'filter': filter_set,
            'emails': emails,
            'status_choices': IncomingEmail.Status.choices,
            'category_choices': EMAIL_CATEGORY_CODES,
            **_mail_context_flags(self.request.user),
        })
        return context

    def render_to_response(self, context, **response_kwargs):
        # HTMX: отдаём только фрагмент списка (_inbox_table.html).
        template_names = (
            [self.partial_template_name] if self.request.htmx else [self.template_name]
        )
        response_kwargs.setdefault('content_type', self.content_type)
        return self.response_class(
            request=self.request,
            template=template_names,
            context=context,
            using=self.template_engine,
            **response_kwargs,
        )


class MailEmailCardView(MailAccessMixin, TemplateView):
    """Карточка письма: вложения, панель действий, индикатор LLM-подсказки."""

    template_name = 'mail/email_card.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        email = _get_visible_email(self.request.user, kwargs['email_id'])
        company = get_mail_company(self.request.user)
        context.update({
            'email': email,
            'attachments': email.attachments.all(),
            'task_links': email.task_links.select_related('task'),
            'document_links': email.document_links.select_related('document'),
            'category_choices': EMAIL_CATEGORY_CODES,
            'project_choices': Project.objects.filter(
                company=email.company, is_deleted=False,
            ).order_by('code'),
            'staff_choices': (
                UserProfile.objects
                .filter(company=email.company)
                .exclude(role__in=('customer', 'contractor'))
                .select_related('user')
            ),
            **_mail_context_flags(self.request.user),
        })
        return context


class MailEmailActionMixin(MailAccessMixin):
    """Общая механика POST-действий над письмом."""

    def post(self, request, email_id: int):
        email = _get_visible_email(request.user, email_id)
        try:
            result = self.run_action(request, email)
        except PermissionDenied:
            raise
        except ValueError as error:
            messages.error(request, str(error))
        else:
            if result is not None:
                messages.success(request, self.success_message.format(**result))
        return redirect(reverse('mail:email_card', args=[email.pk]))

    def run_action(self, request, email):
        raise NotImplementedError


class MailAssignActionView(MailEmailActionMixin, View):
    """Привязка письма к проекту и исполнителю — ГИП и РО."""

    success_message = 'Письмо привязано к проекту и исполнителю.'

    def run_action(self, request, email):
        project_id = (request.POST.get('project_id') or '').strip() or None
        assignee_id = (request.POST.get('assignee_id') or '').strip() or None
        if project_id is not None and not project_id.isdigit():
            project_id = None
        if assignee_id is not None and not assignee_id.isdigit():
            assignee_id = None
        if project_id is None and assignee_id is None:
            raise ValueError('Выберите проект или исполнителя')
        assign_email(
            request.user,
            email.pk,
            project_id=int(project_id) if project_id else None,
            assignee_id=int(assignee_id) if assignee_id else None,
        )
        return None


class MailCategoryActionView(MailEmailActionMixin, View):
    """Подтверждение/изменение категории (LLM-подсказка — P-5)."""

    success_message = 'Категория письма обновлена.'

    def run_action(self, request, email):
        category = (request.POST.get('category') or '').strip()
        confidence_raw = (request.POST.get('category_confidence') or '').strip()
        confidence = None
        if confidence_raw:
            try:
                confidence = float(confidence_raw)
            except ValueError:
                raise ValueError('Уверенность должна быть числом 0..1')
            if not 0 <= confidence <= 1:
                raise ValueError('Уверенность должна быть числом 0..1')
        set_email_category(request.user, email.pk, category, confidence)
        return None


class MailSpamActionView(MailEmailActionMixin, View):
    """Пометка «Спам» — скрытие из общих списков (восстановимо)."""

    success_message = 'Письмо помечено как спам (восстановимо).'

    def run_action(self, request, email):
        mark_email_as_spam(request.user, email.pk)
        return None


class MailSpamRestoreActionView(MailEmailActionMixin, View):
    """Восстановление письма из спама."""

    success_message = 'Письмо восстановлено из спама.'

    def run_action(self, request, email):
        restore_email_from_spam(request.user, email.pk)
        return None


class _MailStubActionView(MailAccessMixin, View):
    """Заглушка действий P-3: маршрут и панель есть, реализация — P-3."""

    stub_label = ''
    stub_stage = 'P-3'

    def get(self, request, email_id: int):
        _get_visible_email(request.user, email_id)
        return self._stub()

    def post(self, request, email_id: int):
        _get_visible_email(request.user, email_id)
        return self._stub()

    def _stub(self) -> HttpResponse:
        return HttpResponse(
            f'<div class="alert alert-info" data-role="mail-stub" '
            f'data-stage="{self.stub_stage}">'
            f'Действие «{self.stub_label}» будет реализовано в этапе {self.stub_stage}.'
            f'</div>',
            status=501,
        )


class MailCreateTaskStubView(_MailStubActionView):
    stub_label = 'Создать задание'


class MailRegisterDocumentStubView(_MailStubActionView):
    stub_label = 'Зарегистрировать документ'


class MailForwardStubView(_MailStubActionView):
    stub_label = 'Перенаправить'


class MailAttachmentDownloadView(MailAccessMixin, View):
    """Выдача вложения (файл через FileStorage) — только своей компании."""

    def get(self, request, attachment_id: int):
        company = get_mail_company(request.user)
        queryset = EmailAttachment.objects.select_related('incoming_email__company')
        if request.user.is_superuser:
            attachment = queryset.filter(pk=attachment_id).first()
        else:
            attachment = queryset.filter(pk=attachment_id, incoming_email__company=company).first()
        if attachment is None:
            raise Http404('Вложение не найдено')
        return FileResponse(
            attachment.file.open('rb'),
            as_attachment=True,
            filename=attachment.filename,
        )
