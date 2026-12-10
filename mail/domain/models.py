"""Модели почтового контура К10 — P-1 (MASTER_SPEC_3_0.md, P1).

Порядок таблиц задан Спекой (раздел P1):

- EmailAccount      — подключение внешнего ящика (секрет шифруется в P-2);
- IncomingEmail     — входящее письмо реестра, статусы
                      new|classified|in_task|registered|archived|spam;
- EmailAttachment   — вложение письма, файл через порт FileStorage
                      (FileField поверх default_storage — тот же
                      механизм, что у адаптера LocalFileStorage ядра);
- OutgoingEmail     — исходящее письмо «ИСХ-YY-N», related_object —
                      полиморфная ссылка (contenttypes, паттерн ядра);
- EmailTaskLink     — письмо ↔ задание DesignTask (many-to-many);
- EmailDocumentLink — письмо ↔ документ ядра;
- EmailNumberRegistry — счётчик регистрационных номеров НА КОМПАНИЮ
                      (паттерн ChangePermissionRegistry ядра:
                      select_for_update, сквозной номер);
- EmailCategory     — справочник категорий сортировки P5 (ТЗ 5.2/8.3:
                      конфигурируемые данные, правка без релиза).

P-2 (Спека P2): у EmailAccount появились watermark сборщика
(last_uid, uidvalidity, last_fetch_at) и счётчики останова
(last_error, failure_count, alert_sent_at) — миграция mail/0002;
секрет шифруется Fernet при сохранении (mail/domain/crypto.py,
ключ MAIL_SECRET_KEY из окружения, fail-closed).
Миграции не входят в патч P-1 — генерирует Координатор локально
(правило 4 Спеки: патч = код + тесты + docs).
"""

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.search import SearchVectorField
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from storage.domain.models import Company


class EmailAccount(models.Model):
    """Подключение внешнего ящика (Спека P1).

    Поле ``secret`` — пароль/токен ящика. P-2 (Спека P2, контракт
    P-2_стенд.md §2): хранится ТОЛЬКО как Fernet-токен; ключ —
    MAIL_SECRET_KEY из окружения. ``save()`` шифрует изменённый
    открытый секрет и не пишет открытый текст в БД без ключа
    (fail-closed, mail.domain.crypto). Для соединения используйте
    ``decrypt_secret`` (mail.domain.crypto) — открытое значение не
    кэшируется и не выводится в UI/логи.

    Watermark сборщика (P-2, решение владельца от 02.12.2026,
    п. 6 стендового отчёта):
    - ``last_uid``/``uidvalidity`` — продолжение с последнего UID
      после обрыва сети (критерий P2); смена UIDVALIDITY — полная
      сверка, дублей по (account, message_id) нет;
    - ``last_fetch_at`` — время последнего успешного цикла;
    - ``last_error``/``failure_count``/``alert_sent_at`` — счётчики
      останова: алерт — один на инцидент после
      MAIL_FETCH_FAILURE_THRESHOLD подряд неудач.
    """

    class Protocol(models.TextChoices):
        IMAP = 'imap', 'IMAP'

    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name='email_accounts',
        verbose_name='Компания',
    )
    name = models.CharField(max_length=255, verbose_name='Название ящика')
    protocol = models.CharField(
        max_length=10,
        choices=Protocol.choices,
        default=Protocol.IMAP,
        verbose_name='Протокол',
    )
    host = models.CharField(max_length=255, verbose_name='Сервер (IMAP)')
    port = models.PositiveIntegerField(default=993, verbose_name='Порт IMAP')
    # P-2: SMTP-реквизиты исходящей отправки (Спека P2: send(msg)).
    # Пустые → ящик годится только для сбора; отправка через него не
    # выполняется (решение по итогам смоук-теста P-2, зафиксировано в
    # отчёте: IMAP/SMTP-хосты различаются, например
    # imap.timeweb.ru:993 / smtp.timeweb.ru:587).
    smtp_host = models.CharField(
        max_length=255,
        blank=True,
        default='',
        verbose_name='Сервер (SMTP)',
    )
    smtp_port = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name='Порт SMTP (587 STARTTLS / 465 SSL)',
    )
    login = models.CharField(max_length=255, verbose_name='Логин')
    secret = models.CharField(
        max_length=512,
        blank=True,
        default='',
        # P-2: в БД — только Fernet-токен («gAAAAA…»); шифрование при
        # сохранении (save()), ключ — MAIL_SECRET_KEY (окружение).
        verbose_name='Секрет (Fernet-токен)',
    )
    folder_filters = models.JSONField(
        default=list,
        blank=True,
        verbose_name='Правила папок',
    )
    active = models.BooleanField(default=True, verbose_name='Активен')
    poll_interval = models.PositiveIntegerField(
        default=300,
        # Расписание сборщика — P-2 (Celery Beat по этому интервалу).
        verbose_name='Интервал опроса, с',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создано')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Обновлено')

    # ── P-2: watermark сборщика и счётчики останова (миграция mail/0002) ──
    last_uid = models.CharField(
        max_length=64,
        blank=True,
        default='',
        verbose_name='Последний собранный UID',
    )
    uidvalidity = models.CharField(
        max_length=64,
        blank=True,
        default='',
        verbose_name='UIDVALIDITY ящика',
    )
    last_fetch_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Последний успешный сбор',
    )
    last_error = models.TextField(
        blank=True,
        default='',
        verbose_name='Последняя ошибка сбора',
    )
    failure_count = models.PositiveIntegerField(
        default=0,
        verbose_name='Неудачных циклов подряд',
    )
    alert_sent_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Когда отправлен алерт останова',
    )

    class Meta:
        verbose_name = 'Почтовый ящик'
        verbose_name_plural = 'Почтовые ящики'
        constraints = [
            # Один логин на хост в рамках компании — без дублей подключения.
            models.UniqueConstraint(
                fields=['company', 'host', 'login'],
                name='mail_account_uniq_company_host_login',
            ),
        ]

    def __str__(self):
        return f'{self.name} ({self.login}@{self.host})'

    def save(self, *args, **kwargs):
        """Шифрование секрета при записи (P-2, fail-closed).

        Изменённый открытый секрет превращается в Fernet-токен до
        попадания в БД. Без ключа MAIL_SECRET_KEY запись открытого
        секрета поднимает MailSecretKeyError — «тихого „сохраню как
        есть“» нет (чек-лист P-2 §3.4). Fernet-токен при перезаписи
        идентичным значением не перешифровывается повторно.
        """
        from mail.domain.crypto import encrypt_secret, is_fernet_token

        changed = True
        if self.pk is not None:
            previous = (
                EmailAccount.objects.filter(pk=self.pk)
                .values_list('secret', flat=True)
                .first()
            ) or ''
            changed = self.secret != previous
        if changed and self.secret and not is_fernet_token(self.secret):
            self.secret = encrypt_secret(self.secret)
        super().save(*args, **kwargs)


