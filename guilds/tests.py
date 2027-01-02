"""Тесты моделей гильдий и альянсов (фаза 1, порция P2), цепного синка
gameinfo (P1.3) и гильд-страницы с управлением ролями (п. 1.6).

Сетевой клиент в тестах синка — мок (`mock.Mock`): реальных запросов к
gameinfo нет. Кэш ответов очищается в setUp (изоляция gi:* ключей).
"""

import io
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import Character
from albionapi.client import AlbionAPIError

from .models import Alliance, Guild, GuildActionLog, GuildRole, Region, SyncTask
from .sync import (
    PARKED_ATTEMPTS,
    WORKER_LOCK_KEY,
    enqueue_sync,
    ensure_guild_from_search,
    run_worker,
    sync_alliance_entity,
    sync_guild_entity,
)


class AllianceModelTests(TestCase):
    """Модель Alliance: поля, __str__, обратная связь с гильдиями."""

    def test_str_with_and_without_tag(self):
        a = Alliance.objects.create(gi_id='alliance1', gi_name='Dynasty', gi_tag='DRG')
        self.assertEqual(str(a), '[DRG] Dynasty')
        b = Alliance.objects.create(gi_id='alliance2', gi_name='NoTag')
        self.assertEqual(str(b), 'NoTag')
        self.assertEqual(b.gi_tag, '')  # default blank

    def test_gi_id_unique(self):
        Alliance.objects.create(gi_id='dup')
        with self.assertRaises(IntegrityError), transaction.atomic():
            Alliance.objects.create(gi_id='dup', gi_name='Дубль')

    def test_guilds_reverse_relation(self):
        a = Alliance.objects.create(gi_id='a1', gi_name='Dynasty', gi_tag='DRG')
        Guild.objects.create(gi_id='g1', gi_name='One', alliance=a)
        Guild.objects.create(gi_id='g2', gi_name='Two', alliance=a)
        self.assertEqual(a.guilds.count(), 2)
        self.assertSequenceEqual(
            a.guilds.values_list('gi_name', flat=True),  # ordering=['gi_name']
            ['One', 'Two'],
        )


class GuildModelTests(TestCase):
    """Модель Guild: дефолты, уникальность, связь с альянсом."""

    def test_create_defaults(self):
        g = Guild.objects.create(
            gi_id='XKzwd_n4Q-yPaCnafM-q5w', gi_name='Water Crow Order'
        )
        self.assertEqual(g.region, Region.EU)  # default
        self.assertIsNone(g.alliance)
        self.assertIsNone(g.last_synced_at)
        self.assertEqual(g.gi_founder_name, '')  # default blank
        self.assertIsNotNone(g.created_at)
        self.assertIsNotNone(g.updated_at)
        self.assertEqual(str(g), 'Water Crow Order [EU]')

    def test_gi_id_unique(self):
        Guild.objects.create(gi_id='gid1', gi_name='A')
        with self.assertRaises(IntegrityError), transaction.atomic():
            Guild.objects.create(gi_id='gid1', gi_name='B')

    def test_name_unique_within_region(self):
        Guild.objects.create(gi_id='gid1', gi_name='SameName', region=Region.EU)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Guild.objects.create(gi_id='gid2', gi_name='SameName', region=Region.EU)

    def test_same_name_different_regions_allowed(self):
        Guild.objects.create(gi_id='gid1', gi_name='SameName', region=Region.EU)
        g = Guild.objects.create(gi_id='gid2', gi_name='SameName', region=Region.ASIA)
        self.assertEqual(g.region, Region.ASIA)
        self.assertEqual(Guild.objects.filter(gi_name='SameName').count(), 2)

    def test_alliance_set_null_on_delete(self):
        a = Alliance.objects.create(gi_id='a1', gi_name='Dynasty')
        g = Guild.objects.create(gi_id='gid1', gi_name='One', alliance=a)
        a.delete()
        g.refresh_from_db()
        self.assertIsNone(g.alliance)
        self.assertTrue(Guild.objects.filter(pk=g.pk).exists())  # гильдия жива


class GuildRoleModelTests(TestCase):
    """Модель GuildRole: уникальность имени, одна роль-глава, CASCADE."""

    def setUp(self):
        self.guild = Guild.objects.create(gi_id='gid1', gi_name='Water Crow Order')

    def test_create_defaults(self):
        role = GuildRole.objects.create(guild=self.guild, name='Офицер')
        self.assertFalse(role.is_leader)  # default
        self.assertEqual(str(role), 'Офицер')

    def test_role_name_unique_per_guild(self):
        GuildRole.objects.create(guild=self.guild, name='Офицер')
        with self.assertRaises(IntegrityError), transaction.atomic():
            GuildRole.objects.create(guild=self.guild, name='Офицер')

    def test_same_role_name_different_guilds_allowed(self):
        GuildRole.objects.create(guild=self.guild, name='Офицер')
        other = Guild.objects.create(gi_id='gid2', gi_name='Other')
        role = GuildRole.objects.create(guild=other, name='Офицер')
        self.assertEqual(role.guild, other)

    def test_only_one_leader_role_per_guild(self):
        GuildRole.objects.create(guild=self.guild, name='Глава', is_leader=True)
        with self.assertRaises(IntegrityError), transaction.atomic():
            GuildRole.objects.create(guild=self.guild, name='Со-глава', is_leader=True)

    def test_multiple_custom_roles_allowed(self):
        GuildRole.objects.create(guild=self.guild, name='Офицер')
        GuildRole.objects.create(guild=self.guild, name='Ветеран')
        self.assertEqual(self.guild.roles.count(), 2)

    def test_roles_cascade_on_guild_delete(self):
        GuildRole.objects.create(guild=self.guild, name='Офицер')
        self.guild.delete()
        self.assertEqual(GuildRole.objects.count(), 0)

    def test_create_base_roles_creates_leader_role(self):
        self.guild.create_base_roles()
        self.assertEqual(self.guild.roles.count(), 1)
        role = self.guild.roles.get()
        self.assertEqual(role.name, 'Глава')
        self.assertTrue(role.is_leader)

    def test_create_base_roles_idempotent(self):
        self.guild.create_base_roles()
        self.guild.create_base_roles()
        self.assertEqual(self.guild.roles.count(), 1)


