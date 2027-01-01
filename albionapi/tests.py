"""Тесты адаптера gameinfo: моки сессии, без сети.

Покрывают (п. 1.2, дизайн утверждён 01.01.2027):
- хосты по регионам, построение URL, маппинг ошибок в `AlbionAPIError`;
- полосы троттлинга: окна на регион и полосу (моки кэша и времени);
- ретраи: транзиентные ошибки (сетевые, 5xx, 429) повторяются по политике
  полосы, детерминированные (404/400, битый JSON) — нет;
- квота 50/мин/регион: синхронная полоса ждёт следующий бакет,
  пользовательская не ждёт никогда;
- мониторинг: структурированный лог запросов и маркер `gi:health:{region}`;
- заглушка (in-memory фикстуры) и фабрика `get_client` (`ALBIONAPI_STUB`).

В URL/ошибках-тестах троттлер отключён (`throttle_interval=0`);
`track=False` отключает счётчики, маркеры и логи — изоляция тестов.
"""

import json
import os
from unittest import mock

import requests
from django.test import SimpleTestCase

from .base import AlbionAPIError, GameinfoAPI
from .client import (
    HOSTS,
    SYNC_LANE,
    THROTTLE_MAX_WAIT,
    THROTTLE_POLL,
    USER_LANE,
    GameinfoClient,
)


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


def _response(status_code=200, json_data=None):
    """Один ответ-мок (для последовательностей side_effect)."""
    response = mock.Mock()
    response.status_code = status_code
    if json_data is None:
        response.json.side_effect = ValueError('no json')
    else:
        response.json.return_value = json_data
    return response


def _sequence_session(*outcomes):
    """Мок сессии с последовательностью исходов .get (ответы/исключения)."""
    session = mock.Mock()
    session.get.side_effect = list(outcomes)
    return session


class GameinfoClientTests(SimpleTestCase):
    """Адаптер gameinfo: хосты, URL, ошибки."""

    def test_hosts_match_region_choices(self):
        """Ключи HOSTS совпадают со значениями Region (иначе вьюха упадёт)."""
        from guilds.models import Region
        self.assertEqual(set(HOSTS), {Region.EU, Region.AMERICAS, Region.ASIA})

    def test_search_uses_host_by_region(self):
        session = _session_mock(json_data={'players': [], 'guilds': []})
        client = GameinfoClient(session=session, throttle_interval=0, track=False)
        client.search('Hero', 'EU')
        url = session.get.call_args.args[0]
        self.assertEqual(url, f'{HOSTS["EU"]}/search?q=Hero')

    def test_search_quotes_query(self):
        session = _session_mock(json_data={'players': [], 'guilds': []})
        client = GameinfoClient(session=session, throttle_interval=0, track=False)
        client.search('Red Doe', 'AMERICAS')
        url = session.get.call_args.args[0]
        self.assertIn('q=Red%20Doe', url)
        self.assertTrue(url.startswith(HOSTS['AMERICAS']))

    def test_player_builds_url(self):
        session = _session_mock(json_data={'Name': 'Hero'})
        client = GameinfoClient(session=session, throttle_interval=0, track=False)
        result = client.player('JZLjMQe3RO-O1cHmCA6J7Q', 'ASIA')
        url = session.get.call_args.args[0]
        self.assertEqual(url, f'{HOSTS["ASIA"]}/players/JZLjMQe3RO-O1cHmCA6J7Q')
        self.assertEqual(result, {'Name': 'Hero'})

    def test_unknown_region_raises(self):
        client = GameinfoClient(session=mock.Mock())
        with self.assertRaises(AlbionAPIError):
            client.search('Hero', 'MARS')

    def test_unknown_lane_raises(self):
        with self.assertRaises(ValueError):
            GameinfoClient(lane='mars')

    def test_deterministic_error_raises_without_retry(self):
        """404 — детерминированная ошибка: сразу AlbionAPIError, без повторов."""
        session = _sequence_session(_response(404))
        client = GameinfoClient(session=session, throttle_interval=0, track=False)
        with self.assertRaises(AlbionAPIError):
            client.player('abc123', 'EU')
        self.assertEqual(session.get.call_count, 1)

    def test_network_error_raises(self):
        """RequestException вне списка транзиентных — сразу ошибка, без ретрая."""
        session = _session_mock(raise_on_get=requests.RequestException('boom'))
        client = GameinfoClient(session=session, throttle_interval=0, track=False)
        with self.assertRaises(AlbionAPIError):
            client.search('Hero', 'EU')
        self.assertEqual(session.get.call_count, 1)

    def test_invalid_json_raises(self):
        session = _session_mock(json_data=None)  # response.json() бросает ValueError
        client = GameinfoClient(session=session, throttle_interval=0, track=False)
        with self.assertRaises(AlbionAPIError):
            client.search('Hero', 'EU')
        self.assertEqual(session.get.call_count, 1)

    def test_timeout_passed_to_session(self):
        session = _session_mock(json_data={})
        client = GameinfoClient(timeout=3, session=session, throttle_interval=0,
                                track=False)
        client.search('Hero', 'EU')
        self.assertEqual(session.get.call_args.kwargs['timeout'], 3)

    def test_lane_defaults(self):
        """Конфигурация полос (решение 01.01.2027): интервалы и таймауты."""
        user = GameinfoClient(session=mock.Mock(), track=False)
        self.assertEqual((user.lane, user.throttle_interval, user.timeout,
                          user.max_attempts), (USER_LANE, 1.0, 5, 7))
        sync = GameinfoClient(lane=SYNC_LANE, session=mock.Mock(), track=False)
        self.assertEqual((sync.lane, sync.throttle_interval, sync.timeout,
                          sync.max_attempts), (SYNC_LANE, 5.0, 10, 4))