class Mailbox(models.Model):
    """Рабочий ящик сотрудника — владелец корреспонденции (P-7а/б).

    P-7а: письма сотрудников (переписка ГИПа/сотрудников с заказчиком,
    субподрядчиками и внутри компании) завозятся в систему вручную
    (файл ``.eml``); источник письма — ящик владельца, который его
    завозит. Владелец подтверждает привязку письма к объекту.

    P-7б: у ящика появилось IMAP-подключение — хост, порт, режим
    шифрования, логин и секрет (пароль/app-password). Секрет хранится
    ТОЛЬКО как Fernet-токен по образцу P-2
    (``EmailAccount.save``/``mail.domain.crypto``): ``save()`` шифрует
    изменённый открытый секрет, ключ — ``MAIL_SECRET_KEY`` из
    окружения, без ключа запись открытого секрета останавливается
    (fail-closed). Открытое значение не выводится в UI, формах и
    админке; для соединения — ``decrypt_secret``.

    Watermark поллера: ``last_seen_uid``/``uidvalidity`` — продолжение
    с последнего обработанного UID (смена UIDVALIDITY — полная сверка,
    дубли отсекает уникальный индекс (company, message_id) WHERE
    mailbox IS NOT NULL); ``last_fetch_at``/``last_fetch_created`` —
    статус последнего сбора, ``last_error``/``failure_count`` —
    счётчик подряд неудачных циклов (по порогу ящик отключается).

    Уникальность — адрес ящика в рамках компании (``company``, ``email``);
    адрес нормализуется (trim + lower) в ``save()``. Пользователь может
    иметь несколько ящиков (рабочий, личный рабочий адрес и т. п.).
    """

    class Status(models.TextChoices):
        ACTIVE = 'active', 'Активен'
        DISABLED = 'disabled', 'Отключён'

    class Encryption(models.TextChoices):
        # Режимы без открытого текста: SSL/TLS сразу (993) или
        # STARTTLS (143/993). Отката на незашифрованный IMAP нет —
        # fail-closed, как у SMTP-отправки P-2.
        SSL = 'ssl', 'SSL/TLS (IMAP4_SSL)'
        STARTTLS = 'starttls', 'STARTTLS'

    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name='mailboxes',
        verbose_name='Компания',
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='mailboxes',
        verbose_name='Владелец',
    )
    email = models.EmailField(verbose_name='Адрес ящика')
    display_name = models.CharField(
        max_length=255,
        blank=True,
        default='',
        verbose_name='Отображаемое имя',
    )
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.ACTIVE,
        db_index=True,
        verbose_name='Статус',
    )

    # ── P-7б: IMAP-подключение (креденшелы; секрет — только Fernet) ──
    host = models.CharField(
        max_length=255,
        blank=True,
        default='',
        verbose_name='Сервер (IMAP)',
    )
    port = models.PositiveIntegerField(
        default=993,
        verbose_name='Порт IMAP',
    )
    encryption = models.CharField(
        max_length=10,
        choices=Encryption.choices,
        default=Encryption.SSL,
        verbose_name='Шифрование',
    )
    login = models.CharField(
        max_length=255,
        blank=True,
        default='',
        verbose_name='Логин',
    )
    secret = models.CharField(
        max_length=512,
        blank=True,
        default='',
        # P-7б: в БД — только Fernet-токен («gAAAAA…»); шифрование при
        # сохранении (save()), ключ — MAIL_SECRET_KEY (окружение).
        verbose_name='Секрет (Fernet-токен)',
    )
    poll_interval = models.PositiveIntegerField(
        default=300,
        verbose_name='Интервал опроса, с',
    )

    # ── P-7б: watermark и статус последнего сбора ──
    last_seen_uid = models.PositiveBigIntegerField(
        default=0,
        verbose_name='Последний обработанный UID',
    )
    uidvalidity = models.CharField(
        max_length=64,
        blank=True,
        default='',
        verbose_name='UIDVALIDITY ящика',
    )
    last_fetch_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Последний сбор',
    )
    last_fetch_created = models.PositiveIntegerField(
        default=0,
        verbose_name='Новых писем за последний сбор',
    )
    last_error = models.TextField(
        blank=True,
        default='',
        verbose_name='Последняя ошибка сбора',
    )
    failure_count = models.PositiveIntegerField(
        default=0,
        verbose_name='Неудачных циклов подряд',
    )

    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создано')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Обновлено')

    class Meta:
        verbose_name = 'Рабочий ящик сотрудника'
        verbose_name_plural = 'Рабочие ящики сотрудников'
        ordering = ['company__name', 'email']
        constraints = [
            models.UniqueConstraint(
                fields=['company', 'email'],
                name='mail_mailbox_uniq_company_email',
            ),
        ]

    def __str__(self):
        return f'{self.email} ({self.user.username})'

    @property
    def is_active(self) -> bool:
        return self.status == self.Status.ACTIVE

    @property
    def has_connection_settings(self) -> bool:
        """Заполнены ли хост, логин и секрет для IMAP-подключения."""
        return bool(self.host and self.login and self.secret)

    def save(self, *args, **kwargs):
        """Нормализация адреса и шифрование секрета (P-7б, fail-closed).

        Изменённый открытый секрет превращается в Fernet-токен до
        попадания в БД (тот же механизм, что у ``EmailAccount`` P-2,
        ``mail.domain.crypto``). Без ключа MAIL_SECRET_KEY запись
        открытого секрета поднимает MailSecretKeyError — «тихого
        „сохраню как есть“» нет. Готовый Fernet-токен повторно не
        перешифровывается.
        """
        from mail.domain.crypto import encrypt_secret, is_fernet_token

        self.email = (self.email or '').strip().lower()
        changed = True
        if self.pk is not None:
            previous = (
                Mailbox.objects.filter(pk=self.pk)
                .values_list('secret', flat=True)
                .first()
            ) or ''
            changed = self.secret != previous
        if changed and self.secret and not is_fernet_token(self.secret):
            self.secret = encrypt_secret(self.secret)
        super().save(*args, **kwargs)