class GuildLeaderTests(TestCase):
    """Guild.leader: назначение, SET_NULL, led_guilds, два главенства (grace)."""

    def setUp(self):
        from accounts.models import Character
        self.Character = Character
        self.guild = Guild.objects.create(gi_id='gid1', gi_name='Water Crow Order')

    def test_leader_default_null(self):
        self.assertIsNone(self.guild.leader)

    def test_assign_leader_and_reverse_relation(self):
        c = self.Character.objects.create(name='Boss', guild=self.guild)
        self.guild.leader = c
        self.guild.save()
        self.guild.refresh_from_db()
        self.assertEqual(self.guild.leader, c)
        self.assertSequenceEqual(list(c.led_guilds.all()), [self.guild])

    def test_character_deletion_clears_leader(self):
        """Удаление персонажа = гильдия без главы (SET_NULL), гильдия жива."""
        c = self.Character.objects.create(name='Boss', guild=self.guild)
        self.guild.leader = c
        self.guild.save()
        c.delete()
        self.guild.refresh_from_db()
        self.assertIsNone(self.guild.leader)
        self.assertTrue(Guild.objects.filter(pk=self.guild.pk).exists())

    def test_character_can_lead_two_guilds(self):
        """Grace-период: временно допустимо два главенства (дизайн 01.01.2027)."""
        other = Guild.objects.create(gi_id='gid2', gi_name='Other')
        c = self.Character.objects.create(name='Boss')
        self.guild.leader = c
        self.guild.save()
        other.leader = c
        other.save()
        self.assertEqual(c.led_guilds.count(), 2)


# --- Цепной синк (P1.3) ---------------------------------------------------

GUILD_CARD = {
    'Name': 'Acolyte tripped me',
    'FounderName': 'Iofakh',
    'AllianceId': 'ZCQFYtwzTjSBJLjfUUIxbQ',
    'AllianceName': 'Oops',
    'AllianceTag': 'OOPS',
}

MEMBERS = [
    {
        'Id': 'JZLjMQe3RO-O1cHmCA6J7Q', 'Name': 'Iofakh',
        'KillFame': 100, 'DeathFame': 50, 'FameRatio': 2.0,
        'LifetimeStatistics': {'PvE': {'Total': 999}},
    },
    {
        'Id': 'player2', 'Name': 'Second',
        'KillFame': 0, 'DeathFame': 0, 'FameRatio': None,
        'LifetimeStatistics': None,
    },
]

ALLIANCE_CARD = {
    'AllianceId': 'ZCQFYtwzTjSBJLjfUUIxbQ',
    'AllianceName': 'Oops',
    'AllianceTag': 'OOPS',
    'Guilds': [{'Id': 'g-one', 'Name': 'One'}, {'Id': 'g-two', 'Name': 'Two'}],
    'NumPlayers': 90,
}


def _mock_client(guild_card=None, members=None, alliance_card=None):
    """Мок адаптера gameinfo с управляемыми ответами."""
    client = mock.Mock()
    client.guild.return_value = GUILD_CARD if guild_card is None else guild_card
    client.members.return_value = MEMBERS if members is None else members
    client.alliance.return_value = (
        ALLIANCE_CARD if alliance_card is None else alliance_card
    )
    return client


def _distinct_guild_client():
    """Клиент с уникальными карточками гильдий (с альянсом — для цепного теста).

    Имена гильдий уникальны в рамках региона (констрейнт модели) — мок
    с одной и той же карточкой для нескольких гильдий дал бы конфликт
    при апсерте. Ростер пуст: тесты цепочки проверяют очередь, не снимки.
    """
    client = mock.Mock()
    client.guild.side_effect = lambda gi_id, region: {
        'Name': f'Guild {gi_id}',
        'FounderName': 'Founder',
        'AllianceId': 'ZCQFYtwzTjSBJLjfUUIxbQ',
    }
    client.members.return_value = []
    client.alliance.return_value = ALLIANCE_CARD
    return client


def _plain_guild_client():
    """Клиент с уникальными карточками гильдий БЕЗ альянса.

    Для тестов механики воркера (lock, счёт, ошибки, парковка): гильдия без
    альянса не ставит задачу альянса в очередь — нет каскада, счётчики
    детерминированы.
    """
    client = mock.Mock()
    client.guild.side_effect = lambda gi_id, region: {
        'Name': f'Guild {gi_id}',
        'FounderName': 'Founder',
    }
    client.members.return_value = []
    client.alliance.return_value = ALLIANCE_CARD
    return client


class SyncTaskQueueTests(TestCase):
    """enqueue_sync: дедупликация и сброс в очередь."""

    def test_enqueue_creates_pending(self):
        task = enqueue_sync(SyncTask.EntityType.GUILD, 'g1')
        self.assertEqual(task.status, SyncTask.Status.PENDING)
        self.assertEqual(task.region, Region.EU)
        self.assertEqual(SyncTask.objects.count(), 1)

    def test_enqueue_deduplicates_pending(self):
        first = enqueue_sync(SyncTask.EntityType.GUILD, 'g1')
        second = enqueue_sync(SyncTask.EntityType.GUILD, 'g1')
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(SyncTask.objects.count(), 1)

    def test_enqueue_same_entity_different_types(self):
        """Гильдия и альянс с одинаковым id — разные задачи."""
        enqueue_sync(SyncTask.EntityType.GUILD, 'x1')
        enqueue_sync(SyncTask.EntityType.ALLIANCE, 'x1')
        self.assertEqual(SyncTask.objects.count(), 2)

    def test_enqueue_resets_error_to_pending(self):
        task = enqueue_sync(SyncTask.EntityType.GUILD, 'g1')
        task.status = SyncTask.Status.ERROR
        task.last_error = 'timeout'
        task.save()
        enqueue_sync(SyncTask.EntityType.GUILD, 'g1')
        task.refresh_from_db()
        self.assertEqual(task.status, SyncTask.Status.PENDING)
        self.assertEqual(task.last_error, '')


