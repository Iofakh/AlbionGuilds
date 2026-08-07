from django import forms
from django.contrib.auth import authenticate
from django.contrib.auth.forms import PasswordChangeForm as BasePasswordChangeForm, UserCreationForm
from django.core.exceptions import ValidationError

from .models import Character, User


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
    """Форма ввода шестизначного кода подтверждения электронной почты.

    Адрес электронной почты не запрашивается — он передаётся
    с предыдущей страницы через сессию.
    """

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


class PasswordChangeForm(BasePasswordChangeForm):
    """Форма смены пароля текущего пользователя."""

    old_password = forms.CharField(
        label='Текущий пароль',
        strip=False,
        widget=forms.PasswordInput(attrs={
            'class': 'form-control',
            'placeholder': 'Ваш текущий пароль',
            'autocomplete': 'current-password',
        }),
    )
    new_password1 = forms.CharField(
        label='Новый пароль',
        strip=False,
        widget=forms.PasswordInput(attrs={
            'class': 'form-control',
            'placeholder': 'Минимум 8 символов',
            'autocomplete': 'new-password',
        }),
    )
    new_password2 = forms.CharField(
        label='Подтверждение нового пароля',
        strip=False,
        widget=forms.PasswordInput(attrs={
            'class': 'form-control',
            'placeholder': 'Повторите новый пароль',
            'autocomplete': 'new-password',
        }),
    )


class PasswordResetRequestForm(forms.Form):
    """Форма запроса сброса пароля — ввод адреса электронной почты."""

    email = forms.EmailField(
        label='Адрес электронной почты',
        widget=forms.EmailInput(attrs={
            'class': 'form-control',
            'placeholder': 'you@example.com',
            'autofocus': True,
        }),
    )


class PasswordResetConfirmForm(forms.Form):
    """Форма ввода кода из письма и нового пароля с подтверждением.

    Адрес электронной почты не запрашивается — он передаётся
    с предыдущей страницы через сессию.
    """

    code = forms.CharField(
        label='Код из письма',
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
    new_password1 = forms.CharField(
        label='Новый пароль',
        strip=False,
        widget=forms.PasswordInput(attrs={
            'class': 'form-control',
            'placeholder': 'Минимум 8 символов',
            'autocomplete': 'new-password',
        }),
    )
    new_password2 = forms.CharField(
        label='Подтверждение нового пароля',
        strip=False,
        widget=forms.PasswordInput(attrs={
            'class': 'form-control',
            'placeholder': 'Повторите новый пароль',
            'autocomplete': 'new-password',
        }),
    )

    def clean_code(self):
        code = self.cleaned_data.get('code')
        if code and not code.isdigit():
            raise ValidationError('Код должен состоять только из цифр.')
        return code

    def clean(self):
        cleaned_data = super().clean()
        new_password1 = cleaned_data.get('new_password1')
        new_password2 = cleaned_data.get('new_password2')
        if new_password1 and new_password2 and new_password1 != new_password2:
            raise ValidationError('Пароли не совпадают.')
        return cleaned_data


class CharacterAddForm(forms.Form):
    """Форма добавления персонажа — ввод имени строго латиницей."""

    name = forms.CharField(
        label='Имя персонажа',
        max_length=32,
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'placeholder': 'Например: AlbionHero',
            'autofocus': True,
            'autocomplete': 'off',
        }),
        error_messages={
            'required': 'Введите имя персонажа.',
        },
    )

    def clean_name(self):
        name = self.cleaned_data.get('name', '').strip()
        # Проверка: только латинские буквы, цифры и допустимые символы Albion Online
        import re
        if not re.fullmatch(r'[A-Za-z0-9_\-]+', name):
            raise ValidationError('Имя персонажа должно содержать только латинские буквы, цифры и символы _ -.')
        return name


class CharacterConfirmForm(forms.Form):
    """Форма подтверждения владения персонажем — ввод кода из файла."""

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