class IncomingEmail(models.Model):
    """Входящее письмо реестра (Спека P1).

    Жизненный цикл статуса (правило 2 Спеки — схема в ARCHITECTURE.md):

        new ─→ classified ─→ in_task ─→ registered ─→ archived
                 │              │            │
                 └──────────────┴────────────┴──→ archived
        любой (кроме archived) ─→ spam (восстановимо, право оператора почты)

    ``category`` — код из справочника EmailCategory (P5; ТЗ 5.2/8.3:
    конфигурируемые данные, правка администратором без релиза). Коды не
    фиксируются choices — набор живёт в БД; валидация кода — сервис
    ``set_email_category`` и ``clean()`` ниже (неизвестный код — fail).

    ``category_confirmed_by/at`` — кто и когда подтвердил (или
    исправил) категорию вручную; метрика «доля писем без ручной правки»
    (P5) считается по этим полям.

    ``llm_run`` — запись существующего журнала вызовов LLM Ф0–Ф2
    (ai_checks.LLMCallLog, правило 9 Спеки). Запись появляется на этапе
    P-5 (purpose ``mail_classify``); метаданные, без raw-текста.

    P-5: ``suggested_category/confidence/at`` — подсказка LLM, отдельная
    от ``category`` (модель ничего не применяет сама); ``is_control_set``
    и ``control_gold_category`` — контрольный набор писем с золотой
    разметкой (accuracy), в бизнес-метрики не входит.

    ``search_vector`` — tsvector-колонка по body_text (GIN-индекс ниже);
    заполнение — конвейер RAG-индексации P6, в P-1 колонка пустая.

    P-6a (рабочий почтовый поток): ``mailbox`` — источник/владелец письма
    (ящик сотрудника, который завёл письмо вручную); ``to_addresses`` —
    адресаты из заголовка To (адресат — кандидат в ответственные задания);
    ``suggested_object`` — подсказка объекта эвристикой (код/название
    объекта из БД в теме/теле); ``binding_confirmed_by/at`` — подтверждение
    привязки владельцем ящика. Привязка хранится в существующем поле
    ``project`` (объект = карточка storage.Project, отдельной сущности
    «объект» в системе нет). Письма, заведённые через ящик, до
    подтверждения видны только владельцу ящика (services.visible_emails).
    Старые письма сборщика (``mailbox`` пуст) сохраняют прежние правила
    видимости реестра.
    """

    class Status(models.TextChoices):
        NEW = 'new', 'Новое'
        CLASSIFIED = 'classified', 'Отсортировано'
        IN_TASK = 'in_task', 'В задании'
        REGISTERED = 'registered', 'Зарегистрировано как документ'
        ARCHIVED = 'archived', 'В архиве'
        SPAM = 'spam', 'Спам'

    class Urgency(models.TextChoices):
        LOW = 'low', 'Низкая'
        NORMAL = 'normal', 'Обычная'
        HIGH = 'high', 'Высокая'

    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name='incoming_emails',
        verbose_name='Компания',
    )
    # PROTECT: удаление ящика не должно молча уносить реестр писем.
    # P-6a: у письма, заведённого вручную через ящик сотрудника (Mailbox),
    # серверного EmailAccount нет — поле допускает NULL. Сборщик P-2
    # по-прежнему всегда проставляет EmailAccount.
    email_account = models.ForeignKey(
        EmailAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='incoming_emails',
        verbose_name='Ящик',
    )
    # P-6a: источник письма — рабочий ящик сотрудника, который его завёл.
    # SET_NULL: удаление ящика не уносит реестр писем (история остаётся).
    mailbox = models.ForeignKey(
        'Mailbox',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='incoming_emails',
        verbose_name='Ящик сотрудника (источник)',
    )
    message_id = models.CharField(
        max_length=255,
        db_index=True,
        verbose_name='Message-ID',
    )
    subject = models.CharField(max_length=500, blank=True, default='', verbose_name='Тема')
    sender_name = models.CharField(max_length=255, blank=True, default='', verbose_name='Отправитель (имя)')
    sender_email = models.CharField(max_length=254, blank=True, default='', verbose_name='Отправитель (адрес)')
    # P-6a: адресаты из заголовка To (список адресов, нижний регистр).
    # Адресат — кандидат в ответственные задания по умолчанию, если он
    # зарегистрирован в системе (services.default_assignee_for_email).
    to_addresses = models.JSONField(
        default=list,
        blank=True,
        verbose_name='Адресаты (To)',
    )
    received_at = models.DateTimeField(verbose_name='Получено')
    registered_no = models.CharField(
        max_length=20,
        blank=True,
        default='',
        db_index=True,
        verbose_name='Рег. № «П-YY-N»',
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.NEW,
        db_index=True,
        verbose_name='Статус',
    )
    category = models.CharField(
        max_length=32,
        null=True,
        blank=True,
        db_index=True,
        # Код из справочника EmailCategory (P5). Choices не фиксируются:
        # набор — конфигурируемые данные БД (ТЗ 5.2/8.3); валидация —
        # set_email_category() и clean().
        verbose_name='Категория (P5)',
    )
    category_confidence = models.FloatField(null=True, blank=True, verbose_name='Уверенность категории')
    # Часть Б.3 (аудит п. 25): факт подтверждения/ручной правки категории
    # человеком с правом can_change_category. Заполняются сервисом
    # set_email_category; сбрасываются при смене категории и при
    # применении предложения модели (apply_mail_classification).
    category_confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='mail_category_confirmations',
        verbose_name='Категорию подтвердил',
    )
    category_confirmed_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Когда подтверждена категория',
    )
    llm_run = models.ForeignKey(
        'ai_checks.LLMCallLog',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='incoming_emails',
        verbose_name='Запись журнала LLM (Ф0–Ф2)',
    )
    # ── P-5: подсказка LLM-сортировки (Спека P5, правило 9) ──
    # Модель НЕ применяет категорию сама: предложение хранится отдельно
    # от ``category`` и является черновиком-подсказкой. Человек
    # подтверждает/правит через ``set_email_category`` → заполняются
    # category_confirmed_by/at. Так «Подтвердить» (очередь P-5) — это
    # письма с подсказкой без подтверждения, а SPAM (В12) применяет
    # только человек. Код подсказки — из активного справочника
    # EmailCategory на момент вызова; неизвестный код не сохраняется.
    suggested_category = models.CharField(
        max_length=32,
        null=True,
        blank=True,
        db_index=True,
        verbose_name='Подсказка LLM: категория',
    )
    suggested_confidence = models.FloatField(
        null=True,
        blank=True,
        verbose_name='Подсказка LLM: уверенность',
    )
    suggested_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Подсказка LLM: когда получена',
    )
    # ── P-6a: подсказка объекта и подтверждение привязки ──
    # Объект в системе — существующая карточка storage.Project (код,
    # название, компания); отдельная сущность «объект» не вводится.
    suggested_object = models.ForeignKey(
        'storage.Project',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='mail_suggested_emails',
        verbose_name='Подсказка объекта (эвристика)',
    )
    binding_confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='mail_binding_confirmations',
        verbose_name='Привязку подтвердил',
    )
    binding_confirmed_at = models.DateTimeField(
        null=True,
        blank=True,
        db_index=True,
        verbose_name='Когда подтверждена привязка к объекту',
    )
    # Очередь LLM-сортировки (P-5, Спека P5 «schedule_email_classify»):
    # конвейер сбора только ставит отметку (один UPDATE, без вызова
    # LLM); Celery Beat разбирает очередь отдельной задачей. Так сбор
    # не ждёт модель, а при недоступной модели очередь копится
    # (критерий P5), письма остаются в new.
    classification_queued_at = models.DateTimeField(
        null=True,
        blank=True,
        db_index=True,
        verbose_name='Поставлено в очередь LLM-сортировки',
    )
    # ── P-5: контрольный набор 200 писем (критерий P5) ──
    # Синтетические письма с золотой разметкой создаются через сервисы
    # реестра (management-команда generate_mail_control_set). В метрики
    # дашборда почты и в очередь «Подтвердить» не входят: они не реальная
    # корреспонденция (иначе 200 писем искажали бы объём и долю ручной
    # правки). gold-категория — эталон для accuracy, а не решение LLM.
    is_control_set = models.BooleanField(
        default=False,
        db_index=True,
        verbose_name='Письмо контрольного набора',
    )
    control_gold_category = models.CharField(
        max_length=32,
        blank=True,
        default='',
        verbose_name='Контрольный набор: золотая категория',
    )
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='assigned_emails',
        verbose_name='Исполнитель',
    )
    project = models.ForeignKey(
        'storage.Project',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='incoming_emails',
        verbose_name='Проект',
    )
    raw_file = models.FileField(
        upload_to='mail/raw/%Y/%m/',
        null=True,
        blank=True,
        verbose_name='Исходное письмо (RFC822)',
    )
    body_text = models.TextField(blank=True, default='', verbose_name='Текст письма')
    body_html = models.TextField(blank=True, default='', verbose_name='HTML письма')
    search_vector = SearchVectorField(null=True, editable=False, verbose_name='Поисковый вектор')
    urgency = models.CharField(
        max_length=10,
        choices=Urgency.choices,
        default=Urgency.NORMAL,
        verbose_name='Срочность',
    )
    due_date = models.DateField(null=True, blank=True, verbose_name='Срок отработки')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создано')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Обновлено')

    class Meta:
        verbose_name = 'Входящее письмо'
        verbose_name_plural = 'Реестр входящих писем'
        ordering = ['-received_at', '-pk']
        constraints = [
            # Идемпотентность сборщика (Спека P1): повторная попытка
            # сбора того же письма ящика не создаёт дубликат.
            models.UniqueConstraint(
                fields=['email_account', 'message_id'],
                name='mail_incoming_uniq_account_message_id',
            ),
            # P-7а-fix (аудит В-2): дедуп ручного завоза на уровне БД.
            # Только письма с ящиком: legacy-письма сборщика (mailbox
            # NULL) и осиротевшие ручные записи не ограничиваем, чтобы
            # не ломать историю P-1/P-2. PostgreSQL — частичный
            # уникальный индекс WHERE mailbox IS NOT NULL.
            models.UniqueConstraint(
                fields=['company', 'message_id'],
                condition=models.Q(mailbox__isnull=False),
                name='mail_incoming_uniq_company_manual_mid',
            ),
        ]
        indexes = [
            # Спека P1: фильтры реестра (компания, статус, срок получения).
            models.Index(
                fields=['company', 'status', 'received_at'],
                name='mail_incoming_comp_status_idx',
            ),
            # Спека P1: GIN по tsvector body_text (заполнение — P6).
            GinIndex(
                fields=['search_vector'],
                name='mail_incoming_body_gin_idx',
            ),
            # В11 (ТЗ 3.10, аудит п. 1): суточный счётчик принятых писем
            # компании — агрегат по created_at (серверное время приёма).
            models.Index(
                fields=['company', 'created_at'],
                name='mail_incoming_comp_created_idx',
            ),
            # P-6a: дедуп ручного завоза — поиск письма по Message-ID в
            # компании (без уникального ограничения: старые письма одного
            # Message-ID из разных ящиков могли попасть в реестр, ломать
            # их уникальностью нельзя).
            models.Index(
                fields=['company', 'message_id'],
                name='mail_incoming_comp_mid_idx',
            ),
        ]

    def clean(self):
        """Категория — только код из активного справочника EmailCategory.

        Неизвестный/отключённый код — ValidationError (fail). Справочник
        читается из БД (конфигурируемые данные P5), без константы в коде.
        """
        super().clean()
        if not self.category:
            return
        from mail.domain.services import category_is_active

        if not category_is_active(self.category):
            raise ValidationError({
                'category': (
                    f'Неизвестная категория: {self.category}. '
                    'Коды задаются справочником «Категории писем» (P5).'
                ),
            })

    def __str__(self):
        no = self.registered_no or self.message_id
        return f'{no} — {self.subject or "(без темы)"}'

    @property
    def needs_category_confirmation(self) -> bool:
        """Письмо в очереди «Подтвердить» (P-5).

        Подсказка LLM есть, человек категорию не подтверждал; архив и
        спам — работа закрыта/скрыта, контрольный набор — синтетика.
        То же правило задаёт SQL-фильтр
        ``mail.domain.classify.pending_confirmation_filter`` (бейдж и
        фильтр реестра), см. тест согласованности.
        """
        return bool(
            self.suggested_category
            and self.category_confirmed_at is None
            and not self.is_control_set
            and self.status not in (
                self.Status.ARCHIVED,
                self.Status.SPAM,
            )
        )


