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