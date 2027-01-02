"""
URL configuration for sod_core project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.conf import settings
from django.urls import include, path, re_path

from sod_core.media_serve import protected_media

urlpatterns = [
    path('admin/', admin.site.urls),
    path('login/', auth_views.LoginView.as_view(template_name='registration/login.html'), name='login'),
    path('logout/', auth_views.LogoutView.as_view(), name='logout'),
    path('', include('issues.urls')),
    path('', include('storage.adapters.urls')),
    # Веха Ф0 (ТЗ 4.0, R1): контур циклов — вкладка проекта «Циклы»
    # (?tab=cycles живёт в ProjectDetailView), форма цикла и карточка.
    path('', include('waves.adapters.urls')),
    path('', include('external_api.ui_urls')),
    path('api/v1/', include('external_api.urls')),
    # Волна P, P-1 (Спека 3.0): реестр «Почта», карточка письма,
    # панель действий (действия P-3 — заглушки 501).
    path('mail/', include('mail.adapters.urls')),
    # Этап 19 (Ф1): UI ИИ-контура. Вьюхи сами отдают 404 при
    # AI_CHECKS_ENABLED=False (ARCHITECTURE.md 8.1).
    path('ai/', include('ai_checks.urls')),
    # Волна 2 (S-17/S-19/S-20): HTMX-панель находок института и человеческие
    # решения. Все вьюхи закрыты гейтом AI_CHECKS_ENABLED (404 при False) и
    # RBAC/Company (institute.domain.access).
    path('institute/', include('institute.urls')),
    path('help/', include('help.urls')),
    # Волна 1 (openspec changes/visual-agent-builder, design.md решение 1):
    # конструктор ИИ-агентов. Каркас — пустой urlpatterns; страницы и API
    # добавляются в волнах 6–7. Существующие маршруты не меняются.
    path('agent-builder/', include('agent_builder.urls')),
    # Конвейер ИИ-задач (openspec changes/agent-task-conveyor, шаг 2.2):
    # вкладка «Конвейер» и страницы пакетов на маршрутах /projects/<id>/conveyor/…
    path('', include('agent_builder.urls_conveyor')),
    # Интеграция с Вор-билдером (openspec changes/vor-builder-integration):
    # панель «Сгенерировать ВОР», health-индикатор в карточке проекта.
    path('vor-builder/', include('vor_builder.urls')),
    # Аудит B-1: media отдаётся только после проверки прав
    # (sod_core/media_serve.py). Прежний `static(settings.MEDIA_URL, ...)`
    # раздавал все файлы хранилища анонимам по предсказуемому пути.
    re_path(
        r'^%s(?P<file_path>.+)$' % settings.MEDIA_URL.lstrip('/'),
        protected_media,
    ),
]

handler404 = 'django.views.defaults.page_not_found'
handler500 = 'django.views.defaults.server_error'
