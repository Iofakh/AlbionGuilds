"""Статус gameinfo (п. 1.2, дизайн утверждён 01.01.2027).

Без аргументов — вердикт по маркерам `gi:health:{region}` в кэше (их
обновляет каждый запрос адаптера): итоги, последний успех, последняя ошибка,
счётчик подряд ошибок. Вердикты: OK (подряд ошибок 0), DEGRADED (1–2),
DOWN (>=3), НЕТ ДАННЫХ (маркера не было).

`--ping` — один живой запрос на регион (боевой клиент в обход заглушки:
проверка связи не должна подменяться фикстурами). Код возврата: 1, если
хотя бы один регион DOWN — удобно для cron-мониторинга.
"""

import sys

from django.core.cache import cache
from django.core.management.base import BaseCommand

from albionapi.client import GameinfoClient
from guilds.models import Region

REGIONS = [Region.EU, Region.AMERICAS, Region.ASIA]
DOWN_THRESHOLD = 3  # подряд ошибок для вердикта DOWN


class Command(BaseCommand):
    help = ('Статус gameinfo по маркерам gi:health:{region}; '
            '--ping — один живой запрос на регион.')

    def add_arguments(self, parser):
        parser.add_argument(
            '--ping', action='store_true',
            help='Один живой запрос на регион (боевой клиент, в обход заглушки).',
        )

    def handle(self, *args, **options):
        if options['ping']:
            self._ping()
        self._report()

    def _ping(self):
        """Живая проверка: один search-запрос на регион (дешёвый эндпоинт)."""
        client = GameinfoClient(lane='sync')
        for region in REGIONS:
            try:
                client.search('ping', region)
            except Exception as exc:  # любая ошибка — ping не должен ронять отчёт
                self.stdout.write(f'{region}: ping — ошибка: {exc}')
            else:
                self.stdout.write(f'{region}: ping — ok')

    def _report(self):
        any_down = False
        for region in REGIONS:
            health = cache.get(f'gi:health:{region}')
            if not health:
                self.stdout.write(f'{region}: НЕТ ДАННЫХ (маркер пуст)')
                continue
            consecutive = health.get('consecutive_errors', 0)
            if consecutive >= DOWN_THRESHOLD:
                verdict = 'DOWN'
                any_down = True
            elif consecutive > 0:
                verdict = 'DEGRADED'
            else:
                verdict = 'OK'
            self.stdout.write(
                f'{region}: {verdict} — всего {health.get("total", 0)}, '
                f'успехов {health.get("ok", 0)}, ошибок {health.get("errors", 0)}, '
                f'подряд {consecutive}; '
                f'послед. успех {health.get("last_success") or "—"}, '
                f'послед. ошибка {health.get("last_error") or "—"} '
                f'({health.get("last_error_at") or "—"})'
            )
        if any_down:
            sys.exit(1)