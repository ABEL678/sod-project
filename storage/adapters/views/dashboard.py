"""Дашборд, участники, обратная связь.

Перенесено из storage/adapters/views.py (шаг ТД-2).
"""

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponseBadRequest, JsonResponse
from django import forms
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy
from django.views import View
from django.views.generic import TemplateView, UpdateView

from storage.adapters.local_storage import LocalFileStorage
from storage.domain.models import (
    Company,
    Feedback,
    Project,
    ProjectMembership,
    Section,
    UserProfile,
)
from storage.domain.services import (
    FeedbackRateLimited,
    add_company_member,
    attach_user_to_company,
    get_company_members,
    get_user_company,
    list_feedback,
    remove_company_member,
    submit_feedback,
    update_company_info,
    update_feedback_status,
)


class EditMemberForm(forms.ModelForm):
    email = forms.EmailField(label='Email', required=False)
    projects = forms.ModelMultipleChoiceField(
        queryset=Project.objects.none(),
        required=False,
        label='Проекты',
    )
    allowed_sections = forms.ModelMultipleChoiceField(
        queryset=Section.objects.none(),
        required=False,
        label='Разделы',
    )

    class Meta:
        model = UserProfile
        fields = ('role', 'company', 'phone')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ('email', 'phone'):
            self.fields[name].widget.attrs['class'] = 'form-control form-control-sm'
        self.fields['role'].widget.attrs['class'] = 'form-select form-select-sm'
        self.fields['company'].widget.attrs['class'] = 'form-select form-select-sm'
        self.fields['projects'].widget.attrs.update({
            'class': 'form-select form-select-sm',
            'size': '5',
        })
        self.fields['allowed_sections'].widget.attrs.update({
            'class': 'form-select form-select-sm',
            'size': '5',
        })

        company = self.instance.company if self.instance else None
        if self.is_bound:
            selected_company = self.data.get('company')
            if selected_company:
                company = (
                    Company.objects.filter(pk=selected_company).first()
                    or company
                )
        if company is not None:
            self.fields['projects'].queryset = Project.objects.filter(
                company=company
            ).order_by('code')
            self.fields['allowed_sections'].queryset = Section.objects.filter(
                project__company=company
            ).exclude(code='COMMON').select_related(
                'project'
            ).order_by('project__code', 'order')
            if self.instance.user_id:
                self.fields['projects'].initial = list(
                    ProjectMembership.objects.filter(
                        user=self.instance.user,
                        project__company=company,
                    ).values_list('project_id', flat=True)
                )
                self.fields['allowed_sections'].initial = list(
                    self.instance.allowed_sections.values_list('pk', flat=True)
                )

        if self.instance and self.instance.user_id:
            self.fields['email'].initial = self.instance.user.email

    def save(self, commit=True):
        profile = super().save(commit=False)
        user = profile.user
        user.email = self.cleaned_data.get('email', '')
        user.save()
        if commit:
            profile.save()
            profile.allowed_sections.set(
                self.cleaned_data.get('allowed_sections') or []
            )
            if profile.company_id:
                selected_projects = self.cleaned_data.get('projects') or []
                ProjectMembership.objects.filter(
                    user=user,
                    project__company=profile.company,
                ).exclude(project__in=selected_projects).delete()
                project_role = (
                    profile.role
                    if profile.role in dict(
                        ProjectMembership.ROLE_IN_PROJECT_CHOICES
                    )
                    else 'gip'
                )
                for project in selected_projects:
                    ProjectMembership.objects.update_or_create(
                        user=user,
                        project=project,
                        defaults={'role_in_project': project_role},
                    )
        return profile


