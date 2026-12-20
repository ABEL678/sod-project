"""Вьюхи страницы «Почта» (P-1/P-2/P-3) — тонкие, HTMX-фрагменты.

Правила: бизнес-логика — только в mail.domain.services; здесь состав
контекста, права и редиректы. Действия P-3 («Создать задание»,
«Зарегистрировать документ», «Перенаправить») — реальные формы с
предзаполнением (Спека P3, правило 3 «НЕТ UI — НЕТ ФИЧИ»); ответы «Re:»
из задания, черновики «Fwd:», карточка исходящего с явной отправкой.
"""

from __future__ import annotations

import re
from datetime import date

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.models import User  # type: ignore[attr-defined]
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import FileResponse, HttpResponse, Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View
from django.views.generic import TemplateView

from mail.adapters.filters import IncomingEmailFilter, OwnerQueueFilter
from mail.domain.eml import EmlParseError
from mail.domain.models import (
    EmailAttachment,
    IncomingEmail,
    Mailbox,
    MailTask,
    OutgoingEmail,
)
from mail.domain.services import (
    MAIL_BULK_MAX_IDS,
    MAIL_DASHBOARD_DEFAULT_PERIOD,
    MAIL_IMPORT_MAX_BYTES,
    active_category_codes,
    assign_email,
    bulk_archive,
    bulk_confirm_binding,
    bulk_mark_spam,
    can_assign_email,
    can_change_category,
    can_confirm_binding,
    can_convert_email,
    can_fetch_mail,
    can_mark_spam,
    can_manage_mail_task,
    can_view_mail_registry,
    can_view_mail_dashboard,
    category_choices,
    category_titles,
    check_mailbox_connection,
    confirm_email_binding,
    create_task_from_email,
    default_assignee_for_email,
    fetch_mail_all,
    forward_email,
    get_mail_company,
    import_eml,
    mail_dashboard_metrics,
    manageable_mailbox,
    managed_mailboxes,
    mark_email_as_spam,
    my_mail_tasks,
    object_dossier,
    owner_confirmation_queue,
    owner_mailbox,
    owner_mailboxes,
    owner_queue_count,
    parse_category_confidence,
    parse_due_date,
    register_email_document,
    reply_to_task,
    restore_email_from_spam,
    save_mailbox_connection,
    send_outgoing_email,
    set_email_category,
    set_mail_task_status,
    stalled_accounts,
    visible_emails,
)
from storage.domain.models import DesignTask, Project, Section, UserProfile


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
        'can_fetch_mail': can_fetch_mail(user),
        # P-3: конвертации «Создать задание / Зарегистрировать документ /
        # Перенаправить» и черновики ответов — MAIL_OPERATOR_ROLES.
        'can_convert_email': can_convert_email(user),
        # P-5: дашборд почты — те же роли оператора почты.
        'can_view_mail_dashboard': can_view_mail_dashboard(user),
    }


def _category_options() -> list[dict]:
    """Активный справочник категорий для форм UI (P5: из БД, не константа)."""
    return [
        {'code': code, 'title': title}
        for code, title in category_choices()
    ]


# М-4-UI: сортировка реестра по дате получения (дефолт — новые сверху).
MAIL_SORT_CHOICES = (
    ('date_desc', 'Сначала новые'),
    ('date_asc', 'Сначала старые'),
)

# М-4-UI-3-fix-3: пагинация реестра и очереди — 100 писем на страницу.
# 100 < MAIL_BULK_MAX_IDS (200): «выделить всё» на странице гарантированно
# не упирается в лимит массового действия.
MAIL_PAGE_SIZE = 100

# Символы, недопустимые в имени файла (в т.ч. разделители пути и служебные
# знаки Content-Disposition), заменяются дефисом.
_EML_FILENAME_UNSAFE = re.compile(r'[^0-9A-Za-zА-Яа-яЁё._-]+')


def _eml_filename(email: IncomingEmail) -> str:
    """Имя файла для «Скачать оригинал .eml» — нормализованный Reg. №.

    Reg. № «П-YY-N» может содержать пробелы/разделители (исторические
    записи), поэтому недопустимые для имени файла символы заменяются
    дефисом; пустое значение вырождается в Message-ID. Расширение —
    ``.eml`` (исходник RFC 822).
    """
    base = (email.registered_no or '').strip()
    base = _EML_FILENAME_UNSAFE.sub('-', base).strip('-._')
    if not base:
        base = _EML_FILENAME_UNSAFE.sub(
            '-', (email.message_id or '').strip(),
        ).strip('-._') or 'email'
    return f'{base[:100]}.eml'


def _sender_options(company) -> list[dict]:
    """Фактические отправители писем компании для datalist фильтра «От кого».

    Одна строка на адрес (или имя, если адреса нет); значения — подстрока
    для свободного ввода. Группировка по контактам не делается (бэклог).
    """
    if company is None:
        return []
    rows = (
        IncomingEmail.objects
        .filter(company=company)
        .values_list('sender_email', 'sender_name')
        .order_by('sender_email')
        .distinct()[:300]
    )
    options: list[dict] = []
    seen: set[str] = set()
    for sender_email, sender_name in rows:
        email = (sender_email or '').strip()
        name = (sender_name or '').strip()
        value = email or name
        key = value.lower()
        if not value or key in seen:
            continue
        seen.add(key)
        options.append({'value': value, 'label': name})
    return options


def _get_visible_email(user, email_id: int) -> IncomingEmail:
    """Письмо из видимого реестра или 404 (чужие письма не видны).

    P-7а-fix (аудит К-1): никакого fallback «по компании» больше нет.
    Даже роли gip/manager/admin получают письмо только через
    ``visible_emails``; чужое неподтверждённое письмо (``mailbox``
    заполнен, владелец другой) недоступно ни в карточке, ни в
    POST-действиях. Legacy-письма P-2 и письма без ящика разрешает
    сама ``visible_emails`` по своим правилам.
    """
    email = (
        visible_emails(user)
        .filter(pk=email_id)
        .first()
    )
    if email is None:
        raise Http404('Письмо не найдено')
    return email


