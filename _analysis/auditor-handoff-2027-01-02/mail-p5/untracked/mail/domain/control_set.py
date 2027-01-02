"""Контрольный набор 200 писем для LLM-сортировки (P-5, критерий P5).

Назначение: измерить accuracy сортировки на размеченном наборе
(критерий P5 — ≥ 85 % на 200 письмах). Письма синтетические,
создаются через сервисы реестра (``create_incoming_email``), не через
IMAP и не через API транспорта — реальный ящик не нужен.

Разметка:
- ``IncomingEmail.is_control_set=True`` — письмо контрольного набора
  (в метрики дашборда и очередь «Подтвердить» не входит);
- ``IncomingEmail.control_gold_category`` — золотая категория
  (эталон для accuracy, решение LLM туда не пишется).

Прогон (``run_mail_control_set``) классифицирует набор тем же путём,
что и боевой конвейер (``mail.domain.classify.classify_email``:
подсказка + журнал LLM), и считает accuracy по категориям и
confusion-списки. Локально — fake-провайдером
(``mail.adapters.fake_classify``); настоящий провайдер запускает
владелец на своём контуре.
"""

from __future__ import annotations

import logging
from datetime import timedelta

from django.utils import timezone

from mail.domain.models import EmailAccount, IncomingEmail

logger = logging.getLogger(__name__)

# Отдельный (неактивный) ящик контрольного набора: сбор его никогда не
# опрашивает (active=False), письма создаются сервисом реестра.
CONTROL_ACCOUNT_HOST = 'control.invalid'
CONTROL_ACCOUNT_LOGIN = 'control-set@control.invalid'
CONTROL_ACCOUNT_NAME = 'Контрольный набор LLM (P-5)'
CONTROL_MESSAGE_ID_PREFIX = 'control-p5'

# Планка критерия P5: accuracy контрольного набора ≥ 85 %.
CONTROL_SET_ACCURACY_TARGET = 0.85
CONTROL_SET_DEFAULT_COUNT = 200

# Порядок категорий в генерации — 7 сидов справочника (mail/0005).
CONTROL_SET_CATEGORY_ORDER = (
    'TASK_REQUEST',
    'IRD_REQUEST',
    'REVIEW_REMARK',
    'DOC_DELIVERY',
    'CONTRACT',
    'INFO',
    'SPAM',
)