class EditMemberView(LoginRequiredMixin, UserPassesTestMixin, UpdateView):
    model = UserProfile
    form_class = EditMemberForm
    template_name = 'storage/edit_member.html'
    success_url = reverse_lazy('storage:dashboard')

    def test_func(self):
        user = self.request.user
        if user.is_superuser:
            return True
        profile = getattr(user, 'userprofile', None)
        return profile is not None and profile.role in ('admin', 'gip')

    def get_queryset(self):
        queryset = UserProfile.objects.select_related('user', 'company')
        actor = self.request.user
        if actor.is_superuser:
            return queryset
        actor_profile = getattr(actor, 'userprofile', None)
        if actor_profile is None:
            return queryset.none()
        queryset = queryset.filter(company=actor_profile.company)
        if actor_profile.role != 'admin':
            queryset = queryset.exclude(role='admin')
        return queryset

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        actor = self.request.user
        actor_profile = getattr(actor, 'userprofile', None)
        if not actor.is_superuser:
            form.fields['company'].queryset = Company.objects.filter(
                pk=actor_profile.company_id
            )
            form.fields['company'].disabled = True
            if actor_profile.role != 'admin':
                form.fields['role'].choices = [
                    choice
                    for choice in form.fields['role'].choices
                    if choice[0] != 'admin'
                ]
        return form

    def form_valid(self, form):
        actor = self.request.user
        if not actor.is_superuser:
            actor_profile = getattr(actor, 'userprofile', None)
            if (
                self.object.role == 'admin'
                or form.cleaned_data.get('role') == 'admin'
            ) and actor_profile.role != 'admin':
                raise PermissionDenied(
                    'Только администратор может изменять администраторов'
                )
            form.instance.company = actor_profile.company
        return super().form_valid(form)


class DeleteMemberView(LoginRequiredMixin, UserPassesTestMixin, View):
    def test_func(self):
        user = self.request.user
        if user.is_superuser:
            return True
        profile = getattr(user, 'userprofile', None)
        return profile is not None and profile.role == 'admin'

    def post(self, request, pk):
        queryset = UserProfile.objects.select_related('user', 'company')
        if not request.user.is_superuser:
            actor_profile = getattr(request.user, 'userprofile', None)
            queryset = queryset.filter(company=actor_profile.company)
        profile = get_object_or_404(queryset, pk=pk)
        remove_company_member(
            request.user,
            profile.company,
            profile.user,
        )
        messages.success(request, 'Участник удалён из компании.')
        return redirect('storage:dashboard')


