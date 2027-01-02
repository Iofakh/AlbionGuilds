"""Тесты аккаунт-флоу: регистрация, верификация, вход, пароли, персонажи,
защита от подбора кодов.

Покрывает чек-лист фазы 0 (пункт 0.8) плана ao/PLAN.md и батч Character
(добавление персонажа через поиск gameinfo, unbe-linked создание).
"""

from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import Character
from .utils import CODE_ATTEMPTS_LIMIT

User = get_user_model()

PASSWORD = 'Str0ngPass!2026'


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class RegistrationTests(TestCase):
    """Регистрация и первичная верификация почты."""

    def test_register_creates_unverified_user(self):
        response = self.client.post(reverse('accounts:register'), {
            'email': 'newuser@example.com',
            'password1': PASSWORD,
            'password2': PASSWORD,
        })
        self.assertRedirects(response, reverse('accounts:verify_email'))
        user = User.objects.get(email='newuser@example.com')
        self.assertFalse(user.email_verified)
        self.assertTrue(user.is_active)
        self.assertTrue(user.verification_code)
        self.assertIsNotNone(user.verification_code_created_at)
        # Письмо с кодом отправлено
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(user.verification_code, mail.outbox[0].body)

    def test_register_duplicate_email_rejected(self):
        User.objects.create_user(email='dup@example.com', password=PASSWORD)
        mail.outbox.clear()
        response = self.client.post(reverse('accounts:register'), {
            'email': 'dup@example.com',
            'password1': PASSWORD,
            'password2': PASSWORD,
        })
        self.assertEqual(response.status_code, 200)  # форма с ошибкой
        self.assertContains(response, 'уже зарегистрирован')
        self.assertEqual(User.objects.filter(email='dup@example.com').count(), 1)
        self.assertEqual(len(mail.outbox), 0)


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class EmailVerificationTests(TestCase):
    """Подтверждение почты кодом из письма."""

    def setUp(self):
        self.user = User.objects.create_user(email='verify@example.com', password=PASSWORD)
        self.user.email_verified = False
        self.user.save()
        from .utils import send_verification_email
        send_verification_email(self.user)
        session = self.client.session
        session['verify_email'] = self.user.email
        session.save()

    def test_verify_success(self):
        response = self.client.post(
            reverse('accounts:verify_email'), {'code': self.user.verification_code},
        )
        self.assertContains(response, 'Электронная почта успешно подтверждена')
        self.user.refresh_from_db()
        self.assertTrue(self.user.email_verified)
        self.assertEqual(self.user.verification_code, '')

    def test_verify_wrong_code(self):
        wrong = '000000' if self.user.verification_code != '000000' else '111111'
        response = self.client.post(reverse('accounts:verify_email'), {'code': wrong})
        self.assertContains(response, 'Неверный код подтверждения')
        self.user.refresh_from_db()
        self.assertFalse(self.user.email_verified)

    def test_verify_expired_code(self):
        self.user.verification_code_created_at = timezone.now() - timedelta(minutes=11)
        self.user.save()
        response = self.client.post(
            reverse('accounts:verify_email'), {'code': self.user.verification_code},
        )
        self.assertContains(response, 'Срок действия кода истёк')
        self.user.refresh_from_db()
        self.assertFalse(self.user.email_verified)

    def test_resend_verification_sets_new_code(self):
        old_code = self.user.verification_code
        response = self.client.post(
            reverse('accounts:resend_verification'), {'email': self.user.email},
        )
        self.assertRedirects(response, reverse('accounts:verify_email'))
        self.user.refresh_from_db()
        self.assertTrue(self.user.verification_code)
        self.assertNotEqual(self.user.verification_code, old_code or None)


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class LoginTests(TestCase):
    """Вход: неподтверждённый пользователь блокируется."""

    def setUp(self):
        self.user = User.objects.create_user(email='login@example.com', password=PASSWORD)
        self.user.email_verified = False
        self.user.save()

    def test_login_unverified_blocked(self):
        response = self.client.post(reverse('accounts:login'), {
            'email': self.user.email, 'password': PASSWORD,
        })
        self.assertContains(response, 'подтвердите вашу электронную почту')
        self.assertFalse(response.wsgi_request.user.is_authenticated)

    def test_login_success(self):
        self.user.email_verified = True
        self.user.save()
        response = self.client.post(reverse('accounts:login'), {
            'email': self.user.email, 'password': PASSWORD,
        })
        self.assertRedirects(response, reverse('home'))
        self.assertTrue(response.wsgi_request.user.is_authenticated)

    def test_login_wrong_password(self):
        self.user.email_verified = True
        self.user.save()
        response = self.client.post(reverse('accounts:login'), {
            'email': self.user.email, 'password': 'WrongPass!123',
        })
        self.assertContains(response, 'Неверный адрес электронной почты или пароль')