class EnsureGuildFromSearchTests(TestCase):
    """Короткая цепь: Guild/Alliance из данных поиска, ноль запросов к gi."""

    def test_creates_guild_and_alliance(self):
        guild = ensure_guild_from_search(
            'g1', gi_name='Acolyte tripped me',
            alliance_id='a1', alliance_name='Oops', alliance_tag='OOPS',
        )
        self.assertEqual(guild.gi_id, 'g1')
        self.assertEqual(guild.gi_name, 'Acolyte tripped me')
        self.assertEqual(guild.alliance.gi_id, 'a1')
        self.assertEqual(guild.alliance.gi_tag, 'OOPS')
        self.assertIsNone(guild.last_synced_at)  # полная синк-ция — из воркера
        self.assertTrue(guild.roles.filter(name='Глава').exists())

    def test_without_alliance(self):
        guild = ensure_guild_from_search('g1', gi_name='Solo')
        self.assertIsNone(guild.alliance)

    def test_empty_gi_id_returns_none(self):
        self.assertIsNone(ensure_guild_from_search(''))
        self.assertEqual(Guild.objects.count(), 0)

    def test_idempotent_and_updates_name(self):
        ensure_guild_from_search('g1', gi_name='Old')
        guild = ensure_guild_from_search('g1', gi_name='New')
        self.assertEqual(Guild.objects.count(), 1)
        self.assertEqual(guild.gi_name, 'New')

    def test_existing_guild_alliance_relinked(self):
        ensure_guild_from_search('g1', gi_name='Solo')
        guild = ensure_guild_from_search('g1', gi_name='Solo', alliance_id='a1')
        self.assertEqual(guild.alliance.gi_id, 'a1')


class SyncGuildEntityTests(TestCase):
    """Синк гильдии: карточка → Guild, ростер → персонажи, очередь альянса."""

    def setUp(self):
        cache.clear()  # изоляция gi:* ключей кэша ответов

    def test_sync_creates_guild_roster_and_alliance_task(self):
        synced = sync_guild_entity('g-new', 'EU', client=_mock_client())
        self.assertTrue(synced)
        guild = Guild.objects.get(gi_id='g-new')
        self.assertEqual(guild.gi_name, 'Acolyte tripped me')
        self.assertEqual(guild.gi_founder_name, 'Iofakh')
        self.assertEqual(guild.alliance.gi_id, 'ZCQFYtwzTjSBJLjfUUIxbQ')
        self.assertEqual(guild.alliance.gi_tag, 'OOPS')
        self.assertIsNotNone(guild.last_synced_at)
        self.assertTrue(guild.roles.filter(name='Глава').exists())
        # Ростер: два персонажа со снимками
        self.assertEqual(Character.objects.count(), 2)
        hero = Character.objects.get(gi_player_id='JZLjMQe3RO-O1cHmCA6J7Q')
        self.assertEqual(hero.name, 'Iofakh')
        self.assertEqual(hero.guild, guild)
        self.assertEqual(hero.gi_kill_fame, 100)
        self.assertEqual(hero.gi_death_fame, 50)
        self.assertEqual(hero.lifetime_statistics, {'PvE': {'Total': 999}})
        self.assertIsNotNone(hero.last_synced_at)
        # Альянс поставлен в очередь (цепь продолжается)
        task = SyncTask.objects.get(
            entity_type=SyncTask.EntityType.ALLIANCE,
            gi_id='ZCQFYtwzTjSBJLjfUUIxbQ',
        )
        self.assertEqual(task.status, SyncTask.Status.PENDING)

    def test_sync_extreme_fame_ratio_no_overflow(self):
        """Регрессия бага 01.01.2027: FameRatio=1.5M (кейс carmaPvP) не должен
        ронять синк. Ratio — производная и в БД не пишется; kill/death
        хранятся как есть, соотношение считается в свойстве fame_ratio."""
        members = [{
            'Id': 'extreme1', 'Name': 'carmaPvP',
            'KillFame': 149606, 'DeathFame': 0, 'FameRatio': 1496059.98,
            'LifetimeStatistics': None,
        }]
        synced = sync_guild_entity(
            'g-extreme', 'EU', client=_mock_client(members=members),
        )
        self.assertTrue(synced)
        hero = Character.objects.get(gi_player_id='extreme1')
        self.assertEqual(hero.gi_kill_fame, 149606)
        self.assertEqual(hero.gi_death_fame, 0)
        self.assertEqual(hero.fame_ratio, Decimal('149606.00'))

    def test_sync_skipped_by_cap(self):
        """Гильдия синхронизирована недавно — пропуск без запросов к gi."""
        guild = Guild.objects.create(
            gi_id='g1', gi_name='Fresh', last_synced_at=timezone.now(),
        )
        client = _mock_client()
        synced = sync_guild_entity('g1', 'EU', client=client)
        self.assertFalse(synced)
        client.guild.assert_not_called()
        client.members.assert_not_called()
        guild.refresh_from_db()
        self.assertEqual(guild.gi_name, 'Fresh')  # не тронута

    def test_sync_updates_existing_guild(self):
        Guild.objects.create(gi_id='g1', gi_name='Old Name')
        sync_guild_entity('g1', 'EU', client=_mock_client())
        guild = Guild.objects.get(gi_id='g1')
        self.assertEqual(guild.gi_name, 'Acolyte tripped me')
        self.assertEqual(guild.gi_founder_name, 'Iofakh')

    def test_sync_detaches_alliance_when_guild_left(self):
        """Гильдия вышла из альянса (пустой AllianceId) — связь снимается."""
        alliance = Alliance.objects.create(gi_id='a-old')
        guild = Guild.objects.create(gi_id='g1', gi_name='G', alliance=alliance)
        client = _mock_client(guild_card={'Name': 'G', 'AllianceId': ''})
        sync_guild_entity('g1', 'EU', client=client)
        guild.refresh_from_db()
        self.assertIsNone(guild.alliance)
        self.assertEqual(SyncTask.objects.count(), 0)  # альянс не ставится

    def test_character_cap_skips_fresh_rows(self):
        """Персонаж с свежим last_synced_at не обновляется (кап 10 минут)."""
        guild = Guild.objects.create(gi_id='g1', gi_name='G')
        fresh = Character.objects.create(
            gi_player_id='JZLjMQe3RO-O1cHmCA6J7Q', name='OldName', guild=guild,
            gi_kill_fame=1, last_synced_at=timezone.now(),
        )
        stale = Character.objects.create(
            gi_player_id='player2', name='OldName2', guild=guild,
            gi_kill_fame=2,
            last_synced_at=timezone.now() - timedelta(minutes=11),
        )
        sync_guild_entity('g1', 'EU', client=_mock_client())
        fresh.refresh_from_db()
        stale.refresh_from_db()
        self.assertEqual(fresh.gi_kill_fame, 1)  # кап: снимок не тронут
        self.assertEqual(fresh.name, 'OldName')
        self.assertEqual(stale.gi_kill_fame, 0)  # устарел — обновлён
        self.assertEqual(stale.name, 'Second')

    def test_sync_does_not_touch_roles_and_leader(self):
        """Роли и Guild.leader — данные сайта, синк их не трогает."""
        guild = Guild.objects.create(gi_id='g1', gi_name='G')
        role = GuildRole.objects.create(guild=guild, name='Офицер')
        boss = Character.objects.create(
            gi_player_id='JZLjMQe3RO-O1cHmCA6J7Q', name='Iofakh',
            guild=guild, role=role,
        )
        guild.leader = boss
        guild.save()
        Character.objects.create(
            gi_player_id='player2', name='Second', guild=guild,
        )
        sync_guild_entity('g1', 'EU', client=_mock_client())
        boss.refresh_from_db()
        self.assertEqual(boss.role, role)
        guild.refresh_from_db()
        self.assertEqual(guild.leader, boss)

    def test_roster_race_integrity_error_recovers(self):
        """Гонка: параллельный процесс вставил персонажа — ретрай через чтение.

        Имитация: строка уже есть в БД (устаревшая), но пакетное чтение
        воркера «не успело» её увидеть; create падает с IntegrityError;
        ветка обработки перечитывает строку и применяет снимок.
        """
        guild = Guild.objects.create(gi_id='g1', gi_name='G')
        stale_time = timezone.now() - timedelta(minutes=11)
        for pid, name in [('JZLjMQe3RO-O1cHmCA6J7Q', 'Iofakh'), ('player2', 'Second')]:
            Character.objects.create(
                gi_player_id=pid, name='Old' + name, guild=guild,
                gi_kill_fame=1, last_synced_at=stale_time,
            )

        real_filter = Character.objects.filter

        def race_filter(*args, **kwargs):
            # Пакетное чтение (gi_player_id__in) «не видит» строки гонки;
            # точечное перечитывание — видит.
            if 'gi_player_id__in' in kwargs:
                return real_filter(*args, **kwargs).none()
            return real_filter(*args, **kwargs)

        with mock.patch.object(Character.objects, 'filter', side_effect=race_filter), \
                mock.patch.object(Character.objects, 'create', side_effect=IntegrityError):
            sync_guild_entity('g1', 'EU', client=_mock_client())

        hero = Character.objects.get(gi_player_id='JZLjMQe3RO-O1cHmCA6J7Q')
        self.assertEqual(hero.gi_kill_fame, 100)  # снимок применён ретраем
        self.assertEqual(hero.name, 'Iofakh')
        self.assertGreater(hero.last_synced_at, stale_time)


