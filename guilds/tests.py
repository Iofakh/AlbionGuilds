"""Тесты моделей гильдий и альянсов (фаза 1, порция P2).

Проверяет: создание и дефолты, уникальность gi_id, уникальность пары
(gi_name, region), связь альянс ↔ гильдии и поведение SET_NULL при
удалении альянса.
"""

from django.db import IntegrityError, transaction
from django.test import TestCase

from .models import Alliance, Guild, Region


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