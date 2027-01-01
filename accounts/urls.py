from django.urls import path

from . import views

app_name = 'accounts'

urlpatterns = [
    path('register/', views.register_view, name='register'),
    path('register/done/', views.register_done_view, name='register_done'),
    path('login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),
    path('password/change/', views.password_change_view, name='password_change'),
    path('password/reset/', views.password_reset_request_view, name='password_reset_request'),
    path('password/reset/confirm/', views.password_reset_confirm_view, name='password_reset_confirm'),
    path('verify/', views.verify_email_view, name='verify_email'),
    path('resend-verification/', views.resend_verification_view, name='resend_verification'),
    path('characters/add/', views.add_character_view, name='add_character'),
    path('characters/add/pick/', views.add_character_pick_view, name='add_character_pick'),
    path('characters/<str:name>/', views.character_detail_view, name='character_detail'),
    path('characters/<str:name>/delete/', views.delete_character_view, name='delete_character'),
]