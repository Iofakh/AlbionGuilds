from django.db import models


class Region(models.TextChoices):
    """Игровые сервера (регионы) Albion Online."""

    EU = 'EU', 'Europe (AMS)'
    AMERICAS = 'AMERICAS', 'Americas'
    ASIA = 'ASIA', 'Asia (SGP)'


class Alliance(models.Model):
    """Альянс гильдий. Все поля — снимки из gameinfo."""

    gi_id = models.CharField('Gameinfo Id', max_length=32, unique=True)
    gi_name = models.CharField('Название', max_length=128, blank=True, default='')
    gi_tag = models.CharField('Тег', max_length=16, blank=True, default='')

    class Meta:
        verbose_name = 'Альянс'
        verbose_name_plural = 'Альянсы'
        ordering = ['gi_name']

    def __str__(self):
        return f'[{self.gi_tag}] {self.gi_name}' if self.gi_tag else self.gi_name


class Guild(models.Model):
    """Гильдия. Поля gi_* — снимки из gameinfo; остальное — данные сайта."""

    gi_id = models.CharField('Gameinfo Id', max_length=32, unique=True)
    gi_name = models.CharField('Название', max_length=128)
    gi_founder_name = models.CharField(
        'Основатель (снимок API)', max_length=64, blank=True, default=''
    )
    alliance = models.ForeignKey(
        Alliance,
        verbose_name='Альянс',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='guilds',
    )
    leader = models.ForeignKey(
        'accounts.Character',
        verbose_name='Глава',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='led_guilds',
        help_text='Источник истины о главе гильдии.',
    )
    region = models.CharField(
        'Регион', max_length=8, choices=Region.choices, default=Region.EU
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    last_synced_at = models.DateTimeField(
        'Последняя синхронизация', null=True, blank=True
    )

    class Meta:
        verbose_name = 'Гильдия'
        verbose_name_plural = 'Гильдии'
        ordering = ['gi_name']
        constraints = [
            models.UniqueConstraint(
                fields=['gi_name', 'region'], name='unique_guild_name_region'
            ),
        ]

    def __str__(self):
        return f'{self.gi_name} [{self.region}]'

    def create_base_roles(self):
        """Создаёт базовые строки ролей гильдии (идемпотентно).

        Пока только «глава»: рекрут — это NULL-роль, строки не требует.
        Базовые роли нередактируемы; кастомные роли добавляет глава.
        """
        self.roles.get_or_create(name='Глава', defaults={'is_leader': True})


class GuildRole(models.Model):
    """Роль в гильдии.

    Кастомные роли — ярлыки без прав (права отложены на фазы 2–3).
    Строка роли «глава» (`is_leader=True`) — маркер ранга для единообразного
    ростера; источник истины о главе — `Guild.leader`. Ровно одна роль-глава
    на гильдию (констрейнт). Рекрут строки не имеет: `Character.role=NULL`.
    """

    guild = models.ForeignKey(
        Guild,
        verbose_name='Гильдия',
        on_delete=models.CASCADE,
        related_name='roles',
    )
    name = models.CharField('Название', max_length=32)
    is_leader = models.BooleanField('Роль главы', default=False)

    class Meta:
        verbose_name = 'Роль'
        verbose_name_plural = 'Роли'
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(
                fields=['guild', 'name'], name='unique_role_name_per_guild'
            ),
            models.UniqueConstraint(
                fields=['guild'],
                condition=models.Q(is_leader=True),
                name='unique_leader_role_per_guild',
            ),
        ]

    def __str__(self):
        return self.name