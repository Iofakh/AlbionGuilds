from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import User


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    list_display = ('email', 'internal_id', 'email_verified', 'is_staff', 'is_active', 'date_joined')
    list_filter = ('email_verified', 'is_staff', 'is_active')
    search_fields = ('email', 'internal_id')
    ordering = ('email',)

    fieldsets = (
        (None, {'fields': ('email', 'password')}),
        ('Идентификатор', {'fields': ('internal_id',)}),
        ('Статус подтверждения', {'fields': ('email_verified',)}),
        ('Код подтверждения', {'fields': ('verification_code', 'verification_code_created_at')}),
        ('Код сброса пароля', {'fields': ('password_reset_code', 'password_reset_code_created_at')}),
        ('Права доступа', {'fields': ('is_active', 'is_staff', 'is_superuser', 'groups', 'user_permissions')}),
        ('Важные даты', {'fields': ('last_login', 'date_joined')}),
    )

    add_fieldsets = (
        (None, {
            'classes': ('wide',),
            'fields': ('email', 'password1', 'password2'),
        }),
    )

    readonly_fields = (
        'internal_id', 'verification_code', 'verification_code_created_at',
        'password_reset_code', 'password_reset_code_created_at',
        'date_joined', 'last_login',
    )