def _clamped_page_redirect(request, context):
    """Канонический редирект на последнюю доступную страницу (fix-3).

    Если запрошена страница за пределами ``num_pages`` (например, после
    массового действия опустела последняя страница), возвращаем
    HttpResponseRedirect на ту же выборку с ``page=num_pages``.
    Нечисловой ``page`` не трогаем (``Paginator.get_page`` даёт первую).
    HTMX-фрагменты не редиректим: их меняет hx-swap, а не навигация.
    """
    raw_page = (request.GET.get('page') or '').strip()
    page_obj = context.get('page_obj')
    paginator = context.get('paginator')
    if not raw_page.isdigit() or page_obj is None or paginator is None:
        return None
    if getattr(request, 'htmx', False):
        return None
    if int(raw_page) <= paginator.num_pages:
        return None
    params = request.GET.copy()
    params['page'] = str(paginator.num_pages)
    return redirect(f'{request.path}?{params.urlencode()}')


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
        # М-4-UI: сортировка по дате получения; дефолт — по убыванию.
        sort = (self.request.GET.get('sort') or 'date_desc').strip()
        if sort not in {code for code, _title in MAIL_SORT_CHOICES}:
            sort = 'date_desc'
        filtered = filter_set.qs
        if sort == 'date_asc':
            filtered = filtered.order_by('received_at', 'pk')
        else:
            filtered = filtered.order_by('-received_at', '-pk')
        # М-4-UI-3-fix-3: пагинация 100 писем на страницу. Paginator
        # получает QuerySet (COUNT + LIMIT/OFFSET), поэтому названия
        # категорий подставляются только строкам текущей страницы.
        paginator = Paginator(filtered, MAIL_PAGE_SIZE)
        page_obj = paginator.get_page(self.request.GET.get('page'))
        emails = list(page_obj.object_list)
        # P-5b: человекочитаемые названия категорий из справочника БД —
        # одним запросом на страницу (не N+1). Код остаётся вторичной
        # меткой/тултипом; для старой (отключённой) категории название
        # всё равно показываем, а отсутствующий в справочнике код —
        # как есть, без падения.
        titles = category_titles(include_inactive=True)
        for email in emails:
            email.category_title = titles.get(email.category or '', '')
            email.suggested_category_title = titles.get(
                email.suggested_category or '', '',
            )
        context.update({
            'filter': filter_set,
            'emails': emails,
            'page_obj': page_obj,
            'paginator': paginator,
            'page_size': MAIL_PAGE_SIZE,
            'status_choices': IncomingEmail.Status.choices,
            # P5: коды — активный справочник EmailCategory (правка
            # администратором без релиза, ТЗ 5.2/8.3).
            'category_choices': active_category_codes(),
            # М-4-UI: фильтры «От кого» (фактические отправители) и
            # сортировка по дате получения.
            'sender_options': _sender_options(company),
            'sort': sort,
            'sort_choices': MAIL_SORT_CHOICES,
            # P-2: бейдж «сбор остановлен N минут» (чек-лист §3.5) —
            # ящики компании с достижением порога неудач; реестр при
            # этом открывается (не 500).
            'stalled_accounts': stalled_accounts(company),
            # P-6a: «моя очередь подтверждения» — счётчик для ссылки в
            # шапке (владелец ящика видит только свои неподтверждённые
            # письма).
            'owner_queue_count': owner_queue_count(self.request.user),
            'has_mailbox': owner_mailbox(self.request.user) is not None,
            **_mail_context_flags(self.request.user),
        })
        return context

    def render_to_response(self, context, **response_kwargs):
        # М-4-UI-3-fix-3: страница за пределами выборки (в т.ч. опустевшая
        # после массового действия) — редирект на последнюю доступную.
        clamped = _clamped_page_redirect(self.request, context)
        if clamped is not None:
            return clamped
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


class MailDashboardView(MailAccessMixin, TemplateView):
    """Дашборд почты (P-5, Спека P5/В14): три метрики, без графиков.

    Роли — MAIL_OPERATOR_ROLES (gip/manager/admin). Период — селектор
    7/30 дней (GET ``period``). Метрики: объём входящей за период,
    доля писем без ручной правки категории (планка ≥ 70 % — ориентир),
    просроченная отработка. Разграничение по компании пользователя.
    """

    template_name = 'mail/dashboard.html'

    def get_context_data(self, **kwargs):
        if not can_view_mail_dashboard(self.request.user):
            raise PermissionDenied(
                'Дашборд почты — право оператора почты: ГИП, руководитель, администратор',
            )
        company = get_mail_company(self.request.user)
        if company is None:
            raise PermissionDenied('Нет компании для дашборда почты')
        period_raw = (self.request.GET.get('period') or '').strip()
        try:
            days = int(period_raw)
        except (TypeError, ValueError):
            days = MAIL_DASHBOARD_DEFAULT_PERIOD
        metrics = mail_dashboard_metrics(company, days)
        context = super().get_context_data(**kwargs)
        context.update(metrics)
        context['company'] = company
        context['manual_share_percent'] = (
            round(metrics['manual_share'] * 100, 1)
            if metrics['manual_share'] is not None else None
        )
        return context


