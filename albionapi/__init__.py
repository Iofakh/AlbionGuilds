"""Адаптер игровых API Albion Online (п. 1.2, дизайн утверждён 01.01.2027).

Контракт — `base.GameinfoAPI` (пять методов gameinfo); реализации:
- `client.GameinfoClient` — боевой: полосы троттлинга (пользователь 1/с,
  синк 1/5 с), ретраи на транзиентные ошибки, квота 50/мин/регион,
  структурированный лог запросов, маркер здоровья `gi:health:{region}`;
- `stub.StubGameinfoClient` — in-memory фикстуры из живых снимков gameinfo
  (разработка без обращения к боевому API и детерминированные тесты).

Фабрика `get_client(lane)`: env-флаг `ALBIONAPI_STUB=1` → заглушка,
иначе боевой клиент указанной полосы. Вьюхи вызывают `get_client()`
(полоса пользователя), синк — `get_client(lane='sync')`.
"""

import os


def get_client(lane='user'):
    """Клиент gameinfo: заглушка при `ALBIONAPI_STUB=1`, иначе боевой."""
    if os.environ.get('ALBIONAPI_STUB') == '1':
        from .stub import StubGameinfoClient
        return StubGameinfoClient()
    from .client import GameinfoClient
    return GameinfoClient(lane=lane)