# Реалистичные шаблоны писем: {n} — номер письма в наборе.
CONTROL_SET_TEMPLATES: dict[str, tuple[dict, ...]] = {
    'TASK_REQUEST': (
        {
            'subject': 'РЗ № {n} на корректировку раздела ОВ',
            'body': (
                'Направляем рабочее задание РЗ № {n} на корректировку '
                'раздела ОВ по объекту «Северный». Просим выполнить '
                'корректировку в срок до 20.12.2026 и сообщить о готовности.'
            ),
            'sender_name': 'Пётр Заказчиков',
            'sender_email': 'p.zakazchikov@customer.example.ru',
        },
        {
            'subject': 'Поручение по объекту «Северный»: подготовить расчёт',
            'body': (
                'Поручение по объекту «Северный»: необходимо подготовить '
                'расчёт воздухообмена по разделу ОВ и согласовать его с ГИПом.'
            ),
            'sender_name': 'Ирина ГИПова',
            'sender_email': 'i.gipova@customer.example.ru',
        },
        {
            'subject': 'Задание на разработку раздела ЭОМ',
            'body': (
                'Задание на разработку раздела ЭОМ: требуется провести '
                'расчёт нагрузок и выпустить комплект до конца месяца.'
            ),
            'sender_name': 'Сергей Электриков',
            'sender_email': 's.elektrikov@customer.example.ru',
        },
        {
            'subject': 'Прошу согласовать график выполнения работ',
            'body': (
                'Прошу согласовать график выполнения проектных работ по '
                'договору; прошу подтвердить сроки до 15.01.2027.'
            ),
            'sender_name': 'Анна Плановская',
            'sender_email': 'a.plan@customer.example.ru',
        },
    ),
    'IRD_REQUEST': (
        {
            'subject': 'Запрос ИРД по объекту «Западный»',
            'body': (
                'Просим предоставить ИРД (исходно-разрешительную '
                'документацию) по объекту «Западный» для начала '
                'проектирования.'
            ),
            'sender_name': 'Олег Изыскателев',
            'sender_email': 'o.izyskaniya@customer.example.ru',
        },
        {
            'subject': 'Запрос ГПЗУ и технических условий',
            'body': (
                'Прошу предоставить ГПЗУ и технические условия для '
                'проектирования наружных сетей. Без них невозможно '
                'продолжить разработку раздела НВК.'
            ),
            'sender_name': 'Мария Снабженцева',
            'sender_email': 'm.snab@customer.example.ru',
        },
        {
            'subject': 'Исходные данные для проектирования раздела КР',
            'body': (
                'Направляем запрос исходных данных для раздела КР: '
                'необходимы отчёты по геологическим изысканиям и '
                'исходные данные по фундаментам.'
            ),
            'sender_name': 'Виктор Геологов',
            'sender_email': 'v.geolog@customer.example.ru',
        },
        {
            'subject': 'Запрос ИРД: отсутствуют исходные данные по фундаментам',
            'body': (
                'Запрос ИРД повторно: отсутствуют исходные данные по '
                'фундаментам и разрешительная документация на земельный '
                'участок.'
            ),
            'sender_name': 'Оксана Документова',
            'sender_email': 'o.doc@customer.example.ru',
        },
    ),
    'REVIEW_REMARK': (
        {
            'subject': 'Замечания к рабочей документации по разделу ОВ',
            'body': (
                'Направляем замечания к РД по разделу ОВ: замечания '
                'касаются вентиляции. Просим исправить до повторной сдачи '
                'комплекта.'
            ),
            'sender_name': 'Вадим Экспертов',
            'sender_email': 'v.expert@expertise.example.ru',
        },
        {
            'subject': 'Замечания экспертизы к разделу АР',
            'body': (
                'Экспертиза выдала замечания к разделу АР; часть решений '
                'отклонена. Замечания прилагаются, требуется доработка.'
            ),
            'sender_name': 'Галина Экспертова',
            'sender_email': 'g.expert@expertise.example.ru',
        },
        {
            'subject': 'Не согласовано: замечания заказчика к планировкам',
            'body': (
                'Не согласовано: замечания заказчика к планировкам этажей. '
                'Просим исправить и направить на повторное рассмотрение.'
            ),
            'sender_name': 'Николай Строгий',
            'sender_email': 'n.strict@customer.example.ru',
        },
        {
            'subject': 'Замечания к сметной документации',
            'body': (
                'Замечания к сметам: требуется доработка разделов и '
                'уточнение объёмов работ. Замечания во вложении.'
            ),
            'sender_name': 'Елена Сметчикова',
            'sender_email': 'e.smeta@customer.example.ru',
        },
    ),
    'DOC_DELIVERY': (
        {
            'subject': 'Передача документации по накладной № {n}',
            'body': (
                'Передаём комплект документации по накладной № {n}. Акт '
                'приёмки во вложении; просим подтвердить получение.'
            ),
            'sender_name': 'Артём Курьеров',
            'sender_email': 'a.kurier@contractor.example.ru',
        },
        {
            'subject': 'Трансмиттал № {n}: передача комплекта РД',
            'body': (
                'Направляем трансмиттал № {n} на комплект рабочей '
                'документации по разделу АР.'
            ),
            'sender_name': 'Дарья Трансмитталова',
            'sender_email': 'd.transmittal@contractor.example.ru',
        },
        {
            'subject': 'Накладная на передачу документов № {n}',
            'body': (
                'Направляем накладную на передачу документов; акт '
                'приёмки-передачи прилагается. Комплект передан в '
                'полном объёме.'
            ),
            'sender_name': 'Кирилл Логистов',
            'sender_email': 'k.logist@contractor.example.ru',
        },
        {
            'subject': 'Акт приёмки-передачи документации',
            'body': (
                'Передаём акт приёмки-передачи по комплекту документации '
                'раздела КЖ. Подписанный экземпляр вернём курьером.'
            ),
            'sender_name': 'Светлана Актовна',
            'sender_email': 's.akt@contractor.example.ru',
        },
    ),
    'CONTRACT': (
        {
            'subject': 'Договор № {n}/2026 на проектирование',
            'body': (
                'Направляем договор № {n}/2026 на проектирование объекта. '
                'Просим согласовать и подписать в двух экземплярах.'
            ),
            'sender_name': 'Роман Договоров',
            'sender_email': 'r.dogovor@contractor.example.ru',
        },
        {
            'subject': 'Дополнительное соглашение к договору подряда',
            'body': (
                'Направляем дополнительное соглашение к договору подряда '
                'об изменении сроков; просим подписать.'
            ),
            'sender_name': 'Людмила Контрактова',
            'sender_email': 'l.contract@contractor.example.ru',
        },
        {
            'subject': 'Счёт на оплату проектных работ',
            'body': (
                'Направляем счёт на оплату проектных работ за декабрь. '
                'Просим оплатить до 25.12.2026.'
            ),
            'sender_name': 'Бухгалтерия Подрядчика',
            'sender_email': 'buh@contractor.example.ru',
        },
        {
            'subject': 'Согласование договора с контрагентом',
            'body': (
                'Просим согласовать договор с контрагентом до конца недели '
                'и направить замечания по тексту договора.'
            ),
            'sender_name': 'Максим Юристов',
            'sender_email': 'm.urist@contractor.example.ru',
        },
    ),
    'INFO': (
        {
            'subject': 'Уведомление о смене реквизитов',
            'body': (
                'Уведомляем о смене реквизитов организации. '
                'Информационное письмо, действий не требуется.'
            ),
            'sender_name': 'Наталья Реквизитова',
            'sender_email': 'n.rekvizity@contractor.example.ru',
        },
        {
            'subject': 'Информационное письмо: график работы в праздники',
            'body': (
                'Информационное письмо: график работы офиса в праздничные '
                'дни. Для сведения.'
            ),
            'sender_name': 'Отдел кадров',
            'sender_email': 'hr@customer.example.ru',
        },
        {
            'subject': 'Приглашаем на совещание по проекту',
            'body': (
                'Приглашаем на совещание по проекту «Северный»; для '
                'сведения направляем повестку.'
            ),
            'sender_name': 'Алексей Секретарёв',
            'sender_email': 'a.secretar@customer.example.ru',
        },
        {
            'subject': 'Напоминаем о сроке предоставления отчётности',
            'body': (
                'Напоминаем о сроке предоставления отчётности за квартал. '
                'Информационное письмо, ответ не требуется.'
            ),
            'sender_name': 'Ольга Отчётова',
            'sender_email': 'o.otchet@customer.example.ru',
        },
    ),
    'SPAM': (
        {
            'subject': 'Акция! Скидка 40 % на проектные услуги',
            'body': (
                'Рекламная рассылка: только сегодня скидка 40 % на '
                'проектные услуги. Подписка на новости отрасли.'
            ),
            'sender_name': 'Отдел рекламы',
            'sender_email': 'promo@spam.example.ru',
        },
        {
            'subject': 'Выиграйте сертификат — розыгрыш недели',
            'body': (
                'Розыгрыш призов недели: участие бесплатно, выиграйте '
                'сертификат на обучение.'
            ),
            'sender_name': 'Розыгрыш',
            'sender_email': 'win@spam.example.ru',
        },
        {
            'subject': 'Кредит на развитие бизнеса под 5 %',
            'body': (
                'Кредит для проектных организаций под 5 %: реклама банка, '
                'одобрение за 5 минут.'
            ),
            'sender_name': 'Банк',
            'sender_email': 'credit@spam.example.ru',
        },
        {
            'subject': 'Подписка на рассылку новостей отрасли',
            'body': (
                'Оформите подписку на рассылку новостей отрасли: рекламные '
                'материалы и акции партнёров.'
            ),
            'sender_name': 'Рассылка',
            'sender_email': 'subscribe@spam.example.ru',
        },
    ),
}