class ThrottleTests(SimpleTestCase):
    """Полосы троттлинга: окно на регион и полосу (решение 01.01.2027).

    Кэш и время мокаются — без реальных задержек и записи на диск.
    """

    def test_zero_interval_skips_window(self):
        """throttle_interval=0 — окно не проверяется (тесты/отладка)."""
        session = _session_mock(json_data={})
        client = GameinfoClient(session=session, throttle_interval=0, track=False)
        with mock.patch('albionapi.client.cache') as mock_cache:
            client.search('Hero', 'EU')
        mock_cache.add.assert_not_called()
        session.get.assert_called_once()

    def test_first_request_acquires_window(self):
        """Свободное окно: cache.add занимает его на interval секунд
        (полоса пользователя по умолчанию — 1 запрос / 1 с)."""
        session = _session_mock(json_data={})
        client = GameinfoClient(session=session, track=False)
        with mock.patch('albionapi.client.cache') as mock_cache, \
                mock.patch('albionapi.client.time') as mock_time:
            mock_cache.add.return_value = True
            client.search('Hero', 'EU')
        mock_cache.add.assert_called_once_with('gi:window:EU:user', True, 1.0)
        mock_time.sleep.assert_not_called()
        session.get.assert_called_once()

    def test_busy_window_waits_and_proceeds(self):
        """Занятое окно: ожидание освобождения (sleep) и проход."""
        session = _session_mock(json_data={'players': []})
        client = GameinfoClient(session=session, track=False)
        with mock.patch('albionapi.client.cache') as mock_cache, \
                mock.patch('albionapi.client.time') as mock_time:
            mock_cache.add.side_effect = [False, True]  # занято → свободно
            # 0.0/1.0 — проверка дедлайна окна; остальные — замер задержки
            mock_time.monotonic.side_effect = [0.0, 1.0, 2.0, 3.0]
            client.search('Hero', 'EU')
        self.assertEqual(mock_time.sleep.call_count, 1)
        mock_time.sleep.assert_called_with(THROTTLE_POLL)
        session.get.assert_called_once()

    def test_window_wait_times_out(self):
        """Окно не освобождается дольше THROTTLE_MAX_WAIT — ошибка."""
        session = _session_mock(json_data={})
        client = GameinfoClient(session=session, track=False)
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

    def test_window_keys_are_per_region_and_lane(self):
        """Окна не пересекаются: разные регионы (разные хосты) и разные
        полосы (пользовательскую не замедляет синк)."""
        session = _session_mock(json_data={})
        user = GameinfoClient(session=session, track=False)
        sync = GameinfoClient(lane=SYNC_LANE, session=session, track=False)
        with mock.patch('albionapi.client.cache') as mock_cache, \
                mock.patch('albionapi.client.time'):
            mock_cache.add.return_value = True
            mock_cache.get.return_value = 0  # квота свободна (синк-полоса)
            user.search('Hero', 'EU')
            sync.search('Hero', 'EU')
            user.search('Hero', 'ASIA')
        keys = [call.args[0] for call in mock_cache.add.call_args_list]
        self.assertEqual(
            keys,
            ['gi:window:EU:user', 'gi:window:EU:sync', 'gi:window:ASIA:user'],
        )