class MailFetchNowView(MailAccessMixin, View):
    """Ручной (аварийный) сбор почты — оператор почты (Спека P2).

    POST /mail/fetch/ — синхронный цикл по активным ящикам компании
    пользователя (force=True — без учёта poll_interval, лок действует);
    транспорт — боевой ImapSmtpAdapter (SMTP/IMAP с TLS). Отчёт
    fetched/created/skipped/failed — в django.messages без секретов.
    """

    def post(self, request):
        if not can_fetch_mail(request.user):
            raise PermissionDenied('Ручной сбор почты — право оператора почты: ГИП, руководитель, администратор')
        company = get_mail_company(request.user)
        reports = fetch_mail_all(company=company, force=True)
        fetched = sum(report.get('fetched', 0) for report in reports)
        created = sum(report.get('created', 0) for report in reports)
        skipped = sum(report.get('skipped', 0) for report in reports)
        failed = [report for report in reports if report.get('failed')]
        locked = [report for report in reports if report.get('reason') == 'locked']
        # В11 (ТЗ 3.10): остановка по суточному лимиту компании — отдельное
        # предупреждение; принятые до превышения письма уже в реестре.
        limit_stopped = [report for report in reports if report.get('limit_reached')]
        if failed:
            messages.error(
                request,
                f'Сбор остановлен: {len(failed)} ящик(ов) с ошибкой. '
                'Проверьте настройки ящика; при повторных сбоях уйдёт алерт.',
            )
        else:
            messages.success(
                request,
                f'Сбор почты завершён: получено {fetched}, новых {created}, '
                f'дублей пропущено {skipped}.',
            )
        for report in limit_stopped:
            messages.warning(
                request,
                f'Сбор остановлен по суточному лимиту организации: принято '
                f'{report.get("accepted_today")} из {report.get("limit")} писем. '
                'Письма до превышения сохранены; лимит обнулится на следующие сутки.',
            )
        if locked:
            messages.warning(
                request,
                'Часть ящиков пропущена: сбор уже идёт (лок другого запуска).',
            )
        return redirect(reverse('mail:inbox'))