def resolve_control_company(company_id: int | None = None):
    """Компания контрольного набора: явный id или единственная в БД."""
    from storage.domain.models import Company

    if company_id is not None:
        company = Company.objects.filter(pk=company_id).first()
        if company is None:
            raise ValueError(f'Компания {company_id} не найдена')
        return company
    companies = list(Company.objects.order_by('pk')[:2])
    if not companies:
        raise ValueError('В БД нет ни одной компании')
    if len(companies) > 1:
        raise ValueError('Компаний несколько — укажите --company-id')
    return companies[0]


def get_control_account(company) -> EmailAccount:
    """Неактивный ящик контрольного набора компании (создаётся один раз)."""
    account, _ = EmailAccount.objects.get_or_create(
        company=company,
        host=CONTROL_ACCOUNT_HOST,
        login=CONTROL_ACCOUNT_LOGIN,
        defaults={
            'name': CONTROL_ACCOUNT_NAME,
            # Неактивный ящик: Beat-сбор его никогда не опрашивает.
            'active': False,
            'port': 993,
        },
    )
    return account


def _control_raw(index: int, template: dict):
    """Сырое письмо контрольного набора (без вложений — набор лёгкий)."""
    from mail.ports.mail_transport import RawEmail

    number = index + 1
    return RawEmail(
        message_id=f'{CONTROL_MESSAGE_ID_PREFIX}-{index:04d}@control.invalid',
        received_at=timezone.now() - timedelta(hours=(index * 7) % (14 * 24)),
        uid=str(number),
        subject=template['subject'].format(n=number),
        sender_name=template['sender_name'],
        sender_email=template['sender_email'],
        body_text=template['body'].format(n=number),
        body_html='',
        raw_bytes=b'',
        attachments=[],
    )


