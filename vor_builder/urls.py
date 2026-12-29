"""URL-маршруты приложения vor_builder (СОД ↔ Вор-билдер)."""

from django.urls import path

from vor_builder import views

app_name = 'vor_builder'

urlpatterns = [
    path(
        'projects/<int:project_id>/vor-builder/panel/',
        views.VorBuilderPanelView.as_view(),
        name='panel',
    ),
    path(
        'projects/<int:project_id>/vor-builder/generate/',
        views.VorBuilderGenerateView.as_view(),
        name='generate',
    ),
    path(
        'projects/<int:project_id>/vor-builder/health/',
        views.VorBuilderHealthView.as_view(),
        name='health',
    ),
    # SSO для UI Вор-билдера (nginx auth_request + cookie .stream-cad.ru).
    path('auth/', views.sso_auth, name='sso_auth'),
    path('sso/', views.sso_login, name='sso_login'),
]
