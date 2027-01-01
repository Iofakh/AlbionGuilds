"""Контракт адаптера gameinfo (п. 1.2, дизайн утверждён 01.01.2027).

`GameinfoAPI` — ABC с пятью методами gameinfo; `AlbionAPIError` — единственное
исключение адаптера (вьюхи показывают понятное сообщение, а не падают).

Runtime-проверок `isinstance` в коде нет намеренно: вьюхи и синк работают
через duck typing, поэтому мок-клиенты в тестах (`mock.Mock()`) продолжают
работать без наследования от ABC.
"""

from abc import ABC, abstractmethod


class AlbionAPIError(Exception):
    """gameinfo недоступен или вернул ошибку."""


class GameinfoAPI(ABC):
    """Контракт клиента gameinfo: пять методов, регион явно в аргументах."""

    @abstractmethod
    def search(self, query, region):
        """Поиск игроков и гильдий по имени (GET /search?q=)."""

    @abstractmethod
    def player(self, player_id, region):
        """Карточка персонажа (GET /players/{id})."""

    @abstractmethod
    def guild(self, guild_id, region):
        """Карточка гильдии (GET /guilds/{id})."""

    @abstractmethod
    def members(self, guild_id, region):
        """Ростер гильдии (GET /guilds/{id}/members)."""

    @abstractmethod
    def alliance(self, alliance_id, region):
        """Карточка альянса (GET /alliances/{id})."""