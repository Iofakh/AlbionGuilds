from django.contrib import admin

from .models import SyncTask


@admin.register(SyncTask)
class SyncTaskAdmin(admin.ModelAdmin):
    """Очередь синка: мониторинг и сброс запаркованных задач (attempts >= 10)."""

    list_display = (
        'entity_type', 'gi_id', 'region', 'status',
        'attempts', 'created_at', 'updated_at',
    )
    list_filter = ('entity_type', 'status', 'region')
    search_fields = ('gi_id',)
    readonly_fields = ('created_at', 'updated_at')
