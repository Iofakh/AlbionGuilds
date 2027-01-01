"""Клиент gameinfo: три хоста по регионам, поиск, карточки, троттлер.

Минимальный адаптер (батч Character, часть плана п. 1.2): без кэша и
ретраев (кэш ответов — в сервисном слое `guilds.sync`); сетевые ошибки и
не-200 ответы поднимаются как `AlbionAPIError`, чтобы вьюхи показывали
пользователю понятное сообщение, а не падали.

Троттлер (решение 01.01.2027, цепной синк P1.3): жёсткий лимит — 1 запрос
в `THROTTLE_INTERVAL` секунд на хост. Окно — в общем кэше (`cache.add`),
общем для веб-процесса и воркера синка.
"""

import time
from urllib.parse import quote

import requests
from django.core.cache import cache

# Ключи совпадают со значениями guilds.models.Region (EU / AMERICAS / ASIA).
HOSTS = {
    'EU': 'https://gameinfo-ams.albiononline.com/api/gameinfo',
    'AMERICAS': 'https://gameinfo.albiononline.com/api/gameinfo',
    'ASIA': 'https://gameinfo-sgp.albiononline.com/api/gameinfo',
}

DEFAULT_TIMEOUT = 10  # секунд
THROTTLE_INTERVAL = 5.0   # жёсткий лимит: 1 запрос / 5 с на хост
THROTTLE_POLL = 0.25      # интервал перепроверки окна при ожидании
THROTTLE_MAX_WAIT = 30.0  # максимум ожидания окна (секунды)


class AlbionAPIError(Exception):
    """gameinfo недоступен или вернул ошибку."""


class GameinfoClient:
    """Минимальный клиент gameinfo.

    Методы возвращают разобранный JSON; при недоступности или ошибке
    ответа поднимается `AlbionAPIError`. `session` можно подменить в тестах;
    `throttle_interval=0` отключает троттлер (тесты).
    """

    def __init__(self, timeout=DEFAULT_TIMEOUT, session=None,
                 throttle_interval=THROTTLE_INTERVAL):
        self.timeout = timeout
        self.throttle_interval = throttle_interval
        self._session = session or requests.Session()

    def _throttle(self, region):
        """Жёсткий лимит: не более одного запроса в throttle_interval секунд
        на хост. Окно — в общем кэше: первый занявший окно (`cache.add`)
        проходит, остальные ждут освобождения. После THROTTLE_MAX_WAIT секунд
        — ошибка (веб-запрос не должен ждать вечно).
        """
        if self.throttle_interval <= 0:
            return
        key = f'gi:window:{region}'
        deadline = time.monotonic() + THROTTLE_MAX_WAIT
        while not cache.add(key, True, self.throttle_interval):
            if time.monotonic() > deadline:
                raise AlbionAPIError(
                    f'gameinfo: превышено время ожидания окна троттлера '
                    f'(регион {region})'
                )
            time.sleep(THROTTLE_POLL)

    def _get(self, region, path):
        host = HOSTS.get(region)
        if host is None:
            raise AlbionAPIError(f'Неизвестный регион: {region!r}')
        self._throttle(region)
        url = f'{host}{path}'
        try:
            response = self._session.get(url, timeout=self.timeout)
        except requests.RequestException as exc:
            raise AlbionAPIError(f'gameinfo недоступен (регион {region}): {exc}') from exc
        if response.status_code != 200:
            raise AlbionAPIError(
                f'gameinfo вернул {response.status_code} на {path} (регион {region})'
            )
        try:
            return response.json()
        except ValueError as exc:
            raise AlbionAPIError(f'gameinfo вернул некорректный JSON на {path}') from exc

    def search(self, query, region):
        """Поиск игроков и гильдий по имени (GET /search?q=).

        Возвращает {'players': [...], 'guilds': [...]}; players — до 10
        записей, включая однофамильцев-гостей (выбор кандидата делает
        пользователь, сервер не угадывает).
        """
        return self._get(region, f'/search?q={quote(query)}')

    def player(self, player_id, region):
        """Карточка персонажа (GET /players/{id})."""
        return self._get(region, f'/players/{player_id}')

    def guild(self, guild_id, region):
        """Карточка гильдии (GET /guilds/{id})."""
        return self._get(region, f'/guilds/{guild_id}')

    def members(self, guild_id, region):
        """Ростер гильдии (GET /guilds/{id}/members) — один список, без пагинации."""
        return self._get(region, f'/guilds/{guild_id}/members')

    def alliance(self, alliance_id, region):
        """Карточка альянса (GET /alliances/{id})."""
        return self._get(region, f'/alliances/{alliance_id}')