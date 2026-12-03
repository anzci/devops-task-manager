# Планировщик задач

Небольшое веб-приложение на Python и PostgreSQL. Есть вход по имени и паролю, управление задачами, поиск, фильтры и сводка.

## Требования

- Python 3.10+
- PostgreSQL 14+

## Запуск

1. Создайте базу и пользователя в PostgreSQL, например:

   ```sql
   CREATE USER task_manager WITH PASSWORD 'change-me';
   CREATE DATABASE task_manager OWNER task_manager;
   ```

2. Создайте виртуальное окружение и установите зависимости:

   ```bash
   python3 -m venv .venv
   . .venv/bin/activate
   pip install -r requirements.txt
   ```

3. Скопируйте `.env.example` в `.env` и при необходимости измените `DATABASE_URL`.
4. Запустите сайт:

   ```bash
   python app.py
   ```

   При первом запуске приложение создаёт таблицы и пользователя `admin` с паролем `qwerty`.
5. Откройте <http://127.0.0.1:8000>.

Пароль демонстрационный. Для учебного проекта не используйте его в публичной среде.

## Проверка тестов

```bash
python -m unittest discover -s tests -v
```
