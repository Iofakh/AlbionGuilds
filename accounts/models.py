import uuid
from decimal import Decimal

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.models import PermissionsMixin
from django.db import models


class UserManager(BaseUserManager):
    """Менеджер пользователей без поля username."""

    use_in_migrations = True

    def _create_user(self, email, password, **extra_fields):
        """Создаёт и сохраняет пользователя с указанным email и паролем."""
        if not email:
            raise ValueError('Необходимо указать адрес электронной почты.')
        email = self.normalize_email(email)
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra_fields):
        """Создаёт обычного пользователя."""
        extra_fields.setdefault('is_staff', False)
        extra_fields.setdefault('is_superuser', False)
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email, password=None, **extra_fields):
        """Создаёт суперпользователя."""
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        extra_fields.setdefault('email_verified', True)

        if extra_fields.get('is_staff') is not True:
            raise ValueError('Суперпользователь должен иметь is_staff=True.')
        if extra_fields.get('is_superuser') is not True:
            raise ValueError('Суперпользователь должен иметь is_superuser=True.')

        return self._create_user(email, password, **extra_fields)


class User(AbstractBaseUser, PermissionsMixin):
    """
    Кастомная модель пользователя.

    Аутентификация выполняется по адресу электронной почты.
    Вместо username используется внутренний идентификатор internal_id,
    по которому можно связывать записи других таблиц с пользователем.
    """

    internal_id = models.UUIDField(
        'Внутренний идентификатор',
        default=uuid.uuid4,
        editable=False,
        unique=True,
        help_text='Внутренний идентификатор пользователя для связывания записей.',
    )
    email = models.EmailField(
        'Адрес электронной почты',
        unique=True,
        error_messages={
            'unique': 'Пользователь с таким адресом электронной почты уже существует.',
        },
    )
    email_verified = models.BooleanField(
        'Почта подтверждена',
        default=False,
        help_text='Указывает, подтвердил ли пользователь свой адрес электронной почты.',
    )
    verification_code = models.CharField(
        'Код подтверждения',
        max_length=6,
        blank=True,
        default='',
        help_text='Шестизначный код для подтверждения электронной почты.',
    )
    verification_code_created_at = models.DateTimeField(
        'Дата создания кода подтверждения',
        null=True,
        blank=True,
        help_text='Время отправки кода подтверждения для контроля срока его действия.',
    )
    password_reset_code = models.CharField(
        'Код сброса пароля',
        max_length=6,
        blank=True,
        default='',
        help_text='Шестизначный код для сброса пароля.',
    )
    password_reset_code_created_at = models.DateTimeField(
        'Дата создания кода сброса пароля',
        null=True,
        blank=True,
        help_text='Время отправки кода сброса пароля для контроля срока его действия.',
    )
    is_staff = models.BooleanField(
        'Статус персонала',
        default=False,
        help_text='Определяет, может ли пользователь войти в админ-панель.',
    )
    is_active = models.BooleanField(
        'Активен',
        default=True,
        help_text='Определяет, может ли пользователь входить в систему.',
    )
    date_joined = models.DateTimeField('Дата регистрации', auto_now_add=True)

    objects = UserManager()

    # Аутентификация происходит по адресу электронной почты
    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = []

    class Meta:
        verbose_name = 'Пользователь'
        verbose_name_plural = 'Пользователи'

    def __str__(self):
        return self.email

    @staticmethod
    def generate_verification_code():
        """Генерирует шестизначный код подтверждения."""
        import secrets
        return f'{secrets.randbelow(1000000):06d}'


class Character(models.Model):
    """Персонаж в игре Albion Online.

    Персонажи создаются из данных gameinfo: при синхронизации ростера гильдии
    или через поиск при добавлении персонажа на сайте. Привязка к аккаунту
    пользователя (`user`) происходит только после верификации владения
    (игровая почта); до этого персонаж не привязан (`user=NULL`).
    `requested_by` — лишь заявитель, прав не даёт.
    """

    user = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='characters',
        verbose_name='Владелец',
    )
    requested_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='requested_characters',
        verbose_name='Заявитель',
        help_text='Пользователь, добавивший персонажа через поиск. Не привязка.',
    )
    gi_player_id = models.CharField(
        'Gameinfo Id',
        max_length=32,
        unique=True,
        null=True,
        blank=True,
        help_text='Идентификатор персонажа в gameinfo (ключ синхронизации).',
    )
    name = models.CharField(
        'Имя персонажа',
        max_length=32,
        help_text='Имя персонажа (только латиница).',
    )
    guild = models.ForeignKey(
        'guilds.Guild',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='members',
        verbose_name='Гильдия',
    )
    role = models.ForeignKey(
        'guilds.GuildRole',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='characters',
        verbose_name='Роль',
        help_text='Роль в гильдии; NULL = рекрут.',
    )
    date_joined = models.DateTimeField('Дата добавления', auto_now_add=True)

    # Снимки Fame из gameinfo (заполняются при синхронизации)
    gi_kill_fame = models.BigIntegerField('Kill Fame (снимок API)', default=0)
    gi_death_fame = models.BigIntegerField('Death Fame (снимок API)', default=0)
    lifetime_statistics = models.JSONField(
        'Lifetime-статистика (снимок API)',
        null=True,
        blank=True,
        help_text='LifetimeStatistics из gameinfo (включает Timestamp снимка).',
    )
    last_synced_at = models.DateTimeField(
        'Последняя синхронизация', null=True, blank=True,
        help_text='Кап-интервал обновления снимка — 10 минут.',
    )

    class Meta:
        verbose_name = 'Персонаж'
        verbose_name_plural = 'Персонажи'
        ordering = ['date_joined']
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'name'],
                name='unique_character_name_per_user',
            ),
        ]

    def __str__(self):
        return self.name

    @property
    def fame_ratio(self):
        """Kill Fame / Death Fame — считается на лету, в БД не хранится.

        Проверено на 1257 живых записях ростера: FameRatio от gameinfo
        совпадает с KillFame/DeathFame во всех случаях при DeathFame > 0,
        так что колонка была бы дублем производных данных.

        При нулевых смертях знаменатель приравнивается к 1 (решение
        01.01.2027): gameinfo при DeathFame=0 отдаёт собственную
        undocumented-конвенцию (пример: 1 496 059,98 при 149 606 киллов),
        её не воспроизводим — считаем честно от 1.

        До первой синхронизации (last_synced_at is None) — None,
        шаблон показывает «—».
        """
        if self.last_synced_at is None:
            return None
        death_fame = self.gi_death_fame or 0
        if death_fame <= 0:
            death_fame = 1
        return (Decimal(self.gi_kill_fame or 0) / Decimal(death_fame)).quantize(
            Decimal('0.01'),
        )
