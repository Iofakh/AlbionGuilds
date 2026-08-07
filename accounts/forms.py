from django import forms
from django.contrib.auth import authenticate
from django.contrib.auth.forms import UserCreationForm
from django.core.exceptions import ValidationError

from .models import User


class RegistrationForm(UserCreationForm):
    """Форма регистрации нового пользователя по электронной почте и паролю."""

    email = forms.EmailField(
        label='Адрес электронной почты',
        widget=forms.EmailInput(attrs={
            'class': 'form-control',
            'placeholder': 'you@example.com',
            'autofocus': True,
        }),
    )
    password1 = forms.CharField(
        label='Пароль',
        strip=False,
        widget=forms.PasswordInput(attrs={
            'class': 'form-control',
            'placeholder': 'Минимум 8 символов',
            'autocomplete': 'new-password',
        }),
    )
    password2 = forms.CharField(
        label='Подтверждение пароля',
        strip=False,
        widget=forms.PasswordInput(attrs={
            'class': 'form-control',
            'placeholder': 'Повторите пароль',
            'autocomplete': 'new-password',
        }),
    )

    class Meta:
        model = User
        fields = ('email', 'password1', 'password2')

    def clean_email(self):
        email = self.cleaned_data.get('email')
        if email:
            email = email.lower()
            if User.objects.filter(email=email).exists():
                raise ValidationError(
                    'Пользователь с таким адресом электронной почты уже зарегистрирован.'
                )
        return email

    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = self.cleaned_data['email']
        user.is_active = True
        user.email_verified = False
        if commit:
            user.save()
        return user


class LoginForm(forms.Form):
    """Форма входа в систему по электронной почте и паролю."""

    email = forms.EmailField(
        label='Адрес электронной почты',
        widget=forms.EmailInput(attrs={
            'class': 'form-control',
            'placeholder': 'you@example.com',
            'autofocus': True,
        }),
    )
    password = forms.CharField(
        label='Пароль',
        strip=False,
        widget=forms.PasswordInput(attrs={
            'class': 'form-control',
            'placeholder': 'Ваш пароль',
            'autocomplete': 'current-password',
        }),
    )

    def clean(self):
        cleaned_data = super().clean()
        email = cleaned_data.get('email')
        password = cleaned_data.get('password')

        if email and password:
            user = authenticate(
                self.request,
                email=email.lower(),
                password=password,
            )
            if user is None:
                raise ValidationError(
                    'Неверный адрес электронной почты или пароль.'
                )
            if not user.email_verified:
                raise ValidationError(
                    'Пожалуйста, подтвердите вашу электронную почту перед входом.'
                )
            cleaned_data['user'] = user
        return cleaned_data


class VerificationCodeForm(forms.Form):
    """Форма ввода шестизначного кода подтверждения электронной почты."""

    email = forms.EmailField(
        label='Адрес электронной почты',
        widget=forms.EmailInput(attrs={
            'class': 'form-control',
            'placeholder': 'you@example.com',
        }),
    )
    code = forms.CharField(
        label='Код подтверждения',
        min_length=6,
        max_length=6,
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'placeholder': '000000',
            'inputmode': 'numeric',
            'pattern': '[0-9]{6}',
            'maxlength': '6',
            'autocomplete': 'one-time-code',
        }),
        error_messages={
            'min_length': 'Код должен состоять ровно из 6 цифр.',
            'max_length': 'Код должен состоять ровно из 6 цифр.',
        },
    )

    def clean_code(self):
        code = self.cleaned_data.get('code')
        if code and not code.isdigit():
            raise ValidationError('Код должен состоять только из цифр.')
        return code


class ResendVerificationForm(forms.Form):
    """Форма повторной отправки письма с подтверждением почты."""

    email = forms.EmailField(
        label='Адрес электронной почты',
        widget=forms.EmailInput(attrs={
            'class': 'form-control',
            'placeholder': 'you@example.com',
        }),
    )