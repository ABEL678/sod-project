"""Формы ИИ-контура: настройки ИИ компании (T7 плана v2, §2.5).

Форма ``CompanyAISettingsForm`` — обычная ``forms.Form`` (не ``ModelForm``):
поля ключей в модели хранят только Fernet-токены, а форма принимает открытый
ввод и никогда не возвращает его в HTML (``PasswordInput(render_value=False)``,
пустое поле = «ключ не менять»). Сохранение и шифрование — не здесь, а в
доменном ``save_company_ai_settings`` (T4): форма лишь нормализует данные,
проверяет обязательность полей и безопасность базовых URL, а также считает
предупреждение о смене пространства эмбеддингов (R1).

Правила валидации (план v2 §2.5, §2.7, §2.10):

- проверяются только активные секции (``*_use_system=False``): поля
  выключенной секции резолвером игнорируются, поэтому её ``base_url``,
  модель и обязательность не дают ошибок формы — иначе устаревший
  адрес/модель не позволили бы вернуть секцию на системные настройки
  (F-1 аудита P2);
- при ``*_use_system=False`` ключ обязателен — введённый сейчас или уже
  сохранённый (флаг «Очистить ключ» старше введённого ключа, как и в сервисе
  сохранения);
- ``openai_compatible`` (LLM и эмбеддинги) требует ``base_url``, модель и
  API-ключ; у ``gigachat``/``cloudru`` модель и ``base_url`` необязательны
  (пусто = системный дефолт, см. резолвер T4);
- модель LLM у ``gigachat`` — только из ``settings.AI_AVAILABLE_MODELS``
  (UI-allowlist GigaChat); у ``openai_compatible`` модель свободная (имя
  задаёт провайдер компании);
- эмбеддинги ``gigachat`` без своего ключа используют ключ LLM компании
  (правило §2.6), поэтому ключ LLM засчитывается и здесь;
- непустой ``base_url`` проверяется ``net_guard.validate_base_url(...,
  resolve=True)``: только https, без userinfo/query/fragment и пути
  эндпоинта, allowlist ``AI_COMPANY_AI_ALLOWED_HOSTS``, **DNS-резолв и запрет
  непубличных адресов** — невалидный адрес не попадает в БД;
- ввод ключа без ``AI_SECRET_KEY`` ловит сервис сохранения
  (``AIProviderConfigError`` → ошибка формы во вьюхе), запись не меняется;
- при смене пространства эмбеддингов форма выставляет
  ``space_change_warning`` — вьюха показывает его сообщением после
  сохранения; в шаблоне есть и постоянная подсказка о переиндексации.

Модуль не делает сетевых запросов, кроме DNS-резолва в ``net_guard`` (его
тесты подменяют ``ai_checks.adapters.net_guard.resolve_host_addresses``).
"""

from __future__ import annotations

from django import forms
from django.conf import settings

from ai_checks.adapters.net_guard import UnsafeURL, validate_base_url
from ai_checks.domain.ai_settings import (
    AIProviderConfigError,
    embedding_space,
    resolve_embedding_config,
)
from ai_checks.domain.models import CompanyAISettings

__all__ = ['CompanyAISettingsForm']

_INPUT = {'class': 'form-control form-control-sm'}
_SELECT = {'class': 'form-select form-select-sm'}
_CHECK = {'class': 'form-check-input'}