class EmailAttachment(models.Model):
    """Вложение входящего письма (Спека P1).

    Файл кладётся через хранилище файлов (порт FileStorage ядра:
    FileField поверх default_storage — тот же адаптер, что и у
    DocumentVersion); ``sha256`` — контроль целостности как в ядре.
    """

    class OcrStatus(models.TextChoices):
        PENDING = 'pending', 'Ожидает OCR'
        DONE = 'done', 'OCR выполнен'
        FAILED = 'failed', 'Ошибка OCR'
        SKIPPED = 'skipped', 'OCR не требуется'

    incoming_email = models.ForeignKey(
        IncomingEmail,
        on_delete=models.CASCADE,
        related_name='attachments',
        verbose_name='Письмо',
    )
    filename = models.CharField(max_length=500, verbose_name='Имя файла')
    size = models.PositiveBigIntegerField(default=0, verbose_name='Размер, байт')
    sha256 = models.CharField(max_length=64, db_index=True, verbose_name='SHA-256')
    file = models.FileField(upload_to='mail/attachments/%Y/%m/', verbose_name='Файл')
    ocr_status = models.CharField(
        max_length=10,
        choices=OcrStatus.choices,
        default=OcrStatus.PENDING,
        # OCR-конвейер вложений — этап P6 (индексация содержимого).
        verbose_name='Статус OCR',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создано')

    class Meta:
        verbose_name = 'Вложение письма'
        verbose_name_plural = 'Вложения писем'
        ordering = ['pk']

    def __str__(self):
        return f'{self.filename} ({self.size} байт)'


class OutgoingEmail(models.Model):
    """Исходящее письмо «ИСХ-YY-N» (Спека P1).

    ``related_object`` — полиморфная ссылка (task/transmittal/invoice):
    contenttypes GenericForeignKey; transmittal/invoice появятся в
    волне T, поэтому FK nullable без ограничений по типу.

    Рег. номер присваивается при отправке (Спека P3: «отправка через
    MailTransport.send, регистрация „ИСХ-YY-N“»), поэтому черновик
    живёт без номера.
    """

    class Status(models.TextChoices):
        DRAFT = 'draft', 'Черновик'
        QUEUED = 'queued', 'В очереди'
        SENT = 'sent', 'Отправлено'
        FAILED = 'failed', 'Ошибка отправки'

    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name='outgoing_emails',
        verbose_name='Компания',
    )
    subject = models.CharField(max_length=500, verbose_name='Тема')
    to_addresses = models.JSONField(default=list, verbose_name='Кому')
    cc_addresses = models.JSONField(default=list, blank=True, verbose_name='Копия')
    registered_no = models.CharField(
        max_length=20,
        blank=True,
        default='',
        db_index=True,
        verbose_name='Рег. № «ИСХ-YY-N»',
    )
    body_text = models.TextField(blank=True, default='', verbose_name='Текст письма')
    sent_at = models.DateTimeField(null=True, blank=True, verbose_name='Отправлено')
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.DRAFT,
        db_index=True,
        verbose_name='Статус',
    )
    content_type = models.ForeignKey(
        ContentType,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name='Тип связанного объекта',
    )
    object_id = models.PositiveIntegerField(null=True, blank=True, verbose_name='ID связанного объекта')
    related_object = GenericForeignKey('content_type', 'object_id')
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='outgoing_emails',
        verbose_name='Автор',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создано')

    class Meta:
        verbose_name = 'Исходящее письмо'
        verbose_name_plural = 'Исходящие письма'
        ordering = ['-created_at']
        indexes = [
            models.Index(
                fields=['content_type', 'object_id'],
                name='mail_outgoing_related_idx',
            ),
        ]

    def __str__(self):
        return f'{self.registered_no or "(черновик)"} — {self.subject}'


