"""Клиент gameinfo: три хоста по регионам, поиск и карточка персонажа.

Минимальный адаптер (батч Character, часть плана п. 1.2): без кэша и
ретраев; сетевые ошибки и не-200 ответы поднимаются как `AlbionAPIError`,
чтобы вьюхи показывали пользователю понятное сообщение, а не падали.
"""

from urllib.parse import quote

import requests

# Ключи совпадают со значениями guilds.models.Region (EU / AMERICAS / ASIA).
HOSTS = {
    'EU': 'https://gameinfo-ams.albiononline.com/api/gameinfo',
    'AMERICAS': 'https://gameinfo.albiononline.com/api/gameinfo',
    'ASIA': 'https://gameinfo-sgp.albiononline.com/api/gameinfo',
}

DEFAULT_TIMEOUT = 10  # секунд


class AlbionAPIError(Exception):
    """gameinfo недоступен или вернул ошибку."""


class GameinfoClient:
    """Минимальный клиент gameinfo.

    Методы возвращают разобранный JSON; при недоступности или ошибке
    ответа поднимается `AlbionAPIError`. `session` можно подменить в тестах.
    """

    def __init__(self, timeout=DEFAULT_TIMEOUT, session=None):
        self.timeout = timeout
        self._session = session or requests.Session()

    def _get(self, region, path):
        host = HOSTS.get(region)
        if host is None:
            raise AlbionAPIError(f'Неизвестный регион: {region!r}')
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
        записей, включая однофамильцев-гостов (выбор кандидата делает
        пользователь, сервер не угадывает).
        """
        return self._get(region, f'/search?q={quote(query)}')

    def player(self, player_id, region):
        """Карточка персонажа (GET /players/{id})."""
        return self._get(region, f'/players/{player_id}')