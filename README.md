# DevConnect

Платформа для IT-разработчиков: публикуйте проекты/идеи, отмечайте нужный стек и роли, собирайте команду и общайтесь в чате проекта.

## Запуск за 5 шагов (локально)

1. **Окружение и зависимости**
   ```bash
   python -m venv .venv
   # Windows: .venv\Scripts\activate
   # Linux/macOS: source .venv/bin/activate
   pip install -r requirements.txt
   # For tests/linting, instead use: pip install -r requirements-dev.txt
   ```

2. **Настройка переменных окружения**
   ```bash
   # Windows (PowerShell): Copy-Item .env.example .env
   # Linux/macOS: cp .env.example .env
   ```
   В `.env` обязательно задайте `SECRET_KEY` (случайная строка длиной ≥ 32):
   ```bash
   python -c "import secrets; print(secrets.token_urlsafe(32))"
   ```

3. **База данных**
   - Быстрый старт (SQLite по умолчанию, `DATABASE_URL` не задан): таблицы создаются автоматически при запуске.
   - PostgreSQL: укажите `DATABASE_URL` и при необходимости примените миграции Alembic:
     ```bash
     alembic upgrade head
     ```

4. **Запуск приложения**
   ```bash
   python app.py
   # или: flask run
   ```
   Корневой `app.py` — тонкая обёртка: он запускает `backend.app.main` (точка входа и конфигурация в `backend/app/main.py`).
   Приложение будет доступно по адресу, указанному в выводе (обычно http://127.0.0.1:5000).

5. **(Опционально) Тесты**
   ```bash
   pip install -r requirements-dev.txt
   python -m pytest
   ```

## Флаги функций (FEATURE_*)

Переключаются через переменные окружения / `.env` (см. `.env.example`). Значения «включено»: `1`, `true`, `yes`, `on`.

| Флаг | По умолчанию | Описание |
|---|---|---|
| `FEATURE_DM` | `0` (OFF) | Личные сообщения и E2EE |
| `FEATURE_FOLLOWERS` | `0` (OFF) | Подписки и подписчики |
| `FEATURE_HASHTAGS` | `0` (OFF) | Хэштеги и лента по хэштегам |
| `FEATURE_POSTS` | `0` (OFF) | Пользовательская лента постов (`/feed`) |
| `FEATURE_NEWS` | `1` (ON) | Лента новостей и событий (`/news`) |

Всегда доступны (ядро): вход/регистрация и профиль, проекты/идеи (создание, просмотр, отклики, чат проекта), поиск, данные GitHub. Приложение стартует без Redis/Grafana/Prometheus/Celery (rate limiting без Redis — в памяти).

## Структура проекта

```
app.py                  тонкая обёртка запуска (runpy -> backend.app.main)
backend/app/
  main.py               конфигурация, инфраструктура, хелперы, ошибки, socketio, register-блок
  module.py             модели БД и общие утилиты
  routes/               обработчики по темам: public, auth, e2ee, posts, ideas,
                        channels, chats, admin, media (каждый — register(app))
backend/migrations/     миграции Alembic (alembic upgrade head)
backend/migrations_legacy/  исторические SQL-скрипты (не смешивать с Alembic)
frontend/templates/     шаблоны Jinja
frontend/static/        CSS/JS/шрифты/изображения (URL вида /static/... не изменились)
static/uploads/         загруженные пользователями файлы (папка не переносилась)
docs/                   ARCHITECTURE.md, ENV.md
tests/, security_tests/ тесты pytest и security-harness
```

Подробности — `docs/ARCHITECTURE.md`; переменные окружения — `docs/ENV.md` и `.env.example`.

## Дополнительно

- Docker/продакшен: `docker-compose.yml`, `nginx.conf`, `deploy.yml` (требуются секреты/переменные, см. `.env.example`).
- Вход через GitHub OAuth: задайте `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET` и (за прокси) `GITHUB_REDIRECT_URI`; callback — `/auth/github/callback`, он должен совпадать с URL в настройках GitHub.
- Демо-данные для пустой базы: `flask --app app seed-demo` или `python seed.py --users 20 --projects 10`.

## Единый запуск в production

Один процесс, `eventlet`, Flask-SocketIO:

```bash
gunicorn -c deploy/gunicorn.conf.py app:app
```

- Docker использует тот же `CMD`.
- `Procfile` использует тот же вызов.
- `fly.toml` использует `Dockerfile`.
- Адрес/порт: `BIND_HOST`/`BIND_PORT` или `PORT`; Docker-дефолт `0.0.0.0:8000`.
- `python app.py` остаётся только для разработки.
- nginx проксирует `/socket.io/` с `Upgrade`/`Connection`.
