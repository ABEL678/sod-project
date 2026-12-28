from django.urls import path

from . import views

app_name = 'help'

urlpatterns = [
    path('', views.HelpHomeView.as_view(), name='home'),
    # Явный маршрут объявлен раньше динамического <slug:slug>/.
    path('map/', views.HelpMapView.as_view(), name='map'),
    path('<slug:slug>/', views.HelpArticleView.as_view(), name='article'),
]