class RetryTests(SimpleTestCase):
    """Ретраи: только транзиентные ошибки, политика по полосам.

    Пользователь: до 7 попыток (3 + пауза 5 с + 3). Синк: 4 попытки
    (интервалы обеспечивает окно полосы — здесь оно отключено).
    """

    def _client(self, session, lane=USER_LANE):
        return GameinfoClient(lane=lane, session=session,
                              throttle_interval=0, track=False)

    def test_transient_503_retried_then_success(self):
        session = _sequence_session(_response(503), _response(200, {'ok': 1}))
        result = self._client(session).search('Hero', 'EU')
        self.assertEqual(result, {'ok': 1})
        self.assertEqual(session.get.call_count, 2)

    def test_429_retried(self):
        session = _sequence_session(_response(429), _response(200, {}))
        self._client(session).search('Hero', 'EU')
        self.assertEqual(session.get.call_count, 2)

    def test_network_timeout_retried(self):
        session = _sequence_session(requests.Timeout('t'), _response(200, {}))
        self._client(session).search('Hero', 'EU')
        self.assertEqual(session.get.call_count, 2)

    def test_connection_error_retried(self):
        session = _sequence_session(requests.ConnectionError('c'),
                                    _response(200, {}))
        self._client(session).search('Hero', 'EU')
        self.assertEqual(session.get.call_count, 2)

    def test_user_lane_exhausts_after_7_attempts_with_pause(self):
        """Все 7 попыток неудачны → ошибка; между раундами — пауза 5 с
        (после 4-й неудачи), интервалы внутри раундов — окна троттлинга."""
        session = _sequence_session(*([_response(503)] * 7))
        with mock.patch('albionapi.client.time.sleep') as mock_sleep:
            with self.assertRaises(AlbionAPIError):
                self._client(session).search('Hero', 'EU')
        self.assertEqual(session.get.call_count, 7)
        mock_sleep.assert_called_once_with(5.0)

    def test_sync_lane_exhausts_after_4_attempts(self):
        session = _sequence_session(*([_response(503)] * 4))
        with mock.patch('albionapi.client.time.sleep') as mock_sleep:
            with self.assertRaises(AlbionAPIError):
                self._client(session, lane=SYNC_LANE).search('Hero', 'EU')
        self.assertEqual(session.get.call_count, 4)
        mock_sleep.assert_not_called()  # интервал даёт окно полосы (отключено)

    def test_retry_attempt_number_increases(self):
        """Каждая попытка ретрая — новый запрос (side_effect по позициям)."""
        session = _sequence_session(
            _response(503), _response(503), _response(200, {'n': 3}),
        )
        result = self._client(session).search('Hero', 'EU')
        self.assertEqual(result, {'n': 3})
        self.assertEqual(session.get.call_count, 3)