class MailEmailCardView(MailAccessMixin, TemplateView):
    """Карточка письма: вложения, панель действий, индикатор LLM-подсказки."""

    template_name = 'mail/email_card.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        email = _get_visible_email(self.request.user, kwargs['email_id'])
        options = _category_options()
        # P-5b: названия — из справочника БД, включая отключённые категории
        # (письмо со старой категорией/золотой разметкой не должно терять
        # подпись). Формы по-прежнему предлагают только активные коды.
        titles = category_titles(include_inactive=True)
        context.update({
            'email': email,
            'attachments': email.attachments.all(),
            'task_links': email.task_links.select_related('task'),
            'document_links': email.document_links.select_related('document'),
            # P-6a: задания почтового потока, созданные из письма, и
            # возможность подтвердить привязку (только владелец ящика).
            'mail_tasks': email.mail_tasks.select_related(
                'assignee', 'object',
            ).order_by('-created_at'),
            'can_confirm_binding': can_confirm_binding(
                self.request.user, email,
            ),
            'binding_pending': email.binding_confirmed_at is None,
            # P5: коды — активный справочник EmailCategory (БД).
            'category_choices': active_category_codes(),
            # P-5: подсказка LLM — code + title из БД на момент запроса.
            'category_options': options,
            'suggested_title': titles.get(email.suggested_category or '', ''),
            'confirmed_title': titles.get(email.category or '', ''),
            'control_gold_title': titles.get(
                email.control_gold_category or '', '',
            ),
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
        # P-5b: «0.1» и «0,1» — оба формата; ошибка — человекочитаемая,
        # без технического текста float()/ValueError в баннере.
        confidence = parse_category_confidence(
            request.POST.get('category_confidence'),
        )
        set_email_category(request.user, email.pk, category, confidence)
        return None


class MailClassifyNowView(MailEmailActionMixin, View):
    """Постановка письма в очередь LLM-сортировки (кнопка карточки, P-5).

    Классификация в запросе НЕ выполняется (LLM ≤ 30 с): письмо
    помечается в очереди, разбор — Celery Beat
    (``mail.tasks.classify_queued_emails``). Право — MAIL_OPERATOR_ROLES
    (``can_change_category``): подсказку запрашивает оператор почты.
    """

    success_message = ''

    def run_action(self, request, email):
        if not can_change_category(request.user):
            raise PermissionDenied(
                'Запрос LLM-подсказки — право оператора почты: ГИП, руководитель, администратор',
            )
        if (
            email.suggested_category
            and email.category_confirmed_at is None
            and email.llm_run_id
        ):
            messages.info(
                request,
                'Подсказка уже есть — подтвердите категорию или выберите другую.',
            )
            return None
        from mail.domain.classify import schedule_email_classify

        schedule_email_classify(email.pk)
        messages.success(
            request,
            'Письмо поставлено в очередь LLM-сортировки; подсказка '
            'появится после обработки (без вызова модели в запросе).',
        )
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


class MailBulkActionBaseView(MailAccessMixin, View):
    """Общая механика массовых действий (M-4-UI-3): только POST.

    - id берутся из POST ``ids`` (повторяющиеся схлопываются);
    - лимит ``MAIL_BULK_MAX_IDS`` (200) проверяется до любых изменений;
      превышение — сообщение и редирект назад без выполнения;
    - права и видимость проверяются построчно в сервисе через
      ``visible_emails``; чужие/несуществующие id неотличимы;
    - результат — флеш «Обработано: N, пропущено: M (причина)»;
    - редирект назад с сохранением фильтров/страницы (``_safe_next``);
      HTMX-обновление таблицы не требуется.
    """

    action_label = 'Массовое действие'
    fallback_url_name = 'mail:inbox'

    def post(self, request):
        destination = _safe_next(
            request, reverse(self.fallback_url_name),
        )
        raw_ids = request.POST.getlist('ids')
        unique_ids: list[str] = []
        seen: set[str] = set()
        for raw in raw_ids:
            value = (raw or '').strip()
            if not value or value in seen:
                continue
            seen.add(value)
            unique_ids.append(value)
        if not unique_ids:
            messages.error(request, 'Не выбрано ни одного письма.')
            return redirect(destination)
        if len(unique_ids) > MAIL_BULK_MAX_IDS:
            messages.error(
                request,
                f'За одно действие можно обработать не более '
                f'{MAIL_BULK_MAX_IDS} писем — выборка из '
                f'{len(unique_ids)} не выполнена.',
            )
            return redirect(destination)
        try:
            result = self.run_action(request, unique_ids)
        except PermissionDenied:
            raise
        except ValueError as error:
            messages.error(request, str(error))
            return redirect(destination)
        flash = result.message()
        if result.skipped_total:
            messages.warning(request, flash)
        else:
            messages.success(request, flash)
        return redirect(destination)

    def run_action(self, request, email_ids):
        raise NotImplementedError


class MailBulkSpamView(MailBulkActionBaseView):
    """«Разметить спамом» — реестр и очередь (POST, CSRF)."""

    action_label = 'Пометка «Спам»'

    def run_action(self, request, email_ids):
        return bulk_mark_spam(request.user, email_ids)


class MailBulkArchiveView(MailBulkActionBaseView):
    """«В архив» — реестр и очередь (POST, CSRF)."""

    action_label = 'Архивирование'
    fallback_url_name = 'mail:inbox'

    def run_action(self, request, email_ids):
        return bulk_archive(request.user, email_ids)


class MailBulkConfirmBindingView(MailBulkActionBaseView):
    """«Подтвердить привязку» — только очередь (POST, CSRF).

    Единичный сценарий подтверждения не меняется: сервис вызывает тот
    же ``confirm_email_binding``. Письма без категории/объекта
    пропускаются и попадают в счётчик причин.
    """

    action_label = 'Подтверждение привязки'
    fallback_url_name = 'mail:owner_queue'

    def run_action(self, request, email_ids):
        return bulk_confirm_binding(request.user, email_ids)


class _MailConversionContextMixin(MailAccessMixin):
    """Общая механика конвертаций P-3: право, письмо, разделы компании."""

    success_message = ''

    def _guard(self, request, email_id: int):
        """Письмо + право конвертации; (email, None) или (None, response)."""
        email = _get_visible_email(request.user, email_id)
        if not can_convert_email(request.user):
            raise PermissionDenied(self.permission_message)
        return email

    def _sections_by_project(self, company):
        """Разделы проектов компании (для optgroup в формах), без COMMON.

        Формат под шаблоны: [{'project': <Project>, 'sections': [...]}].
        """
        project_sections: list[dict] = []
        for project in Project.objects.filter(
            company=company, is_deleted=False,
        ).order_by('code'):
            sections = list(
                Section.objects.filter(project=project)
                .exclude(code='COMMON')
                .order_by('code', 'name')
            )
            project_sections.append({'project': project, 'sections': sections})
        return project_sections

    def _parse_due(self, raw: str, errors: list[str]):
        if not raw:
            return None
        try:
            return date.fromisoformat(raw)
        except ValueError:
            errors.append('Некорректный формат срока.')
            return None


class MailCreateTaskFormView(_MailConversionContextMixin, View):
    """«Создать задание» (Спека P3 п. 1).

    GET — форма, предзаполненная по письму (тема → название, текст
    (первые 2000 знаков) → описание, срок письма → срок); POST —
    create_task_from_email: задание DRAFT, EmailTaskLink, письмо →
    in_task. Исполнитель и срок — выбор ГИПа в форме.
    """

    template_name = 'mail/email_create_task_form.html'
    permission_message = 'Конвертация письма в задание — право оператора почты: ГИП, руководитель, администратор'

    def _context(self, email, errors=None, form_data=None):
        company = email.company
        default_data = {
            'project_id': str(email.project_id or ''),
            'source_section_id': '',
            'target_section_id': '',
            'title': email.subject or '',
            'description': (email.body_text or '')[:2000],
            'assignee_id': str(email.assigned_to_id or ''),
            'due_date': email.due_date.isoformat() if email.due_date else '',
            'priority': 'normal',
            # В8: копирование вложений в задание — по умолчанию выключено.
            'copy_attachments': False,
        }
        return {
            'email': email,
            'projects': Project.objects.filter(
                company=company, is_deleted=False,
            ).order_by('code'),
            'project_sections': self._sections_by_project(company),
            'staff_choices': (
                UserProfile.objects
                .filter(company=company)
                .exclude(role__in=('customer', 'contractor'))
                .select_related('user')
            ),
            'priority_choices': DesignTask.Priority.choices,
            'errors': errors or [],
            'form_data': form_data or default_data,
        }

    def get(self, request, email_id: int):
        email = self._guard(request, email_id)
        return render(request, self.template_name, self._context(email))

    def post(self, request, email_id: int):
        email = self._guard(request, email_id)
        data = {
            key: (request.POST.get(key) or '').strip()
            for key in (
                'project_id', 'source_section_id', 'target_section_id',
                'title', 'description', 'assignee_id', 'due_date', 'priority',
            )
        }
        # В8: чекбокс «Копировать вложения в задание» (default — выключен).
        data['copy_attachments'] = bool(request.POST.get('copy_attachments'))
        errors: list[str] = []
        for field in ('project_id', 'source_section_id', 'target_section_id'):
            if not data[field].isdigit():
                errors.append('Выберите проект и оба раздела задания.')
                break
        due_date = self._parse_due(data['due_date'], errors)
        if errors:
            return render(
                request, self.template_name,
                self._context(email, errors=errors, form_data=data),
                status=400,
            )
        try:
            task, converted = create_task_from_email(
                request.user,
                email_id,
                project_id=int(data['project_id']),
                source_section_id=int(data['source_section_id']),
                target_section_id=int(data['target_section_id']),
                title=data['title'],
                description=data['description'],
                assignee_id=int(data['assignee_id']) if data['assignee_id'].isdigit() else None,
                due_date=due_date,
                priority=data['priority'] or 'normal',
                copy_attachments=data['copy_attachments'],
            )
        except PermissionDenied:
            raise
        except ValueError as error:
            return render(
                request, self.template_name,
                self._context(email, errors=[str(error)], form_data=data),
                status=400,
            )
        messages.success(
            request,
            f'Задание #{task.pk} создано из письма {converted.registered_no}; '
            'письмо переведено в статус «В задании».',
        )
        return redirect(reverse('storage:task_detail', args=[task.project_id, task.pk]))


class MailRegisterDocumentFormView(_MailConversionContextMixin, View):
    """«Зарегистрировать документ» (Спека P3 п. 2): вложения письма
    уходят в регистрацию входящего документа ядра (upload_document),
    EmailDocumentLink, письмо → registered."""

    template_name = 'mail/email_register_document_form.html'
    permission_message = 'Регистрация документа из письма — право оператора почты: ГИП, руководитель, администратор'

    def _context(self, email, errors=None, form_data=None):
        default_data = {
            'section_id': '',
            'name': email.subject or '',
            'code': '',
        }
        return {
            'email': email,
            'attachments': list(email.attachments.all()),
            'project_sections': self._sections_by_project(email.company),
            'errors': errors or [],
            'form_data': form_data or default_data,
        }

    def get(self, request, email_id: int):
        email = self._guard(request, email_id)
        return render(request, self.template_name, self._context(email))

    def post(self, request, email_id: int):
        email = self._guard(request, email_id)
        data = {
            key: (request.POST.get(key) or '').strip()
            for key in ('section_id', 'name', 'code')
        }
        if not data['section_id'].isdigit():
            return render(
                request, self.template_name,
                self._context(email, errors=['Выберите раздел регистрации.'], form_data=data),
                status=400,
            )
        try:
            document, converted = register_email_document(
                request.user,
                email_id,
                section_id=int(data['section_id']),
                name=data['name'],
                code=data['code'],
            )
        except PermissionDenied:
            raise
        except ValueError as error:
            return render(
                request, self.template_name,
                self._context(email, errors=[str(error)], form_data=data),
                status=400,
            )
        messages.success(
            request,
            f'Документ «{document.name}» ({document.code}) зарегистрирован из письма '
            f'{converted.registered_no}; письмо переведено в статус «Зарегистрировано». '
            'Связь — в блоке «Связи» карточки письма.',
        )
        # Редирект — в карточку письма (прослеживаемость через блок
        # «Связи»): оператор почты (ГИП/руководитель/админ) читает
        # карточку документа ядра по своей роли.
        return redirect(reverse('mail:email_card', args=[converted.pk]))


class MailForwardFormView(_MailConversionContextMixin, View):
    """«Перенаправить» (Спека P3): черновик исходящего «Fwd: …» с цитатой
    письма; отправка — отдельное действие с правом ГИП/РО."""

    template_name = 'mail/email_forward_form.html'
    permission_message = 'Перенаправление письма — право оператора почты: ГИП, руководитель, администратор'

    def get(self, request, email_id: int):
        email = self._guard(request, email_id)
        return render(
            request, self.template_name,
            {'email': email, 'errors': [], 'form_data': {'recipient': '', 'comment': ''}},
        )

    def post(self, request, email_id: int):
        email = self._guard(request, email_id)
        data = {
            'recipient': (request.POST.get('recipient') or '').strip(),
            'comment': (request.POST.get('comment') or '').strip(),
        }
        try:
            draft = forward_email(
                request.user, email_id,
                recipient=data['recipient'],
                comment=data['comment'],
            )
        except PermissionDenied:
            raise
        except ValueError as error:
            return render(
                request, self.template_name,
                {'email': email, 'errors': [str(error)], 'form_data': data},
                status=400,
            )
        messages.success(request, 'Черновик перенаправления создан; отправка — отдельным действием.')
        return redirect(reverse('mail:outgoing_card', args=[draft.pk]))


class MailOutgoingCardView(MailAccessMixin, TemplateView):
    """Карточка исходящего письма: черновик/ошибка, кнопка «Отправить»
    (право ГИП/РО — право отправки как у привязки), рег. № «ИСХ-YY-N».
    """

    template_name = 'mail/email_outgoing_card.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        outgoing = (
            OutgoingEmail.objects
            .select_related('company', 'content_type')
            .filter(pk=kwargs['email_id'])
            .first()
        )
        company = get_mail_company(self.request.user)
        if outgoing is None or (
            not self.request.user.is_superuser
            and outgoing.company_id != company.pk
        ):
            raise Http404('Письмо не найдено')
        context.update({
            'outgoing': outgoing,
            'related': outgoing.related_object,
            'can_send': can_assign_email(self.request.user),
            'can_edit': can_convert_email(self.request.user),
        })
        return context


class MailOutgoingSendActionView(MailAccessMixin, View):
    """Отправка черновика/ошибки через боевой транспорт (ГИП/РО)."""

    def post(self, request, email_id: int):
        try:
            sent = send_outgoing_email(request.user, email_id)
        except PermissionDenied:
            raise
        except ValueError as error:
            messages.error(request, str(error))
        else:
            if sent.status == OutgoingEmail.Status.SENT:
                messages.success(
                    request,
                    f'Письмо отправлено, рег. № {sent.registered_no}.',
                )
            else:
                messages.error(
                    request,
                    'SMTP-транспорт не принял письмо — статус «Ошибка отправки»; '
                    'повтор возможен после устранения причины.',
                )
        return redirect(reverse('mail:outgoing_card', args=[email_id]))


class MailTaskReplyActionView(MailAccessMixin, View):
    """«Ответить письмом» из задания (Спека P3 п. 3): черновик «Re: …»
    с адресом отправителя письма-источника; related_object — задание."""

    def post(self, request, task_id: int):
        body_text = request.POST.get('body_text') or ''
        try:
            draft = reply_to_task(request.user, task_id, body_text=body_text)
        except PermissionDenied:
            raise
        except ValueError as error:
            messages.error(request, str(error))
            # Аудит 2026-12-20 (M-3): raw `next` из POST был открытым
            # редиректом (redirect() пропускает абсолютные URL).
            return redirect(_safe_next(request, reverse('mail:inbox')))
        messages.success(
            request,
            f'Черновик ответа «{draft.subject}» создан; отправка — отдельным действием.',
        )
        return redirect(reverse('mail:outgoing_card', args=[draft.pk]))


class MailAttachmentDownloadView(MailAccessMixin, View):
    """Выдача вложения (файл через FileStorage) — только своей компании."""

    def get(self, request, attachment_id: int):
        queryset = EmailAttachment.objects.select_related('incoming_email__company')
        if request.user.is_superuser:
            attachment = queryset.filter(pk=attachment_id).first()
        else:
            # P-7а-fix (аудит М-1): вложение доступно только вместе с
            # письмом, которое разрешено visible_emails (а не всей компании).
            attachment = queryset.filter(
                pk=attachment_id,
                incoming_email__in=visible_emails(request.user),
            ).first()
        if attachment is None:
            raise Http404('Вложение не найдено')
        return FileResponse(
            attachment.file.open('rb'),
            as_attachment=True,
            filename=attachment.filename,
        )


class MailOriginalEmlView(MailAccessMixin, View):
    """«Скачать оригинал .eml» — исходное письмо RFC 822 из карточки.

    Права — те же, что у карточки: письмо берётся из ``visible_emails``
    пользователя (своя компания и правила видимости P-6a/P-7a), чужое
    письмо неотличимо от несуществующего (404). Имя файла — нормализованный
    Reg. № «П-YY-N.eml»; содержимое не меняется (архивная копия).
    """

    def get(self, request, email_id: int):
        email = _get_visible_email(request.user, email_id)
        if not email.raw_file:
            raise Http404('Оригинал письма не сохранён')
        try:
            stream = email.raw_file.open('rb')
        except (FileNotFoundError, OSError):
            raise Http404('Файл оригинала недоступен') from None
        return FileResponse(
            stream,
            as_attachment=True,
            filename=_eml_filename(email),
            content_type='message/rfc822',
        )


# ---------------------------------------------------------------------------
# P-6a: рабочий почтовый поток — импорт .eml, очередь владельца,
# подтверждение привязки, досье объекта, «мои задания».
# ---------------------------------------------------------------------------


def _safe_next(request, fallback: str) -> str:
    """Безопасный редирект «next»: только внутренний путь сайта.

    Аудит 2026-12-20 (M-3): раньше проверка была ``startswith('/')`` без
    учёта ``//host`` и ``/\\host`` — браузеры нормализуют обратный слэш в
    protocol-relative URL, и ``next=/\\evil.com`` уводил пользователя на
    внешний домен. Проверка — штатный
    ``url_has_allowed_host_and_scheme`` (текущий хост, схема как у запроса).
    """
    candidate = (request.POST.get('next') or '').strip()
    if candidate and url_has_allowed_host_and_scheme(
        candidate,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return candidate
    return fallback


def _iso_date(raw: str):
    """Срок из формы: ISO-дата или None (пусто); ошибка — ValueError."""
    raw = (raw or '').strip()
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        raise ValueError('Некорректный формат срока (ожидается ДД.ММ.ГГГГ)') from None


class MailImportEmlView(MailAccessMixin, TemplateView):
    """Ручной завоз письма .eml (P-6a, п. 2).

    Владелец выбирает файл (и при нескольких ящиках — ящик-источник);
    сервис `import_eml` разбирает письмо stdlib-парсером, дедупит по
    Message-ID в компании, ставит источник — ящик владельца, пишет
    подсказку объекта и синхронно классифицирует письмо существующим
    провайдером (В12: только подсказка). Битый файл — сообщение на
    странице (400), не 500.
    """

    template_name = 'mail/import_eml.html'

    def _context(self, errors=None, form_data=None):
        return {
            'mailboxes': list(owner_mailboxes(self.request.user)),
            'mailbox': owner_mailbox(self.request.user),
            'user_email': self.request.user.email,
            'max_megabytes': MAIL_IMPORT_MAX_BYTES // (1024 * 1024),
            'errors': errors or [],
            'form_data': form_data or {},
            **_mail_context_flags(self.request.user),
        }

    def get(self, request, *args, **kwargs):
        return render(request, self.template_name, self._context())

    def post(self, request, *args, **kwargs):
        uploaded = request.FILES.get('eml')
        mailbox_raw = (request.POST.get('mailbox_id') or '').strip()
        form_data = {'mailbox_id': mailbox_raw}
        errors: list[str] = []
        if uploaded is None:
            errors.append('Выберите файл письма (.eml).')
        elif uploaded.size > MAIL_IMPORT_MAX_BYTES:
            errors.append(
                'Файл больше '
                f'{MAIL_IMPORT_MAX_BYTES // (1024 * 1024)} МБ — завоз невозможен.',
            )
        if errors:
            return render(
                request, self.template_name,
                self._context(errors=errors, form_data=form_data),
                status=400,
            )
        mailbox = (
            owner_mailbox(request.user, int(mailbox_raw))
            if mailbox_raw.isdigit() else owner_mailbox(request.user)
        )
        try:
            result = import_eml(
                uploaded.read(), user=request.user, mailbox=mailbox,
            )
        except PermissionDenied:
            raise
        except EmlParseError as error:
            return render(
                request, self.template_name,
                self._context(errors=[str(error)], form_data=form_data),
                status=400,
            )
        except ValueError as error:
            return render(
                request, self.template_name,
                self._context(errors=[str(error)], form_data=form_data),
                status=400,
            )
        email = result.email
        if result.duplicate:
            # P-7а-fix (аудит М-3): чужой дубль не раскрывает registered_no
            # и не ведёт в чужую карточку (она всё равно недоступна).
            if result.duplicate_foreign:
                messages.info(
                    request,
                    'Письмо с таким Message-ID уже зарегистрировано.',
                )
                return redirect(reverse('mail:import_eml'))
            messages.info(
                request,
                f'Письмо с этим Message-ID уже есть в вашем ящике — '
                f'{email.registered_no}. Дубль не создан.',
            )
            return redirect(reverse('mail:email_card', args=[email.pk]))
        hint = getattr(result.outcome, 'category', None) if result.outcome else ''
        hint_title = category_titles(include_inactive=True).get(hint or '', '')
        hint_label = hint_title or hint or 'нет'
        object_hint = email.suggested_object.code if email.suggested_object else ''
        messages.success(
            request,
            f'Письмо завезено: {email.registered_no}. '
            f'Подсказка категории: {hint_label}; '
            f'подсказка объекта: {object_hint or "нет"}. '
            'Подтвердите привязку к объекту.',
        )
        return redirect(reverse('mail:confirm_binding', args=[email.pk]))


class MailboxListView(MailAccessMixin, TemplateView):
    """«Мои ящики» (P-7б): рабочие ящики и состояние последнего сбора.

    Владелец видит свои ящики, администратор компании — ящики компании,
    суперюзер — все. Креденшелы на страницу не попадают: только статус
    «секрет задан/не задан».
    """

    template_name = 'mail/mailboxes.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update({
            'mailboxes': list(managed_mailboxes(self.request.user)),
            **_mail_context_flags(self.request.user),
        })
        return context


