# Архитектура DevConnect

Документ описывает текущую структуру репозитория. URL-адреса, имена endpoint'ов, шаблоны и дизайн при переносе файлов не менялись.

## Точки входа

- `app.py` (корень репозитория) — тонкая обёртка. При `python app.py` использует `runpy.run_module("backend.app.main", run_name="__main__", alter_sys=True)`; при импорте регистрация `sys.modules['app']` сохраняет совместимость со старыми импортами (`import app`).
- `backend/app/main.py` — создаёт объект `Flask`, загружает `.env` из корня репозитория (`load_dotenv`), хранит конфигурацию, подключения (Redis, БД, SMTP, Sentry, метрики), хелперы, обработчики ошибок, Socket.IO, seed/инициализацию БД и блок регистрации маршрутов.

Запуск для разработки: `python app.py`. Для продакшена — gunicorn + nginx (`deploy/`), а не встроенный сервер Flask.

## Слои приложения

| Путь | Назначение |
|---|---|
| `backend/app/main.py` | Конфигурация и инфраструктура; хелперы (в т.ч. `_generate_and_send_email_code`, `_send_email`, проверки доступа), error handlers, Socket.IO; внизу файла — импорт и регистрация модулей маршрутов. |
| `backend/app/module.py` | Модели SQLAlchemy (`User`, `Post`, `Idea`, `Channel*`, `Message`, ...) и общие утилиты (безопасное сохранение файлов, сброс пароля и т.п.). |
| `backend/app/routes/*.py` | Обработчики HTTP-маршрутов, сгруппированные по темам. |
| `frontend/templates/` | Шаблоны Jinja (29 файлов). |
| `frontend/static/` | Статические ассеты; Flask по-прежнему раздаёт их по `/static/...` (`static_url_path='/static'`). |
| `static/uploads/` | Загруженные пользователями файлы. Папка **не переносилась**: путь берётся из `STATIC_UPLOADS_FOLDER` (по умолчанию `<корень>/static/uploads`); для неё добавлен явный маршрут `/static/uploads/<path:filename>`. Приватные файлы чата лежат в `uploads/chat_media` и не попадают в публичную раздачу. |
| `backend/migrations/` | Активные миграции Alembic; `alembic.ini` указывает `script_location = backend/migrations`. |
| `backend/migrations_legacy/` | Исторические raw-SQL миграции, используемые скриптами развёртывания (docker-compose, `DEPLOY.md`). Папка перенесена как есть и **не объединяется** с Alembic. |
| `tests/`, `security_tests/` | Тесты pytest и security-harness. |
| `deploy/`, `grafana/`, `scripts/`, `certbot/`, `.github/` | Инфраструктура развёртывания, мониторинг, служебные скрипты и CI. |

## Маршруты

Модули в `backend/app/routes/`: `public`, `auth`, `e2ee`, `posts`, `ideas`, `channels`, `chats`, `admin`, `media`. Каждый содержит функцию `register(app)`, которая регистрирует свои обработчики декораторами `@app.route(...)`.

- Blueprint'ы с префиксом **не используются**: префиксы изменили бы URL. Все правила и имена функций (а значит, `url_for()` и редиректы) сохранены прежними.
- Порядок регистрации в `main.py`: `public, auth, e2ee, posts, ideas, channels, chats, admin, media`.
- Обработчики импортируют из `backend.app.main` необходимые хелперы и модели; `main.py` импортирует модули маршрутов **внизу файла**, после определения всех хелперов. Для запуска через `runpy` (`python app.py`) в начале `main.py` установлен псевдоним `sys.modules.setdefault('backend.app.main', ...)`.
- Хелперы, конфигурация, обработчики ошибок и Socket.IO остаются в `main.py`; обработчики маршрутов сгруппированы по темам и регистрируются через `register(app)`.
- Набор маршрутов и имена endpoint'ов стабильны: `url_for()` и редиректы работают как раньше.

## Конфигурация и секреты

Переменные читаются в `backend/app/main.py` через `os.environ` / `dotenv` (см. `docs/ENV.md` и `.env.example`). Файл `.env`, базы данных (`*.db`) и `secrets/` игнорируются Git; реальные секреты в репозиторий не попадают и не выводятся в логи.

## Тесты

- `python -m pytest -q` — полный набор тестов проекта.
- Тесты принудительно включают `FEATURE_DM`, `FEATURE_FOLLOWERS`, `FEATURE_HASHTAGS`, `FEATURE_POSTS` (см. `tests/conftest.py`); в dev-окружении часть фич по умолчанию выключена, поэтому, например, `/feed` может отдавать 404 — это ожидаемое поведение `feature_required`.
- Некоторые тесты подменяют глобалы (`HAS_GITHUB_OAUTH`, `EMAIL_CODE_RESEND_COOLDOWN`, `_generate_and_send_email_code`). После разделения обработчики хранят свои значения в `backend.app.routes.auth`, поэтому такие подмены делаются одновременно в `backend.app.main` и в `backend.app.routes.auth`.
