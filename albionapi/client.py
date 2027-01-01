"""Клиент gameinfo: три хоста по регионам, поиск, карточки.

Полосы троттлинга (решение 01.01.2027, п. 1.2): две независимые полосы —
пользовательская (1 запрос / 1 с, таймаут 5 с) и синхронная (1 запрос / 5 с,
таймаут 10 с); окна — в общем кэше (их видят и веб-процесс, и воркер).
Ретраи только на транзиентные ошибки: таймауты, сетевые (Timeout /
ConnectionError), 5xx, 429. 404/400/403 и битый JSON — детерминированные,
повтор бесполезен и тратит квоту.

Глобальная квота: 50 запросов/мин/регион на обе полосы (фиксированное
поминутное окно, включая ретраи). При превышении ждёт синхронная полоса;
пользовательская не замедляется никогда. Счётчик best-effort: `incr` у
FileBasedCache неатомарен (проверено по исходнику Django) — лимит защитный,
не тарифный, дрейф допустим.

Каждый запрос логируется (JSON: метод, регион, path, статус, задержка,
попытка, полоса) и обновляет маркер здоровья `gi:health:{region}`
(итогам, последнему успеху, последней ошибке и счётчику подряд ошибок).
`track=False` отключает счётчики, маркеры и логи — изоляция тестов.
"""

import json
import logging
import time
from urllib.parse import quote

import requests
from django.core.cache import cache
from django.utils import timezone

from .base import AlbionAPIError, GameinfoAPI

# Ключи совпадают со значениями guilds.models.Region (EU / AMERICAS / ASIA).
HOSTS = {
    'EU': 'https://gameinfo-ams.albiononline.com/api/gameinfo',
    'AMERICAS': 'https://gameinfo.albiononline.com/api/gameinfo',
    'ASIA': 'https://gameinfo-sgp.albiononline.com/api/gameinfo',
}

USER_LANE = 'user'
SYNC_LANE = 'sync'

# Конфигурация полос (решение 01.01.2027): интервал между запросами (окно),
# таймаут запроса, максимум попыток.
# Пользователь: 3 попытки с интервалом 1 с → пауза 5 с → ещё 3 с интервалом
# 1 с (итого до 7). Синк: 3 попытки с интервалом 5 с (итого 4) — интервал
# обеспечивает окно полосы: каждая попытка (включая ретраи) его занимает.
LANE_CONFIG = {
    USER_LANE: {'interval': 1.0, 'timeout': 5, 'max_attempts': 7},
    SYNC_LANE: {'interval': 5.0, 'timeout': 10, 'max_attempts': 4},
}

USER_RETRY_PAUSE = 5.0  # пауза между раундами ретраев (после 4-й неудачи)

THROTTLE_POLL = 0.25      # интервал перепроверки окна при ожидании
THROTTLE_MAX_WAIT = 30.0  # максимум ожидания окна (секунды)

QUOTA_PER_MINUTE = 50        # квота на регион, обе полосы вместе
QUOTA_BUCKET_SECONDS = 60    # фиксированное минутное окно
QUOTA_KEY_TTL = 120          # время жизни ключа счётчика (секунды)

HEALTH_KEY_TTL = 7 * 24 * 3600  # время жизни маркера здоровья (7 дней)

logger = logging.getLogger('albionapi')


def _is_transient_status(status):
    """Транзиентные HTTP-статусы: 429 (слишком часто) и 5xx (ошибка сервера)."""
    return status == 429 or 500 <= status <= 599


