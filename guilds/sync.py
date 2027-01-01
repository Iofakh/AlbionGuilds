"""Цепной синк gameinfo (P1.3, дизайн утверждён 01.01.2027).

Цепочка: персонаж → гильдия → альянс → гильдии альянса → ростеры → персонажи.

Слои защиты:
- жёсткий троттлер 1 запрос / 5 с на хост — в адаптере (albionapi.client);
- кап-интервалы по `last_synced_at`: альянс 1 час, гильдия 20 мин,
  персонаж 10 мин;
- кэш ответов: карточка гильдии 20 мин, ростер 15 мин, карточка альянса 1 час.

Сеть — вне транзакций, запись в БД — внутри; апсерты идемпотентны. Роли и
`Guild.leader` не трогаются никогда (роли — данные сайта, глава назначается
вручную до верификации игровой почтой).
"""

import logging
import time
from datetime import timedelta

from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.utils import timezone

from accounts.models import Character
from albionapi.client import GameinfoClient

from .models import Alliance, Guild, Region, SyncTask

logger = logging.getLogger(__name__)

# Кап-интервалы: минимальный интервал между синками сущности (по last_synced_at).
GUILD_CAP = timedelta(minutes=20)
ALLIANCE_CAP = timedelta(hours=1)
CHARACTER_CAP = timedelta(minutes=10)

# TTL кэша ответов gameinfo (секунды).
GUILD_CARD_TTL = 20 * 60       # карточка гильдии = кап гильдии
MEMBERS_TTL = 15 * 60          # ростер (gi сам отстаёт на 30–50 мин)
ALLIANCE_CARD_TTL = 60 * 60    # карточка альянса = кап альянса

# После стольки неудач задача паркуется: воркер её пропускает (сброс — админ).
PARKED_ATTEMPTS = 10

# Ключи троттлера/воркера и кэша ответов.
WORKER_LOCK_KEY = 'gi:worker:lock'
WORKER_LOCK_TTL_MARGIN = 120  # запас к max_runtime, сек


def enqueue_sync(entity_type, gi_id, region=Region.EU):
    """Ставит сущность в очередь синка.

    Дедупликация по (entity_type, gi_id, region): если задача уже PENDING —
    ничего не делает; иначе сбрасывает в PENDING (в т.ч. после ERROR/DONE
    и парковки).
    """
    task, created = SyncTask.objects.get_or_create(
        entity_type=entity_type,
        gi_id=gi_id,
        region=region,
        defaults={'status': SyncTask.Status.PENDING, 'last_error': ''},
    )
    if not created and task.status != SyncTask.Status.PENDING:
        task.status = SyncTask.Status.PENDING
        task.last_error = ''
        task.save(update_fields=['status', 'last_error', 'updated_at'])
    return task


def _is_due(last_synced_at, cap):
    """Кап-проверка: синк разрешён, если его не было или интервал прошёл."""
    if last_synced_at is None:
        return True
    return timezone.now() - last_synced_at >= cap


def _cached_get(client, method, cache_key, ttl, *args):
    """GET с кэшем: сначала кэш, при промахе — API, результат в кэш."""
    data = cache.get(cache_key)
    if data is None:
        data = method(*args)
        cache.set(cache_key, data, ttl)
    return data


def ensure_guild_from_search(gi_id, gi_name='', alliance_id='', alliance_name='',
                             alliance_tag='', region=Region.EU):
    """Создаёт/обновляет Guild + Alliance из данных поиска (ноль запросов к gi).

    Используется на шаге выбора кандидата (короткая цепь): `last_synced_at`
    остаётся NULL — полная синхронизация (карточка, ростер) придёт из воркера.
    Возвращает None, если gi_id пуст.
    """
    if not gi_id:
        return None
    alliance = None
    if alliance_id:
        alliance, _ = Alliance.objects.get_or_create(
            gi_id=alliance_id,
            defaults={'gi_name': alliance_name or '', 'gi_tag': alliance_tag or ''},
        )
    guild, created = Guild.objects.get_or_create(
        gi_id=gi_id,
        defaults={
            'gi_name': gi_name or gi_id,
            'region': region,
            'alliance': alliance,
        },
    )
    if not created:
        changed = []
        if gi_name and guild.gi_name != gi_name:
            guild.gi_name = gi_name
            changed.append('gi_name')
        if alliance is not None and guild.alliance_id != alliance.pk:
            guild.alliance = alliance
            changed.append('alliance')
        if changed:
            guild.save(update_fields=changed)
    guild.create_base_roles()
    return guild


