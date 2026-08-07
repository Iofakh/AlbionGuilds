import os
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

# Срок действия кода подтверждения (в минутах)
VERIFICATION_CODE_TTL = timedelta(minutes=10)

# Директория для временного хранения «писем» при эмуляции отправки
MAILS_DIR = settings.BASE_DIR / 'mails'

# Директория для хранения кодов подтверждения владения персонажем
CHARACTERS_DIR = settings.BASE_DIR / 'characters'


def _safe_filename(email):
    """Преобразует email в безопасное имя файла.

    В Linux символ @ допустим в именах файлов, поэтому адрес почты
    используется как есть. Защищаемся лишь от недопустимого символа '/'.
    """
    return email.replace('/', '_')


def _generate_and_save_code(user):
    """Генерирует шестизначный код и сохраняет его пользователю."""
    code = user.generate_verification_code()
    user.verification_code = code
    user.verification_code_created_at = timezone.now()
    user.save(update_fields=['verification_code', 'verification_code_created_at'])
    return code


def _write_mail_file(user, subject, message, sent_at):
    """Создаёт файл-«письмо» в папке mails для эмуляции отправки.

    В имени файла указываем адрес почты и время отправки
    в формате ГГГГММДДЧЧММСС.
    """
    os.makedirs(MAILS_DIR, exist_ok=True)
    sent_at_local = timezone.localtime(sent_at)
    filename = f'{_safe_filename(user.email)}_{sent_at_local:%Y%m%d%H%M%S}.txt'
    filepath = os.path.join(MAILS_DIR, filename)
    with open(filepath, 'w', encoding='utf-8') as f:
        f.write(f'Кому: {user.email}\n')
        f.write(f'Тема: {subject}\n')
        f.write('=' * 50 + '\n\n')
        f.write(message)
        f.write('\n')


def send_verification_email(user, request=None):
    """Отправляет пользователю письмо с кодом подтверждения почты.

    Вместо реальной отправки создаёт файл в папке mails/ с именем,
    соответствующим адресу почты и времени отправки. Это временная
    эмуляция для разработки.
    """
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
    _write_mail_file(user, subject, message, user.verification_code_created_at)


def send_password_reset_email(user, request=None):
    """Отправляет пользователю письмо с кодом для сброса пароля.

    Вместо реальной отправки создаёт файл в папке mails/ с именем,
    соответствующим адресу почты и времени отправки. Это временная
    эмуляция для разработки.
    """
    code = _generate_and_save_code(user)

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
    _write_mail_file(user, subject, message, user.verification_code_created_at)


def send_character_verification_code(character):
    """Генерирует код подтверждения владения персонажем и создаёт файл.

    Вместо реального обращения к игровому API создаёт текстовый файл
    с шестизначным кодом в папке characters/. Это временная заглушка
    скрипта подтверждения владения персонажем для разработки.
    """
    code = character.generate_verification_code()
    character.verification_code = code
    character.verification_code_created_at = timezone.now()
    character.save(update_fields=['verification_code', 'verification_code_created_at'])

    os.makedirs(CHARACTERS_DIR, exist_ok=True)
    created_at_local = timezone.localtime(character.verification_code_created_at)
    safe_name = character.name.replace('/', '_')
    filename = f'{safe_name}_{created_at_local:%Y%m%d%H%M%S}.txt'
    filepath = os.path.join(CHARACTERS_DIR, filename)
    with open(filepath, 'w', encoding='utf-8') as f:
        f.write(f'Персонаж: {character.name}\n')
        f.write(f'Пользователь: {character.user.email}\n')
        f.write('=' * 50 + '\n\n')
        f.write(f'Код подтверждения владения персонажем:\n\n')
        f.write(f'{code}\n\n')
        f.write('Введите этот код на сайте Albion Guilds, чтобы подтвердить владение персонажем.\n')
        f.write('Код действителен в течение 10 минут.\n')
    return code


def fetch_character_stats(character):
    """Заполняет статистику персонажа по внешнему API.

    Вызывается при открытии подробной страницы персонажа. На данный момент
    это заглушка: вместо реального HTTP-запроса к игровому API данные
    заполняются значениями по умолчанию (Fame = 0, Guild/Alliance =
    'AnyGuild'/'AnyAlliance'). При подключении реального API здесь будет
    выполняться запрос по имени персонажа.
    """
    # TODO: реальный HTTP-запрос к внешнему API Albion Online по character.name
    data = {
        'fame_pve': 0,
        'fame_pvp': 0,
        'fame_gathering': 0,
        'fame_crafting': 0,
        'guild': 'AnyGuild',
        'alliance': 'AnyAlliance',
    }

    character.fame_pve = data['fame_pve']
    character.fame_pvp = data['fame_pvp']
    character.fame_gathering = data['fame_gathering']
    character.fame_crafting = data['fame_crafting']
    character.guild = data['guild']
    character.alliance = data['alliance']
    character.save(update_fields=[
        'fame_pve', 'fame_pvp', 'fame_gathering', 'fame_crafting',
        'guild', 'alliance',
    ])
    return data