def generate_control_set(
    company,
    count: int = CONTROL_SET_DEFAULT_COUNT,
    *,
    reset: bool = False,
) -> dict:
    """Создаёт контрольный набор писем через сервисы реестра (P-5).

    Идемпотентно: message_id детерминированы
    (``control-p5-0000@control.invalid``), повторный вызов возвращает
    существующие письма, не создавая дублей. ``reset=True`` — удалить
    прежний набор компании и создать заново.

    Возвращает счётчики: total (сколько писем в наборе), created,
    existing, deleted, per_category (золотое распределение).
    """
    from mail.domain.services import create_incoming_email

    count = max(int(count), 0)
    if count == 0:
        raise ValueError('Количество писем контрольного набора должно быть > 0')
    account = get_control_account(company)
    deleted = 0
    if reset:
        deleted, _ = (
            IncomingEmail.objects
            .filter(company=company, is_control_set=True)
            .delete()
        )
    # Удаление писем не сбрасывает счётчик номеров компании — это
    # нормально: рег. № контрольного набора идут общим потоком «П-YY-N».

    created = 0
    existing = 0
    per_category: dict[str, int] = {}
    for index in range(count):
        code = CONTROL_SET_CATEGORY_ORDER[index % len(CONTROL_SET_CATEGORY_ORDER)]
        templates = CONTROL_SET_TEMPLATES[code]
        template = templates[(index // len(CONTROL_SET_CATEGORY_ORDER)) % len(templates)]
        email, was_created = create_incoming_email(account, _control_raw(index, template))
        if was_created:
            created += 1
        else:
            existing += 1
        per_category[code] = per_category.get(code, 0) + 1
        if email.is_control_set and email.control_gold_category == code:
            continue
        # Разметка набора: письмо контрольного набора + золотая категория.
        IncomingEmail.objects.filter(pk=email.pk).update(
            is_control_set=True,
            control_gold_category=code,
        )
    return {
        'company': company,
        'account': account,
        'total': count,
        'created': created,
        'existing': existing,
        'deleted': deleted,
        'per_category': per_category,
    }


def run_control_set(company, provider, limit: int | None = None) -> dict:
    """Классифицирует контрольный набор и считает accuracy (P-5).

    provider — ``LLMProvider`` (fake или локальный адаптер). Возвращает
    total/correct/accuracy, per_category ({code: {total, correct}}),
    confusion ({gold: {predicted|'—': count}}) и результаты по письмам.
    """
    from mail.domain.classify import classify_email

    queryset = (
        IncomingEmail.objects
        .filter(company=company, is_control_set=True)
        .order_by('pk')
    )
    emails = list(queryset[:int(limit)] if limit else queryset)
    results = []
    per_category: dict[str, dict] = {}
    confusion: dict[str, dict] = {}
    correct = 0
    for email in emails:
        outcome = classify_email(email.pk, provider=provider)
        predicted = outcome.category if outcome.status == 'hinted' else None
        gold = email.control_gold_category
        bucket = per_category.setdefault(gold, {'total': 0, 'correct': 0})
        bucket['total'] += 1
        if predicted == gold:
            bucket['correct'] += 1
            correct += 1
        else:
            key = predicted or '—'
            bucket = confusion.setdefault(gold, {})
            bucket[key] = bucket.get(key, 0) + 1
        results.append({
            'email_id': email.pk,
            'gold': gold,
            'predicted': predicted,
            'status': outcome.status,
        })
    total = len(results)
    return {
        'company': company,
        'total': total,
        'correct': correct,
        'accuracy': (correct / total) if total else None,
        'target': CONTROL_SET_ACCURACY_TARGET,
        'per_category': per_category,
        'confusion': confusion,
        'results': results,
    }