class MailboxCardView(MailAccessMixin, View):
    """Карточка Mailbox (P-7б): реквизиты IMAP и статус сбора.

    GET — форма подключения (секрет только на запись) и состояние
    последнего сбора; POST — сохранение через сервис (валидация и
    шифрование секрета в домене). Кнопка «Проверить подключение» —
    отдельный POST (MailboxCheckView), синхронный IMAP-логин.
    """

    template_name = 'mail/mailbox_card.html'

    def _mailbox(self, request, mailbox_id: int):
        try:
            return manageable_mailbox(request.user, mailbox_id)
        except LookupError:
            raise Http404('Рабочий ящик не найден')

    def _context(self, mailbox) -> dict:
        return {
            'mailbox': mailbox,
            'status_choices': Mailbox.Status.choices,
            'encryption_choices': Mailbox.Encryption.choices,
            'has_secret': bool(mailbox.secret),
            'can_check': bool(
                mailbox.host and mailbox.login and mailbox.secret,
            ),
            **_mail_context_flags(self.request.user),
        }

    def get(self, request, mailbox_id: int):
        mailbox = self._mailbox(request, mailbox_id)
        return render(request, self.template_name, self._context(mailbox))

    def post(self, request, mailbox_id: int):
        self._mailbox(request, mailbox_id)
        try:
            mailbox = save_mailbox_connection(
                request.user,
                mailbox_id,
                host=request.POST.get('host', ''),
                port=request.POST.get('port', ''),
                encryption=request.POST.get('encryption', ''),
                login=request.POST.get('login', ''),
                secret=request.POST.get('secret', ''),
                poll_interval=request.POST.get('poll_interval', ''),
                status=request.POST.get('status') or None,
            )
        except LookupError:
            raise Http404('Рабочий ящик не найден')
        except ValueError as error:
            messages.error(request, str(error))
            return redirect(reverse('mail:mailbox_card', args=[mailbox_id]))
        messages.success(
            request,
            'Реквизиты подключения сохранены. '
            'Проверьте подключение перед включением сбора.',
        )
        return redirect(reverse('mail:mailbox_card', args=[mailbox.pk]))