class CompanyAISettingsForm(forms.Form):
    """Настройки ИИ компании: LLM и эмбеддинги компании (план v2 T7).

    ``company`` — компания администратора (для расчёта текущего пространства
    эмбеддингов), ``ai_settings`` — сохранённая строка ``CompanyAISettings``
    или ``None``. Ключи из строки в форму не попадают: только булевы флаги
    ``llm_key_set``/``embedding_key_set`` для маски «ключ задан/не задан».
    """

    llm_use_system = forms.BooleanField(
        label='Использовать системные настройки LLM',
        required=False,
        widget=forms.CheckboxInput(attrs=_CHECK),
    )
    llm_provider = forms.ChoiceField(
        label='Провайдер LLM',
        choices=CompanyAISettings.LLMProvider.choices,
        widget=forms.Select(attrs=_SELECT),
    )
    llm_model = forms.CharField(
        label='Модель LLM',
        max_length=100,
        required=False,
        widget=forms.TextInput(attrs={
            **_INPUT,
            'placeholder': 'Например, GigaChat-2-Max',
            'list': 'aiAvailableModels',
        }),
    )
    llm_api_key = forms.CharField(
        label='API-ключ LLM',
        required=False,
        widget=forms.PasswordInput(
            render_value=False,
            attrs={
                **_INPUT,
                'autocomplete': 'off',
                'placeholder': 'Оставьте пустым — сохранённый ключ не менять',
            },
        ),
    )
    llm_base_url = forms.CharField(
        label='Базовый URL LLM',
        max_length=255,
        required=False,
        widget=forms.TextInput(attrs={
            **_INPUT, 'placeholder': 'https://api.example.com/v1',
        }),
    )
    llm_clear_key = forms.BooleanField(
        label='Очистить сохранённый ключ LLM',
        required=False,
        widget=forms.CheckboxInput(attrs=_CHECK),
    )
    embedding_use_system = forms.BooleanField(
        label='Использовать системные настройки эмбеддингов',
        required=False,
        widget=forms.CheckboxInput(attrs=_CHECK),
    )
    embedding_provider = forms.ChoiceField(
        label='Провайдер эмбеддингов',
        choices=CompanyAISettings.EmbeddingProvider.choices,
        widget=forms.Select(attrs=_SELECT),
    )
    embedding_model = forms.CharField(
        label='Модель эмбеддингов',
        max_length=100,
        required=False,
        widget=forms.TextInput(attrs={
            **_INPUT, 'placeholder': 'Например, BAAI/bge-m3',
        }),
    )
    embedding_api_key = forms.CharField(
        label='API-ключ эмбеддингов',
        required=False,
        widget=forms.PasswordInput(
            render_value=False,
            attrs={
                **_INPUT,
                'autocomplete': 'off',
                'placeholder': 'Оставьте пустым — сохранённый ключ не менять',
            },
        ),
    )
    embedding_base_url = forms.CharField(
        label='Базовый URL эмбеддингов',
        max_length=255,
        required=False,
        widget=forms.TextInput(attrs={
            **_INPUT, 'placeholder': 'https://api.example.com/v1',
        }),
    )
    embedding_clear_key = forms.BooleanField(
        label='Очистить сохранённый ключ эмбеддингов',
        required=False,
        widget=forms.CheckboxInput(attrs=_CHECK),
    )

    def __init__(self, *args, company=None, ai_settings=None, **kwargs):
        self.company = company
        self.ai_settings = ai_settings
        if 'initial' not in kwargs:
            kwargs['initial'] = self.initial_from_settings(ai_settings)
        super().__init__(*args, **kwargs)
        # Маска ключей: только «задан/не задан», без значений и токенов.
        self.llm_key_set = bool(
            ai_settings is not None and ai_settings.llm_api_key_encrypted,
        )
        self.embedding_key_set = bool(
            ai_settings is not None and ai_settings.embedding_api_key_encrypted,
        )
        # Предупреждение о смене пространства эмбеддингов (R1); заполняется
        # в clean() и переживает редирект через messages во вьюхе.
        self.space_change_warning = ''

    @staticmethod
    def initial_from_settings(ai_settings):
        """Начальные значения формы из сохранённой строки (без ключей)."""
        if ai_settings is None:
            return {
                'llm_use_system': True,
                'llm_provider': CompanyAISettings.LLMProvider.GIGACHAT,
                'embedding_use_system': True,
                'embedding_provider': CompanyAISettings.EmbeddingProvider.CLOUDRU,
            }
        return {
            'llm_use_system': ai_settings.llm_use_system,
            'llm_provider': ai_settings.llm_provider,
            'llm_model': ai_settings.llm_model,
            'llm_base_url': ai_settings.llm_base_url,
            'embedding_use_system': ai_settings.embedding_use_system,
            'embedding_provider': ai_settings.embedding_provider,
            'embedding_model': ai_settings.embedding_model,
            'embedding_base_url': ai_settings.embedding_base_url,
        }

    # --- очистка и валидация ------------------------------------------------

    def clean(self):
        cleaned = super().clean()
        llm_use_system = bool(cleaned.get('llm_use_system'))
        embedding_use_system = bool(cleaned.get('embedding_use_system'))

        # F-1 аудита P2: поля выключенной секции резолвер игнорирует —
        # проверяем URL только у активных секций, иначе сохранённый адрес,
        # переставший проходить DNS/allowlist, не дал бы вернуть секцию на
        # системные настройки.
        self._validate_url(
            cleaned, 'llm_base_url', 'LLM', validate=not llm_use_system,
        )
        self._validate_url(
            cleaned, 'embedding_base_url', 'эмбеддингов',
            validate=not embedding_use_system,
        )

        llm_key_present = self._key_present(cleaned, 'llm')
        embedding_key_present = self._key_present(cleaned, 'embedding')

        llm_provider = cleaned.get('llm_provider') or ''
        llm_model = (cleaned.get('llm_model') or '').strip()
        if 'llm_model' in cleaned:
            cleaned['llm_model'] = llm_model
        # Модель GigaChat проверяется только у активной секции (F-1):
        # выключенная секция с убранной из allowlist моделью должна
        # сохраняться и возвращаться на системные настройки.
        if not llm_use_system and llm_provider == 'gigachat' and llm_model:
            allowed = {
                code for code, _label in getattr(
                    settings, 'AI_AVAILABLE_MODELS', [],
                )
            }
            if llm_model not in allowed:
                self.add_error(
                    'llm_model',
                    'Модель LLM не входит в разрешённый список '
                    'AI_AVAILABLE_MODELS — выберите модель из списка '
                    'GigaChat или укажите провайдера «OpenAI-совместимый».',
                )
        if not llm_use_system and llm_provider:
            if llm_provider == 'openai_compatible':
                self._require(
                    cleaned, 'llm_base_url',
                    'Для провайдера «OpenAI-совместимый» укажите базовый '
                    'URL LLM.',
                )
                self._require(
                    cleaned, 'llm_model',
                    'Для провайдера «OpenAI-совместимый» укажите модель LLM.',
                )
            if not llm_key_present:
                self.add_error(
                    'llm_api_key',
                    'Укажите API-ключ LLM: при собственных настройках '
                    'системный ключ не используется (или оставьте '
                    'сохранённый ключ, не отмечая «Очистить ключ»).',
                )

        embedding_provider = cleaned.get('embedding_provider') or ''
        embedding_model = (cleaned.get('embedding_model') or '').strip()
        if 'embedding_model' in cleaned:
            cleaned['embedding_model'] = embedding_model
        if not embedding_use_system and embedding_provider:
            if embedding_provider == 'openai_compatible':
                self._require(
                    cleaned, 'embedding_base_url',
                    'Для провайдера «OpenAI-совместимый» укажите базовый '
                    'URL эмбеддингов.',
                )
                self._require(
                    cleaned, 'embedding_model',
                    'Для провайдера «OpenAI-совместимый» укажите модель '
                    'эмбеддингов.',
                )
            # GigaChat-эмбеддинги компании без своего ключа используют ключ
            # LLM компании (план §2.6) — он тоже засчитывается.
            fallback_llm_key = (
                embedding_provider == 'gigachat' and llm_key_present
            )
            if not embedding_key_present and not fallback_llm_key:
                self.add_error(
                    'embedding_api_key',
                    'Укажите API-ключ эмбеддингов: при собственных '
                    'настройках системный ключ не используется (для '
                    'GigaChat подойдёт и ключ LLM компании).',
                )

        self._set_space_change_warning(cleaned)
        return cleaned

    def _validate_url(
        self, cleaned, field: str, label: str, *, validate: bool = True,
    ) -> None:
        """Проверить непустой base_url (синтаксис + allowlist + DNS/IP).

        Ошибка — у поля; в cleaned_data остаётся нормализованный URL без
        завершающего ``/``. Текст ``UnsafeURL`` безопасен (хост и причина).
        При ``validate=False`` (секция выключена, ``*_use_system=True``)
        значение только обрезается по краям: поля такой секции резолвер
        игнорирует, и устаревший URL не должен блокировать сохранение
        (F-1 аудита P2).
        """
        value = (cleaned.get(field) or '').strip()
        cleaned[field] = value
        if not validate or not value:
            return
        try:
            cleaned[field] = validate_base_url(value, resolve=True)
        except UnsafeURL as exc:
            self.add_error(field, f'Базовый URL {label}: {exc}')

    def _require(self, cleaned, field: str, message: str) -> None:
        """Добавить ошибку обязательности поля, если оно пусто."""
        if not (cleaned.get(field) or '').strip():
            self.add_error(field, message)

    def _key_present(self, cleaned, prefix: str) -> bool:
        """Ключ будет задан после сохранения (введён сейчас или уже есть)."""
        if cleaned.get(f'{prefix}_clear_key'):
            return False
        if (cleaned.get(f'{prefix}_api_key') or '').strip():
            return True
        row = self.ai_settings
        if row is None:
            return False
        return bool(getattr(row, f'{prefix}_api_key_encrypted'))

    @staticmethod
    def _resolved_space(company) -> str:
        """Текущее/системное пространство эмбеддингов ('' — не определить)."""
        try:
            return resolve_embedding_config(company).space
        except AIProviderConfigError:
            return ''

    @staticmethod
    def _effective_embedding_model(provider: str, model: str) -> str:
        """Модель для расчёта пространства: пусто → системный дефолт.

        Дефолты провайдеров — единственный источник в резолвере T4
        (``ai_settings``); у ``openai_compatible`` пустая модель недопустима.
        """
        if model:
            return model
        if provider == 'openai_compatible':
            return ''
        from ai_checks.domain.ai_settings import _system_embedding_model

        return _system_embedding_model(provider)

    def _set_space_change_warning(self, cleaned) -> None:
        """Предупреждение о смене пространства эмбеддингов (R1, §2.3.5)."""
        self.space_change_warning = ''
        provider = cleaned.get('embedding_provider') or ''
        if not provider:
            return
        current = self._resolved_space(self.company)
        if cleaned.get('embedding_use_system'):
            target = self._resolved_space(None)
        else:
            model = self._effective_embedding_model(
                provider, (cleaned.get('embedding_model') or '').strip(),
            )
            if not model:
                target = ''
            else:
                dim = int(getattr(settings, 'AI_EMBEDDING_DIM', 1024))
                target = embedding_space(provider, model, dim)
        if not current or not target or current == target:
            return
        self.space_change_warning = (
            f'Пространство эмбеддингов меняется ({current} → {target}): '
            'старые фрагменты в прежнем пространстве не будут найдены. '
            'После сохранения выполните полную переиндексацию: перезагрузите '
            'источники базы знаний и нажмите «Переиндексировать проект».'
        )

    # --- данные для сервиса сохранения --------------------------------------

    def save_data(self) -> dict:
        """Нормализованный словарь для ``save_company_ai_settings`` (T4).

        Ключи — те, что читает сервис; пустые ``*_api_key`` означают
        «ключ не менять», флаги ``*_clear_key`` — «очистить». Открытый ключ
        уходит только в сервис (шифрование до записи) и никуда не пишется.
        У выключенной секции (``*_use_system=True``) ``base_url`` в словарь не
        передаётся — поле не проверяется формой и не меняется в строке
        (сервис иначе отклонил бы устаревший адрес, F-1 аудита P2).
        """
        cleaned = self.cleaned_data
        data = {
            'llm_use_system': bool(cleaned.get('llm_use_system')),
            'llm_provider': cleaned.get('llm_provider', ''),
            'llm_model': (cleaned.get('llm_model') or '').strip(),
            'llm_api_key': (cleaned.get('llm_api_key') or '').strip(),
            'llm_clear_key': bool(cleaned.get('llm_clear_key')),
            'embedding_use_system': bool(cleaned.get('embedding_use_system')),
            'embedding_provider': cleaned.get('embedding_provider', ''),
            'embedding_model': (cleaned.get('embedding_model') or '').strip(),
            'embedding_api_key': (
                cleaned.get('embedding_api_key') or ''
            ).strip(),
            'embedding_clear_key': bool(cleaned.get('embedding_clear_key')),
        }
        if not data['llm_use_system']:
            data['llm_base_url'] = (
                cleaned.get('llm_base_url') or ''
            ).strip()
        if not data['embedding_use_system']:
            data['embedding_base_url'] = (
                cleaned.get('embedding_base_url') or ''
            ).strip()
        return data
