from django.contrib.auth.tokens import PasswordResetTokenGenerator


class EmailVerificationTokenGenerator(PasswordResetTokenGenerator):
    """Генератор токенов для подтверждения адреса электронной почты."""

    def _make_hash_value(self, user, timestamp):
        # Привязываем токен к пользователю и его текущему состоянию.
        # Если email_verified изменится, токен станет недействительным.
        return f"{user.pk}{timestamp}{user.email}{user.email_verified}"


email_verification_token = EmailVerificationTokenGenerator()