def _alliance_from_guild_card(card):
    """Снимок альянса из карточки гильдии; None, если гильдия вне альянса.

    Название/тег обновляются из карточки (это снимок, а не синк карточки
    альянса — `last_synced_at` самого альянса не трогается).
    """
    alliance_id = card.get('AllianceId')
    if not alliance_id:
        return None
    alliance, _ = Alliance.objects.get_or_create(
        gi_id=alliance_id,
        defaults={
            'gi_name': card.get('AllianceName') or '',
            'gi_tag': card.get('AllianceTag') or '',
        },
    )
    changed = []
    name = card.get('AllianceName') or ''
    tag = card.get('AllianceTag') or ''
    if alliance.gi_name != name:
        alliance.gi_name = name
        changed.append('gi_name')
    if alliance.gi_tag != tag:
        alliance.gi_tag = tag
        changed.append('gi_tag')
    if changed:
        alliance.save(update_fields=changed)
    return alliance


def _character_snapshot(entry):
    """Fame-снимок из записи ростера (объект участника /guilds/{id}/members)."""
    return {
        'gi_kill_fame': entry.get('KillFame') or 0,
        'gi_death_fame': entry.get('DeathFame') or 0,
        'gi_fame_ratio': entry.get('FameRatio'),
        'lifetime_statistics': entry.get('LifetimeStatistics'),
    }


def _apply_character_snapshot(character, name, guild, snapshot, now):
    """Записывает снимок в строку персонажа. Роли и Guild.leader не трогает."""
    character.name = name
    character.guild = guild
    for field, value in snapshot.items():
        setattr(character, field, value)
    character.last_synced_at = now
    character.save(update_fields=[
        'name', 'guild', 'gi_kill_fame', 'gi_death_fame', 'gi_fame_ratio',
        'lifetime_statistics', 'last_synced_at',
    ])


def _upsert_roster(guild, members, now):
    """Апсерт персонажей ростера по gi_player_id (пакетное чтение).

    Кап персонажа: строка с `last_synced_at` свежее CHARACTER_CAP не
    обновляется. Выходы из гильдии не обрабатываются (grace — P7).
    """
    members = members or []
    ids = [entry.get('Id') for entry in members if entry.get('Id') and entry.get('Name')]
    existing = {
        character.gi_player_id: character
        for character in Character.objects.filter(gi_player_id__in=ids)
    }
    for entry in members:
        player_id = entry.get('Id')
        name = entry.get('Name')
        if not player_id or not name:
            continue
        snapshot = _character_snapshot(entry)
        character = existing.get(player_id)
        if character is None:
            try:
                # Вложенный atomic = savepoint: IntegrityError не «отравляет»
                # внешнюю транзакцию PostgreSQL, ретрай ниже её ломает.
                with transaction.atomic():
                    Character.objects.create(
                        gi_player_id=player_id,
                        name=name,
                        guild=guild,
                        last_synced_at=now,
                        **snapshot,
                    )
            except IntegrityError:
                # Гонка: персонажа вставил параллельный процесс — один ретрай
                # через повторное чтение.
                character = Character.objects.filter(gi_player_id=player_id).first()
                if character is not None and _is_due(character.last_synced_at, CHARACTER_CAP):
                    _apply_character_snapshot(character, name, guild, snapshot, now)
            continue
        if not _is_due(character.last_synced_at, CHARACTER_CAP):
            continue  # кап персонажа: снимок уже свеж
        _apply_character_snapshot(character, name, guild, snapshot, now)


def sync_guild_entity(gi_id, region, client=None):
    """Синк гильдии: карточка → Guild → ростер → персонажи.

    Возвращает True, если синк выполнен, False — если пропущен по капу
    (гильдия синхронизирована недавно). При наличии альянса ставит в очередь
    задачу синка альянса (полная цепь). На недоступность API поднимает
    `AlbionAPIError`.
    """
    client = client or GameinfoClient()
    guild = Guild.objects.filter(gi_id=gi_id).first()
    if guild is not None and not _is_due(guild.last_synced_at, GUILD_CAP):
        return False  # кап: синхронизировали недавно

    # Сеть — вне транзакций.
    card = _cached_get(
        client, client.guild, f'gi:guild:{region}:{gi_id}', GUILD_CARD_TTL, gi_id, region,
    )
    members = _cached_get(
        client, client.members, f'gi:members:{region}:{gi_id}', MEMBERS_TTL, gi_id, region,
    )

    now = timezone.now()
    with transaction.atomic():
        alliance = _alliance_from_guild_card(card)
        guild, created = Guild.objects.get_or_create(
            gi_id=gi_id,
            defaults={
                'gi_name': card.get('Name') or gi_id,
                'gi_founder_name': card.get('FounderName') or '',
                'region': region,
                'alliance': alliance,
            },
        )
        if not created:
            changed = []
            card_name = card.get('Name')
            if card_name and guild.gi_name != card_name:
                guild.gi_name = card_name
                changed.append('gi_name')
            founder = card.get('FounderName') or ''
            if guild.gi_founder_name != founder:
                guild.gi_founder_name = founder
                changed.append('gi_founder_name')
            new_alliance_pk = alliance.pk if alliance is not None else None
            if guild.alliance_id != new_alliance_pk:
                guild.alliance = alliance
                changed.append('alliance')
            if changed:
                guild.save(update_fields=changed)
        guild.create_base_roles()
        _upsert_roster(guild, members, now)
        guild.last_synced_at = now
        guild.save(update_fields=['last_synced_at', 'updated_at'])

    if alliance is not None:
        enqueue_sync(SyncTask.EntityType.ALLIANCE, alliance.gi_id, region)
    return True


