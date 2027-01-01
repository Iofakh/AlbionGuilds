from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.core.mail import send_mail
from django.utils import timezone

# Срок действия кода подтверждения (в минутах)
VERIFICATION_CODE_TTL = timedelta(minutes=10)

# --- Защита от подбора кодов подтверждения -------------------------------
# Лимит неудачных попыток ввода кода и длительность блокировки.
CODE_ATTEMPTS_LIMIT = 5
CODE_ATTEMPTS_LOCKOUT = timedelta(minutes=15)


def _client_ip(request):
    """IP-адрес клиента (для ключей rate-limit)."""
    return request.META.get('REMOTE_ADDR', 'unknown')


def is_code_input_blocked(request, scope):
    """Проверяет, не исчерпан ли лимит попыток ввода кода для клиента.

    `scope` — область применения (например, 'verify_email'), чтобы лимиты
    разных форм не блокировали друг друга.
    """
    key = f'code_attempts:{scope}:{_client_ip(request)}'
    return cache.get(key, 0) >= CODE_ATTEMPTS_LIMIT


def register_failed_code_attempt(request, scope):
    """Учитывает неудачную попытку ввода кода; при достижении лимита
    включает блокировку на CODE_ATTEMPTS_LOCKOUT."""
    key = f'code_attempts:{scope}:{_client_ip(request)}'
    attempts = cache.get(key, 0) + 1
    cache.set(key, attempts, int(CODE_ATTEMPTS_LOCKOUT.total_seconds()))


def clear_code_attempts(request, scope):
    """Сбрасывает счётчик неудачных попыток после успешного ввода кода."""
    cache.delete(f'code_attempts:{scope}:{_client_ip(request)}')


# --- Доставка писем -------------------------------------------------------

def _deliver_mail(to_email, subject, message):
    """Отправляет письмо через настроенный в settings бэкенд почты.

    В режиме разработки (console backend) письмо печатается в консоль,
    в production (MAIL_BACKEND=smtp) — отправляется по SMTP.
    """
    send_mail(
        subject=subject,
        message=message,
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[to_email],
        fail_silently=False,
    )


# --- Коды подтверждения ---------------------------------------------------

def _generate_and_save_code(user):
    """Генерирует шестизначный код и сохраняет его пользователю."""
    code = user.generate_verification_code()
    user.verification_code = code
    user.verification_code_created_at = timezone.now()
    user.save(update_fields=['verification_code', 'verification_code_created_at'])
    return code


def send_verification_email(user, request=None):
    """Отправляет пользователю письмо с кодом подтверждения почты."""
    code = _generate_and_save_code(user)

    subject = 'Код подтверждения — Albion Guilds'
    message = (
        f'Здравствуйте!\n\n'
        f'Ваш код подтверждения электронной почты:\n\n'
        f'{code}\n\n'
        f'Введите этот код на сайте Albion Guilds для завершения регистрации.\n'
        f'Код действителен в течение 10 минут.\n\n'
        f'Если вы не регистрировались, просто проигнорируйте это письмо.\n\n'
        f'С уважением, команда Albion Guilds.'
    )
    _deliver_mail(user.email, subject, message)


def send_password_reset_email(user, request=None):
    """Отправляет пользователю письмо с кодом для сброса пароля.

    Код хранится отдельно от кода подтверждения почты
    (поле password_reset_code), чтобы один запрос не затирал другой.
    """
    code = user.generate_verification_code()
    user.password_reset_code = code
    user.password_reset_code_created_at = timezone.now()
    user.save(update_fields=['password_reset_code', 'password_reset_code_created_at'])

    subject = 'Сброс пароля — Albion Guilds'
    message = (
        f'Здравствуйте!\n\n'
        f'Вы запросили сброс пароля на сайте Albion Guilds.\n\n'
        f'Ваш код для сброса пароля:\n\n'
        f'{code}\n\n'
        f'Введите этот код на сайте Albion Guilds, чтобы задать новый пароль.\n'
        f'Код действителен в течение 10 минут.\n\n'
        f'Если вы не запрашивали сброс пароля, просто проигнорируйте это письмо.\n\n'
        f'С уважением, команда Albion Guilds.'
    )
    _deliver_mail(user.email, subject, message)