class MailboxCheckView(MailAccessMixin, View):
    """«Проверить подключение» (P-7б): IMAP-логин без сбора писем.

    Одно действие и для карточки ящика, и для строки списка «Мои ящики»
    (М-4-UI-2): куда вернуть пользователя, задаёт безопасный ``next``
    (по умолчанию — карточка).
    """

    def post(self, request, mailbox_id: int):
        try:
            ok, message = check_mailbox_connection(request.user, mailbox_id)
        except LookupError:
            raise Http404('Рабочий ящик не найден')
        if ok:
            messages.success(request, message)
        else:
            messages.error(request, message)
        fallback = reverse('mail:mailbox_card', args=[mailbox_id])
        return redirect(_safe_next(request, fallback))


class MailOwnerQueueView(MailAccessMixin, TemplateView):
    """«Моя очередь подтверждения» — письма ящика владельца (P-6a, п. 4.2).

    Письма с уверенной подсказкой SPAM в очередь не попадают (п. 4.1):
    они остаются во «входящих» владельца. Неподтверждённые письма чужих
    ящиков сюда не видны — очередь строится по ящику пользователя.
    """

    template_name = 'mail/queue.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # М-4-UI-2: фильтры очереди (статус / категория / отправитель) —
        # GET-форма, база — письма своего ящика без подтверждённой привязки.
        queue_filter = OwnerQueueFilter(
            self.request.GET or None,
            queryset=owner_confirmation_queue(self.request.user),
        )
        # М-4-UI-3-fix-3: пагинация очереди — 100 писем на страницу, как
        # в реестре. До этого очередь отдавала все ~1000 строк одной
        # страницей, «выделить всё» упиралось в лимит 200.
        paginator = Paginator(queue_filter.qs, MAIL_PAGE_SIZE)
        page_obj = paginator.get_page(self.request.GET.get('page'))
        emails = list(page_obj.object_list)
        titles = category_titles(include_inactive=True)
        for email in emails:
            email.suggested_category_title = titles.get(
                email.suggested_category or '', '',
            )
        context.update({
            'emails': emails,
            'page_obj': page_obj,
            'paginator': paginator,
            'page_size': MAIL_PAGE_SIZE,
            'queue_filter': queue_filter,
            'mailbox': owner_mailbox(self.request.user),
            'mailboxes': list(owner_mailboxes(self.request.user)),
            'category_options': _category_options(),
            **_mail_context_flags(self.request.user),
        })
        return context

    def render_to_response(self, context, **response_kwargs):
        # М-4-UI-3-fix-3: опустевшая/недоступная страница очереди —
        # на последнюю доступную (после массового действия).
        clamped = _clamped_page_redirect(self.request, context)
        if clamped is not None:
            return clamped
        return super().render_to_response(context, **response_kwargs)


