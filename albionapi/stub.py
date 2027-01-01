"""Заглушка gameinfo: in-memory фикстуры из живых снимков (п. 1.2).

Фикстуры — `fixtures/gameinfo-eu.json`: 24 сырых ответа gameinfo EU,
снятые 01.01.2027 при живом прогоне цепного синка (персонажи BURbon,
Iofakh, Nakh): карточки и ростеры 11 гильдий, карточки 2 альянсов.

Назначение — разработка без обращения к боевому API (`ALBIONAPI_STUB=1`)
и детерминированные тесты. Fault-injection намеренно нет: заглушка для
детерминированности, не для хаоса.

Ограничения (честные и явные):
- данные только региона EU; другой регион — `AlbionAPIError`;
- фикстур `search`/`player` нет (живой прогон их не снимал) — метод
  отвечает понятной ошибкой, а не выдуманными данными;
- ответ — тот же объект в памяти: вызывающий код не должен его мутировать.
"""

import json
from pathlib import Path

from .base import AlbionAPIError, GameinfoAPI

FIXTURES_PATH = Path(__file__).parent / 'fixtures' / 'gameinfo-eu.json'


class StubGameinfoClient(GameinfoAPI):
    """Клиент-заглушка gameinfo: отвечает фикстурами из живых снимков."""

    def __init__(self, fixtures_path=FIXTURES_PATH):
        self._fixtures = json.loads(Path(fixtures_path).read_text(encoding='utf-8'))
        self._region = self._fixtures['region']

    def _lookup(self, kind, gi_id, region, name):
        if region != self._region:
            raise AlbionAPIError(
                f'gameinfo-заглушка: фикстуры только региона {self._region}, '
                f'запрошен {region!r}'
            )
        try:
            return self._fixtures[kind][gi_id]
        except KeyError:
            raise AlbionAPIError(
                f'gameinfo-заглушка: нет фикстуры {name} {gi_id!r} '
                f'(снимок 01.01.2027)'
            ) from None

    def search(self, query, region):
        raise AlbionAPIError(
            'gameinfo-заглушка: фикстур search нет (живой прогон их не снимал); '
            'для флоу выбора персонажа нужен боевой клиент'
        )

    def player(self, player_id, region):
        raise AlbionAPIError(
            'gameinfo-заглушка: фикстур player нет (живой прогон их не снимал); '
            'нужен боевой клиент'
        )

    def guild(self, guild_id, region):
        """Карточка гильдии из фикстур."""
        return self._lookup('guilds', guild_id, region, 'гильдии')

    def members(self, guild_id, region):
        """Ростер гильдии из фикстур."""
        return self._lookup('members', guild_id, region, 'ростера гильдии')

    def alliance(self, alliance_id, region):
        """Карточка альянса из фикстур."""
        return self._lookup('alliances', alliance_id, region, 'альянса')