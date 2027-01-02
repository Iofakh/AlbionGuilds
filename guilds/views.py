"""Представления гильдий и альянсов (п. 1.6, дизайн утверждён 02.01.2027).

Регион-контекст сайта: селектор в хедере, активный регион в сессии
(`gi_region`, дефолт EU). Гильд-страница показывает свой регион.

Управление ролями (промежуточно до 11.01.2027): действует персонаж
пользователя в этой гильдии; право — только если этот персонаж глава
(`Guild.leader`). До верификации игровой почтой привязка персонажа к
аккаунту — ручное действие админа. Все действия пишутся в `GuildActionLog`
(автор — персонаж, не пользователь).
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import (
    Case,
    F,
    IntegerField,
    DecimalField,
    Value,
    When,
)
from django.db.models.expressions import ExpressionWrapper
from django.db.models.functions import Cast, Greatest
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.models import Character

from .models import Alliance, Guild, GuildActionLog, GuildRole, Region

# Ключ сессии активного региона (решение 02.01.2027).
SESSION_REGION_KEY = 'gi_region'

ROSTER_PAGE_SIZE = 50  # пагинация ростера (решение 02.01.2027)
ACTION_LOG_LIMIT = 20  # записей журнала в блоке главы
ROLE_NAME_MAX_LENGTH = 32

# Коэффициент в сортировке: kill / max(death, 1) — конвенция та же,
# что у Character.fame_ratio (знаменатель 0 → 1).
_DECIMAL_TYPE = DecimalField(max_digits=40, decimal_places=10)
RATIO_EXPR = ExpressionWrapper(
    Cast(F('gi_kill_fame'), _DECIMAL_TYPE)
    / Greatest(F('gi_death_fame'), Value(1, output_field=_DECIMAL_TYPE)),
    output_field=_DECIMAL_TYPE,
)

# Порядок ролей по умолчанию: глава → кастомные (по алфавиту) → рекруты.
ROLE_RANK = Case(
    When(role__is_leader=True, then=Value(0)),
    When(role__isnull=True, then=Value(2)),
    default=Value(1),
    output_field=IntegerField(),
)


def active_region(request):
    """Активный регион из сессии; невалидное значение → EU."""
    try:
        return Region(request.session.get(SESSION_REGION_KEY, Region.EU))
    except ValueError:
        return Region.EU


def set_region_view(request):
    """Селектор региона в хедере: запоминает регион в сессии.

    Логин не требуется: контекст просмотра нужен и гостям. Редирект —
    только на относительный путь того же сайта (защита от open redirect).
    """
    if request.method == 'POST':
        try:
            region = Region(request.POST.get('region', ''))
        except ValueError:
            pass  # мусорное значение — сессия не меняется
        else:
            request.session[SESSION_REGION_KEY] = region.value
    next_url = request.POST.get('next', '')
    if not next_url.startswith('/') or next_url.startswith('//'):
        next_url = '/'
    return redirect(next_url)


@login_required
def guild_detail_view(request, pk):
    """Гильд-страница: шапка, счётчик участников, ростер, блок главы."""
    guild = get_object_or_404(
        Guild.objects.select_related('alliance', 'leader'), pk=pk,
    )

    # Зритель — персонаж пользователя в этой гильдии (если есть).
    viewer = request.user.characters.filter(guild=guild).first()
    # Колонка ролей видна только зрителю с ролью ≠ NULL в этой гильдии
    # (решение 02.01.2027); глава публичен всегда (метка у имени).
    show_roles = viewer is not None and viewer.role_id is not None
    # Право управления ролями — только действующему главе.
    is_leader = (
        guild.leader_id is not None
        and viewer is not None
        and viewer.pk == guild.leader_id
    )

    members = guild.members.select_related('role')
    sort = request.GET.get('sort', '')
    if sort == 'name':
        members = members.order_by('name')
    elif sort in ('kill', 'death'):
        members = members.order_by(f'-gi_{sort}_fame')
    elif sort == 'ratio':
        members = members.order_by(RATIO_EXPR.desc())
    else:
        sort = ''
        members = members.order_by(ROLE_RANK, F('role__name'), 'name')

    paginator = Paginator(members, ROSTER_PAGE_SIZE)
    page_obj = paginator.get_page(request.GET.get('page'))

    context = {
        'guild': guild,
        'page_obj': page_obj,
        'member_count': paginator.count,
        'sort': sort,
        'show_roles': show_roles,
        'is_leader': is_leader,
        'viewer': viewer,
    }
    if is_leader:
        context['roles'] = guild.roles.all()
        context['action_log'] = guild.action_log.select_related(
            'actor', 'target', 'role',
        )[:ACTION_LOG_LIMIT]
        # Кандидаты на передачу главы — все участники, кроме текущего
        # (не только видимая страница ростера).
        context['transfer_candidates'] = (
            guild.members.exclude(pk=guild.leader_id).order_by('name')
        )
    return render(request, 'guilds/guild_detail.html', context)


@login_required
def alliance_detail_view(request, pk):
    """Минимальная страница альянса: тег+имя, данные обновлены, гильдии."""
    alliance = get_object_or_404(
        Alliance.objects.prefetch_related('guilds'), pk=pk,
    )
    return render(request, 'guilds/alliance_detail.html', {'alliance': alliance})


def _log_action(guild, actor, action, target=None, role=None, details=''):
    GuildActionLog.objects.create(
        guild=guild, actor=actor, action=action,
        target=target, role=role, details=details,
    )


def _clean_role_name(request):
    """Имя роли из POST: непустое, ≤32 символа; иначе сообщение и None."""
    name = request.POST.get('name', '').strip()
    if not name:
        messages.error(request, 'Введите название роли.')
        return None
    if len(name) > ROLE_NAME_MAX_LENGTH:
        messages.error(request, f'Название роли — не длиннее {ROLE_NAME_MAX_LENGTH} символов.')
        return None
    return name


@require_POST
@login_required
def guild_roles_view(request, pk):
    """Действия блока ролей (только для действующего главы гильдии).

    Промежуточная модель до 11.01.2027: глава — unbe-linked персонаж,
    привязка к аккаунту ручная (админ). Действует персонаж пользователя
    в этой гильдии; если он не `Guild.leader` — 404 (блок скрыт, но и
    прямой POST отбивается).
    """
    guild = get_object_or_404(Guild.objects.select_related('leader'), pk=pk)
    actor = request.user.characters.filter(guild=guild).first()
    if guild.leader_id is None or actor is None or actor.pk != guild.leader_id:
        raise Http404('Блок ролей доступен только главе гильдии.')

    action = request.POST.get('action', '')
    detail_url = 'guilds:guild_detail'

    if action == 'create_role':
        name = _clean_role_name(request)
        if name is None:
            return redirect(detail_url, pk=pk)
        if guild.roles.filter(name=name).exists():
            messages.error(request, f'Роль «{name}» уже существует.')
            return redirect(detail_url, pk=pk)
        role = GuildRole.objects.create(guild=guild, name=name)
        _log_action(guild, actor, GuildActionLog.Action.ROLE_CREATE,
                    role=role, details=name)
        messages.success(request, f'Роль «{name}» создана.')

    elif action in ('rename_role', 'delete_role'):
        role = get_object_or_404(guild.roles, pk=request.POST.get('role_id'))
        if role.is_leader:
            messages.error(request, 'Базовую роль «Глава» нельзя изменять или удалять.')
            return redirect(detail_url, pk=pk)
        if action == 'rename_role':
            name = _clean_role_name(request)
            if name is None:
                return redirect(detail_url, pk=pk)
            if guild.roles.filter(name=name).exclude(pk=role.pk).exists():
                messages.error(request, f'Роль «{name}» уже существует.')
                return redirect(detail_url, pk=pk)
            old_name = role.name
            role.name = name
            role.save(update_fields=['name'])
            _log_action(guild, actor, GuildActionLog.Action.ROLE_RENAME,
                        role=role, details=f'{old_name} → {name}')
            messages.success(request, f'Роль «{old_name}» переименована в «{name}».')
        else:
            name = role.name
            role.delete()  # у персонажей роль → NULL (SET_NULL)
            _log_action(guild, actor, GuildActionLog.Action.ROLE_DELETE,
                        details=name)  # role уже удалена — имя в details
            messages.success(request, f'Роль «{name}» удалена; её носители — рекруты.')

    elif action in ('assign_role', 'unassign_role'):
        character = get_object_or_404(
            guild.members, pk=request.POST.get('character_id'),
        )
        if guild.leader_id == character.pk:
            messages.error(
                request,
                'Роль главы не меняется — используйте передачу главы.',
            )
            return redirect(detail_url, pk=pk)
        if action == 'assign_role':
            role = get_object_or_404(guild.roles, pk=request.POST.get('role_id'))
            if role.is_leader:
                messages.error(
                    request,
                    'Роль «Глава» выдаётся только передачей главы.',
                )
                return redirect(detail_url, pk=pk)
            character.role = role
            character.save(update_fields=['role'])
            _log_action(guild, actor, GuildActionLog.Action.ROLE_ASSIGN,
                        target=character, role=role, details=role.name)
            messages.success(
                request, f'Персонажу {character.name} назначена роль «{role.name}».',
            )
        else:
            character.role = None
            character.save(update_fields=['role'])
            _log_action(guild, actor, GuildActionLog.Action.ROLE_UNASSIGN,
                        target=character)
            messages.success(request, f'Роль персонажа {character.name} снята.')

    elif action == 'transfer_leader':
        _transfer_leader(request, guild, actor)

    else:
        messages.error(request, 'Неизвестное действие.')

    return redirect(detail_url, pk=pk)


def _transfer_leader(request, guild, actor):
    """Передача главы: двухшаговое подтверждение (решение 02.01.2027).

    Чекбокс понимания + ввод имени нового главы текстом. Одна транзакция:
    прежнему главе роль сбрасывается в NULL, новому — роль-маркер «Глава»
    (решение GuildRole №5: маркер пересобирается из `Guild.leader`).
    """
    target = get_object_or_404(guild.members, pk=request.POST.get('character_id'))
    if request.POST.get('confirm_understand') != 'on':
        messages.error(request, 'Подтвердите понимание действия (чекбокс).')
        return
    confirm_name = request.POST.get('confirm_name', '').strip()
    if confirm_name != target.name:
        messages.error(
            request,
            'Имя нового главы введено неверно — введите имя персонажа точно.',
        )
        return

    old_leader = guild.leader
    with transaction.atomic():
        if old_leader is not None and old_leader.pk != target.pk:
            Character.objects.filter(pk=old_leader.pk).update(role=None)
        leader_role, _ = guild.roles.get_or_create(
            name='Глава', defaults={'is_leader': True},
        )
        guild.leader = target
        guild.save(update_fields=['leader'])
        target.role = leader_role
        target.save(update_fields=['role'])

    details = (
        f'{old_leader.name} → {target.name}' if old_leader else f'назначен {target.name}'
    )
    _log_action(guild, actor, GuildActionLog.Action.LEADER_TRANSFER,
                target=target, role=leader_role, details=details)
    messages.success(request, f'Глава гильдии: {target.name}.')