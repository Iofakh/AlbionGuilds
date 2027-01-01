"""Обработка очереди синка gameinfo (запускать из cron).

Рекомендуемый cron (прецедент ai-tg): каждые 5 минут с пределом времени
работы — `*/5 * * * * ... manage.py sync_worker --max-runtime 240`.
"""

from django.core.management.base import BaseCommand

from guilds.sync import run_worker


class Command(BaseCommand):
    help = 'Обрабатывает очередь задач синхронизации gameinfo (SyncTask).'

    def add_arguments(self, parser):
        parser.add_argument(
            '--max-runtime', type=int, default=240,
            help='Максимальное время работы воркера в секундах (default: 240).',
        )

    def handle(self, *args, **options):
        processed = run_worker(max_runtime=options['max_runtime'])
        self.stdout.write(f'Обработано задач: {processed}')