def sync_alliance_entity(gi_id, region, client=None):
    """Синк альянса: карточка → Alliance → задачи гильдий альянса.

    Карточка альянса отдаёт для каждой гильдии только {Id, Name} — детали
    подтянет собственная задача гильдии; так закрывается звено «альянс →
    гильдии альянса → ростеры → персонажи».
    """
    client = client or GameinfoClient()
    alliance = Alliance.objects.filter(gi_id=gi_id).first()
    if alliance is not None and not _is_due(alliance.last_synced_at, ALLIANCE_CAP):
        return False

    card = _cached_get(
        client, client.alliance, f'gi:alliance:{region}:{gi_id}',
        ALLIANCE_CARD_TTL, gi_id, region,
    )

    with transaction.atomic():
        if alliance is None:
            alliance = Alliance.objects.create(gi_id=gi_id)
        changed = []
        name = card.get('AllianceName') or ''
        tag = card.get('AllianceTag') or ''
        if alliance.gi_name != name:
            alliance.gi_name = name
            changed.append('gi_name')
        if alliance.gi_tag != tag:
            alliance.gi_tag = tag
            changed.append('gi_tag')
        if changed:
            alliance.save(update_fields=changed)
        alliance.last_synced_at = timezone.now()
        alliance.save(update_fields=['last_synced_at'])

    for entry in card.get('Guilds') or []:
        guild_id = entry.get('Id')
        if guild_id:
            enqueue_sync(SyncTask.EntityType.GUILD, guild_id, region)
    return True


def run_worker(client=None, max_runtime=None):
    """Обрабатывает очередь синка. Возвращает число обработанных задач.

    Lock через кэш (`cache.add`): cron не накладывается сам на себя; если
    воркер аварийно завершился, lock истечёт по TTL. `max_runtime` — предел
    времени работы в секундах (None — без предела). Задачи с attempts >=
    PARKED_ATTEMPTS пропускаются (parked; сброс — админ). ERROR-задачи
    повторяются на следующем запуске (в текущем запуске каждая задача
    выполняется не более одного раза).
    """
    client = client or GameinfoClient()
    lock_ttl = int((max_runtime if max_runtime is not None else 600) + WORKER_LOCK_TTL_MARGIN)
    if not cache.add(WORKER_LOCK_KEY, True, lock_ttl):
        logger.info('Воркер синка уже запущен — пропуск.')
        return 0
    try:
        return _run_worker_loop(client, max_runtime)
    finally:
        cache.delete(WORKER_LOCK_KEY)


def _run_worker_loop(client, max_runtime):
    processed = 0
    started = time.monotonic()
    seen_ids = []  # в текущем запуске задача обрабатывается не более одного раза
    while True:
        if max_runtime is not None and time.monotonic() - started > max_runtime:
            break
        task = (
            SyncTask.objects
            .filter(status__in=[SyncTask.Status.PENDING, SyncTask.Status.ERROR])
            .exclude(attempts__gte=PARKED_ATTEMPTS)
            .exclude(pk__in=seen_ids)
            .order_by('created_at')
            .first()
        )
        if task is None:
            break
        seen_ids.append(task.pk)
        task.attempts += 1
        task.save(update_fields=['attempts', 'updated_at'])
        try:
            if task.entity_type == SyncTask.EntityType.GUILD:
                sync_guild_entity(task.gi_id, task.region, client=client)
            else:
                sync_alliance_entity(task.gi_id, task.region, client=client)
        except Exception as exc:  # падение задачи не должно ронять воркер
            task.status = SyncTask.Status.ERROR
            task.last_error = str(exc) or exc.__class__.__name__
            task.save(update_fields=['status', 'last_error', 'updated_at'])
            logger.warning(
                'Задача синка %s (pk=%s) упала, попытка %s: %s',
                task, task.pk, task.attempts, exc,
            )
            continue
        task.status = SyncTask.Status.DONE
        task.last_error = ''
        task.save(update_fields=['status', 'last_error', 'updated_at'])
        processed += 1
    return processed