import logging

from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError
from django.db.models import Q
from django.shortcuts import redirect, render
from django.utils import timezone

from albionapi import get_client
from albionapi.client import AlbionAPIError
from guilds.models import Region, SyncTask
from guilds.sync import enqueue_sync, ensure_guild_from_search
from guilds.views import active_region

from .forms import (
    CharacterSearchForm,
    LoginForm,
    PasswordChangeForm,
    PasswordResetConfirmForm,
    PasswordResetRequestForm,
    RegistrationForm,
    ResendVerificationForm,
    VerificationCodeForm,
)
from .models import Character, User
from .utils import (
    VERIFICATION_CODE_TTL,
    clear_code_attempts,
    is_code_input_blocked,
    register_failed_code_attempt,
    send_password_reset_email,
    send_verification_email,
)

logger = logging.getLogger(__name__)


def register_view(request):
    """Регистрация нового пользователя с последующей отправкой письма подтверждения."""
    if request.user.is_authenticated:
        return redirect('home')

    form = RegistrationForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        user = form.save()
        send_verification_email(user, request)
        # Сохраняем email в сессии, чтобы не запрашивать его при подтверждении кода
        request.session['verify_email'] = user.email
        messages.success(
            request,
            'Регистрация прошла успешно! На вашу почту отправлено '
            'письмо с шестизначным кодом подтверждения.',
        )
        return redirect('accounts:verify_email')

    return render(request, 'accounts/register.html', {'form': form})


def register_done_view(request):
    """Показывает сообщение о необходимости подтверждения почты."""
    return render(request, 'accounts/register_done.html')


def login_view(request):
    """Авторизация зарегистрированного пользователя."""
    if request.user.is_authenticated:
        return redirect('home')

    form = LoginForm(request.POST or None)
    if request.method == 'POST':
        form.request = request
        if form.is_valid():
            user = form.cleaned_data['user']
            login(request, user)
            messages.success(request, f'Добро пожаловать, {user.email}!')
            return redirect('home')

    return render(request, 'accounts/login.html', {'form': form})


@login_required
def logout_view(request):
    """Выход из системы."""
    logout(request)
    messages.info(request, 'Вы вышли из системы.')
    return redirect('accounts:login')


@login_required
def password_change_view(request):
    """Смена пароля авторизованного пользователя."""
    if request.method == 'POST':
        form = PasswordChangeForm(request.user, request.POST)
        if form.is_valid():
            form.save()
            # Обновляем сессию, чтобы пользователь не был разлогинен после смены пароля
            from django.contrib.auth import update_session_auth_hash
            update_session_auth_hash(request, request.user)
            messages.success(request, 'Ваш пароль успешно изменён.')
            return redirect('home')
    else:
        form = PasswordChangeForm(request.user)

    return render(request, 'accounts/password_change.html', {'form': form})


def password_reset_request_view(request):
    """Запрос сброса пароля: ввод email и отправка кода подтверждения."""
    if request.user.is_authenticated:
        return redirect('home')

    form = PasswordResetRequestForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        email = form.cleaned_data['email'].lower()
        user = User.objects.filter(email=email).first()

        if user is not None:
            send_password_reset_email(user, request)
            # Сохраняем email в сессии, чтобы не запрашивать его повторно
            request.session['password_reset_email'] = email
            messages.success(
                request,
                'На вашу почту отправлен код для сброса пароля. '
                'Введите его вместе с новым паролем.',
            )
            return redirect('accounts:password_reset_confirm')
        else:
            messages.error(
                request,
                'Пользователь с таким адресом электронной почты не найден.',
            )

    return render(request, 'accounts/password_reset_request.html', {'form': form})


def password_reset_confirm_view(request):
    """Подтверждение сброса пароля: ввод кода и нового пароля."""
    if request.user.is_authenticated:
        return redirect('home')

    # Email берём из сессии, сохранённый на предыдущей странице
    email = request.session.get('password_reset_email', '')
    if not email:
        messages.error(request, 'Сначала укажите адрес электронной почты.')
        return redirect('accounts:password_reset_request')

    form = PasswordResetConfirmForm(request.POST or None)
    blocked = request.method == 'POST' and is_code_input_blocked(request, 'password_reset')

    if blocked:
        messages.error(
            request,
            'Превышено число попыток ввода кода. Повторите через 15 минут.',
        )
    elif request.method == 'POST' and form.is_valid():
        code = form.cleaned_data['code']
        user = User.objects.filter(email=email).first()

        if user is None:
            form.add_error(None, 'Пользователь с таким адресом электронной почты не найден.')
        elif not user.password_reset_code:
            form.add_error(None, 'Для этого адреса не отправлен код для сброса пароля.')
        elif user.password_reset_code_created_at is None or \
                timezone.now() > user.password_reset_code_created_at + VERIFICATION_CODE_TTL:
            form.add_error(None, 'Срок действия кода истёк. Запросите новый код.')
        elif user.password_reset_code != code:
            form.add_error('code', 'Неверный код для сброса пароля.')
        else:
            # Код верный — устанавливаем новый пароль
            user.set_password(form.cleaned_data['new_password1'])
            user.password_reset_code = ''
            user.password_reset_code_created_at = None
            user.save(update_fields=[
                'password', 'password_reset_code', 'password_reset_code_created_at',
            ])
            clear_code_attempts(request, 'password_reset')
            messages.success(request, 'Пароль успешно изменён. Теперь вы можете войти.')
            return redirect('accounts:login')

        # Любая ветка без успешного завершения — считаем неудачной попыткой
        register_failed_code_attempt(request, 'password_reset')

    return render(request, 'accounts/password_reset_confirm.html', {'form': form, 'email': email})