class EmailTaskLink(models.Model):
    """Связь «письмо ↔ задание» (Спека P1).

    Many-to-many: одно письмо → несколько заданий (Спека P3). Запись —
    «полиморфная причина версии» по паттерну ChangeSet ядра: созданное
    из письма задание прослеживается к источнику через эту ссылку.
    """

    incoming_email = models.ForeignKey(
        IncomingEmail,
        on_delete=models.CASCADE,
        related_name='task_links',
        verbose_name='Письмо',
    )
    task = models.ForeignKey(
        'storage.DesignTask',
        on_delete=models.CASCADE,
        related_name='email_links',
        verbose_name='Задание',
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='email_task_links',
        verbose_name='Кто связал',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создано')

    class Meta:
        verbose_name = 'Связь письма с заданием'
        verbose_name_plural = 'Связи писем с заданиями'
        constraints = [
            models.UniqueConstraint(
                fields=['incoming_email', 'task'],
                name='mail_task_link_uniq_email_task',
            ),
        ]

    def __str__(self):
        return f'{self.incoming_email.registered_no} ↔ {self.task.title}'


class MailTask(models.Model):
    """Задание из подтверждённого письма — рабочий поток P-6a.

    Почему отдельная модель, а не ``storage.DesignTask``: задание ядра —
    это задание между разделами проекта (обязательные source_section/
    target_section, матрица статусов волны 2 и права разделов). Задание
    почтового потока — лёгкая рабочая единица по объекту: «что нужно
    сделать по письму», ответственный и срок. Оно создаётся владельцем
    ящика одним действием подтверждения письма с категорией
    TASK_REQUEST и живёт в досье объекта. Интеграция с DesignTask —
    отдельный шаг (в P-6a не заявлена).

    Статусы: новое / в работе / готово. Просрочка вычисляется
    (``is_overdue``): срок в прошлом и задание не готово. Ссылка на
    письмо-источник обязательна (PROTECT: удаление письма не должно
    молча уносить задание).
    """

    class Status(models.TextChoices):
        NEW = 'new', 'Новое'
        IN_PROGRESS = 'in_progress', 'В работе'
        DONE = 'done', 'Готово'

    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name='mail_tasks',
        verbose_name='Компания',
    )
    # Объект — существующая карточка проекта (код, название, компания).
    object = models.ForeignKey(
        'storage.Project',
        on_delete=models.PROTECT,
        related_name='mail_tasks',
        verbose_name='Объект',
    )
    email = models.ForeignKey(
        IncomingEmail,
        on_delete=models.PROTECT,
        related_name='mail_tasks',
        verbose_name='Письмо-источник',
    )
    title = models.CharField(max_length=255, verbose_name='Краткое название')
    description = models.TextField(blank=True, default='', verbose_name='Суть задания')
    assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='mail_tasks',
        verbose_name='Ответственный',
    )
    due_date = models.DateField(null=True, blank=True, verbose_name='Срок')
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.NEW,
        db_index=True,
        verbose_name='Статус',
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_mail_tasks',
        verbose_name='Кто создал',
    )
    completed_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Когда закрыто',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создано')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Обновлено')

    class Meta:
        verbose_name = 'Задание из письма'
        verbose_name_plural = 'Задания из писем'
        ordering = ['-created_at', '-pk']
        indexes = [
            models.Index(
                fields=['object', 'status', 'due_date'],
                name='mail_task_obj_status_due_idx',
            ),
            models.Index(
                fields=['assignee', 'status'],
                name='mail_task_assignee_status_idx',
            ),
        ]

    def __str__(self):
        return f'{self.title} ({self.get_status_display()})'

    @property
    def is_overdue(self) -> bool:
        """Срок в прошлом и задание не готово (просрочка вычисляется)."""
        if self.status == self.Status.DONE or self.due_date is None:
            return False
        return self.due_date < timezone.localdate()


