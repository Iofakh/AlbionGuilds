from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.utils import timezone

from .forms import (
    CharacterAddForm,
    CharacterConfirmForm,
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
    fetch_character_stats,
    is_code_input_blocked,
    register_failed_code_attempt,
    send_character_verification_code,
    send_password_reset_email,
    send_verification_email,
)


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
    """Добавление персонажа: ввод имени латиницей и создание кода подтверждения."""
    form = CharacterAddForm(request.POST or None)

    if request.method == 'POST' and form.is_valid():
        name = form.cleaned_data['name']

        # Проверяем, нет ли уже такого персонажа у пользователя
        if Character.objects.filter(user=request.user, name=name).exists():
            form.add_error('name', 'У вас уже есть персонаж с таким именем.')
        else:
            character = Character.objects.create(
                user=request.user,
                name=name,
            )
            send_character_verification_code(character)
            # Сохраняем id персонажа в сессии для страницы подтверждения
            request.session['confirm_character_id'] = character.id
            messages.success(
                request,
                f'Персонаж {name} создан. Подтвердите владение, введя код из файла.',
            )
            return redirect('accounts:confirm_character')

    return render(request, 'accounts/character_add.html', {'form': form})


@login_required
def confirm_character_view(request):
    """Подтверждение владения персонажем вводом шестизначного кода."""
    character_id = request.session.get('confirm_character_id')
    character = None
    if character_id:
        character = Character.objects.filter(
            id=character_id,
            user=request.user,
            confirmed=False,
        ).first()

    if character is None:
        messages.error(request, 'Сначала добавьте персонажа.')
        return redirect('accounts:add_character')

    form = CharacterConfirmForm(request.POST or None)
    blocked = request.method == 'POST' and is_code_input_blocked(request, 'character_confirm')

    if blocked:
        messages.error(
            request,
            'Превышено число попыток ввода кода. Повторите через 15 минут.',
        )
    elif request.method == 'POST' and form.is_valid():
        code = form.cleaned_data['code']

        if not character.verification_code:
            form.add_error(None, 'Для этого персонажа не отправлен код подтверждения.')
        elif character.verification_code_created_at is None or \
                timezone.now() > character.verification_code_created_at + VERIFICATION_CODE_TTL:
            form.add_error(None, 'Срок действия кода истёк. Удалите и добавьте персонажа заново.')
        elif character.verification_code != code:
            form.add_error('code', 'Неверный код подтверждения.')
        else:
            character.confirmed = True
            character.verification_code = ''
            character.verification_code_created_at = None
            character.save(update_fields=['confirmed', 'verification_code', 'verification_code_created_at'])
            request.session.pop('confirm_character_id', None)
            clear_code_attempts(request, 'character_confirm')
            messages.success(request, f'Персонаж {character.name} успешно подключён!')
            return redirect('home')

        # Любая ветка без успешного завершения — считаем неудачной попыткой
        register_failed_code_attempt(request, 'character_confirm')

    return render(request, 'accounts/character_confirm.html', {'form': form, 'character': character})


@login_required
def character_detail_view(request, name):
    """Подробная страница персонажа.

    При открытии совершается запрос к внешнему API для заполнения
    статистики Fame и Social-данных.
    """
    character = Character.objects.filter(user=request.user, name=name, confirmed=True).first()
    if character is None:
        messages.error(request, 'Персонаж не найден.')
        return redirect('home')

    # Заполняем данные персонажа по внешнему API при открытии
    fetch_character_stats(character)

    return render(request, 'accounts/character_detail.html', {'character': character})


@login_required
def delete_character_view(request, name):
    """Удаление персонажа."""
    character = Character.objects.filter(user=request.user, name=name).first()
    if character is not None:
        character_name = character.name
        character.delete()
        messages.success(request, f'Персонаж {character_name} удалён.')
    else:
        messages.error(request, 'Персонаж не найден.')
    return redirect('home')


def home_view(request):
    """Главная страница: список персонажей пользователя."""
    characters = []
    if request.user.is_authenticated:
        characters = request.user.characters.filter(confirmed=True)
    return render(request, 'home.html', {'characters': characters})
