"""Тесты аккаунт-флоу: регистрация, верификация, вход, пароли, персонажи,
защита от подбора кодов.

Покрывает чек-лист фазы 0 (пункт 0.8) плана ao/PLAN.md.
"""

import tempfile
from datetime import timedelta
from pathlib import Path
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
    """Персонажи: добавление, подтверждение, детальная, удаление.

    Коды подтверждения владения пишутся в файлы (эмуляция игрового канала);
    в тестах каталог.characters подменяется временным, чтобы не мусорить в репозитории.
    """

    def setUp(self):
        self.user = User.objects.create_user(email='char@example.com', password=PASSWORD)
        self.user.email_verified = True
        self.user.save()
        self.client.login(email=self.user.email, password=PASSWORD)

        self.tmpdir = tempfile.TemporaryDirectory()
        patcher = mock.patch('accounts.utils.CHARACTERS_DIR', Path(self.tmpdir.name))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmpdir.cleanup)

    def test_add_character_creates_unconfirmed(self):
        response = self.client.post(reverse('accounts:add_character'), {'name': 'Hero'})
        self.assertRedirects(response, reverse('accounts:confirm_character'))
        character = Character.objects.get(user=self.user, name='Hero')
        self.assertFalse(character.confirmed)
        self.assertTrue(character.verification_code)
        self.assertEqual(self.client.session['confirm_character_id'], character.id)

    def test_add_duplicate_name_rejected(self):
        self.client.post(reverse('accounts:add_character'), {'name': 'Hero'})
        response = self.client.post(reverse('accounts:add_character'), {'name': 'Hero'})
        self.assertContains(response, 'уже есть персонаж')
        self.assertEqual(Character.objects.filter(user=self.user, name='Hero').count(), 1)

    def test_unique_constraint_per_user(self):
        Character.objects.create(user=self.user, name='Dup')
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Character.objects.create(user=self.user, name='Dup')

    def test_confirm_character(self):
        self.client.post(reverse('accounts:add_character'), {'name': 'Hero'})
        character = Character.objects.get(user=self.user, name='Hero')
        response = self.client.post(
            reverse('accounts:confirm_character'), {'code': character.verification_code},
        )
        self.assertRedirects(response, reverse('home'))
        character.refresh_from_db()
        self.assertTrue(character.confirmed)
        self.assertNotIn('confirm_character_id', self.client.session)

    def test_detail_does_not_wipe_stats(self):
        """Регрессия баги 0.3: открытие страницы не должно затырать данные дефолтами."""
        character = Character.objects.create(
            user=self.user, name='Hero', confirmed=True,
            fame_pvp=12345, guild='TestGuild', alliance='TestAlliance',
        )
        response = self.client.get(reverse('accounts:character_detail', args=['Hero']))
        self.assertEqual(response.status_code, 200)
        character.refresh_from_db()
        self.assertEqual(character.fame_pvp, 12345)
        self.assertEqual(character.guild, 'TestGuild')
        self.assertEqual(character.alliance, 'TestAlliance')

    def test_delete_character(self):
        character = Character.objects.create(user=self.user, name='Hero', confirmed=True)
        response = self.client.post(
            reverse('accounts:delete_character', args=['Hero']),
        )
        self.assertRedirects(response, reverse('home'))
        self.assertFalse(Character.objects.filter(id=character.id).exists())

    def test_home_lists_only_confirmed(self):
        Character.objects.create(user=self.user, name='Confirmed', confirmed=True)
        Character.objects.create(user=self.user, name='Unconfirmed', confirmed=False)
        response = self.client.get(reverse('home'))
        self.assertContains(response, 'Confirmed')
        self.assertNotContains(response, 'Unconfirmed')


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