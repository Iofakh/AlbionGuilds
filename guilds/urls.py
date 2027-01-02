"""URL-ы гильдий, альянсов и региона-контекста (п. 1.6).

Порядок важен: явные пути (`region/`, `alliances/…`) — до `<int:pk>/`.
"""

from django.urls import path

from . import views

app_name = 'guilds'

urlpatterns = [
    path('region/', views.set_region_view, name='set_region'),
    path('alliances/<int:pk>/', views.alliance_detail_view, name='alliance_detail'),
    path('<int:pk>/roles/', views.guild_roles_view, name='guild_roles'),
    path('<int:pk>/', views.guild_detail_view, name='guild_detail'),
]