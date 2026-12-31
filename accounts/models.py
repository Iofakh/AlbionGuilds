import uuid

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
    """Персонаж пользователя в игре Albion Online.

    Имя персонажа указывается строго латиницей. Подключение персонажа
    требует подтверждения владения шестизначным кодом.
    """

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='characters',
        verbose_name='Владелец',
    )
    name = models.CharField(
        'Имя персонажа',
        max_length=32,
        help_text='Имя персонажа (только латиница).',
    )
    verification_code = models.CharField(
        'Код подтверждения',
        max_length=6,
        blank=True,
        default='',
        help_text='Шестизначный код подтверждения владения персонажем.',
    )
    verification_code_created_at = models.DateTimeField(
        'Дата создания кода подтверждения',
        null=True,
        blank=True,
        help_text='Время создания кода подтверждения владения персонажем.',
    )
    confirmed = models.BooleanField(
        'Подтверждён',
        default=False,
        help_text='Указывает, подтверждено ли владение персонажем.',
    )
    date_joined = models.DateTimeField('Дата добавления', auto_now_add=True)

    # Статистика Fame (заполняется при обращении к внешнему API)
    fame_pve = models.BigIntegerField('Fame PvE', default=0)
    fame_pvp = models.BigIntegerField('Fame PvP', default=0)
    fame_gathering = models.BigIntegerField('Fame Gathering', default=0)
    fame_crafting = models.BigIntegerField('Fame Crafting', default=0)

    # Социальная информация (заполняется при обращении к внешнему API)
    guild = models.CharField(
        'Гильдия',
        max_length=64,
        default='AnyGuild',
        help_text='Название гильдии персонажа.',
    )
    alliance = models.CharField(
        'Альянс',
        max_length=64,
        default='AnyAlliance',
        help_text='Название альянса персонажа.',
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

    @staticmethod
    def generate_verification_code():
        """Генерирует шестизначный код подтверждения."""
        import secrets
        return f'{secrets.randbelow(1000000):06d}'