class SyncAllianceEntityTests(TestCase):
    """Синк альянса: карточка → Alliance, задачи гильдий альянса."""

    def setUp(self):
        cache.clear()

    def test_sync_updates_alliance_and_enqueues_guilds(self):
        Alliance.objects.create(gi_id='a1', gi_name='Old')
        synced = sync_alliance_entity('a1', 'EU', client=_mock_client())
        self.assertTrue(synced)
        alliance = Alliance.objects.get(gi_id='a1')
        self.assertEqual(alliance.gi_name, 'Oops')
        self.assertEqual(alliance.gi_tag, 'OOPS')
        self.assertIsNotNone(alliance.last_synced_at)
        guild_tasks = SyncTask.objects.filter(
            entity_type=SyncTask.EntityType.GUILD,
        ).order_by('gi_id')
        self.assertEqual(
            list(guild_tasks.values_list('gi_id', flat=True)), ['g-one', 'g-two'],
        )
        for task in guild_tasks:
            self.assertEqual(task.status, SyncTask.Status.PENDING)

    def test_sync_creates_missing_alliance(self):
        sync_alliance_entity('a-new', 'EU', client=_mock_client())
        self.assertTrue(Alliance.objects.filter(gi_id='a-new').exists())

    def test_sync_skipped_by_cap(self):
        recent = timezone.now() - timedelta(minutes=5)  # внутри капа 1 час
        alliance = Alliance.objects.create(gi_id='a1', last_synced_at=recent)
        client = _mock_client()
        synced = sync_alliance_entity('a1', 'EU', client=client)
        self.assertFalse(synced)
        client.alliance.assert_not_called()
        self.assertEqual(SyncTask.objects.count(), 0)
        alliance.refresh_from_db()
        self.assertEqual(alliance.last_synced_at, recent)  # не тронут