class PasswordChangeTests(TestCase):
    """Смена пароля (требует шаблон password_change.html — баг 0.1)."""

    def setUp(self):
        self.user = User.objects.create_user(email='change@example.com', password=PASSWORD)
        self.user.email_verified = True
        self.user.save()
        self.client.login(email=self.user.email, password=PASSWORD)

    def test_change_password_page_renders(self):
        response = self.client.get(reverse('accounts:password_change'))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'accounts/password_change.html')

    def test_change_password_success_keeps_session(self):
        new_password = 'NewStr0ngPass!2026'
        response = self.client.post(reverse('accounts:password_change'), {
            'old_password': PASSWORD,
            'new_password1': new_password,
            'new_password2': new_password,
        })
        self.assertRedirects(response, reverse('home'))
        # Сессия не разлогинена
        self.assertTrue(response.wsgi_request.user.is_authenticated)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(new_password))

    def test_change_password_wrong_old(self):
        response = self.client.post(reverse('accounts:password_change'), {
            'old_password': 'WrongOld!123',
            'new_password1': 'NewStr0ngPass!2026',
            'new_password2': 'NewStr0ngPass!2026',
        })
        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(PASSWORD))


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class PasswordResetTests(TestCase):
    """Сброс пароля по коду; код отделён от кода подтверждения почты (баг 0.4)."""

    def setUp(self):
        self.user = User.objects.create_user(email='reset@example.com', password=PASSWORD)
        self.user.email_verified = True
        self.user.save()

    def test_reset_request_sets_separate_code(self):
        from .utils import send_verification_email
        send_verification_email(self.user)
        email_code = self.user.verification_code

        response = self.client.post(
            reverse('accounts:password_reset_request'), {'email': self.user.email},
        )
        self.assertRedirects(response, reverse('accounts:password_reset_confirm'))
        self.user.refresh_from_db()
        self.assertTrue(self.user.password_reset_code)
        # Код подтверждения почты не затёрт
        self.assertEqual(self.user.verification_code, email_code)

    def test_reset_confirm_sets_new_password(self):
        self.client.post(
            reverse('accounts:password_reset_request'), {'email': self.user.email},
        )
        self.user.refresh_from_db()
        new_password = 'ResetStr0ng!2026'
        response = self.client.post(reverse('accounts:password_reset_confirm'), {
            'code': self.user.password_reset_code,
            'new_password1': new_password,
            'new_password2': new_password,
        })
        self.assertRedirects(response, reverse('accounts:login'))
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(new_password))
        self.assertEqual(self.user.password_reset_code, '')
        # Новый пароль работает
        self.client.logout()
        self.assertTrue(self.client.login(email=self.user.email, password=new_password))

    def test_reset_wrong_code(self):
        self.client.post(
            reverse('accounts:password_reset_request'), {'email': self.user.email},
        )
        self.user.refresh_from_db()
        wrong = '000000' if self.user.password_reset_code != '000000' else '111111'
        response = self.client.post(reverse('accounts:password_reset_confirm'), {
            'code': wrong,
            'new_password1': 'ResetStr0ng!2026',
            'new_password2': 'ResetStr0ng!2026',
        })
        self.assertContains(response, 'Неверный код для сброса пароля')
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(PASSWORD))


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class CharacterTests(TestCase):
    """Персонажи: добавление через поиск gameinfo, карточка, удаление/отмена.

    Добавление: имя+регион → поиск (мок get_client) → выбор кандидата →
    unbe-linked строка (`user=NULL`, `requested_by`=заявитель). Привязка
    (`user`) — только через верификацию в игровой почте (отдельный инкремент).
    """

    def setUp(self):
        from django.core.cache import cache
        cache.clear()  # изоляция счётчиков rate-limit между тестами
        self.user = User.objects.create_user(email='char@example.com', password=PASSWORD)
        self.user.email_verified = True
        self.user.save()
        self.client.login(email=self.user.email, password=PASSWORD)

    def _other_user(self, email):
        other = User.objects.create_user(email=email, password=PASSWORD)
        other.email_verified = True
        other.save()
        return other

    # --- Поиск и добавление через поиск ---------------------------------

    @mock.patch('accounts.views.get_client')
    def test_search_shows_candidates(self, mock_get_client):
        mock_get_client.return_value.search.return_value = {
            'players': [
                {'Id': 'abc123', 'Name': 'Hero', 'GuildName': 'TestGuild',
                 'AllianceName': '', 'KillFame': 100, 'DeathFame': 50},
                {'Id': 'def456', 'Name': 'Hero', 'GuildName': '',
                 'AllianceName': '', 'KillFame': 0, 'DeathFame': 0},
            ],
            'guilds': [],
        }
        response = self.client.post(
            reverse('accounts:add_character'), {'name': 'Hero'},
        )
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'accounts/character_search_results.html')
        self.assertContains(response, 'abc123')
        self.assertContains(response, 'TestGuild')
        mock_get_client.return_value.search.assert_called_once_with('Hero', 'EU')

    @mock.patch('accounts.views.get_client')
    def test_search_region_from_session(self, mock_get_client):
        """Регион поиска — из региона-контекста (сессия), не из формы."""
        mock_get_client.return_value.search.return_value = {'players': [], 'guilds': []}
        session = self.client.session
        session['gi_region'] = 'ASIA'
        session.save()
        self.client.post(reverse('accounts:add_character'), {'name': 'Hero'})
        mock_get_client.return_value.search.assert_called_once_with('Hero', 'ASIA')

    @mock.patch('accounts.views.get_client')
    def test_search_invalid_name_rejected(self, mock_get_client):
        response = self.client.post(
            reverse('accounts:add_character'), {'name': 'Герой'},
        )
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'accounts/character_search.html')
        self.assertIn('name', response.context['form'].errors)
        mock_get_client.assert_not_called()  # до API дело не доходит

    @mock.patch('accounts.views.get_client')
    def test_search_no_results(self, mock_get_client):
        mock_get_client.return_value.search.return_value = {'players': [], 'guilds': []}
        response = self.client.post(
            reverse('accounts:add_character'), {'name': 'Nobody'},
        )
        self.assertContains(response, 'Персонажи с таким именем не найдены')

    @mock.patch('accounts.views.get_client')
    def test_search_api_error_handled(self, mock_get_client):
        from albionapi.client import AlbionAPIError
        mock_get_client.return_value.search.side_effect = AlbionAPIError('timeout')
        response = self.client.post(
            reverse('accounts:add_character'), {'name': 'Hero'},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Ошибка поиска')

    # --- Выбор кандидата (создание unbe-linked) --------------------------

    def test_pick_creates_unbound_character(self):
        response = self.client.post(reverse('accounts:add_character_pick'), {
            'gi_player_id': 'abc123', 'name': 'Hero',
        })
        self.assertRedirects(response, reverse('home'))
        character = Character.objects.get(gi_player_id='abc123')
        self.assertEqual(character.name, 'Hero')
        self.assertIsNone(character.user)  # привязка — только после верификации
        self.assertEqual(character.requested_by, self.user)
        self.assertIsNone(character.guild)
        self.assertEqual(character.gi_kill_fame, 0)
        self.assertIsNone(character.lifetime_statistics)

    def test_pick_duplicate_gi_player_id(self):
        Character.objects.create(
            gi_player_id='abc123', name='Hero', requested_by=self.user,
        )
        response = self.client.post(reverse('accounts:add_character_pick'), {
            'gi_player_id': 'abc123', 'name': 'Hero',
        })
        self.assertRedirects(response, reverse('home'))
        self.assertEqual(Character.objects.filter(gi_player_id='abc123').count(), 1)
        # Строка не тронута: заявитель остался прежним
        character = Character.objects.get(gi_player_id='abc123')
        self.assertEqual(character.requested_by, self.user)

    def test_pick_race_integrity_error(self):
        # Гонка: параллельный запрос уже вставил того же персонажа
        with mock.patch.object(Character.objects, 'create', side_effect=IntegrityError):
            response = self.client.post(reverse('accounts:add_character_pick'), {
                'gi_player_id': 'race123', 'name': 'Hero',
            })
        self.assertRedirects(response, reverse('home'))
        self.assertEqual(Character.objects.filter(gi_player_id='race123').count(), 0)

    def test_pick_missing_data(self):
        response = self.client.post(reverse('accounts:add_character_pick'), {'name': 'Hero'})
        self.assertRedirects(response, reverse('accounts:add_character'))
        self.assertEqual(Character.objects.count(), 0)

    def test_pick_get_redirects_to_search(self):
        response = self.client.get(reverse('accounts:add_character_pick'))
        self.assertRedirects(response, reverse('accounts:add_character'))

    # --- Короткая цепь синка на шаге выбора (P1.3) ------------------------

    def test_pick_creates_guild_and_enqueues_sync(self):
        """Выбор кандидата с гильдией: Guild/Alliance из данных поиска + очередь."""
        from guilds.models import Alliance, Guild, SyncTask
        response = self.client.post(reverse('accounts:add_character_pick'), {
            'gi_player_id': 'abc123', 'name': 'Hero',
            'guild_id': 'g1', 'guild_name': 'TestGuild',
            'alliance_id': 'a1', 'alliance_name': 'Oops',
            'region': 'EU',
        })
        self.assertRedirects(response, reverse('home'))
        self.assertTrue(Character.objects.filter(gi_player_id='abc123').exists())
        guild = Guild.objects.get(gi_id='g1')
        self.assertEqual(guild.gi_name, 'TestGuild')
        self.assertEqual(guild.alliance.gi_id, 'a1')
        self.assertEqual(guild.alliance.gi_name, 'Oops')
        self.assertIsNone(guild.last_synced_at)  # полная синк-ция — из воркера
        task = SyncTask.objects.get(
            entity_type=SyncTask.EntityType.GUILD, gi_id='g1',
        )
        self.assertEqual(task.status, SyncTask.Status.PENDING)

    def test_pick_invalid_region_falls_back_to_eu(self):
        from guilds.models import Guild, Region
        self.client.post(reverse('accounts:add_character_pick'), {
            'gi_player_id': 'abc123', 'name': 'Hero',
            'guild_id': 'g1', 'guild_name': 'TestGuild', 'region': 'MARS',
        })
        self.assertEqual(Guild.objects.get(gi_id='g1').region, Region.EU)

    def test_pick_without_guild_data_no_sync(self):
        """Кандидат без гильдии: только персонаж, без очереди."""
        from guilds.models import Guild, SyncTask
        self.client.post(reverse('accounts:add_character_pick'), {
            'gi_player_id': 'abc123', 'name': 'Hero',
        })
        self.assertEqual(Guild.objects.count(), 0)
        self.assertEqual(SyncTask.objects.count(), 0)

    @mock.patch('accounts.views.ensure_guild_from_search')
    def test_pick_guild_sync_failure_non_fatal(self, mock_ensure):
        """Сбой короткой цепи не блокирует добавление персонажа."""
        mock_ensure.side_effect = RuntimeError('boom')
        response = self.client.post(reverse('accounts:add_character_pick'), {
            'gi_player_id': 'abc123', 'name': 'Hero',
            'guild_id': 'g1', 'guild_name': 'TestGuild',
        })
        self.assertRedirects(response, reverse('home'))
        self.assertTrue(Character.objects.filter(gi_player_id='abc123').exists())

    @mock.patch('accounts.views.get_client')
    def test_search_results_render_guild_hidden_fields(self, mock_get_client):
        """Шаг выбора: гильдия/альянс/регион уходят в hidden-полях формы."""
        mock_get_client.return_value.search.return_value = {
            'players': [
                {'Id': 'abc123', 'Name': 'Hero', 'GuildId': 'g1',
                 'GuildName': 'TestGuild', 'AllianceId': 'a1',
                 'AllianceName': 'Oops'},
                {'Id': 'def456', 'Name': 'Hero', 'GuildId': None,
                 'GuildName': None, 'AllianceId': None, 'AllianceName': None},
            ],
            'guilds': [],
        }
        response = self.client.post(
            reverse('accounts:add_character'), {'name': 'Hero'},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="guild_id" value="g1"')
        self.assertContains(response, 'name="alliance_id" value="a1"')
        self.assertContains(response, 'name="region" value="EU"')
        # None рендерится пустой строкой (не 'None')
        self.assertContains(response, 'name="guild_id" value=""')

    # --- Модель ----------------------------------------------------------

    def test_unique_constraint_per_user(self):
        Character.objects.create(user=self.user, name='Dup')
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Character.objects.create(user=self.user, name='Dup')

    # --- Карточка персонажа ------------------------------------------------

    def test_detail_does_not_wipe_stats(self):
        """Регрессия баги 0.3: открытие страницы не должно затырать данные дефолтами."""
        from guilds.models import Alliance, Guild
        alliance = Alliance.objects.create(gi_id='al1', gi_name='TestAlliance')
        guild = Guild.objects.create(gi_id='g1', gi_name='TestGuild', alliance=alliance)
        character = Character.objects.create(
            user=self.user, name='Hero', gi_player_id='abc123', guild=guild,
            gi_kill_fame=12345, gi_death_fame=678,
            last_synced_at=timezone.now(),
            lifetime_statistics={'PvE': {'Total': 999}, 'Timestamp': '2026-12-20T00:00:00Z'},
        )
        response = self.client.get(reverse('accounts:character_detail', args=['Hero']))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'TestGuild')
        self.assertContains(response, 'TestAlliance')
        character.refresh_from_db()
        self.assertEqual(character.gi_kill_fame, 12345)
        self.assertEqual(character.gi_death_fame, 678)
        self.assertEqual(character.fame_ratio, Decimal('18.21'))
        self.assertEqual(character.lifetime_statistics['PvE']['Total'], 999)

    def test_fame_ratio_computed_on_the_fly(self):
        """Ratio считается на лету: kill/death; нулевые смерти → знаменатель 1;
        до первой синхронизации — None («—»). Регрессия бага 01.01.2027
        (FameRatio=1.5M ронял Decimal(4,2))."""
        extreme = Character.objects.create(
            user=self.user, name='Extreme', gi_player_id='p1',
            gi_kill_fame=149606, gi_death_fame=0,
            last_synced_at=timezone.now(),
        )
        self.assertEqual(extreme.fame_ratio, Decimal('149606.00'))
        normal = Character.objects.create(
            user=self.user, name='Normal', gi_player_id='p2',
            gi_kill_fame=12345, gi_death_fame=678,
            last_synced_at=timezone.now(),
        )
        self.assertEqual(normal.fame_ratio, Decimal('18.21'))
        unsynced = Character.objects.create(user=self.user, name='Fresh')
        self.assertIsNone(unsynced.fame_ratio)

    def test_detail_only_owner_and_requester(self):
        """Чужие персонажи не видны: ни владельцу чужого, ни заявителю чужой заявки."""
        other = self._other_user('other@example.com')
        Character.objects.create(user=other, name='Secret')
        Character.objects.create(requested_by=other, name='Pending')
        response = self.client.get(reverse('accounts:character_detail', args=['Secret']))
        self.assertRedirects(response, reverse('home'))
        response = self.client.get(reverse('accounts:character_detail', args=['Pending']))
        self.assertRedirects(response, reverse('home'))

    def test_detail_prefers_bound_character(self):
        """При одинаковых именах приоритет у привязанной записи."""
        Character.objects.create(requested_by=self.user, name='Hero', gi_player_id='pending1')
        bound = Character.objects.create(user=self.user, name='Hero', gi_player_id='bound1')
        response = self.client.get(reverse('accounts:character_detail', args=['Hero']))
        self.assertEqual(response.context['character'], bound)

    # --- Удаление / отмена заявки ------------------------------------------

    def test_delete_character(self):
        character = Character.objects.create(
            user=self.user, name='Hero', gi_player_id='abc123',
        )
        response = self.client.post(
            reverse('accounts:delete_character', args=['Hero']),
        )
        self.assertRedirects(response, reverse('home'))
        self.assertFalse(Character.objects.filter(id=character.id).exists())

    def test_delete_unbound_cancels_request(self):
        """Удаление unbe-linked персонажа = отмена заявки (вариант b)."""
        character = Character.objects.create(
            requested_by=self.user, name='Hero', gi_player_id='abc123',
        )
        response = self.client.post(
            reverse('accounts:delete_character', args=['Hero']),
        )
        self.assertRedirects(response, reverse('home'))
        self.assertFalse(Character.objects.filter(id=character.id).exists())

    def test_delete_other_characters_forbidden(self):
        other = self._other_user('other@example.com')
        character = Character.objects.create(user=other, name='Secret')
        response = self.client.post(
            reverse('accounts:delete_character', args=['Secret']),
        )
        self.assertRedirects(response, reverse('home'))
        self.assertTrue(Character.objects.filter(id=character.id).exists())

    # --- Главная -----------------------------------------------------------

    def test_home_lists_bound_and_pending(self):
        Character.objects.create(user=self.user, name='Bound', gi_player_id='b1')
        Character.objects.create(requested_by=self.user, name='Pending', gi_player_id='p1')
        other = self._other_user('other@example.com')
        Character.objects.create(user=other, name='Stranger', gi_player_id='s1')
        response = self.client.get(reverse('home'))
        self.assertContains(response, 'Bound')
        self.assertContains(response, 'Pending')
        self.assertContains(response, 'Ожидают верификации')
        self.assertNotContains(response, 'Stranger')


class CharacterModelTests(TestCase):
    """Модель Character: уникальность gi_player_id, SET_NULL-семантика."""

    def setUp(self):
        self.user = User.objects.create_user(email='model@example.com', password=PASSWORD)
        self.user.email_verified = True
        self.user.save()

    def test_gi_player_id_unique(self):
        Character.objects.create(gi_player_id='dup1', name='Hero')
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Character.objects.create(gi_player_id='dup1', name='Hero2')

    def test_multiple_null_gi_player_ids_allowed(self):
        """NULL в уникальном индексе PostgreSQL не конфликтует."""
        Character.objects.create(name='Ghost1')
        Character.objects.create(name='Ghost2')
        self.assertEqual(Character.objects.filter(gi_player_id=None).count(), 2)

    def test_user_deletion_unbinds_character(self):
        """Удаление аккаунта = принудительный разбинд (SET_NULL), строка живёт."""
        character = Character.objects.create(
            user=self.user, name='Hero', gi_player_id='abc123',
        )
        self.user.delete()
        character.refresh_from_db()
        self.assertIsNone(character.user)
        self.assertTrue(Character.objects.filter(id=character.id).exists())

    def test_requester_deletion_keeps_character(self):
        character = Character.objects.create(
            requested_by=self.user, name='Hero', gi_player_id='abc123',
        )
        self.user.delete()
        character.refresh_from_db()
        self.assertIsNone(character.requested_by)
        self.assertTrue(Character.objects.filter(id=character.id).exists())

    def test_guild_deletion_unbinds_character(self):
        from guilds.models import Guild
        guild = Guild.objects.create(gi_id='g1', gi_name='TestGuild')
        character = Character.objects.create(user=self.user, name='Hero', guild=guild)
        guild.delete()
        character.refresh_from_db()
        self.assertIsNone(character.guild)
        self.assertTrue(Character.objects.filter(id=character.id).exists())


class CharacterRoleTests(TestCase):
    """Character.role: NULL = рекрут, назначение роли, SET_NULL-семантика."""

    def setUp(self):
        from guilds.models import Guild, GuildRole
        self.GuildRole = GuildRole
        self.guild = Guild.objects.create(gi_id='g1', gi_name='TestGuild')

    def test_role_null_by_default(self):
        """Рекрут — NULL-роль, строки БД не требует."""
        character = Character.objects.create(name='Recruit')
        self.assertIsNone(character.role)

    def test_assign_role_and_reverse_relation(self):
        role = self.GuildRole.objects.create(guild=self.guild, name='Офицер')
        character = Character.objects.create(name='Hero', guild=self.guild, role=role)
        self.assertEqual(character.role, role)
        self.assertSequenceEqual(list(role.characters.all()), [character])

    def test_role_deletion_unbinds_character(self):
        """Удаление роли = понижение до рекрута (SET_NULL), персонаж живёт."""
        role = self.GuildRole.objects.create(guild=self.guild, name='Офицер')
        character = Character.objects.create(name='Hero', guild=self.guild, role=role)
        role.delete()
        character.refresh_from_db()
        self.assertIsNone(character.role)
        self.assertTrue(Character.objects.filter(id=character.id).exists())

    def test_guild_deletion_cascades_role_and_unbinds_character(self):
        """Удаление гильдии: роли CASCADE, персонаж разбиндится (SET_NULL)."""
        role = self.GuildRole.objects.create(guild=self.guild, name='Офицер')
        character = Character.objects.create(name='Hero', guild=self.guild, role=role)
        self.guild.delete()
        character.refresh_from_db()
        self.assertIsNone(character.guild)
        self.assertIsNone(character.role)
        self.assertFalse(self.GuildRole.objects.filter(pk=role.pk).exists())


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class CodeInputRateLimitTests(TestCase):
    """Защита от подбора 6-значных кодов (баг 0.5): лимит попыток → блокировка."""

    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        self.user = User.objects.create_user(email='limit@example.com', password=PASSWORD)
        self.user.email_verified = False
        self.user.save()
        from .utils import send_verification_email
        send_verification_email(self.user)
        session = self.client.session
        session['verify_email'] = self.user.email
        session.save()

    def test_blocked_after_limit_failed_attempts(self):
        wrong = '000000' if self.user.verification_code != '000000' else '111111'
        for _ in range(CODE_ATTEMPTS_LIMIT):
            self.client.post(reverse('accounts:verify_email'), {'code': wrong})

        # Даже верный код не принимается после исчерпания лимита
        response = self.client.post(
            reverse('accounts:verify_email'), {'code': self.user.verification_code},
        )
        self.assertContains(response, 'Превышено число попыток ввода кода')
        self.user.refresh_from_db()
        self.assertFalse(self.user.email_verified)

    def test_success_clears_attempts(self):
        from django.core.cache import cache
        wrong = '000000' if self.user.verification_code != '000000' else '111111'
        for _ in range(CODE_ATTEMPTS_LIMIT - 1):
            self.client.post(reverse('accounts:verify_email'), {'code': wrong})

        response = self.client.post(
            reverse('accounts:verify_email'), {'code': self.user.verification_code},
        )
        self.assertContains(response, 'Электронная почта успешно подтверждена')

        # Счётчик попыток сброшен
        from django.conf import settings as django_settings
        key = f'code_attempts:verify_email:127.0.0.1'
        self.assertIsNone(cache.get(key))