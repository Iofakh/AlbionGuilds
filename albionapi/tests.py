"""Тесты адаптера gameinfo: моки сессии, без сети.

Проверяют хосты по регионам, построение URL и преобразование
сетевых ошибок/не-200/битого JSON в `AlbionAPIError`.

Троттлер в этих тестах отключён (`throttle_interval=0`): они проверяют
URL/ошибки, а не окно лимита. Поведение троттлера — в `ThrottleTests`
(с моками кэша и времени, без реальных задержек).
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
        client = GameinfoClient(session=session, throttle_interval=0)
        client.search('Hero', 'EU')
        url = session.get.call_args.args[0]
        self.assertEqual(url, f'{HOSTS["EU"]}/search?q=Hero')

    def test_search_quotes_query(self):
        session = _session_mock(json_data={'players': [], 'guilds': []})
        client = GameinfoClient(session=session, throttle_interval=0)
        client.search('Red Doe', 'AMERICAS')
        url = session.get.call_args.args[0]
        self.assertIn('q=Red%20Doe', url)
        self.assertTrue(url.startswith(HOSTS['AMERICAS']))

    def test_player_builds_url(self):
        session = _session_mock(json_data={'Name': 'Hero'})
        client = GameinfoClient(session=session, throttle_interval=0)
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
        client = GameinfoClient(session=session, throttle_interval=0)
        with self.assertRaises(AlbionAPIError):
            client.player('abc123', 'EU')

    def test_network_error_raises(self):
        session = _session_mock(raise_on_get=requests.RequestException('timeout'))
        client = GameinfoClient(session=session, throttle_interval=0)
        with self.assertRaises(AlbionAPIError):
            client.search('Hero', 'EU')

    def test_invalid_json_raises(self):
        session = _session_mock(json_data=None)  # response.json() бросает ValueError
        client = GameinfoClient(session=session, throttle_interval=0)
        with self.assertRaises(AlbionAPIError):
            client.search('Hero', 'EU')

    def test_timeout_passed_to_session(self):
        session = _session_mock(json_data={})
        client = GameinfoClient(timeout=3, session=session, throttle_interval=0)
        client.search('Hero', 'EU')
        self.assertEqual(session.get.call_args.kwargs['timeout'], 3)


class ThrottleTests(SimpleTestCase):
    """Троттлер gameinfo: окно 1 запрос / 5 с на хост (решение 01.01.2027).

    Кэш и время мокаются — без реальных задержек и записи на диск.
    """

    def test_zero_interval_skips_window(self):
        """throttle_interval=0 — окно не проверяется (тесты/отладка)."""
        session = _session_mock(json_data={})
        client = GameinfoClient(session=session, throttle_interval=0)
        with mock.patch('albionapi.client.cache') as mock_cache:
            client.search('Hero', 'EU')
        mock_cache.add.assert_not_called()
        session.get.assert_called_once()

    def test_first_request_acquires_window(self):
        """Свободное окно: cache.add занимает его на interval секунд."""
        session = _session_mock(json_data={})
        client = GameinfoClient(session=session)
        with mock.patch('albionapi.client.cache') as mock_cache, \
                mock.patch('albionapi.client.time') as mock_time:
            mock_cache.add.return_value = True
            client.search('Hero', 'EU')
        mock_cache.add.assert_called_once_with('gi:window:EU', True, 5.0)
        mock_time.sleep.assert_not_called()
        session.get.assert_called_once()

    def test_busy_window_waits_and_proceeds(self):
        """Занятое окно: воркер ждёт освобождения (sleep) и проходит."""
        from .client import THROTTLE_POLL
        session = _session_mock(json_data={'players': []})
        client = GameinfoClient(session=session)
        with mock.patch('albionapi.client.cache') as mock_cache, \
                mock.patch('albionapi.client.time') as mock_time:
            mock_cache.add.side_effect = [False, True]  # занято → свободно
            mock_time.monotonic.side_effect = [0.0, 1.0]  # дедлайн, проверка
            client.search('Hero', 'EU')
        self.assertEqual(mock_time.sleep.call_count, 1)
        mock_time.sleep.assert_called_with(THROTTLE_POLL)
        session.get.assert_called_once()

    def test_window_wait_times_out(self):
        """Окно не освобождается дольше THROTTLE_MAX_WAIT — ошибка."""
        from .client import THROTTLE_MAX_WAIT
        session = _session_mock(json_data={})
        client = GameinfoClient(session=session)
        with mock.patch('albionapi.client.cache') as mock_cache, \
                mock.patch('albionapi.client.time') as mock_time:
            mock_cache.add.return_value = False  # окно занято вечно
            mock_time.monotonic.side_effect = [
                0.0,  # дедлайн = 0 + THROTTLE_MAX_WAIT
                1.0, THROTTLE_MAX_WAIT / 2, THROTTLE_MAX_WAIT + 1.0,  # просрочка
            ]
            with self.assertRaises(AlbionAPIError):
                client.search('Hero', 'EU')
        session.get.assert_not_called()  # до сети дело не дошло

    def test_window_key_is_per_region(self):
        """Окна разных регионов не пересекаются (разные хосты)."""
        session = _session_mock(json_data={})
        client = GameinfoClient(session=session)
        with mock.patch('albionapi.client.cache') as mock_cache, \
                mock.patch('albionapi.client.time'):
            mock_cache.add.return_value = True
            client.search('Hero', 'EU')
            client.player('abc', 'ASIA')
        keys = [call.args[0] for call in mock_cache.add.call_args_list]
        self.assertEqual(keys, ['gi:window:EU', 'gi:window:ASIA'])