class SyncWorkerTests(TestCase):
    """Воркер очереди: lock, обработка, ошибки, парковка, кап."""

    def setUp(self):
        cache.clear()

    def test_worker_processes_pending_tasks(self):
        enqueue_sync(SyncTask.EntityType.GUILD, 'g1')
        enqueue_sync(SyncTask.EntityType.GUILD, 'g2')
        processed = run_worker(client=_plain_guild_client())
        self.assertEqual(processed, 2)
        self.assertEqual(
            SyncTask.objects.filter(status=SyncTask.Status.DONE).count(), 2,
        )
        for task in SyncTask.objects.all():
            self.assertEqual(task.attempts, 1)
        # Замок освобождён
        self.assertFalse(cache.get(WORKER_LOCK_KEY))

    def test_worker_lock_blocks_second_run(self):
        """Lock через кэш: cron не накладывается сам на себя."""
        enqueue_sync(SyncTask.EntityType.GUILD, 'g1')
        cache.set(WORKER_LOCK_KEY, True, 60)
        processed = run_worker(client=_plain_guild_client())
        self.assertEqual(processed, 0)
        task = SyncTask.objects.get()
        self.assertEqual(task.status, SyncTask.Status.PENDING)
        cache.delete(WORKER_LOCK_KEY)
        self.assertEqual(run_worker(client=_plain_guild_client()), 1)

    def test_worker_error_recorded_and_retried_next_run(self):
        """Ошибка задачи → ERROR + last_error; следующий запуск повторяет."""
        enqueue_sync(SyncTask.EntityType.GUILD, 'g1')
        failing = _plain_guild_client()
        failing.guild.side_effect = AlbionAPIError('timeout')
        run_worker(client=failing)
        task = SyncTask.objects.get()
        self.assertEqual(task.status, SyncTask.Status.ERROR)
        self.assertIn('timeout', task.last_error)
        self.assertEqual(task.attempts, 1)
        # Второй запуск (клиент заработал) — повтор успешен
        run_worker(client=_plain_guild_client())
        task.refresh_from_db()
        self.assertEqual(task.status, SyncTask.Status.DONE)
        self.assertEqual(task.attempts, 2)
        self.assertEqual(task.last_error, '')

    def test_worker_error_not_retried_in_same_run(self):
        """В одном запуске задача attempt'ится один раз (seen_ids)."""
        enqueue_sync(SyncTask.EntityType.GUILD, 'g1')
        failing = _plain_guild_client()
        failing.guild.side_effect = AlbionAPIError('timeout')
        run_worker(client=failing)
        self.assertEqual(failing.guild.call_count, 1)

    def test_worker_parks_repeated_failures(self):
        """attempts >= PARKED_ATTEMPTS — задача паркуется (пропуск воркером)."""
        task = enqueue_sync(SyncTask.EntityType.GUILD, 'g1')
        task.attempts = PARKED_ATTEMPTS
        task.save()
        processed = run_worker(client=_plain_guild_client())
        self.assertEqual(processed, 0)
        task.refresh_from_db()
        self.assertEqual(task.status, SyncTask.Status.PENDING)
        self.assertEqual(task.attempts, PARKED_ATTEMPTS)

    def test_worker_cap_skip_counts_as_done(self):
        """Кап-пропуск гильдии — задача считается выполненной (DONE)."""
        Guild.objects.create(gi_id='g1', gi_name='Fresh', last_synced_at=timezone.now())
        enqueue_sync(SyncTask.EntityType.GUILD, 'g1')
        client = _plain_guild_client()
        processed = run_worker(client=client)
        self.assertEqual(processed, 1)
        task = SyncTask.objects.get()
        self.assertEqual(task.status, SyncTask.Status.DONE)
        client.guild.assert_not_called()

    def test_worker_chain_alliance_then_guilds(self):
        """Цепь: альянс → гильдии → альянс гильдий; сходимость за два цикла.

        Первый cron-прогон обрабатывает альянс и его гильдии; гильдии
        переставляют задачу своего альянса в очередь, но `seen_ids` не даёт
        перерабатывать её в том же прогоне. Второй прогон добирает хвост —
        кап-интервалы гасят повторные запросы, очередь опустевает.
        """
        enqueue_sync(SyncTask.EntityType.ALLIANCE, 'a1')
        run_worker(client=_distinct_guild_client(), max_runtime=30)
        run_worker(client=_distinct_guild_client(), max_runtime=30)  # 2-й cron
        self.assertFalse(SyncTask.objects.filter(
            status__in=[SyncTask.Status.PENDING, SyncTask.Status.ERROR],
        ).exists())  # сходимость: живых задач не осталось
        self.assertTrue(Guild.objects.filter(gi_id='g-one').exists())
        self.assertTrue(Guild.objects.filter(gi_id='g-two').exists())
        # Альянс из карточки гильдии (AllianceId) тоже синк-ся
        self.assertTrue(Alliance.objects.filter(
            gi_id='ZCQFYtwzTjSBJLjfUUIxbQ',
        ).exists())

class GiHealthCommandTests(TestCase):
    """Команда gi_health (п. 1.2): вердикт по маркерам gi:health:{region};
    --ping — один живой запрос на регион (боевой клиент)."""

    def setUp(self):
        cache.clear()

    def _marker(self, **overrides):
        marker = {
            'total': 10, 'ok': 10, 'errors': 0,
            'last_success': '2027-01-01T20:00:00+00:00',
            'last_error': '', 'last_error_at': '',
            'consecutive_errors': 0,
        }
        marker.update(overrides)
        return marker

    def _run(self, *args):
        out = io.StringIO()
        call_command('gi_health', *args, stdout=out)
        return out.getvalue()

    def test_no_markers_means_no_data(self):
        text = self._run()
        self.assertEqual(text.count('НЕТ ДАННЫХ'), 3)  # EU, AMERICAS, ASIA

    def test_ok_verdict(self):
        cache.set('gi:health:EU', self._marker())
        self.assertIn('EU: OK', self._run())

    def test_degraded_verdict(self):
        cache.set('gi:health:EU', self._marker(
            consecutive_errors=1, errors=1, ok=9,
            last_error='HTTP 503', last_error_at='2027-01-01T20:01:00+00:00',
        ))
        text = self._run()
        self.assertIn('EU: DEGRADED', text)
        self.assertIn('HTTP 503', text)

    def test_down_verdict_exits_with_error(self):
        """DOWN (>=3 подряд ошибок) — код возврата 1 (для cron-мониторинга)."""
        cache.set('gi:health:EU', self._marker(
            consecutive_errors=3, errors=3, ok=7,
        ))
        with self.assertRaises(SystemExit):
            self._run()

    def test_ping_one_request_per_region(self):
        with mock.patch(
            'guilds.management.commands.gi_health.GameinfoClient'
        ) as mock_cls:
            self._run('--ping')
        client = mock_cls.return_value
        self.assertEqual(client.search.call_count, 3)
        regions = [call.args[1] for call in client.search.call_args_list]
        self.assertEqual(regions, ['EU', 'AMERICAS', 'ASIA'])

    def test_ping_error_does_not_break_report(self):
        with mock.patch(
            'guilds.management.commands.gi_health.GameinfoClient'
        ) as mock_cls:
            mock_cls.return_value.search.side_effect = AlbionAPIError('недоступен')
            text = self._run('--ping')
        self.assertIn('ошибка', text)
        self.assertIn('НЕТ ДАННЫХ', text)  # отчёт по маркерам печатается после ping


# --- Гильд-страница и управление ролями (п. 1.6) ---------------------------

User = get_user_model()
PASSWORD = 'Str0ngPass!2026'