class DashboardView(LoginRequiredMixin, UserPassesTestMixin, TemplateView):
    template_name = 'storage/dashboard.html'

    def test_func(self):
        user = self.request.user
        if user.is_superuser:
            return True
        profile = getattr(user, 'userprofile', None)
        return profile is not None and profile.role in ('admin', 'gip')

    def get_company(self):
        company = get_user_company(self.request.user)
        if company is None and self.request.user.is_superuser:
            company = Company.objects.first()
        return company

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        company = self.get_company()
        context['company'] = company
        context['members'] = (
            get_company_members(company)
            if company is not None
            else UserProfile.objects.none()
        )
        context['role_choices'] = UserProfile.ROLE_CHOICES
        context['available_users'] = (
            get_user_model()
            .objects.filter(
                Q(userprofile__isnull=True)
                | Q(userprofile__company__isnull=True)
            )
            .order_by('last_name', 'username')
            if company is not None
            else get_user_model().objects.none()
        )
        context['available_sections'] = (
            Section.objects.filter(project__company=company)
            .select_related('project')
            .order_by('project__code', 'order')
            if company is not None
            else Section.objects.none()
        )
        context['all_companies'] = (
            Company.objects.order_by('name')
            if self.request.user.is_superuser
            else Company.objects.none()
        )
        context['projects'] = (
            Project.objects.filter(company=company).order_by('code')
            if company is not None
            else Project.objects.none()
        )
        return context

    def post(self, request):
        company = self.get_company()
        if company is None:
            messages.error(request, 'Компания не найдена.')
            return redirect('storage:dashboard')

        action = request.POST.get('action')
        try:
            if action == 'update_company':
                update_company_info(
                    company,
                    name=request.POST.get('name', '').strip(),
                    logo=request.FILES.get('logo'),
                    is_private=request.POST.get('is_private') == 'on',
                )
                messages.success(request, 'Информация о компании обновлена.')
            elif action == 'add_member':
                username = request.POST.get('username', '').strip()
                user = None
                if username:
                    user = get_user_model().objects.filter(
                        username=username
                    ).first()
                    if user is None:
                        password = request.POST.get('password', '')
                        if not password:
                            raise ValueError(
                                'Для нового пользователя укажите пароль'
                            )
                        # Спринт 5: create_user обходит AUTH_PASSWORD_VALIDATORS —
                        # валидируем вручную, чтобы «123» не прошёл.
                        from django.contrib.auth.password_validation import (
                            validate_password,
                        )
                        from django.core.exceptions import ValidationError as _ValidationError

                        try:
                            validate_password(password)
                        except _ValidationError as exc:
                            raise ValueError('; '.join(exc.messages))
                        user = get_user_model().objects.create_user(
                            username=username,
                            password=password,
                        )
                else:
                    user = get_user_model().objects.filter(
                        pk=request.POST.get('user_id')
                    ).first()

                if user is None:
                    raise ValueError('Пользователь не найден')

                selected_company = company
                company_id = request.POST.get('company_id')
                if request.user.is_superuser and company_id:
                    selected_company = (
                        Company.objects.filter(pk=company_id).first()
                        or company
                    )

                allowed_sections = [
                    int(pk)
                    for pk in request.POST.getlist('allowed_sections')
                    if str(pk).isdigit()
                ]
                role = request.POST.get('role', '')
                profile = add_company_member(
                    request.user,
                    selected_company,
                    user,
                    role,
                    allowed_sections,
                )

                profile.phone = request.POST.get('phone', '').strip()
                profile.save(update_fields=['phone'])

                full_name = request.POST.get('full_name', '').strip()
                if full_name:
                    parts = full_name.split()
                    user.first_name = parts[0]
                    user.last_name = ' '.join(parts[1:])
                email = request.POST.get('email', '').strip()
                if email:
                    user.email = email
                user.save()

                project_id = request.POST.get('project_id')
                if project_id:
                    project = Project.objects.filter(
                        pk=project_id,
                        company=selected_company,
                    ).first()
                    if project is not None:
                        project_role = (
                            role
                            if role in dict(
                                ProjectMembership.ROLE_IN_PROJECT_CHOICES
                            )
                            else 'gip'
                        )
                        ProjectMembership.objects.update_or_create(
                            project=project,
                            user=user,
                            defaults={'role_in_project': project_role},
                        )

                messages.success(request, 'Участник добавлен.')
            elif action == 'remove_member':
                user = get_user_model().objects.filter(
                    pk=request.POST.get('user_id')
                ).first()
                if user is not None:
                    remove_company_member(request.user, company, user)
                    messages.success(request, 'Участник удалён из компании.')
        except (PermissionDenied, ValueError) as exc:
            messages.error(request, str(exc))

        return redirect('storage:dashboard')


class AttachCompanyView(LoginRequiredMixin, View):
    """Спринт 8, задача 7: «Моя компания» — привязка пользователя к компании.

    POST company_id (+ опционально role) из Панели управления:
    - superuser может привязать себя к любой компании и сменить её;
    - админ компании может привязывать пользователей к своей компании;
    - остальные получают PermissionDenied (сообщение в messages).
    """

    def post(self, request):
        company = Company.objects.filter(
            pk=request.POST.get('company_id')
        ).first()
        if company is None:
            messages.error(request, 'Выберите компанию из списка.')
            return redirect('storage:dashboard')

        role = request.POST.get('role', 'admin')
        try:
            attach_user_to_company(
                request.user,
                company,
                role=role,
                actor=request.user,
            )
        except (PermissionDenied, ValueError) as exc:
            messages.error(request, str(exc))
            return redirect('storage:dashboard')

        messages.success(
            request, f'Вы привязаны к компании «{company.name}».'
        )
        return redirect('storage:dashboard')


FEEDBACK_STATUS_BADGE = {
    "NEW": "cde-badge--new",
    "IN_PROGRESS": "cde-badge--in_progress",
    "RESOLVED": "cde-badge--done",
    "REJECTED": "cde-badge--rejected",
}

FEEDBACK_CATEGORY_BADGE = {
    "BUG": "cde-badge--attention",
    "UX": "cde-badge--review",
    "IDEA": "cde-badge--wait",
    "OTHER": "cde-badge--closed",
}


