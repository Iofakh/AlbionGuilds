"""Синк одной гильдии: задача в очереди (+ немедленный синк с --wait)."""

from django.core.management.base import BaseCommand, CommandError

from albionapi.client import AlbionAPIError
from guilds.models import Region, SyncTask
from guilds.sync import enqueue_sync, sync_guild_entity


class Command(BaseCommand):
    help = 'Ставит гильдию в очередь синка gameinfo (или синхронизирует сразу с --wait).'

    def add_arguments(self, parser):
        parser.add_argument('gi_id', help='Id гильдии из gameinfo.')
        parser.add_argument(
            '--region', default=Region.EU, choices=[r.value for r in Region],
            help='Регион (сервер) гильдии (default: EU).',
        )
        parser.add_argument(
            '--wait', action='store_true',
            help='Не ждать cron, синхронизировать сразу.',
        )

    def handle(self, *args, **options):
        gi_id = options['gi_id'].strip()
        if not gi_id:
            raise CommandError('Пустой gi_id.')
        region = options['region']
        enqueue_sync(SyncTask.EntityType.GUILD, gi_id, region)
        self.stdout.write(f'Задача синка гильдии {gi_id} [{region}] поставлена в очередь.')
        if not options['wait']:
            return
        try:
            synced = sync_guild_entity(gi_id, region)
        except AlbionAPIError as exc:
            raise CommandError(f'Ошибка синка: {exc}') from exc
        self.stdout.write('Синк выполнен.' if synced else 'Пропущено (кап 20 минут).')