class QuotaTests(SimpleTestCase):
    """Глобальная квота 50/мин/регион (решение 01.01.2027).

    Счётчик — на обе полосы, включая ретраи; ждёт при превышении только
    синхронная полоса (фиксированное минутное окно, best-effort).
    """

    def test_attempt_recorded_in_minute_bucket(self):
        session = _session_mock(json_data={})
        client = GameinfoClient(lane=SYNC_LANE, session=session,
                                throttle_interval=0)
        with mock.patch('albionapi.client.cache') as mock_cache, \
                mock.patch('albionapi.client.time.time', return_value=1000.0):
            mock_cache.get.return_value = None
            client.search('Hero', 'EU')
        # 1000 // 60 = 16 — минутный бакет
        quota_sets = [
            call for call in mock_cache.set.call_args_list
            if call.args[0] == 'gi:quota:EU:16'
        ]
        self.assertEqual(len(quota_sets), 1)
        self.assertEqual(quota_sets[0].args[1], 1)

    def test_sync_waits_for_next_bucket_when_quota_exceeded(self):
        session = _session_mock(json_data={})
        client = GameinfoClient(lane=SYNC_LANE, session=session,
                                throttle_interval=0)
        with mock.patch('albionapi.client.cache') as mock_cache, \
                mock.patch('albionapi.client.time.time',
                           side_effect=[1000.0, 1000.0, 1025.0, 1025.0]), \
                mock.patch('albionapi.client.time.sleep') as mock_sleep:
            # квота бакета 16 (превышена) → квота бакета 17 → запись → здоровье
            mock_cache.get.side_effect = [50, 0, 0, None]
            client.search('Hero', 'EU')
        mock_sleep.assert_called_once()
        # 20 с до перехода в бакет 17 + THROTTLE_POLL
        self.assertAlmostEqual(mock_sleep.call_args.args[0], 20.25)
        session.get.assert_called_once()

    def test_user_lane_never_waits_for_quota(self):
        session = _session_mock(json_data={})
        client = GameinfoClient(lane=USER_LANE, session=session,
                                throttle_interval=0)
        with mock.patch('albionapi.client.cache') as mock_cache, \
                mock.patch('albionapi.client.time.sleep') as mock_sleep:
            # квота «превышена» для учёта; здоровье — пусто
            mock_cache.get.side_effect = [999, None]
            client.search('Hero', 'EU')
        mock_sleep.assert_not_called()
        session.get.assert_called_once()


class HealthTests(SimpleTestCase):
    """Маркер `gi:health:{region}`: итоги, успехи/ошибки, подряд ошибок."""

    def _health_set(self, mock_cache):
        calls = [
            call for call in mock_cache.set.call_args_list
            if call.args[0] == 'gi:health:EU'
        ]
        self.assertEqual(len(calls), 1)
        return calls[0].args[1]

    def test_success_updates_marker(self):
        session = _session_mock(json_data={})
        client = GameinfoClient(session=session, throttle_interval=0)
        with mock.patch('albionapi.client.cache') as mock_cache:
            mock_cache.get.return_value = None
            client.search('Hero', 'EU')
        marker = self._health_set(mock_cache)
        self.assertEqual(marker['total'], 1)
        self.assertEqual(marker['ok'], 1)
        self.assertEqual(marker['errors'], 0)
        self.assertEqual(marker['consecutive_errors'], 0)
        self.assertTrue(marker['last_success'])

    def test_failure_increments_consecutive_errors(self):
        session = _session_mock(status_code=404)
        client = GameinfoClient(session=session, throttle_interval=0)
        existing = {'total': 5, 'ok': 5, 'errors': 0, 'consecutive_errors': 0}
        with mock.patch('albionapi.client.cache') as mock_cache:
            # учёт квоты → 0; текущий маркер → existing
            mock_cache.get.side_effect = [0, existing]
            with self.assertRaises(AlbionAPIError):
                client.search('Hero', 'EU')
        marker = self._health_set(mock_cache)
        self.assertEqual(marker['total'], 6)
        self.assertEqual(marker['errors'], 1)
        self.assertEqual(marker['consecutive_errors'], 1)
        self.assertEqual(marker['last_error'], 'HTTP 404')
        self.assertTrue(marker['last_error_at'])

    def test_success_resets_consecutive_errors(self):
        session = _session_mock(json_data={})
        client = GameinfoClient(session=session, throttle_interval=0)
        existing = {'total': 5, 'ok': 3, 'errors': 2, 'consecutive_errors': 2}
        with mock.patch('albionapi.client.cache') as mock_cache:
            mock_cache.get.side_effect = [0, existing]
            client.search('Hero', 'EU')
        marker = self._health_set(mock_cache)
        self.assertEqual(marker['consecutive_errors'], 0)
        self.assertEqual(marker['ok'], 4)