class MailConfirmBindingView(MailAccessMixin, View):
    """Форма подтверждения: объект, категория, ответственный, срок (P-6a).

    Предзаполнение: подсказка категории модели, подсказка объекта
    эвристикой, ответственный — адресат письма (если он сотрудник),
    срок — эвристический парсер по теме/телу. Одно действие подтверждает
    привязку; для TASK_REQUEST создаётся задание (сервис
    `confirm_email_binding`).
    """

    template_name = 'mail/confirm_binding.html'

    def _email(self, request, email_id: int):
        email = _get_visible_email(request.user, email_id)
        if not can_confirm_binding(request.user, email):
            raise PermissionDenied('Привязку письма подтверждает владелец ящика')
        return email

    def _context(self, email, errors=None, form_data=None):
        suggested_object = email.suggested_object
        default_assignee = default_assignee_for_email(email)
        default_due = parse_due_date(email.subject, email.body_text)
        default_data = {
            'object_id': str(suggested_object.pk) if suggested_object else '',
            'category': email.suggested_category or '',
            'assignee_id': (
                str(default_assignee.pk) if default_assignee else ''
            ),
            'due_date': default_due.isoformat() if default_due else '',
        }
        titles = category_titles(include_inactive=True)
        return {
            'email': email,
            'suggested_title': titles.get(email.suggested_category or '', ''),
            'projects': Project.objects.filter(
                company=email.company, is_deleted=False,
            ).order_by('code'),
            'category_options': _category_options(),
            'staff_choices': (
                UserProfile.objects
                .filter(company=email.company)
                .exclude(role__in=('customer', 'contractor'))
                .select_related('user')
            ),
            'errors': errors or [],
            'form_data': form_data or default_data,
            'suggested_object': suggested_object,
            'default_assignee': default_assignee,
            **_mail_context_flags(self.request.user),
        }

    def get(self, request, email_id: int):
        email = self._email(request, email_id)
        if email.binding_confirmed_at is not None:
            messages.info(request, 'Письмо уже привязано к объекту.')
            return redirect(reverse('mail:email_card', args=[email.pk]))
        return render(request, self.template_name, self._context(email))

    def post(self, request, email_id: int):
        email = self._email(request, email_id)
        data = {
            key: (request.POST.get(key) or '').strip()
            for key in ('object_id', 'category', 'assignee_id', 'due_date')
        }
        errors: list[str] = []
        if data['object_id'] and not data['object_id'].isdigit():
            errors.append('Выберите объект привязки.')
        if data['assignee_id'] and not data['assignee_id'].isdigit():
            errors.append('Ответственный выбран некорректно.')
        try:
            due_date = _iso_date(data['due_date'])
        except ValueError as error:
            errors.append(str(error))
            due_date = None
        if errors:
            return render(
                request, self.template_name,
                self._context(email, errors=errors, form_data=data),
                status=400,
            )
        try:
            result = confirm_email_binding(
                request.user,
                email_id,
                category=data['category'],
                object_id=(
                    int(data['object_id']) if data['object_id'] else None
                ),
                assignee_id=(
                    int(data['assignee_id'])
                    if data['assignee_id'] else None
                ),
                due_date=due_date,
            )
        except PermissionDenied:
            raise
        except ValueError as error:
            return render(
                request, self.template_name,
                self._context(email, errors=[str(error)], form_data=data),
                status=400,
            )
        confirmed = result.email
        if confirmed.status == IncomingEmail.Status.SPAM:
            messages.success(
                request,
                'Письмо подтверждено как спам и скрыто (восстановимо).',
            )
            return redirect(reverse('mail:owner_queue'))
        if result.task is not None:
            messages.success(
                request,
                f'Письмо привязано к объекту «{confirmed.project.name}»; '
                f'создано задание #{result.task.pk} '
                f'(ответственный: {result.task.assignee or "не выбран"}, '
                f'срок: {result.task.due_date or "не задан"}).',
            )
        else:
            messages.success(
                request,
                f'Письмо привязано к объекту «{confirmed.project.name}» '
                'и добавлено в досье.',
            )
        return redirect(
            reverse('mail:object_dossier', args=[confirmed.project_id]),
        )


