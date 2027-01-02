"""Контекст-процессор региона (п. 1.6, решение 02.01.2027).

Регион-контекст сайта: селектор в хедере, активный регион в сессии.
Значения для шаблона base.html: все регионы (choices) и активный.
"""

from .models import Region
from .views import active_region


def region_context(request):
    return {
        'available_regions': Region.choices,
        'active_region': active_region(request),
    }