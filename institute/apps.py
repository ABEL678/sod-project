from django.apps import AppConfig


class InstituteConfig(AppConfig):
    name = 'institute'
    verbose_name = 'Проектный институт (institute)'

    def ready(self):
        # S-32 (FR-12): сигналы инвалидации кэша сверки. Импорт здесь — после
        # загрузки всех моделей; сбой хука логируется и не ломает сервисы.
        from institute.domain import cache_signals  # noqa: F401
