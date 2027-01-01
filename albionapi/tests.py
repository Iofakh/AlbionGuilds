"""Тесты адаптера gameinfo: моки сессии, без сети.

Проверяют хосты по регионам, построение URL и преобразование
сетевых ошибок/не-200/битого JSON в `AlbionAPIError`.
"""

from unittest import mock

import requests
from django.test import SimpleTestCase

from .client import HOSTS, AlbionAPIError, GameinfoClient


def _session_mock(status_code=200, json_data=None, raise_on_get=None):
    """Мок requests.Session с управляемым ответом."""
    session = mock.Mock()
    if raise_on_get is not None:
        session.get.side_effect = raise_on_get
        return session
    response = mock.Mock()
    response.status_code = status_code
    if json_data is None:
        response.json.side_effect = ValueError('no json')
    else:
        response.json.return_value = json_data
    session.get.return_value = response
    return session


class GameinfoClientTests(SimpleTestCase):
    """Адаптер gameinfo: хосты, URL, ошибки."""

    def test_hosts_match_region_choices(self):
        """Ключи HOSTS совпадают со значениями Region (иначе вьюха упадёт)."""
        from guilds.models import Region
        self.assertEqual(set(HOSTS), {Region.EU, Region.AMERICAS, Region.ASIA})

    def test_search_uses_host_by_region(self):
        session = _session_mock(json_data={'players': [], 'guilds': []})
        client = GameinfoClient(session=session)
        client.search('Hero', 'EU')
        url = session.get.call_args.args[0]
        self.assertEqual(url, f'{HOSTS["EU"]}/search?q=Hero')

    def test_search_quotes_query(self):
        session = _session_mock(json_data={'players': [], 'guilds': []})
        client = GameinfoClient(session=session)
        client.search('Red Doe', 'AMERICAS')
        url = session.get.call_args.args[0]
        self.assertIn('q=Red%20Doe', url)
        self.assertTrue(url.startswith(HOSTS['AMERICAS']))

    def test_player_builds_url(self):
        session = _session_mock(json_data={'Name': 'Hero'})
        client = GameinfoClient(session=session)
        result = client.player('JZLjMQe3RO-O1cHmCA6J7Q', 'ASIA')
        url = session.get.call_args.args[0]
        self.assertEqual(url, f'{HOSTS["ASIA"]}/players/JZLjMQe3RO-O1cHmCA6J7Q')
        self.assertEqual(result, {'Name': 'Hero'})

    def test_unknown_region_raises(self):
        client = GameinfoClient(session=mock.Mock())
        with self.assertRaises(AlbionAPIError):
            client.search('Hero', 'MARS')

    def test_non_200_raises(self):
        session = _session_mock(status_code=503)
        client = GameinfoClient(session=session)
        with self.assertRaises(AlbionAPIError):
            client.player('abc123', 'EU')

    def test_network_error_raises(self):
        session = _session_mock(raise_on_get=requests.RequestException('timeout'))
        client = GameinfoClient(session=session)
        with self.assertRaises(AlbionAPIError):
            client.search('Hero', 'EU')

    def test_invalid_json_raises(self):
        session = _session_mock(json_data=None)  # response.json() бросает ValueError
        client = GameinfoClient(session=session)
        with self.assertRaises(AlbionAPIError):
            client.search('Hero', 'EU')

    def test_timeout_passed_to_session(self):
        session = _session_mock(json_data={})
        client = GameinfoClient(timeout=3, session=session)
        client.search('Hero', 'EU')
        self.assertEqual(session.get.call_args.kwargs['timeout'], 3)