def verify_email_view(request):
    """Подтверждение электронной почты вводом шестизначного кода из письма."""
    # Email берём из сессии, сохранённый при регистрации
    email = request.session.get('verify_email', '').lower()
    if not email:
        messages.error(request, 'Сначала зарегистрируйтесь или укажите адрес электронной почты.')
        return redirect('accounts:register')

    form = VerificationCodeForm(request.POST or None)
    blocked = request.method == 'POST' and is_code_input_blocked(request, 'verify_email')

    if blocked:
        messages.error(
            request,
            'Превышено число попыток ввода кода. Повторите через 15 минут.',
        )
    elif request.method == 'POST' and form.is_valid():
        code = form.cleaned_data['code']
        user = User.objects.filter(email=email).first()

        if user is None:
            form.add_error(None, 'Пользователь с таким адресом электронной почты не найден.')
        elif user.email_verified:
            messages.info(request, 'Ваша электронная почта уже подтверждена.')
            return redirect('accounts:login')
        elif not user.verification_code:
            form.add_error(None, 'Для этого адреса не отправлен код подтверждения.')
        elif user.verification_code_created_at is None or \
                timezone.now() > user.verification_code_created_at + VERIFICATION_CODE_TTL:
            form.add_error(None, 'Срок действия кода истёк. Запросите новый код.')
        elif user.verification_code != code:
            form.add_error('code', 'Неверный код подтверждения.')
        else:
            # Код верный
            user.email_verified = True
            user.verification_code = ''
            user.verification_code_created_at = None
            user.save(update_fields=['email_verified', 'verification_code', 'verification_code_created_at'])
            clear_code_attempts(request, 'verify_email')
            messages.success(request, 'Электронная почта успешно подтверждена! Теперь вы можете войти.')
            return render(request, 'accounts/verification_success.html')

        # Любая ветка без успешного завершения — считаем неудачной попыткой
        register_failed_code_attempt(request, 'verify_email')

    return render(request, 'accounts/verify_email.html', {'form': form, 'email': email})


def resend_verification_view(request):
    """Повторная отправка письма с подтверждением почты."""
    form = ResendVerificationForm(request.POST or None)
    blocked = request.method == 'POST' and is_code_input_blocked(request, 'resend_verification')

    if blocked:
        messages.error(
            request,
            'Слишком много запросов повторной отправки. Повторите через 15 минут.',
        )
    elif request.method == 'POST' and form.is_valid():
        email = form.cleaned_data['email'].lower()
        user = User.objects.filter(email=email, email_verified=False).first()

        if user is not None:
            send_verification_email(user, request)
            # Сохраняем email в сессии для страницы подтверждения
            request.session['verify_email'] = email
            messages.success(request, 'Новый код подтверждения отправлен на вашу почту.')
            return redirect('accounts:verify_email')
        else:
            messages.error(
                request,
                'Не удалось найти неподтверждённый аккаунт с таким адресом электронной почты.',
            )

        register_failed_code_attempt(request, 'resend_verification')

    return render(request, 'accounts/resend_verification.html', {'form': form})


@login_required
def add_character_view(request):
    """Добавление персонажа: поиск в gameinfo по имени (регион — из контекста).

    Выбор кандидата — обязательный шаг: /search возвращает до 10
    однофамильцев («гостей»), сервер не угадывает, какой персонаж
    нужен пользователю. Выбор — не доказательство владения: привязка
    (`user`) произойдёт только после верификации в игровой почте.

    Регион берётся из региона-контекста сайта (селектор в хедере,
    решение 02.01.2027) — отдельного поля в форме нет.
    """
    form = CharacterSearchForm(request.POST or None)

    if request.method == 'POST':
        if is_code_input_blocked(request, 'character_search'):
            messages.error(
                request,
                'Слишком много поисков. Повторите через 15 минут.',
            )
        elif form.is_valid():
            # Счётчик запросов к /search (анти-абьюз, вежливость к ~1 req/sec)
            register_failed_code_attempt(request, 'character_search')
            region = active_region(request)
            client = get_client()
            try:
                results = client.search(form.cleaned_data['name'], region)
            except AlbionAPIError as exc:
                form.add_error(None, f'Ошибка поиска: {exc}')
            else:
                players = results.get('players', [])
                if not players:
                    form.add_error('name', 'Персонажи с таким именем не найдены.')
                else:
                    return render(
                        request,
                        'accounts/character_search_results.html',
                        {
                            'candidates': players,
                            # Регион нужен в hidden-полях формы выбора
                            # (цепной синк: гильдия создаётся в этом регионе).
                            'region': region,
                        },
                    )

    return render(request, 'accounts/character_search.html', {'form': form})


