from datetime import timedelta

from django.conf import settings
from django.core.mail import send_mail
from django.utils import timezone

# Срок действия кода подтверждения (в минутах)
VERIFICATION_CODE_TTL = timedelta(minutes=10)


def send_verification_email(user, request=None):
    """Генерирует шестизначный код и отправляет его пользователю на почту."""
    code = user.generate_verification_code()
    user.verification_code = code
    user.verification_code_created_at = timezone.now()
    user.save(update_fields=['verification_code', 'verification_code_created_at'])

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
    send_mail(
        subject=subject,
        message=message,
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[user.email],
        fail_silently=False,
    )