class EmailDocumentLink(models.Model):
    """Связь «письмо ↔ документ ядра» (Спека P1).

    PROTECT: документ с прослеживаемостью до письма нельзя удалить
    «молча» — аналогично PROTECT у разделов DesignTask ядра.
    """

    incoming_email = models.ForeignKey(
        IncomingEmail,
        on_delete=models.CASCADE,
        related_name='document_links',
        verbose_name='Письмо',
    )
    document = models.ForeignKey(
        'storage.Document',
        on_delete=models.PROTECT,
        related_name='email_links',
        verbose_name='Документ',
    )
    note = models.TextField(blank=True, default='', verbose_name='Примечание')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создано')

    class Meta:
        verbose_name = 'Связь письма с документом'
        verbose_name_plural = 'Связи писем с документами'
        constraints = [
            models.UniqueConstraint(
                fields=['incoming_email', 'document'],
                name='mail_document_link_uniq_email_doc',
            ),
        ]

    def __str__(self):
        return f'{self.incoming_email.registered_no} ↔ {self.document.name}'


class EmailNumberRegistry(models.Model):
    """Счётчик регистрационных номеров НА КОМПАНИЮ (Спека 0.3).

    Паттерн ядра — ChangePermissionRegistry / ChangePermissionOriginalRegistry:
    строка реестра блокируется ``select_for_update`` при нумерации,
    номера выдаются атомарно и без дыр. Отдельные счётчики входящих
    «П-YY-N» и исходящих «ИСХ-YY-N».
    """

    company = models.OneToOneField(
        Company,
        on_delete=models.CASCADE,
        related_name='email_number_registry',
        verbose_name='Компания',
    )
    last_incoming = models.PositiveIntegerField(default=0, verbose_name='Последний № входящего')
    last_outgoing = models.PositiveIntegerField(default=0, verbose_name='Последний № исходящего')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Обновлено')

    class Meta:
        verbose_name = 'Счётчик номеров писем'
        verbose_name_plural = 'Счётчики номеров писем'

    def __str__(self):
        return f'{self.company}: П-{self.last_incoming} / ИСХ-{self.last_outgoing}'