@login_required
def add_character_pick_view(request):
    """Добавление персонажа по выбранному кандидату из результатов поиска.

    Создаёт unbe-linked строку (`user=NULL`, `requested_by`=заявитель);
    ключ `gi_player_id` исключает дубли: персонаж, добавленный ранее
    (синком или другим заявителем), уже есть в базе — строка не трогается.

    Цепной синк (P1.3, короткая цепь): если результат поиска содержал
    гильдию — Guild/Alliance создаются из данных поиска (ноль запросов к
    gameinfo), а задача полной синхронизации ставится в очередь `SyncTask`;
    карточка и ростер придут из воркера за один cron-цикл. Ошибки этой
    части добавление персонажа не блокируют.
    """
    if request.method != 'POST':
        return redirect('accounts:add_character')

    gi_player_id = request.POST.get('gi_player_id', '').strip()
    name = request.POST.get('name', '').strip()
    if not gi_player_id or not name:
        messages.error(request, 'Некорректные данные персонажа.')
        return redirect('accounts:add_character')

    if Character.objects.filter(gi_player_id=gi_player_id).exists():
        messages.info(request, 'Персонаж уже есть в базе данных.')
        return redirect('home')

    try:
        Character.objects.create(
            gi_player_id=gi_player_id,
            name=name,
            requested_by=request.user,
        )
    except IntegrityError:
        # Гонка: тот же персонаж добавили параллельным запросом
        messages.info(request, 'Персонаж уже есть в базе данных.')
        return redirect('home')

    message = (
        f'Персонаж {name} добавлен и ожидает верификации: привязка '
        'к аккаунту произойдёт после подтверждения владения в игровой почте.'
    )

    # Короткая цепь синка: гильдия из данных поиска + очередь (без запросов к gi).
    guild_id = request.POST.get('guild_id', '').strip()
    if guild_id:
        try:
            region = Region(request.POST.get('region', '').strip())
        except ValueError:
            region = Region.EU
        try:
            guild = ensure_guild_from_search(
                gi_id=guild_id,
                gi_name=request.POST.get('guild_name', '').strip(),
                alliance_id=request.POST.get('alliance_id', '').strip(),
                alliance_name=request.POST.get('alliance_name', '').strip(),
                region=region,
            )
            if guild is not None:
                enqueue_sync(SyncTask.EntityType.GUILD, guild.gi_id, guild.region)
                message += ' Данные гильдии синхронизируются в фоне.'
        except Exception:  # постановка в очередь не блокирует добавление
            logger.exception('Не удалось создать гильдию %s / поставить её в очередь', guild_id)

    messages.success(request, message)
    return redirect('home')


@login_required
def character_detail_view(request, name):
    """Подробная страница персонажа.

    Персонаж виден владельцу (`user=я`) и заявителю, ожидающему
    верификации (`requested_by=я, user=NULL`). При нескольких записях
    с одинаковым именем приоритет у привязанной.
    """
    character = Character.objects.filter(
        Q(user=request.user) | Q(requested_by=request.user),
        name=name,
    ).order_by('user_id', 'date_joined').first()
    if character is None:
        messages.error(request, 'Персонаж не найден.')
        return redirect('home')

    return render(request, 'accounts/character_detail.html', {'character': character})


@login_required
def delete_character_view(request, name):
    """Удаление персонажа или отмена заявки.

    Для привязанного персонажа — удаление строки (семантика «разбинд
    vs удаление» — в инкременте почтовой верификации); для unbe-linked
    — отмена заявки (строка удаляется; при следующем синке будет
    восстановлена unbe-linked, если персонаж в ростере гильдии).
    """
    character = Character.objects.filter(
        Q(user=request.user) | Q(requested_by=request.user),
        name=name,
    ).order_by('user_id', 'date_joined').first()
    if character is not None:
        character_name = character.name
        character.delete()
        messages.success(request, f'Персонаж {character_name} удалён.')
    else:
        messages.error(request, 'Персонаж не найден.')
    return redirect('home')


def home_view(request):
    """Главная страница: персонажи пользователя.

    `characters` — привязанные (`user=я`); `pending_characters` —
    заявленные и ожидающие верификации (`requested_by=я, user=NULL`).
    """
    characters = []
    pending_characters = []
    if request.user.is_authenticated:
        characters = request.user.characters.all()
        pending_characters = request.user.requested_characters.filter(user=None)
    return render(request, 'home.html', {
        'characters': characters,
        'pending_characters': pending_characters,
    })
