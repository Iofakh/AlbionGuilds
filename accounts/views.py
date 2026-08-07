from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone

from .forms import (
    LoginForm,
    RegistrationForm,
    ResendVerificationForm,
    VerificationCodeForm,
)
from .models import User
from .utils import VERIFICATION_CODE_TTL, send_verification_email


def register_view(request):
    """Регистрация нового пользователя с последующей отправкой письма подтверждения."""
    if request.user.is_authenticated:
        return redirect('home')

    form = RegistrationForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        user = form.save()
        send_verification_email(user, request)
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


def verify_email_view(request):
    """Подтверждение электронной почты вводом шестизначного кода из письма."""
    form = VerificationCodeForm(request.POST or None)

    if request.method == 'POST' and form.is_valid():
        email = form.cleaned_data['email'].lower()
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
            messages.success(request, 'Электронная почта успешно подтверждена! Теперь вы можете войти.')
            return render(request, 'accounts/verification_success.html')

    return render(request, 'accounts/verify_email.html', {'form': form})


def resend_verification_view(request):
    """Повторная отправка письма с подтверждением почты."""
    form = ResendVerificationForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        email = form.cleaned_data['email'].lower()
        user = User.objects.filter(email=email, email_verified=False).first()

        if user is not None:
            send_verification_email(user, request)
            messages.success(request, 'Новый код подтверждения отправлен на вашу почту.')
            return redirect('accounts:verify_email')
        else:
            messages.error(
                request,
                'Не удалось найти неподтверждённый аккаунт с таким адресом электронной почты.',
            )

    return render(request, 'accounts/resend_verification.html', {'form': form})


def home_view(request):
    """Заглушка главной страницы — сайт находится в разработке."""
    return render(request, 'home.html')