class GameinfoClient(GameinfoAPI):
    """Клиент gameinfo: полосы троттлинга, ретраи, квота, мониторинг.

    Методы возвращают разобранный JSON; при недоступности или ошибке ответа
    поднимается `AlbionAPIError`. `session` можно подменить в тестах;
    `throttle_interval=0` отключает окна (тесты); `track=False` отключает
    счётчики квоты, маркер здоровья и логи (изоляция тестов).
    """

    def __init__(self, lane=USER_LANE, timeout=None, session=None,
                 throttle_interval=None, track=True):
        if lane not in LANE_CONFIG:
            raise ValueError(f'Неизвестная полоса: {lane!r}')
        config = LANE_CONFIG[lane]
        self.lane = lane
        self.timeout = config['timeout'] if timeout is None else timeout
        self.throttle_interval = (
            config['interval'] if throttle_interval is None else throttle_interval
        )
        self.max_attempts = config['max_attempts']
        self.track = track
        self._session = session or requests.Session()

    # --- Троттлинг-полосы и квота --------------------------------------

    def _throttle(self, region):
        """Жёсткий лимит: не более одного запроса в throttle_interval секунд
        на хост в рамках полосы. Окно — в общем кэше: первый занявший окно
        (`cache.add`) проходит, остальные ждут освобождения. После
        THROTTLE_MAX_WAIT секунд — ошибка (веб-запрос не должен ждать вечно).
        """
        if self.throttle_interval <= 0:
            return
        key = f'gi:window:{region}:{self.lane}'
        deadline = time.monotonic() + THROTTLE_MAX_WAIT
        while not cache.add(key, True, self.throttle_interval):
            if time.monotonic() > deadline:
                raise AlbionAPIError(
                    f'gameinfo: превышено время ожидания окна троттлера '
                    f'(регион {region}, полоса {self.lane})'
                )
            time.sleep(THROTTLE_POLL)

    def _quota_wait(self, region):
        """Квота 50/мин/регион: ждёт только синхронная полоса (полоса
        пользователя не замедляется никогда). Окно фиксированное — минутный
        бакет; при превышении ждём перехода в следующий бакет.
        """
        if self.lane != SYNC_LANE:
            return
        while True:
            bucket = int(time.time() // QUOTA_BUCKET_SECONDS)
            used = cache.get(f'gi:quota:{region}:{bucket}') or 0
            if used < QUOTA_PER_MINUTE:
                return
            wait = (bucket + 1) * QUOTA_BUCKET_SECONDS - time.time()
            if self.track:
                logger.info(json.dumps({
                    'event': 'quota_wait', 'region': region,
                    'used': used, 'wait_s': round(wait, 1),
                }, ensure_ascii=False))
            time.sleep(max(wait, 0.0) + THROTTLE_POLL)

    def _quota_record(self, region):
        """Учёт попытки в текущий минутный бакет (обе полосы, включая ретраи).

        best-effort: get+set, не атомарно — осознанно (см. docstring модуля).
        """
        bucket = int(time.time() // QUOTA_BUCKET_SECONDS)
        key = f'gi:quota:{region}:{bucket}'
        used = cache.get(key) or 0
        cache.set(key, used + 1, timeout=QUOTA_KEY_TTL)

    # --- Мониторинг ------------------------------------------------------

    def _log_request(self, method, region, path, status, latency_ms, attempt):
        """Структурированный лог каждого запроса (JSON-строка)."""
        if not self.track:
            return
        logger.info(json.dumps({
            'event': 'request', 'method': method, 'region': region,
            'path': path, 'status': status, 'latency_ms': latency_ms,
            'attempt': attempt, 'lane': self.lane,
        }, ensure_ascii=False))

    def _record_health(self, region, ok, detail=''):
        """Маркер `gi:health:{region}`: итоги, последний успех, последняя
        ошибка, счётчик подряд ошибок. Обновляется один раз на логический
        запрос (не на попытку — детали попыток в логе).
        """
        if not self.track:
            return
        key = f'gi:health:{region}'
        health = cache.get(key) or {}
        now = timezone.now().isoformat()
        if ok:
            health = {
                'total': health.get('total', 0) + 1,
                'ok': health.get('ok', 0) + 1,
                'errors': health.get('errors', 0),
                'last_success': now,
                'last_error': health.get('last_error', ''),
                'last_error_at': health.get('last_error_at', ''),
                'consecutive_errors': 0,
            }
        else:
            health = {
                'total': health.get('total', 0) + 1,
                'ok': health.get('ok', 0),
                'errors': health.get('errors', 0) + 1,
                'last_success': health.get('last_success', ''),
                'last_error': detail,
                'last_error_at': now,
                'consecutive_errors': health.get('consecutive_errors', 0) + 1,
            }
        cache.set(key, health, timeout=HEALTH_KEY_TTL)

    # --- Запрос -----------------------------------------------------------

    def _pause_before_retry(self, attempt):
        """Пауза пользовательской полосы между раундами ретраев (решение
        01.01.2027): 5 с после 4-й неудачи. Интервалы внутри раундов
        обеспечивают окна троттлинга — каждая попытка занимает окно.
        """
        if self.lane == USER_LANE and attempt == 4:
            time.sleep(USER_RETRY_PAUSE)

    def _get(self, region, path, method):
        host = HOSTS.get(region)
        if host is None:
            raise AlbionAPIError(f'Неизвестный регион: {region!r}')
        url = f'{host}{path}'
        attempt = 0
        while True:
            attempt += 1
            self._quota_wait(region)
            self._throttle(region)
            if self.track:
                self._quota_record(region)
            started = time.monotonic()
            try:
                response = self._session.get(url, timeout=self.timeout)
            except (requests.Timeout, requests.ConnectionError) as exc:
                latency_ms = int((time.monotonic() - started) * 1000)
                self._log_request(method, region, path, 'network', latency_ms, attempt)
                if attempt >= self.max_attempts:
                    self._record_health(region, False, f'network: {exc}')
                    raise AlbionAPIError(
                        f'gameinfo недоступен (регион {region}): {exc}'
                    ) from exc
                self._pause_before_retry(attempt)
                continue
            except requests.RequestException as exc:
                latency_ms = int((time.monotonic() - started) * 1000)
                self._log_request(method, region, path, 'network', latency_ms, attempt)
                self._record_health(region, False, str(exc))
                raise AlbionAPIError(
                    f'gameinfo недоступен (регион {region}): {exc}'
                ) from exc
            latency_ms = int((time.monotonic() - started) * 1000)
            status = response.status_code
            self._log_request(method, region, path, status, latency_ms, attempt)
            if _is_transient_status(status):
                if attempt >= self.max_attempts:
                    self._record_health(region, False, f'HTTP {status}')
                    raise AlbionAPIError(
                        f'gameinfo вернул {status} на {path} (регион {region})'
                    )
                self._pause_before_retry(attempt)
                continue
            if status != 200:
                # Детерминированная ошибка (404/400/403...): ретрай бесмысленен.
                self._record_health(region, False, f'HTTP {status}')
                raise AlbionAPIError(
                    f'gameinfo вернул {status} на {path} (регион {region})'
                )
            try:
                data = response.json()
            except ValueError as exc:
                self._record_health(region, False, 'битый JSON')
                raise AlbionAPIError(
                    f'gameinfo вернул некорректный JSON на {path}'
                ) from exc
            self._record_health(region, True)
            return data

    # --- Публичные методы ---------------------------------------------------

    def search(self, query, region):
        """Поиск игроков и гильдий по имени (GET /search?q=).

        Возвращает {'players': [...], 'guilds': [...]}; players — до 10
        записей, включая однофамильцев-гостей (выбор кандидата делает
        пользователь, сервер не угадывает).
        """
        return self._get(region, f'/search?q={quote(query)}', method='search')

    def player(self, player_id, region):
        """Карточка персонажа (GET /players/{id})."""
        return self._get(region, f'/players/{player_id}', method='player')

    def guild(self, guild_id, region):
        """Карточка гильдии (GET /guilds/{id})."""
        return self._get(region, f'/guilds/{guild_id}', method='guild')

    def members(self, guild_id, region):
        """Ростер гильдии (GET /guilds/{id}/members) — один список, без пагинации."""
        return self._get(region, f'/guilds/{guild_id}/members', method='members')

    def alliance(self, alliance_id, region):
        """Карточка альянса (GET /alliances/{id})."""
        return self._get(region, f'/alliances/{alliance_id}', method='alliance')