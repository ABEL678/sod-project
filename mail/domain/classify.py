"""LLM-сортировка входящих писем — P-5 (MASTER_SPEC_3_0.md, P5).

Границы этапа и правила:

- **Только подсказка.** Модель не применяет категорию и не меняет
  статус письма (правило 9 Спеки: черновик-предложение с
  подтверждением человека; В12: SPAM — только предложение). Предложение
  хранится в ``IncomingEmail.suggested_category/confidence/at``,
  итоговая категория и отметка ``category_confirmed_by/at`` — за
  человеком (``set_email_category``).
- **Категории — из БД.** Набор кодов и описания берутся из активного
  справочника ``EmailCategory`` на момент вызова
  (``active_categories()``), а не из константы.
- **Журнал — только метаданные.** Каждый вызов пишется в
  ``ai_checks.LLMCallLog`` через ``record_mail_classification``:
  purpose=mail_classify, провайдер, модель, задержка, токены, версия
  промпта, статус. Тела письма и raw-вывода модели в БД нет
  (правило приватности LLMCallLog).
- **Очередь, а не синхронный вызов в сборе.** Конвейер сбора только
  помечает письмо (``classification_queued_at``); разбор очереди —
  ``process_classification_queue`` из Celery Beat. Неизвестный код,
  низкая уверенность, сбой модели — письмо остаётся без подсказки
  (не падает), очередь при недоступной модели копится.
- **Суточный лимит (P-7б-fix).** Очередь уважает
  ``MAIL_CLASSIFY_DAILY_LIMIT``: письма компаний с исчерпанным лимитом
  остаются в очереди и разбираются на следующих тиках/сутках; это не
  даёт поллеру обойти лимит и не теряет письма из классификации.
- **Промпт версионирован в коде:** активен ``mail_classify_v4`` (P-5g:
  якорь «реклама и рассылки → SPAM» и граница с INFO); ``mail_classify_v1``,
  ``v2`` и ``v3`` сохранены для воспроизводимости/регресса.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field

from django.db.models import Q
from django.utils import timezone

from mail.domain.models import EmailCategory, IncomingEmail

logger = logging.getLogger(__name__)

# Версия промпта сортировки (Спека P5: результат без версии промпта не
# записывается; LLMCallLog.prompt_version). P-5d: v2 — различители границ
# и шкала уверенности. P-5f: v3 — два якоря на CONTRACT. P-5g: v4 — якорь
# «реклама и рассылки → SPAM» и граница с INFO; v1–v3 оставлены в коде для
# воспроизводимости старых прогонов и регресса.
MAIL_CLASSIFY_PROMPT_VERSION_V1 = 'mail_classify_v1'
MAIL_CLASSIFY_PROMPT_VERSION_V2 = 'mail_classify_v2'
MAIL_CLASSIFY_PROMPT_VERSION_V3 = 'mail_classify_v3'
MAIL_CLASSIFY_PROMPT_VERSION_V4 = 'mail_classify_v4'
MAIL_CLASSIFY_PROMPT_VERSION = MAIL_CLASSIFY_PROMPT_VERSION_V4

# Порог подсказки (Спека P5: < 0.6 — «не отсортировано», письмо без
# подсказки; 0.6–0.75/≥0.75 — подсказка с подтверждением человеком,
# авто-применения в P-5 нет вовсе).
MAIL_CLASSIFY_MIN_CONFIDENCE = 0.6

# Тело письма в промпт — не больше 6 000 знаков (Спека P5).
MAIL_CLASSIFY_MAX_BODY_CHARS = 6000

# Сколько писем разбирает один тик очереди (Celery Beat, раз в минуту).
MAIL_CLASSIFY_QUEUE_BATCH = 20

# P-7в-fix (устойчивая классификация): ретраи отложенной задачи при
# ошибке LLM. Письмо не теряется: отметка classification_queued_at
# остаётся в БД (очередь переживает недоступный worker/брокер), а
# задача, ушедшая в Redis, ждёт свободного воркера. Значения по
# умолчанию дублируют settings (тесты/команды могут переопределять).
MAIL_CLASSIFY_TASK_MAX_RETRIES = 3
MAIL_CLASSIFY_TASK_RETRY_DELAY = 120

# Бюджет времени на один тик разбора очереди: локальная модель может
# отвечать до 30 с на письмо (критерий P5), поэтому тик ограничен ~90 с,
# чтобы Beat не накапливал перекрывающиеся задачи при недоступной модели;
# неразобранные письма остаются в очереди до следующего тика.
MAIL_CLASSIFY_QUEUE_TIME_BUDGET = 90.0


@dataclass
class ClassificationOutcome:
    """Результат одной попытки классификации (для UI/команд/тестов)."""

    email_id: int
    # hinted | low_confidence | unknown_code | no_category | error |
    # no_provider | missing
    status: str
    category: str | None = None
    confidence: float | None = None
    raw_category: str | None = None
    run: object | None = None
    error: str = ''
    extra: dict = field(default_factory=dict)

    @property
    def has_hint(self) -> bool:
        return self.status == 'hinted'


def _category_codes(categories: list[EmailCategory]) -> tuple[str, ...]:
    return tuple(category.code for category in categories)


def _category_prompt_lines(categories: list[EmailCategory]) -> list[str]:
    """Строки справочника для системного промпта (общие для v1/v2)."""
    lines = []
    for category in categories:
        description = (category.description or '').strip() or '—'
        lines.append(
            f'- {category.code} — {category.title}: {description}'
        )
    return lines


def _category_prompt_label(
    categories: list[EmailCategory],
    code: str,
    fallback: str,
) -> str:
    """Код + название для различителя, только если категория активна.

    Так подсказки v2 не упоминают отключённую в админке категорию
    (ТЗ 5.2/8.3): для неактивной остаётся нейтральное словесное описание.
    """
    for category in categories:
        if category.code == code:
            return f'{code} («{category.title}»)'
    return fallback


def _system_prompt_v1(categories: list[EmailCategory]) -> str:
    """Системный промпт v1 — сохранён без изменений (регресс/история)."""
    lines = [
        'Ты — классификатор входящей корреспонденции проектной '
        'организации (СОД).',
        'Верни ТОЛЬКО один JSON-объект, без markdown и текста вокруг:',
        '{"category": "<код из списка>", "confidence": <число 0..1>}',
        '',
        'Активные категории справочника (выбирай только из этого списка):',
    ]
    lines.extend(_category_prompt_lines(categories))
    lines.extend([
        '',
        'Правила:',
        '1. Сомневаешься — не угадывай: верни category=null или '
        'confidence ниже 0.6, письмо останется без подсказки.',
        '2. SPAM — только предложение: скрытие письма выполняет человек '
        '(оператор почты), модель письмо не скрывает и статус не меняет.',
        '3. Коды вне списка запрещены; проект, срок и исполнителя не '
        'выдумывай — их определяет человек.',
    ])
    return '\n'.join(lines)


def _system_prompt_v2(categories: list[EmailCategory]) -> str:
    """Системный промпт v2 (P-5d): различители границ + шкала уверенности.

    Формат ответа и правило «только подсказка» (В12) — как в v1.
    """
    lines = [
        'Ты — классификатор входящей корреспонденции проектной '
        'организации (СОД).',
        'Верни ТОЛЬКО один JSON-объект, без markdown и текста вокруг:',
        '{"category": "<код из списка>", "confidence": <число 0..1>}',
        '',
        'Активные категории справочника (выбирай только из этого списка):',
    ]
    lines.extend(_category_prompt_lines(categories))
    contract_label = _category_prompt_label(
        categories, 'CONTRACT', 'Договор/допсоглашение',
    )
    delivery_label = _category_prompt_label(
        categories, 'DOC_DELIVERY',
        'передача уже оформленных документов',
    )
    ird_label = _category_prompt_label(
        categories, 'IRD_REQUEST', 'Запрос документа/сведений',
    )
    task_label = _category_prompt_label(
        categories, 'TASK_REQUEST', 'запрос работы',
    )
    lines.extend([
        '',
        'Различай две близкие границы:',
        f'1) {contract_label} vs {delivery_label}:',
        '   - Договор/допсоглашение — письмо о заключении, изменении, '
        'согласовании условий или подписании договора/допсоглашения; '
        'предмет — условия сделки (цена, сроки, обязанности).',
        '   - Передача документов — вручение или получение УЖЕ ОФОРМЛЕННЫХ '
        'документов: акты, исполнительная документация, журналы, подписанные '
        'экземпляры; предмет — сами документы и способ передачи.',
        '   - Спор или замечание о СОДЕРЖАНИИ документа — это замечание '
        'к документации, а не передача документов.',
        '   Примеры: «Согласуем цену и сроки поставки по договору» — '
        'договор; «Направляем подписанный акт выполненных работ» — '
        'передача документов; «В акте неверно указан объём, просим '
        'исправить» — замечание к документации.',
        f'2) {ird_label} vs {task_label}:',
        '   - Запрос документа/сведений — просьба выдать, прислать или '
        'предоставить документ либо сведения (ИРД, исходные данные, '
        'архивы).',
        '   - Запрос работы — просьба выполнить работу или исправить '
        'результат (сделать, исправить, переделать, выполнить раздел).',
        '   - Если в письме есть и то и другое — решает основной предмет: '
        'что просят в первую очередь.',
        '   Примеры: «Прошу предоставить ГПЗУ и исходные данные» — '
        'запрос сведений; «Прошу выполнить раздел АР» — запрос работы; '
        '«Просим переделать ведомость объёмов» — запрос работы.',
        '',
        'Шкала уверенности:',
        '- 1.0 — категория однозначна, других разумных вариантов нет;',
        '- 0.8 — уверен, но есть второстепенные признаки другой категории;',
        '- 0.6 и ниже — сомнение: лучше category=null, чем угадывание;',
        '- не выдавай одно и то же значение на все письма: уверенность '
        'должна различаться в зависимости от однозначности.',
        '',
        'Правила:',
        '1. Сомневаешься — не угадывай: верни category=null или '
        'confidence ниже 0.6, письмо останется без подсказки.',
        '2. SPAM — только предложение: скрытие письма выполняет человек '
        '(оператор почты), модель письмо не скрывает и статус не меняет.',
        '3. Коды вне списка запрещены; проект, срок и исполнителя не '
        'выдумывай — их определяет человек.',
    ])
    return '\n'.join(lines)


def _system_prompt_v3(categories: list[EmailCategory]) -> str:
    """Системный промпт v3 (P-5f): два якоря на CONTRACT.

    Берём v2 без изменений (различители IRD_REQUEST/TASK_REQUEST и шкала
    уверенности должны остаться прежними) и вставляем перед шкалой два
    якоря по фактуре ошибок прогона v2: «договор как предмет просьбы» и
    «финансовые документы договорной линии».
    """
    base_lines = _system_prompt_v2(categories).split('\n')
    marker = 'Шкала уверенности:'
    insert_at = base_lines.index(marker)
    anchor_lines = [
        'Дополнительные якоря:',
        '1) Договор как предмет просьбы: если основной предмет письма — '
        'договор или допсоглашение (согласовать условия, подписать, '
        'заключить, изменить, направить на ознакомление/на согласование), '
        'категория — договор, даже если письмо сформулировано как просьба '
        'или задание. Просьба «выполнить работу» — это запрос работы '
        'только когда предмет — производственные работы или их результат, '
        'а не условия сделки.',
        '   Примеры: «Просим согласовать условия договора и прислать '
        'замечания по проекту» — договор; «Подпишите допсоглашение об '
        'изменении сроков» — договор.',
        '2) Финансовые документы договорной линии: счёт на оплату (в том '
        'числе по договору подряда/проектных работ), требование оплаты, '
        'допсоглашение об изменении стоимости, платёжные реквизиты по '
        'договору — договорная категория. Передача документов — только '
        'фактическая передача уже согласованных документов (акты, '
        'исполнительная документация, журналы, подписанные экземпляры); '
        '«направляем счёт» — не передача документов.',
        '   Примеры: «Выставляем счёт за проектные работы, оплата до '
        'конца месяца» — договор; «Направляем подписанный акт выполненных '
        'работ» — передача документов.',
        '   Ключевое отличие: «направляем счёт на оплату» — договорная '
        'категория; «направляем подписанный акт» — передача документов.',
        '',
    ]
    lines = base_lines[:insert_at] + anchor_lines + base_lines[insert_at:]
    return '\n'.join(lines)


def _system_prompt_v4(categories: list[EmailCategory]) -> str:
    """Системный промпт v4 (P-5g): якорь «реклама и рассылки → SPAM».

    Берём v3 без изменений (CONTRACT-якоря, различитель IRD_REQUEST/
    TASK_REQUEST и шкала уверенности сохраняются) и вставляем перед шкалой
    границу SPAM/INFO: реклама, кредиты, подписки, рассылки и промо —
    SPAM даже в спокойном «информационном» тоне; INFO — только целевые
    уведомления по проекту/договору в рабочем контексте.
    """
    base_lines = _system_prompt_v3(categories).split('\n')
    insert_at = base_lines.index('Шкала уверенности:')
    anchor_lines = [
        '3) Реклама и рассылки vs целевое уведомление:',
        '   - Реклама услуг и товаров (включая кредиты, банковские офферы, '
        '«одобрение за N минут»), приглашения оформить подписку, рассылки '
        'новостей, акции и промо-материалы партнёров — SPAM, даже если '
        'письмо составлено в спокойном «информационном» тоне и не содержит '
        'грубых признаков спама.',
        '   - INFO — только целевые уведомления по проекту/договору '
        '(сроки, изменения регламента, нормативные требования, статусы '
        'работ), пришедшие в рабочем контексте переписки. Массовый оффер '
        'без адресата и без проектного действия — не INFO.',
        '   Примеры: «Банковский кредит для проектных компаний, решение '
        'за пару минут» — SPAM; «Подпишитесь на дайджест отраслевых '
        'новостей» — SPAM; «Напоминаем: срок сдачи раздела АР по '
        'договору — 20 декабря» — INFO; «С 1 января заявки на '
        'согласование принимаются только через СОД» — INFO.',
        '   Ключевая пара: «Оформите подписку на дайджест» — SPAM; '
        '«Срок сдачи раздела АР — 20 декабря» — INFO.',
        '',
    ]
    lines = base_lines[:insert_at] + anchor_lines + base_lines[insert_at:]
    return '\n'.join(lines)


def build_mail_classify_messages(
    email: IncomingEmail,
    categories: list[EmailCategory] | None = None,
    *,
    version: str | None = None,
) -> list[dict]:
    """Сообщения для LLM: система (справочник из БД + правила) и письмо.

    Активные категории читаются на момент вызова (ТЗ 5.2/8.3: правка
    справочника в админке меняет промпт без релиза). ``version`` —
    ``mail_classify_v4`` по умолчанию; ``mail_classify_v1``/``v2``/``v3``
    оставлены для совместимости. В промпте — код, название и описание;
    правила «не уверен — без подсказки» и «SPAM — только предложение» (В12)
    заданы явно.
    """
    if categories is None:
        from mail.domain.services import active_categories

        categories = active_categories()
    version = version or MAIL_CLASSIFY_PROMPT_VERSION
    if version == MAIL_CLASSIFY_PROMPT_VERSION_V1:
        system_prompt = _system_prompt_v1(categories)
    elif version == MAIL_CLASSIFY_PROMPT_VERSION_V2:
        system_prompt = _system_prompt_v2(categories)
    elif version == MAIL_CLASSIFY_PROMPT_VERSION_V3:
        system_prompt = _system_prompt_v3(categories)
    else:
        system_prompt = _system_prompt_v4(categories)
    body = (email.body_text or '').strip()
    if not body:
        body = '(тело письма пусто)'
    sender = (email.sender_name or '').strip()
    sender_email = (email.sender_email or '').strip()
    sender_line = f'{sender} <{sender_email}>'.strip()
    user_text = (
        f'Тема: {email.subject or "(без темы)"}\n'
        f'Отправитель: {sender_line or "неизвестен"}\n\n'
        f'Текст письма:\n{body[:MAIL_CLASSIFY_MAX_BODY_CHARS]}'
    )
    return [
        {'role': 'system', 'content': system_prompt},
        {'role': 'user', 'content': user_text},
    ]


def parse_mail_classify_output(text: str) -> dict | None:
    """Разбор ответа модели: JSON-объект {"category", "confidence"}.

    Устойчиво к markdown-обёртке (``\\`\\`\\`json ... \\`\\`\\```) и тексту
    вокруг JSON. Возвращает None, если JSON не найден/не разобран или
    это не объект. Код нормализуется (upper, пробелы → «_»), значение
    null/'' → None. Уверенность — число 0..1 (запятая допустима);
    нечисло → None.
    """
    raw = (text or '').strip()
    if not raw:
        return None
    if raw.startswith('```'):
        raw = raw.strip('`').strip()
        if raw[:4].lower() == 'json':
            raw = raw[4:].strip()
    start = raw.find('{')
    end = raw.rfind('}')
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(raw[start:end + 1])
    except (TypeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    category = data.get('category')
    if category is not None:
        category = str(category).strip().upper().replace(' ', '_')
        if category in ('', 'NULL', 'NONE'):
            category = None
    return {
        'category': category,
        'confidence': _parse_confidence(data.get('confidence')),
    }


def _parse_confidence(value) -> float | None:
    if value is None or value == '':
        return None
    try:
        confidence = float(str(value).strip().replace(',', '.'))
    except (TypeError, ValueError):
        return None
    if confidence != confidence:  # NaN
        return None
    return min(max(confidence, 0.0), 1.0)


def classify_email(
    email_id: int,
    *,
    provider=None,
    user=None,
) -> ClassificationOutcome:
    """Классифицирует письмо: подсказка + запись журнала (P-5).

    provider — ``LLMProvider`` (тесты/команды передают fake); без него
    берётся локальный адаптер из настроек. Возвращает outcome; наружу
    исключения модели не идут (критерий P5: сбой не роняет обработку).

    S-01/S-02: один ``correlation_id`` на операцию «письмо» (включая
    ретраи), в журнал пишутся стоимость/статус цены и компания. При
    нарушении лимита стоимости/длительности вызов не выполняется (или
    результат не применяется), статус outcome — ``'stopped'``, запись
    журнала — ``stopped`` с причиной; подсказка не ставится, письмо
    остаётся человеку (ручная доработка/эскалация).
    """
    from ai_checks.domain import llm_journal, llm_limits
    from ai_checks.domain.models import LLMCallLog
    from mail.domain.services import (
        active_categories,
        record_mail_classification,
    )

    email = (
        IncomingEmail.objects
        .select_related('company', 'email_account')
        .filter(pk=email_id)
        .first()
    )
    if email is None:
        logger.warning('LLM-сортировка: письмо %s не найдено', email_id)
        return ClassificationOutcome(email_id=email_id, status='missing')

    # S-33: production-путь (provider не передан) идёт через routed-слой —
    # РФ-only, локальный контур local-vllm, модель из MAIL_CLASSIFY_LLM_MODEL.
    # Отказ маршрута — до вызова провайдера: письмо остаётся человеку,
    # журнал LLMCallLog не пишется.
    route = None
    if provider is None:
        from institute.domain.llm_routing import RouteDenied
        from mail.adapters.classify_llm import route_mail_classify

        try:
            route = route_mail_classify(company_id=email.company_id)
        except RouteDenied as exc:
            logger.warning(
                'LLM-сортировка письма %s остановлена маршрутом (%s): '
                'требуется ручная проверка',
                email_id, exc.code,
            )
            return ClassificationOutcome(
                email_id=email_id,
                status='route_denied',
                error=exc.message[:500],
                extra={'route_reason': exc.code, 'reasons': list(exc.reasons)},
            )

    if provider is None:
        from mail.adapters.classify_llm import get_mail_classify_provider

        provider = get_mail_classify_provider()
    if provider is None:
        # Локальная модель не настроена: внешнюю для сортировки не
        # берём (ПП № 614). Письмо остаётся в new, очередь копится.
        logger.warning(
            'LLM-сортировка письма %s: локальная модель не настроена '
            '(MAIL_CLASSIFY_LLM_BASE_URL пуст)',
            email_id,
        )
        return ClassificationOutcome(
            email_id=email_id, status='no_provider',
        )

    categories = active_categories()
    codes = _category_codes(categories)

    provider_name = getattr(provider, 'name', 'unknown')
    provider_model = (
        route.model if route is not None
        else getattr(provider, 'model', '')
    ) or 'unknown'
    messages = build_mail_classify_messages(email, categories)
    company_id = email.company_id
    # S-01: один correlation_id на операцию классификации письма (все
    # попытки/записи журнала этой операции имеют один идентификатор).
    correlation_id = llm_journal.new_correlation_id()

    # S-02: лимиты стоимости/длительности — до вызова. Нарушение: вызов
    # не выполняется, письмо без подсказки, запись stopped с причиной.
    stop_violation = llm_limits.pre_call_violation(
        provider=provider_name,
        model=provider_model,
        company_id=company_id,
    )
    if stop_violation is not None:
        logger.warning(
            'LLM-сортировка письма %s остановлена лимитом (%s): %s',
            email_id, stop_violation.code, stop_violation.message,
        )
        run = record_mail_classification(
            email,
            provider=provider_name,
            model=provider_model,
            status=LLMCallLog.Status.STOPPED,
            error_message=stop_violation.message,
            prompt_version=MAIL_CLASSIFY_PROMPT_VERSION,
            user=user,
            correlation_id=correlation_id,
            company_id=company_id,
            stop_reason=stop_violation.code,
        )
        return ClassificationOutcome(
            email_id=email_id,
            status='stopped',
            run=run,
            error=stop_violation.message,
            extra={'stop_reason': stop_violation.code},
        )

    # P-5h: одна повторная попытка при ReadTimeout/сбое связи. Каждая
    # неудачная попытка — отдельная запись журнала (попытки различаются),
    # чтобы по LLMCallLog было видно ретрай; финальная ошибка/успех —
    # отдельной записью ниже.
    from mail.adapters.classify_llm import (
        MAIL_CLASSIFY_RETRY_ATTEMPTS,
        complete_with_retry,
    )

    def _log_attempt_error(attempt, exc, latency_ms):
        error_text = (
            f'attempt {attempt}/{MAIL_CLASSIFY_RETRY_ATTEMPTS}: '
            f'{type(exc).__name__}: {exc}'
        )[:1000]
        # S-02: повторная попытка не выполняется, если лимит длительности
        # уже превышен, суточный потолок компании исчерпан или конфигурация
        # лимитов некорректна. Проверяем ДО записи журнала: на одну
        # фактическую попытку — ровно одна запись с итоговым статусом
        # (stopped при остановке лимитом, иначе error).
        retry_stop = llm_limits.retry_violation(
            provider=provider_name,
            model=provider_model,
            company_id=company_id,
            elapsed_ms=int((time.monotonic() - started) * 1000),
        )
        if retry_stop is not None:
            run = record_mail_classification(
                email,
                provider=provider_name,
                model=provider_model,
                latency_ms=latency_ms,
                status=LLMCallLog.Status.STOPPED,
                error_message=(
                    f'{error_text}; остановлено лимитом: '
                    f'{retry_stop.message}'
                )[:1000],
                prompt_version=MAIL_CLASSIFY_PROMPT_VERSION,
                user=user,
                correlation_id=correlation_id,
                company_id=company_id,
                stop_reason=retry_stop.code,
            )
            raise llm_limits.LLMLimitStop(retry_stop, run=run)
        record_mail_classification(
            email,
            provider=provider_name,
            model=provider_model,
            latency_ms=latency_ms,
            status='error',
            error_message=error_text,
            prompt_version=MAIL_CLASSIFY_PROMPT_VERSION,
            user=user,
            correlation_id=correlation_id,
            company_id=company_id,
        )

    started = time.monotonic()
    try:
        response = complete_with_retry(
            provider,
            messages,
            json_mode=True,
            on_attempt_error=_log_attempt_error,
        )
    except llm_limits.LLMLimitStop as stop:
        stop_violation = stop.violation
        logger.warning(
            'LLM-сортировка письма %s остановлена лимитом (%s)',
            email_id, stop_violation.code,
        )
        # MINOR-1: если запись попытки уже создана (stopped с причиной
        # ошибки и лимита), переиспользуем её — вторая строка на ту же
        # попытку не создаётся.
        run = stop.run
        if run is None:
            run = record_mail_classification(
                email,
                provider=provider_name,
                model=provider_model,
                latency_ms=int((time.monotonic() - started) * 1000),
                status=LLMCallLog.Status.STOPPED,
                error_message=stop_violation.message,
                prompt_version=MAIL_CLASSIFY_PROMPT_VERSION,
                user=user,
                correlation_id=correlation_id,
                company_id=company_id,
                stop_reason=stop_violation.code,
            )
        return ClassificationOutcome(
            email_id=email_id,
            status='stopped',
            run=run,
            error=stop_violation.message,
            extra={'stop_reason': stop_violation.code},
        )
    except Exception as exc:  # noqa: BLE001 — сбой модели не роняет письмо
        latency_ms = int((time.monotonic() - started) * 1000)
        logger.exception(
            'LLM-сортировка письма %s: вызов модели упал: %s',
            email_id, type(exc).__name__,
        )
        run = record_mail_classification(
            email,
            provider=provider_name,
            model=provider_model,
            latency_ms=latency_ms,
            status='error',
            error_message=(
                f'attempt {MAIL_CLASSIFY_RETRY_ATTEMPTS}/'
                f'{MAIL_CLASSIFY_RETRY_ATTEMPTS}: '
                f'{type(exc).__name__}: {exc}'
            )[:1000],
            prompt_version=MAIL_CLASSIFY_PROMPT_VERSION,
            user=user,
            correlation_id=correlation_id,
            company_id=company_id,
        )
        # P-5h: связь письма с журналом фиксируется и при ошибке, а не
        # только на успешном пути.
        email.llm_run = run
        email.save(update_fields=['llm_run', 'updated_at'])
        return ClassificationOutcome(
            email_id=email_id,
            status='error',
            run=run,
            error=f'{type(exc).__name__}: {exc}'[:500],
        )

    latency_ms = response.latency_ms
    if latency_ms is None:
        latency_ms = int((time.monotonic() - started) * 1000)
    elapsed_ms = max(
        int((time.monotonic() - started) * 1000), int(latency_ms or 0),
    )
    run = record_mail_classification(
        email,
        provider=provider_name,
        model=response.model or provider_model,
        latency_ms=latency_ms,
        prompt_tokens=response.prompt_tokens,
        completion_tokens=response.completion_tokens,
        status='ok',
        prompt_version=MAIL_CLASSIFY_PROMPT_VERSION,
        user=user,
        correlation_id=correlation_id,
        company_id=company_id,
    )
    # S-02: превышение лимита после вызова — подсказка не применяется,
    # запись журнала переводится в stopped, письмо остаётся человеку.
    violation = llm_journal.apply_post_call_limits(
        run,
        elapsed_ms=elapsed_ms,
        provider=provider_name,
        model=run.model,
        company_id=company_id,
    )
    if violation is not None:
        logger.warning(
            'LLM-сортировка письма %s остановлена лимитом после вызова (%s)',
            email_id, violation.code,
        )
        return ClassificationOutcome(
            email_id=email_id,
            status='stopped',
            run=run,
            error=violation.message,
            extra={'stop_reason': violation.code},
        )

    parsed = parse_mail_classify_output(response.text)
    raw_category = parsed['category'] if parsed else None
    confidence = parsed['confidence'] if parsed else None

    if parsed is None or not raw_category:
        status = 'no_category'
        stored_category, stored_confidence = None, None
    elif raw_category not in codes:
        # Неизвестный/отключённый код: письмо без подсказки, не падаем.
        status = 'unknown_code'
        stored_category, stored_confidence = None, None
        logger.info(
            'LLM-сортировка письма %s: код %r вне активного справочника',
            email_id, raw_category,
        )
    elif confidence is None or confidence < MAIL_CLASSIFY_MIN_CONFIDENCE:
        status = 'low_confidence'
        stored_category, stored_confidence = None, None
    else:
        status = 'hinted'
        stored_category, stored_confidence = raw_category, confidence

    email.suggested_category = stored_category
    email.suggested_confidence = stored_confidence
    email.suggested_at = timezone.now() if stored_category else None
    email.llm_run = run
    email.save(update_fields=[
        'suggested_category', 'suggested_confidence', 'suggested_at',
        'llm_run', 'updated_at',
    ])
    return ClassificationOutcome(
        email_id=email_id,
        status=status,
        category=stored_category,
        confidence=stored_confidence,
        raw_category=raw_category,
        run=run,
    )


# ---------------------------------------------------------------------------
# Очередь LLM-сортировки (Спека P5/P2 п. 26)
# ---------------------------------------------------------------------------


def schedule_email_classify(email_id: int, *, enqueue: bool = True) -> bool:
    """Ставит письмо в очередь LLM-сортировки (без вызова модели).

    Конвейер сбора вызывает это после создания нового письма: один
    UPDATE отметки ``classification_queued_at``, LLM не вызывается
    (Спека P5: синхронный вызов в момент сбора — нет). Идемпотентно:
    уже стоящее в очереди письмо отметку не переписывает.

    P-7в-fix (устойчивая классификация): дополнительно отправляется
    Celery-задача ``mail.tasks.classify_queued_email``. Задача ждёт в
    Redis, пока worker недоступен, и отрабатывает позже; если брокер
    недоступен — отметка в БД остаётся, и письмо подберёт Beat
    (``process_classification_queue``). Отправка не дублируется для
    письма, уже стоящего в очереди.

    Возвращает True, если письмо оказалось в очереди (поставлено сейчас
    или стояло раньше).
    """
    updated = (
        IncomingEmail.objects
        .filter(pk=email_id, classification_queued_at__isnull=True)
        .update(classification_queued_at=timezone.now())
    )
    if updated:
        if enqueue:
            enqueue_classification_task(email_id)
        return True
    return IncomingEmail.objects.filter(
        pk=email_id, classification_queued_at__isnull=False,
    ).exists()


def classification_task_retry_policy() -> tuple[int, int]:
    """Политика ретраев задачи классификации: (попытки, пауза, с).

    Значения — из settings (``MAIL_CLASSIFY_TASK_MAX_RETRIES``,
    ``MAIL_CLASSIFY_TASK_RETRY_DELAY``), с защитой от отрицательных и
    нечисловых значений.
    """
    from django.conf import settings as django_settings

    try:
        max_retries = max(
            int(getattr(
                django_settings, 'MAIL_CLASSIFY_TASK_MAX_RETRIES',
                MAIL_CLASSIFY_TASK_MAX_RETRIES,
            ) or 0),
            0,
        )
    except (TypeError, ValueError):
        max_retries = MAIL_CLASSIFY_TASK_MAX_RETRIES
    try:
        delay = max(
            int(getattr(
                django_settings, 'MAIL_CLASSIFY_TASK_RETRY_DELAY',
                MAIL_CLASSIFY_TASK_RETRY_DELAY,
            ) or 0),
            0,
        )
    except (TypeError, ValueError):
        delay = MAIL_CLASSIFY_TASK_RETRY_DELAY
    return max_retries, delay


def enqueue_classification_task(email_id: int) -> bool:
    """Отправляет задачу классификации в Celery/Redis (P-7в-fix).

    True — задача поставлена в брокер (даже если worker сейчас
    недоступен: сообщение ждёт в Redis). False — отправка не выполнена
    (eager-режим без брокера или брокер недоступен); письмо при этом
    остаётся в очереди БД, его разберёт Beat позже. Ошибка брокера
    логируется без тел писем.
    """
    from django.conf import settings as django_settings

    if getattr(django_settings, 'CELERY_TASK_ALWAYS_EAGER', False):
        # dev/тесты без брокера: задача выполнилась бы синхронно внутри
        # сбора, что запрещено Специей P5. Очередь БД + Beat достаточно.
        logger.debug(
            'LLM-сортировка письма %s: eager-режим, задача не отправлена '
            '(письмо в очереди БД)',
            email_id,
        )
        return False
    try:
        from mail.tasks import classify_queued_email

        classify_queued_email.delay(email_id)
        return True
    except Exception as error:  # noqa: BLE001 — брокер не должен ронять сбор
        logger.warning(
            'LLM-сортировка письма %s: задача не отправлена в Celery '
            '(%s) — письмо остаётся в очереди БД и будет разобрано Beat',
            email_id, type(error).__name__,
        )
        return False


def requeue_classification(email_id: int) -> None:
    """Возвращает письмо в конец очереди классификации (P-7в-fix).

    Ошибка LLM (нет ключа/сервис недоступен) не снимает подсказку-очередь:
    письмо остаётся «без подсказки» и получает новую отметку времени,
    чтобы повторная попытка не застряла в голове FIFO и не блокировала
    более новые письма. Идемпотентно: письмо, уже снятое с очереди
    (классифицировано параллельно), не возвращается.
    """
    IncomingEmail.objects.filter(
        pk=email_id, classification_queued_at__isnull=False,
    ).update(classification_queued_at=timezone.now())


def classify_queued_email_now(email_id: int, *, provider=None) -> dict:
    """Одна попытка классификации письма из очереди (P-7в-fix).

    Возвращает словарь статусов:

    - ``missing`` — письма нет;
    - ``not_queued`` — письмо уже не в очереди (идемпотентный повтор);
    - ``deferred`` — суточный лимит классификаций исчерпан, письмо
      остаётся в очереди до следующих суток;
    - ``hinted``/``low_confidence``/``unknown_code``/``no_category`` —
      модель ответила, отметка очереди снята (письмо может остаться без
      подсказки — это штатный результат);
    - ``error``/``no_provider``/``route_denied`` — модель недоступна/ошибка/
      маршрут S-33 не разрешён: письмо остаётся без подсказки и возвращается
      в очередь (``requeue``).

    LLM-вызов не выполняется синхронно в сборе: функция вызывается
    Celery-задачей/командой/тестом.
    """
    from mail.domain.services import classification_remaining

    email = (
        IncomingEmail.objects
        .only('pk', 'company_id', 'classification_queued_at')
        .filter(pk=email_id)
        .first()
    )
    if email is None:
        logger.warning('LLM-сортировка: письмо %s не найдено', email_id)
        return {'email_id': email_id, 'status': 'missing', 'retry': False}
    if email.classification_queued_at is None:
        # Письмо уже обработано другим тиком/задачей — повтор не нужен.
        return {'email_id': email_id, 'status': 'not_queued', 'retry': False}
    remaining = classification_remaining(email.company_id)
    if remaining == 0:
        logger.info(
            'LLM-сортировка письма %s: суточный лимит исчерпан — '
            'письмо остаётся в очереди',
            email_id,
        )
        return {'email_id': email_id, 'status': 'deferred', 'retry': False}

    outcome = classify_email(email_id, provider=provider)
    if outcome.status in ('no_provider', 'error', 'route_denied'):
        logger.warning(
            'LLM-сортировка письма %s: модель недоступна (%s) — '
            'письмо остаётся без подсказки и возвращено в очередь',
            email_id, outcome.status,
        )
        requeue_classification(email_id)
        return {
            'email_id': email_id,
            'status': outcome.status,
            'retry': True,
            'error': outcome.error,
        }
    IncomingEmail.objects.filter(
        pk=email_id, classification_queued_at__isnull=False,
    ).update(classification_queued_at=None)
    return {
        'email_id': email_id,
        'status': outcome.status,
        'retry': False,
        'category': outcome.category,
        'confidence': outcome.confidence,
    }



def queued_for_classification(limit: int | None = None, *, exclude_company_ids=()):
    """Письма в очереди классификации (FIFO по постановке).

    ``exclude_company_ids`` — компании, у которых исчерпан суточный лимит
    классификаций (P-7б-fix): их письма остаются в очереди, но не
    блокируют разбор писем других компаний.
    """
    queryset = (
        IncomingEmail.objects
        .filter(classification_queued_at__isnull=False)
        .order_by('classification_queued_at', 'pk')
    )
    ids = [int(company_id) for company_id in (exclude_company_ids or ())]
    if ids:
        queryset = queryset.exclude(company_id__in=ids)
    if limit is not None:
        queryset = queryset[:max(int(limit), 0)]
    return queryset


def process_classification_queue(
    limit: int | None = None,
    *,
    provider=None,
    time_budget: float | None = None,
) -> dict:
    """Разбирает очередь: классифицирует до ``limit`` писем за тик.

    P-7б-fix №2: очередь уважает ``MAIL_CLASSIFY_DAILY_LIMIT``. Письма
    компаний, у которых суточный лимит исчерпан, остаются в очереди
    (``deferred``) и автоматически разбираются на следующих тиках/сутках,
    когда лимит восстановится. Компании с исчерпанным лимитом
    исключаются из выборки тика, чтобы не блокировать письма других
    компаний.

    Отметка очереди снимается после успешной попытки (в т.ч. при
    неизвестном коде/низкой уверенности — модель ответила). Если модель
    не настроена/недоступна, письмо остаётся в очереди: она копится,
    письма остаются в new (критерий P5). Тик ограничен
    ``MAIL_CLASSIFY_QUEUE_TIME_BUDGET`` (90 с), чтобы воркер Beat не
    накапливал задачи при медленной/недоступной модели.

    Возвращает счётчики: processed, hinted, skipped, errors, deferred,
    remaining.
    """
    from mail.domain.services import classification_remaining

    limit = MAIL_CLASSIFY_QUEUE_BATCH if limit is None else int(limit)
    budget = (
        MAIL_CLASSIFY_QUEUE_TIME_BUDGET
        if time_budget is None else float(time_budget)
    )
    deadline = time.monotonic() + max(budget, 0.0)
    counts = {
        'processed': 0, 'hinted': 0, 'skipped': 0, 'errors': 0,
        'deferred': 0, 'remaining': 0,
    }
    # Компании, у которых лимит уже исчерпан до тика: их письма не берём
    # в выборку и считаем отложенными (остаются в очереди).
    queued_company_ids = list(
        IncomingEmail.objects
        .filter(classification_queued_at__isnull=False)
        .values_list('company_id', flat=True)
        .distinct()
    )
    exhausted = {
        company_id for company_id in queued_company_ids
        if classification_remaining(company_id) == 0
    }
    if exhausted:
        counts['deferred'] = IncomingEmail.objects.filter(
            classification_queued_at__isnull=False,
            company_id__in=exhausted,
        ).count()
    # Запас выборки: отложенные письма не должны съедать весь батч тика.
    candidate_limit = max(limit * 5, limit)
    remaining_cache: dict[int, int | None] = {}
    for email in list(queued_for_classification(
        candidate_limit, exclude_company_ids=exhausted,
    )):
        if counts['processed'] >= limit:
            break
        if time.monotonic() >= deadline:
            logger.info(
                'Очередь LLM-сортировки: бюджет времени тика исчерпан — '
                'остаток разберётся следующим тиком',
            )
            break
        company_id = email.company_id
        if company_id not in remaining_cache:
            remaining_cache[company_id] = classification_remaining(company_id)
        remaining = remaining_cache[company_id]
        if remaining is not None and remaining <= 0:
            # Лимит исчерпан в ходе тика: письмо остаётся в очереди.
            exhausted.add(company_id)
            counts['deferred'] += 1
            continue
        outcome = classify_email(email.pk, provider=provider)
        counts['processed'] += 1
        if outcome.status == 'hinted':
            counts['hinted'] += 1
        elif outcome.status == 'error':
            counts['errors'] += 1
        if outcome.status in ('no_provider', 'error', 'route_denied'):
            # Модель недоступна — оставляем в очереди (копится) и
            # возвращаем в конец, чтобы сбойные письма не застревали
            # в голове FIFO (P-7в-fix: повторная очередь). Ошибка
            # вызова пишется в LLMCallLog и расходует суточный лимит.
            counts['skipped'] += 1
            requeue_classification(email.pk)
            logger.warning(
                'Очередь LLM-сортировки: письмо %s осталось без подсказки '
                '(%s), возвращено в очередь',
                email.pk, outcome.status,
            )
            if outcome.status == 'error' and remaining is not None:
                remaining_cache[company_id] = max(remaining - 1, 0)
        else:
            IncomingEmail.objects.filter(pk=email.pk).update(
                classification_queued_at=None,
            )
            if remaining is not None:
                remaining_cache[company_id] = max(remaining - 1, 0)
    counts['remaining'] = (
        IncomingEmail.objects
        .filter(classification_queued_at__isnull=False)
        .count()
    )
    if counts['deferred']:
        logger.info(
            'Очередь LLM-сортировки: отложено по суточному лимиту: %s',
            counts['deferred'],
        )
    return counts


# ---------------------------------------------------------------------------
# Очередь «Подтвердить» (P-5): письма с подсказкой без подтверждения
# ---------------------------------------------------------------------------


def pending_confirmation_filter(queryset):
    """Фильтр «требует подтверждения»: подсказка есть, человек не решил.

    Терминальные/скрытые статусы (архив, спам) в очередь не входят:
    работа по ним закрыта, а бейдж-счётчик не должен «залипать».
    Контрольный набор (P-5) — не реальная корреспонденция, в очереди не
    участвует.
    """
    return (
        queryset
        .filter(
            suggested_category__isnull=False,
            category_confirmed_at__isnull=True,
            is_control_set=False,
        )
        .exclude(
            Q(suggested_category='')
            | Q(status__in=(
                IncomingEmail.Status.ARCHIVED,
                IncomingEmail.Status.SPAM,
            )),
        )
    )