# ---------------------------------------------------------------------------
# Справочник категорий сортировки (P5, ТЗ 5.2/8.3)
#
# Требование ТЗ: категории — конфигурируемые данные, правка администратором
# или методологом без релиза. Поэтому набор живёт в таблице EmailCategory,
# а не в константе кода. EMAIL_CATEGORY_SEED ниже — стартовый набор для
# data-миграции mail/0005 и тестов (fallback-источник), в боевом пути
# справочник читается из БД (mail.domain.services.active_categories).
# ---------------------------------------------------------------------------

EMAIL_CATEGORY_SEED = (
    {
        'code': 'TASK_REQUEST',
        'title': 'Запрос/поручение — требует задания',
        'description': 'Письмо содержит запрос, поручение или просьбу выполнить работу.',
        'notify_route': 'task',
        'sort_order': 10,
    },
    {
        'code': 'IRD_REQUEST',
        'title': 'Запрос ИРД / исходных данных',
        'description': 'Запрос исходно-разрешительной документации или исходных данных.',
        'notify_route': 'task',
        'sort_order': 20,
    },
    {
        'code': 'REVIEW_REMARK',
        'title': 'Замечание к переданной документации',
        'description': 'Замечание заказчика/экспертизы к переданной документации.',
        'notify_route': 'notify',
        'sort_order': 30,
    },
    {
        'code': 'DOC_DELIVERY',
        'title': 'Передача документов от контрагента',
        'description': 'Контрагент передаёт документы — регистрация входящего документа.',
        'notify_route': 'document',
        'sort_order': 40,
    },
    {
        'code': 'CONTRACT',
        'title': 'Договоры и ОРД',
        'description': 'Договоры, соглашения и организационно-распорядительная документация.',
        'notify_route': 'none',
        'sort_order': 50,
    },
    {
        'code': 'INFO',
        'title': 'Информационное, без действия',
        'description': 'Информационное письмо, действий не требует.',
        'notify_route': 'none',
        'sort_order': 60,
    },
    {
        'code': 'SPAM',
        'title': 'Спам',
        'description': 'Нежелательная корреспонденция; скрытие — только человеком (оператором почты).',
        'notify_route': 'none',
        'sort_order': 70,
    },
)


