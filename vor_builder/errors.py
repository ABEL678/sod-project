"""Исключения сервиса-клиента Вор-билдера."""


class VorBuilderError(Exception):
    """Базовая ошибка интеграции с Вор-билдером."""


class VorBuilderConfigError(VorBuilderError):
    """Не задана конфигурация VOR_BUILDER_* (fail-closed)."""


class VorBuilderTimeoutError(VorBuilderError):
    """Таймаут или сетевая ошибка при вызове Вор-билдера."""
