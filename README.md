# Albion Guilds

Сайт для управления гильдией в Albion Online: ростер, явки, банк, рейды, регир-фонд.
См. [`../PLAN.md`](../PLAN.md) (план разработки) и [`../research/`](../research/) (исследования).

## Стек

- Python 3.12+, Django 6.1
- PostgreSQL
- DRF + django-cors-headers (задел под API/фронтенд)

## Быстрый старт

```bash
# 1. Виртуальное окружение и зависимости
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 2. Конфигурация
cp .env.example .env
# сгенерируйте SECRET_KEY и подставьте его в .env:
python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
# заполните DB_PASSWORD

# 3. База данных (PostgreSQL должен быть запущен)
sudo -u postgres createuser iofakh        # роль с именем из DB_USER
sudo -u postgres createdb -O iofakh ag    # база из DB_NAME
# при необходимости задайте пароль роли: sudo -u postgres psql -c "ALTER USER iofakh PASSWORD '...';"

# 4. Миграции и запуск
python manage.py migrate
python manage.py runserver
```

Сайт: http://127.0.0.1:8000/

## Тесты

```bash
python manage.py test
```

## Конфигурация (.env)

| Переменная | Назначение |
|---|---|
| `SECRET_KEY` | секретный ключ Django (обязательна, без дефолта) |
| `DEBUG` | режим отладки (`True` в разработке) |
| `ALLOWED_HOSTS` | список хостов через запятую |
| `DB_NAME` / `DB_USER` / `DB_PASSWORD` / `DB_HOST` / `DB_PORT` | параметры PostgreSQL |
| `MAIL_BACKEND` | `console` (по умолчанию) или `smtp`; при `smtp` — `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_USE_TLS` |
| `DEFAULT_FROM_EMAIL` | адрес отправителя |
| `CORS_ALLOWED_ORIGINS` | разрешённые источники CORS |

## Замечания для разработки

- Письма в режиме `console` печатаются в консоль с `runserver` (коды подтверждения брать оттуда).
- Коды подтверждения владения персонажем (эмуляция игрового канала) пишутся в файлы
  в папке `characters/` — папка в `.gitignore`, в репозиторий не попадает.
- Защита от подбора кодов: 5 неудачных попыток → блокировка ввода на 15 минут
  (по IP и форме; в production нужен внешний кэш, например Redis — см. Django CACHES).