class EmailCategory(models.Model):
    """Категория сортировки писем — конфигурируемый справочник (P5).

    ТЗ 5.2/8.3: категории сортировки писем хранятся как конфигурируемые
    данные; обновление вносит администратор/методолог, без релиза
    (аудит п. 5). ``code`` — технический ключ, на него ссылается
    ``IncomingEmail.category``; после создания не редактируется
    (админка), чтобы не оставить письма с «висячим» кодом.

    ``notify_route`` — маршрут категории на будущее (P5/волна W):
    до появления сервиса уведомлений W3 маршрутизация не выполняется,
    но маршруты уже фиксируются в справочнике (решение Р5).
    """

    class NotifyRoute(models.TextChoices):
        NONE = 'none', 'Без маршрута'
        TASK = 'task', 'Черновик задания'
        DOCUMENT = 'document', 'Регистрация документа'
        NOTIFY = 'notify', 'Уведомление ГИПу'

    code = models.SlugField(
        max_length=32,
        unique=True,
        verbose_name='Код',
    )
    title = models.CharField(max_length=150, verbose_name='Название')
    description = models.TextField(
        blank=True,
        default='',
        verbose_name='Описание (подсказка UI/промпта)',
    )
    notify_route = models.CharField(
        max_length=10,
        choices=NotifyRoute.choices,
        default=NotifyRoute.NONE,
        verbose_name='Маршрут по умолчанию',
    )
    sort_order = models.PositiveIntegerField(
        default=100,
        verbose_name='Порядок сортировки',
    )
    is_active = models.BooleanField(
        default=True,
        verbose_name='Активна',
    )
    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name='Обновлено',
    )

    class Meta:
        verbose_name = 'Категория письма'
        verbose_name_plural = 'Категории писем'
        ordering = ['sort_order', 'code']

    def __str__(self):
        return f'{self.code} — {self.title}'