class GuildPageAccessTests(TestCase):
    """Доступ к гильд-странице: логин, 404."""

    def setUp(self):
        self.user = User.objects.create_user(email='guild@example.com', password=PASSWORD)
        self.guild = Guild.objects.create(gi_id='g1', gi_name='Chan Chu')
        self.client.login(email=self.user.email, password=PASSWORD)

    def test_requires_login(self):
        self.client.logout()
        response = self.client.get(reverse('guilds:guild_detail', args=[self.guild.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertIn('/accounts/login/', response.url)

    def test_404_for_missing_guild(self):
        response = self.client.get(reverse('guilds:guild_detail', args=[99999]))
        self.assertEqual(response.status_code, 404)

    def test_alliance_404_for_missing(self):
        response = self.client.get(reverse('guilds:alliance_detail', args=[99999]))
        self.assertEqual(response.status_code, 404)


class GuildPageHeaderTests(TestCase):
    """Шапка гильд-страницы: альянс, глава, данные обновлены, счётчик."""

    def setUp(self):
        self.user = User.objects.create_user(email='hdr@example.com', password=PASSWORD)
        self.client.login(email=self.user.email, password=PASSWORD)
        self.guild = Guild.objects.create(gi_id='g1', gi_name='Chan Chu')

    def test_alliance_link_and_no_alliance(self):
        response = self.client.get(reverse('guilds:guild_detail', args=[self.guild.pk]))
        self.assertContains(response, 'Без альянса')
        alliance = Alliance.objects.create(gi_id='a1', gi_name='Holy Hog', gi_tag='HOG')
        self.guild.alliance = alliance
        self.guild.save()
        response = self.client.get(reverse('guilds:guild_detail', args=[self.guild.pk]))
        self.assertContains(response, reverse('guilds:alliance_detail', args=[alliance.pk]))
        self.assertContains(response, 'Holy Hog')

    def test_leader_null_and_set(self):
        response = self.client.get(reverse('guilds:guild_detail', args=[self.guild.pk]))
        self.assertContains(response, 'не назначен')
        boss = Character.objects.create(name='Boss', guild=self.guild)
        self.guild.leader = boss
        self.guild.save()
        response = self.client.get(reverse('guilds:guild_detail', args=[self.guild.pk]))
        self.assertContains(response, reverse('accounts:character_detail', args=['Boss']))

    def test_synced_date_or_created_at(self):
        response = self.client.get(reverse('guilds:guild_detail', args=[self.guild.pk]))
        self.assertContains(response, 'Гильдия на сайте с')
        self.guild.last_synced_at = timezone.now()
        self.guild.save()
        response = self.client.get(reverse('guilds:guild_detail', args=[self.guild.pk]))
        self.assertContains(response, 'Данные обновлены')
        self.assertNotContains(response, 'Гильдия на сайте с')

    def test_member_count(self):
        for i in range(3):
            Character.objects.create(name=f'Member{i}', guild=self.guild)
        response = self.client.get(reverse('guilds:guild_detail', args=[self.guild.pk]))
        self.assertContains(response, 'Участников: 3')

    def test_region_displayed(self):
        self.guild.region = Region.ASIA
        self.guild.save()
        response = self.client.get(reverse('guilds:guild_detail', args=[self.guild.pk]))
        self.assertContains(response, 'Asia (SGP)')


class GuildRosterTests(TestCase):
    """Ростер: пагинация, сортировка, условная колонка ролей, метка главы."""

    def setUp(self):
        self.user = User.objects.create_user(email='roster@example.com', password=PASSWORD)
        self.guild = Guild.objects.create(gi_id='g1', gi_name='Chan Chu')
        self.leader_role = GuildRole.objects.create(
            guild=self.guild, name='Глава', is_leader=True,
        )
        self.custom_role = GuildRole.objects.create(guild=self.guild, name='Офицер')
        self.boss = Character.objects.create(
            name='Boss', guild=self.guild, role=self.leader_role, user=self.user,
            gi_kill_fame=100, gi_death_fame=10, last_synced_at=timezone.now(),
        )
        self.guild.leader = self.boss
        self.guild.save()
        self.recruit = Character.objects.create(
            name='Recruit', guild=self.guild,
            gi_kill_fame=50, gi_death_fame=50, last_synced_at=timezone.now(),
        )
        self.client.login(email=self.user.email, password=PASSWORD)

    def _url(self, **params):
        from urllib.parse import urlencode
        url = reverse('guilds:guild_detail', args=[self.guild.pk])
        return f'{url}?{urlencode(params)}' if params else url

    def test_leader_badge_public(self):
        """Метка «Глава» видна всем, даже зрителю без персонажа в гильдии."""
        other = User.objects.create_user(email='other@example.com', password=PASSWORD)
        self.client.login(email=other.email, password=PASSWORD)
        response = self.client.get(self._url())
        self.assertContains(response, 'leader-badge')

    def test_role_column_hidden_without_role(self):
        """Зритель без роли в гильдии (рекрут) — колонка ролей скрыта."""
        viewer = User.objects.create_user(email='viewer@example.com', password=PASSWORD)
        self.recruit.user = viewer
        self.recruit.save()
        self.client.login(email=viewer.email, password=PASSWORD)
        response = self.client.get(self._url())
        self.assertNotContains(response, '<th>Роль</th>')

    def test_role_column_shown_with_role(self):
        """Зритель с ролью — колонка ролей видна."""
        response = self.client.get(self._url())  # зритель — Boss с ролью
        self.assertContains(response, '<th>Роль</th>')

    def test_role_column_hidden_for_outsider(self):
        """Зритель без персонажей в гильдии — колонка скрыта."""
        other = User.objects.create_user(email='other2@example.com', password=PASSWORD)
        self.client.login(email=other.email, password=PASSWORD)
        response = self.client.get(self._url())
        self.assertNotContains(response, '<th>Роль</th>')

    def test_empty_roster_message(self):
        empty = Guild.objects.create(gi_id='g2', gi_name='Empty')
        response = self.client.get(reverse('guilds:guild_detail', args=[empty.pk]))
        self.assertContains(response, 'Ростер ещё не синхронизирован')

    def test_pagination_50_per_page(self):
        for i in range(60):
            Character.objects.create(
                name=f'Bot{i:02d}', guild=self.guild,
                last_synced_at=timezone.now(),
            )
        response = self.client.get(self._url())
        self.assertEqual(len(response.context['page_obj']), 50)
        response = self.client.get(self._url(page=2))
        self.assertEqual(len(response.context['page_obj']), 12)  # 62 всего (boss+recruit+60)

    def test_sort_kill_fame(self):
        response = self.client.get(self._url(sort='kill'))
        names = [m.name for m in response.context['page_obj']]
        self.assertEqual(names[0], 'Boss')  # 100 kill > 50

    def test_sort_ratio(self):
        """Сортировка по коэффициенту: Boss 100/10=10 > Recruit 50/50=1."""
        response = self.client.get(self._url(sort='ratio'))
        names = [m.name for m in response.context['page_obj']]
        self.assertEqual(names[0], 'Boss')

    def test_default_sort_role_rank_then_name(self):
        """По умолчанию: глава → кастомные роли → рекруты (по алфавиту)."""
        officer = Character.objects.create(
            name='Aaa Officer', guild=self.guild, role=self.custom_role,
            last_synced_at=timezone.now(),
        )
        response = self.client.get(self._url())
        names = [m.name for m in response.context['page_obj']]
        self.assertEqual(names[0], 'Boss')  # глава первый
        self.assertLess(names.index('Aaa Officer'), names.index('Recruit'))

    def test_invalid_sort_falls_back_to_default(self):
        response = self.client.get(self._url(sort='hack'))
        self.assertEqual(response.context['sort'], '')
        names = [m.name for m in response.context['page_obj']]
        self.assertEqual(names[0], 'Boss')


class GuildAlliancePageTests(TestCase):
    """Страница альянса: тег+имя, обновлено, список гильдий."""

    def setUp(self):
        self.user = User.objects.create_user(email='all@example.com', password=PASSWORD)
        self.client.login(email=self.user.email, password=PASSWORD)
        self.alliance = Alliance.objects.create(
            gi_id='a1', gi_name='Holy Hog', gi_tag='HOG',
            last_synced_at=timezone.now(),
        )
        self.guild = Guild.objects.create(gi_id='g1', gi_name='Chan Chu', alliance=self.alliance)

    def test_shows_tag_name_guilds_and_date(self):
        response = self.client.get(reverse('guilds:alliance_detail', args=[self.alliance.pk]))
        self.assertContains(response, 'HOG')
        self.assertContains(response, 'Holy Hog')
        self.assertContains(response, 'Chan Chu')
        self.assertContains(response, reverse('guilds:guild_detail', args=[self.guild.pk]))
        self.assertContains(response, 'Данные обновлены')

    def test_requires_login(self):
        self.client.logout()
        response = self.client.get(
            reverse('guilds:alliance_detail', args=[self.alliance.pk]),
        )
        self.assertEqual(response.status_code, 302)


class GuildRoleManagementTests(TestCase):
    """Блок ролей: видимость, CRUD, назначение, передача главы, журнал."""

    def setUp(self):
        self.user = User.objects.create_user(email='boss@example.com', password=PASSWORD)
        self.guild = Guild.objects.create(gi_id='g1', gi_name='Chan Chu')
        self.leader_role = GuildRole.objects.create(
            guild=self.guild, name='Глава', is_leader=True,
        )
        self.boss = Character.objects.create(
            name='Boss', guild=self.guild, role=self.leader_role, user=self.user,
        )
        self.guild.leader = self.boss
        self.guild.save()
        self.member = Character.objects.create(name='Member', guild=self.guild)
        self.client.login(email=self.user.email, password=PASSWORD)

    def roles_url(self):
        return reverse('guilds:guild_roles', args=[self.guild.pk])

    def detail_url(self):
        return reverse('guilds:guild_detail', args=[self.guild.pk])

    # --- видимость блока -------------------------------------------------

    def test_leader_block_visible_to_leader(self):
        response = self.client.get(self.detail_url())
        self.assertContains(response, 'Передача главы')
        self.assertTrue(response.context['is_leader'])

    def test_leader_block_hidden_from_member(self):
        viewer = User.objects.create_user(email='member-viewer@example.com', password=PASSWORD)
        self.member.user = viewer
        self.member.save()
        self.client.login(email=viewer.email, password=PASSWORD)
        response = self.client.get(self.detail_url())
        self.assertNotContains(response, 'Передача главы')
        self.assertFalse(response.context['is_leader'])

    def test_roles_post_blocked_for_non_leader(self):
        """Прямой POST в управление ролями не-главе — 404."""
        viewer = User.objects.create_user(email='member-poster@example.com', password=PASSWORD)
        self.member.user = viewer
        self.member.save()
        self.client.login(email=viewer.email, password=PASSWORD)
        response = self.client.post(self.roles_url(), {'action': 'create_role', 'name': 'X'})
        self.assertEqual(response.status_code, 404)

    def test_roles_post_requires_post(self):
        response = self.client.get(self.roles_url())
        self.assertEqual(response.status_code, 405)

    def test_roles_blocked_without_leader(self):
        """Гильдия без главы: блок недоступен никому."""
        self.guild.leader = None
        self.guild.save()
        response = self.client.post(self.roles_url(), {'action': 'create_role', 'name': 'X'})
        self.assertEqual(response.status_code, 404)

    # --- CRUD ролей -------------------------------------------------------

    def test_create_role_and_log(self):
        response = self.client.post(self.roles_url(), {
            'action': 'create_role', 'name': 'Офицер',
        })
        self.assertRedirects(response, self.detail_url())
        self.assertTrue(self.guild.roles.filter(name='Офицер').exists())
        entry = GuildActionLog.objects.get(action=GuildActionLog.Action.ROLE_CREATE)
        self.assertEqual(entry.actor, self.boss)  # автор — персонаж, не User
        self.assertEqual(entry.guild, self.guild)

    def test_create_role_duplicate_rejected(self):
        GuildRole.objects.create(guild=self.guild, name='Офицер')
        self.client.post(self.roles_url(), {'action': 'create_role', 'name': 'Офицер'})
        self.assertEqual(self.guild.roles.filter(name='Офицер').count(), 1)

    def test_create_role_too_long_rejected(self):
        self.client.post(self.roles_url(), {
            'action': 'create_role', 'name': 'ы' * 33,
        })
        self.assertEqual(self.guild.roles.count(), 1)  # только «Глава»

    def test_rename_role(self):
        role = GuildRole.objects.create(guild=self.guild, name='Офицер')
        self.client.post(self.roles_url(), {
            'action': 'rename_role', 'role_id': role.pk, 'name': 'Ветеран',
        })
        role.refresh_from_db()
        self.assertEqual(role.name, 'Ветеран')
        entry = GuildActionLog.objects.get(action=GuildActionLog.Action.ROLE_RENAME)
        self.assertIn('Офицер → Ветеран', entry.details)

    def test_delete_role_sets_members_to_recruit(self):
        role = GuildRole.objects.create(guild=self.guild, name='Офицер')
        self.member.role = role
        self.member.save()
        self.client.post(self.roles_url(), {
            'action': 'delete_role', 'role_id': role.pk,
        })
        self.member.refresh_from_db()
        self.assertIsNone(self.member.role)  # SET_NULL → рекрут
        entry = GuildActionLog.objects.get(action=GuildActionLog.Action.ROLE_DELETE)
        self.assertEqual(entry.details, 'Офицер')  # имя переживает удаление

    def test_leader_role_not_editable(self):
        """Базовую роль «Глава» нельзя переименовать/удалить."""
        self.client.post(self.roles_url(), {
            'action': 'rename_role', 'role_id': self.leader_role.pk, 'name': 'Шеф',
        })
        self.leader_role.refresh_from_db()
        self.assertEqual(self.leader_role.name, 'Глава')
        self.client.post(self.roles_url(), {
            'action': 'delete_role', 'role_id': self.leader_role.pk,
        })
        self.assertTrue(GuildRole.objects.filter(pk=self.leader_role.pk).exists())

    # --- назначение ролей ---------------------------------------------------

    def test_assign_and_unassign_role(self):
        role = GuildRole.objects.create(guild=self.guild, name='Офицер')
        self.client.post(self.roles_url(), {
            'action': 'assign_role', 'character_id': self.member.pk, 'role_id': role.pk,
        })
        self.member.refresh_from_db()
        self.assertEqual(self.member.role, role)
        entry = GuildActionLog.objects.get(action=GuildActionLog.Action.ROLE_ASSIGN)
        self.assertEqual(entry.target, self.member)
        self.client.post(self.roles_url(), {
            'action': 'unassign_role', 'character_id': self.member.pk,
        })
        self.member.refresh_from_db()
        self.assertIsNone(self.member.role)
        self.assertTrue(GuildActionLog.objects.filter(
            action=GuildActionLog.Action.ROLE_UNASSIGN,
        ).exists())

    def test_assign_leader_role_rejected(self):
        """Роль-маркер «Глава» выдаётся только передачей главы."""
        self.client.post(self.roles_url(), {
            'action': 'assign_role', 'character_id': self.member.pk,
            'role_id': self.leader_role.pk,
        })
        self.member.refresh_from_db()
        self.assertIsNone(self.member.role)

    def test_assign_role_to_leader_rejected(self):
        self.client.post(self.roles_url(), {
            'action': 'assign_role', 'character_id': self.boss.pk,
            'role_id': self.leader_role.pk,
        })
        self.boss.refresh_from_db()
        self.assertEqual(self.boss.role, self.leader_role)  # без изменений

    # --- передача главы ------------------------------------------------------

    def test_transfer_requires_checkbox(self):
        self.client.post(self.roles_url(), {
            'action': 'transfer_leader', 'character_id': self.member.pk,
            'confirm_name': 'Member',
        })
        self.guild.refresh_from_db()
        self.assertEqual(self.guild.leader, self.boss)  # без изменений

    def test_transfer_requires_exact_name(self):
        self.client.post(self.roles_url(), {
            'action': 'transfer_leader', 'character_id': self.member.pk,
            'confirm_understand': 'on', 'confirm_name': 'Не то имя',
        })
        self.guild.refresh_from_db()
        self.assertEqual(self.guild.leader, self.boss)

    def test_transfer_leader_success(self):
        """Передача: leader меняется, роль старого главы → NULL, новому — маркер."""
        self.client.post(self.roles_url(), {
            'action': 'transfer_leader', 'character_id': self.member.pk,
            'confirm_understand': 'on', 'confirm_name': 'Member',
        })
        self.guild.refresh_from_db()
        self.assertEqual(self.guild.leader, self.member)
        self.boss.refresh_from_db()
        self.assertIsNone(self.boss.role)  # старый глава — рекрут
        self.member.refresh_from_db()
        self.assertIsNotNone(self.member.role)
        self.assertTrue(self.member.role.is_leader)
        entry = GuildActionLog.objects.get(
            action=GuildActionLog.Action.LEADER_TRANSFER,
        )
        self.assertEqual(entry.actor, self.boss)
        self.assertEqual(entry.target, self.member)
        self.assertIn('Boss → Member', entry.details)

    def test_transfer_to_non_member_404(self):
        outsider = Character.objects.create(name='Outsider')
        self.client.post(self.roles_url(), {
            'action': 'transfer_leader', 'character_id': outsider.pk,
            'confirm_understand': 'on', 'confirm_name': 'Outsider',
        })
        self.guild.refresh_from_db()
        self.assertEqual(self.guild.leader, self.boss)

    # --- журнал ---------------------------------------------------------------

    def test_journal_last_20_in_leader_block(self):
        for i in range(25):
            GuildActionLog.objects.create(
                guild=self.guild, actor=self.boss,
                action=GuildActionLog.Action.ROLE_CREATE, details=f'role{i}',
            )
        response = self.client.get(self.detail_url())
        self.assertEqual(len(response.context['action_log']), 20)
        self.assertContains(response, 'Журнал действий')


class RegionSelectorTests(TestCase):
    """Селектор региона в хедере: сессия, дефолт EU, защита от open redirect."""

    def test_set_region_saves_session(self):
        response = self.client.post(reverse('guilds:set_region'), {
            'region': 'ASIA', 'next': '/',
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.session['gi_region'], 'ASIA')

    def test_invalid_region_ignored(self):
        self.client.post(reverse('guilds:set_region'), {'region': 'MARS', 'next': '/'})
        self.assertNotIn('gi_region', self.client.session)

    def test_open_redirect_blocked(self):
        response = self.client.post(reverse('guilds:set_region'), {
            'region': 'EU', 'next': '//evil.example.com',
        })
        self.assertEqual(response.url, '/')

    def test_guest_can_set_region(self):
        """Селектор доступен гостям (контекст просмотра нужен и им)."""
        response = self.client.post(reverse('guilds:set_region'), {
            'region': 'AMERICAS', 'next': '/',
        })
        self.assertEqual(response.status_code, 302)

    def test_context_processor_provides_regions(self):
        response = self.client.get(reverse('home'))
        self.assertEqual(response.context['active_region'], Region.EU)
        self.assertIn(('EU', 'Europe (AMS)'), response.context['available_regions'])
