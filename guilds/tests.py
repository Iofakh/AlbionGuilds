"""Тесты моделей гильдий и альянсов (фаза 1, порция P2).

Проверяет: создание и дефолты, уникальность gi_id, уникальность пары
(gi_name, region), связь альянс ↔ гильдии и поведение SET_NULL при
удалении альянса.
"""

from django.db import IntegrityError, transaction
from django.test import TestCase

from .models import Alliance, Guild, GuildRole, Region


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