class RequestLogTests(SimpleTestCase):
    """Структурированный лог: JSON-строка на запрос (метод, регион, path,
    статус, задержка, попытка, полоса)."""

    def test_request_logged_as_json(self):
        session = _session_mock(json_data={})
        client = GameinfoClient(session=session, throttle_interval=0)
        with mock.patch('albionapi.client.cache') as mock_cache, \
                self.assertLogs('albionapi', level='INFO') as logs:
            mock_cache.get.return_value = None
            client.guild('abc123', 'EU')
        payload = json.loads(logs.records[0].getMessage())
        self.assertEqual(payload['event'], 'request')
        self.assertEqual(payload['method'], 'guild')
        self.assertEqual(payload['region'], 'EU')
        self.assertEqual(payload['path'], '/guilds/abc123')
        self.assertEqual(payload['status'], 200)
        self.assertEqual(payload['attempt'], 1)
        self.assertEqual(payload['lane'], 'user')
        self.assertIn('latency_ms', payload)

    def test_track_false_is_silent(self):
        session = _session_mock(json_data={})
        client = GameinfoClient(session=session, throttle_interval=0, track=False)
        with mock.patch('albionapi.client.cache') as mock_cache:
            with self.assertNoLogs('albionapi', level='INFO'):
                client.search('Hero', 'EU')


class StubClientTests(SimpleTestCase):
    """Заглушка: in-memory фикстуры из живых снимков gameinfo EU (2027-01-01)."""

    def setUp(self):
        from .stub import StubGameinfoClient
        self.client = StubGameinfoClient()

    def test_implements_contract(self):
        """Обе реализации наследуют ABC; мок-клиенты работают без наследования."""
        self.assertIsInstance(self.client, GameinfoAPI)
        self.assertIsInstance(
            GameinfoClient(session=mock.Mock(), throttle_interval=0, track=False),
            GameinfoAPI,
        )
        self.assertIsInstance(mock.Mock(), object)  # duck typing — без isinstance

    def test_guild_fixture(self):
        card = self.client.guild('6TSy72-tTFu1jFG4_uFo9w', 'EU')
        self.assertEqual(card['Name'], 'Chan Chu')

    def test_members_fixture(self):
        roster = self.client.members('hn4C1lwCQy2PuDui8JBlaw', 'EU')
        self.assertEqual(len(roster), 46)
        names = {m['Name'] for m in roster}
        # экстремальный кейс бага FameRatio — в живых фикстурах
        self.assertIn('carmaPvP', names)

    def test_alliance_fixture(self):
        card = self.client.alliance('AQrsL3leSBWL7I04Jt5MkA', 'EU')
        self.assertEqual(card['AllianceName'], 'HOLY HOG CRUSADE')

    def test_unknown_guild_raises(self):
        with self.assertRaises(AlbionAPIError):
            self.client.guild('no-such-id', 'EU')

    def test_other_region_raises(self):
        with self.assertRaises(AlbionAPIError):
            self.client.guild('6TSy72-tTFu1jFG4_uFo9w', 'ASIA')

    def test_search_not_in_fixtures(self):
        """Фикстур search/player нет (живой прогон не снимал) — честная ошибка."""
        with self.assertRaises(AlbionAPIError):
            self.client.search('Hero', 'EU')
        with self.assertRaises(AlbionAPIError):
            self.client.player('abc', 'EU')


class GetClientFactoryTests(SimpleTestCase):
    """Фабрика get_client: `ALBIONAPI_STUB=1` → заглушка, иначе боевой клиент."""

    def test_env_flag_returns_stub(self):
        from albionapi import get_client
        from .stub import StubGameinfoClient
        with mock.patch.dict(os.environ, {'ALBIONAPI_STUB': '1'}):
            client = get_client()
        self.assertIsInstance(client, StubGameinfoClient)

    def test_default_returns_real_client(self):
        from albionapi import get_client
        env = {k: v for k, v in os.environ.items() if k != 'ALBIONAPI_STUB'}
        with mock.patch.dict(os.environ, env, clear=True):
            client = get_client(lane=SYNC_LANE)
        self.assertIsInstance(client, GameinfoClient)
        self.assertEqual(client.lane, SYNC_LANE)
        self.assertEqual(client.throttle_interval, 5.0)
        self.assertEqual(client.timeout, 10)