class SubmitFeedbackView(LoginRequiredMixin, View):
    """Принимает обратную связь из модалки через fetch/POST."""

    def post(self, request):
        company = get_user_company(request.user)

        try:
            feedback = submit_feedback(
                request.user,
                company,
                request.POST.get("message", ""),
                category=request.POST.get("category") or Feedback.Category.BUG,
                page_url=request.POST.get("page_url", ""),
                contact_email=request.POST.get("contact_email", ""),
                screenshot=request.FILES.get("screenshot"),
                file_storage=LocalFileStorage(),
            )
        except PermissionDenied as exc:
            return JsonResponse(
                {
                    "ok": False,
                    "errors": {"non_field_errors": [str(exc)]},
                },
                status=403,
            )
        except FeedbackRateLimited as exc:
            response = JsonResponse(
                {
                    "ok": False,
                    "errors": {"non_field_errors": [str(exc)]},
                },
                status=429,
            )
            response["Retry-After"] = str(exc.retry_after)
            return response
        except ValidationError as exc:
            if getattr(exc, "error_dict", None):
                errors = exc.message_dict
            else:
                errors = {"non_field_errors": exc.messages}
            return JsonResponse({"ok": False, "errors": errors}, status=400)

        return JsonResponse({"ok": True, "id": feedback.pk})


class FeedbackListView(LoginRequiredMixin, UserPassesTestMixin, View):
    """Список обратной связи компании для администратора."""

    raise_exception = True
    paginate_by = 50

    def test_func(self):
        user = self.request.user
        return user.is_superuser or getattr(
            getattr(user, "userprofile", None), "role", None
        ) == "admin"

    def get(self, request):
        is_superuser = request.user.is_superuser
        companies = None

        if is_superuser:
            companies = Company.objects.order_by("name")
            company = None
            raw_company = (request.GET.get("company") or "").strip()
            if raw_company:
                try:
                    company = companies.filter(pk=int(raw_company)).first()
                except (TypeError, ValueError):
                    company = None
                if company is None:
                    return HttpResponseBadRequest("Компания не найдена")
            if company is None:
                company = get_user_company(request.user) or companies.first()
        else:
            company = get_user_company(request.user)

        if company is None:
            return HttpResponseBadRequest("Не указана компания")

        status = (request.GET.get("status") or "").strip() or None
        category = (request.GET.get("category") or "").strip() or None

        try:
            queryset = list_feedback(
                request.user,
                company,
                status=status,
                category=category,
            )
        except ValidationError as exc:
            return HttpResponseBadRequest(str(exc))

        paginator = Paginator(queryset, self.paginate_by)
        page_obj = paginator.get_page(request.GET.get("page"))

        feedback_items = list(page_obj.object_list)
        for item in feedback_items:
            item.status_badge_class = FEEDBACK_STATUS_BADGE.get(
                item.status, "cde-badge--closed"
            )
            item.category_badge_class = FEEDBACK_CATEGORY_BADGE.get(
                item.category, "cde-badge--closed"
            )

        return render(
            request,
            "feedback_list.html",
            {
                "page_obj": page_obj,
                "feedback_items": feedback_items,
                "status_choices": Feedback.Status.choices,
                "category_choices": Feedback.Category.choices,
                "current_status": status or "",
                "current_category": category or "",
                "companies": companies,
                "selected_company_id": company.pk,
            },
        )


class FeedbackStatusUpdateView(LoginRequiredMixin, View):
    """AJAX-смена статуса/комментария обратной связи."""

    def post(self, request, feedback_id):
        feedback = get_object_or_404(Feedback, pk=feedback_id)
        try:
            updated = update_feedback_status(
                request.user,
                feedback,
                request.POST.get("status") or feedback.status,
                request.POST.get("admin_comment"),
            )
        except PermissionDenied as exc:
            return JsonResponse(
                {
                    "ok": False,
                    "errors": {"non_field_errors": [str(exc)]},
                },
                status=403,
            )
        except ValidationError as exc:
            if getattr(exc, "error_dict", None):
                errors = exc.message_dict
            else:
                errors = {"non_field_errors": exc.messages}
            return JsonResponse({"ok": False, "errors": errors}, status=400)

        return JsonResponse(
            {
                "ok": True,
                "id": updated.pk,
                "status": updated.status,
                "status_display": updated.get_status_display(),
                "status_class": FEEDBACK_STATUS_BADGE.get(
                    updated.status, "cde-badge--closed"
                ),
            }
        )