class MailObjectDossierView(MailAccessMixin, TemplateView):
    """Досье объекта (P-6a, п. 6): подтверждённые письма и задания.

    Права — существующие роли: владелец ящика (письма объекта из его
    ящика), ответственный задания по объекту, оператор почты/admin; посторонний
    получает 403 (PermissionDenied).
    """

    template_name = 'mail/object_dossier.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        try:
            data = object_dossier(self.request.user, kwargs['project_id'])
        except ValueError:
            raise Http404('Объект не найден') from None
        titles = category_titles(include_inactive=True)
        for email in data['emails']:
            email.category_title = titles.get(email.category or '', '')
        for task in data['tasks']:
            task.can_change_status = can_manage_mail_task(
                self.request.user, task,
            )
        context.update({
            'object': data['object'],
            'emails': data['emails'],
            'tasks': data['tasks'],
            'task_statuses': MailTask.Status.choices,
            'overdue_count': sum(
                1 for task in data['tasks'] if task.is_overdue
            ),
            **_mail_context_flags(self.request.user),
        })
        return context


class MailMyTasksView(MailAccessMixin, TemplateView):
    """«Мои задания» — задания, где пользователь ответственный (P-6a)."""

    template_name = 'mail/my_tasks.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        tasks = list(my_mail_tasks(self.request.user))
        context.update({
            'tasks': tasks,
            'task_statuses': MailTask.Status.choices,
            'overdue_count': sum(1 for task in tasks if task.is_overdue),
            **_mail_context_flags(self.request.user),
        })
        return context


class MailTaskStatusActionView(MailAccessMixin, View):
    """Смена статуса задания: новое / в работе / готово (P-6a)."""

    def post(self, request, task_id: int):
        status = (request.POST.get('status') or '').strip()
        fallback = _safe_next(request, reverse('mail:my_tasks'))
        try:
            set_mail_task_status(request.user, task_id, status)
        except PermissionDenied:
            raise
        except ValueError as error:
            messages.error(request, str(error))
        else:
            messages.success(request, 'Статус задания обновлён.')
        return redirect(fallback)
