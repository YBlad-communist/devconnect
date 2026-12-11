# Демо-деплой DevConnect (IP, self-signed HTTPS)

Инструкция развёртывания полного стека на Linux-сервере (VPS) с публичным IP,
без домена — HTTPS на самоподписанном сертификате. Подходит для демо.

## Архитектура стека

`docker-compose.yml` поднимает:

- `db` — PostgreSQL 16 (схема создаётся Alembic; сервис `migrate`)
- `redis-master` / `redis-replica` / `redis-sentinel` — Redis с репликацией и паролем
- `web` — Gunicorn (Flask), порт `8000`, healthcheck `/health`
- `celery-worker` / `celery-beat` — фоновые и периодические задачи
- `nginx` — реверс-прокси, HTTPS, WebSocket, раздача статики/uploads
- `certbot` — автообновление сертификатов (для self-signed не нужен)
- `prometheus` / `grafana` — метрики и дашборды

## Требования

- Linux VPS (Ubuntu/Debian), не менее 1 CPU / 1 GB RAM
- Docker Engine + Compose plugin
- Порты открыты: `22`, `80`, `443`

## Шаг 1. Подготовка каталога

Скопируйте репозиторий на сервер (например, в `/opt/devconnect`):

```bash
git clone <repo-url> /opt/devconnect
cd /opt/devconnect
```

## Шаг 2. Секреты и .env

Задайте публичный IP сервера как DOMAIN (файлы `.env` и `secrets/*.txt` в репозиторий **не попадают** — см. `.gitignore`/`.dockerignore`):

```bash
IP=$(curl -4 -s ifconfig.me)
echo "DOMAIN=$IP" >> .env
```

Сгенерируйте недостающие секреты:

```bash
openssl rand -hex 32 > secrets/db_password.txt
openssl rand -hex 32 > secrets/db_replication_password.txt
openssl rand -hex 24 > secrets/grafana_admin_password.txt
```

Впишите в `.env` (обязательно для redis):

```
SECRET_KEY=<надёжный, >=32 символов>
REDIS_PASSWORD=<тот же, что задан в .env; обязателен>
FLASK_ENV=production
FLASK_DEBUG=0
```

> `DATABASE_URL` можно не задавать: контейнеры (включая `migrate`) соберут URI
> из `POSTGRES_PASSWORD_FILE` (docker secret `db_password`).
>
> Схему создаёт отдельный сервис `migrate` (`alembic upgrade head`); `web`
> стартует только после его успешного завершения.

## Шаг 3. Самоподписанный сертификат (первый запуск без домена)

nginx в 443-блоке требует сертификат. Пока нет реального домена — сгенерируйте
self-signed в каталог, который nginx монтирует из `certbot/conf`:

```bash
DOMAIN=$IP
mkdir -p "certbot/conf/live/$DOMAIN"
openssl req -x509 -nodes -newkey rsa:2048 -days 365 \
  -keyout "certbot/conf/live/$DOMAIN/privkey.pem" \
  -out   "certbot/conf/live/$DOMAIN/fullchain.pem" \
  -subj "/CN=$DOMAIN"
```

(Тот же шаг автоматически делает Ansible-плейбук `deploy.yml`.)

## Шаг 4. Запуск

```bash
docker compose up -d --build
```

Сервис `migrate` выполняет `alembic upgrade head` на пустой БД и идемпотентен
при повторном запуске. Все таблицы и колонки моделей присутствуют, а устаревшие
колонки из первой схемы ослаблены до `NULL` — иначе вставки из нового кода
падали бы на PostgreSQL. Это проверяет `tests/test_migrations.py`.

## Шаг 5. Проверка

```bash
curl -f http://localhost/health        # → 200 (nginx, порт 80)
curl -k https://$IP/health            # → 200 (self-signed)
docker compose ps                     # все сервисы healthy/up
```

Откройте `https://$IP/` в браузере. Предупреждение о сертификате — ожидаемо для
демо; обойдите его, чтобы попасть в приложение.

## Шаг 6. Обновление

```bash
git pull                      # или git clone заново
docker compose up -d --build  # пересборка только изменённых сервисов
```

## Бэкапы

```bash
# бэкап БД + файлов, копия остаётся в ./backups на хосте
docker compose run --rm -v "$PWD/backups:/app/backups" web \
  python scripts/backup.py --out /app/backups --keep 14

# восстановление (остановите web/worker)
docker compose stop web celery-worker celery-beat
docker compose run --rm web python scripts/restore.py \
  /app/backups/devconnect-backup-YYYYMMDD-HHMMSS --yes
docker compose start web celery-worker celery-beat
```

Подробности, cron и проверка восстановления: `deploy/BACKUP.md`.

## Переход на реальный домен + Let's Encrypt (позже)

1. В `.env` задайте `DOMAIN=<ваш домен>`.
2. Удалите self-signed серт и снимите 443-фолбэк при необходимости.
3. Один раз выдайте сертификат:
   `docker compose run --rm certbot certonly --webroot -w /var/www/certbot -d <домен>`
4. `docker compose restart nginx` — certbot далее обновляет автоматически.

## Автоматизация (опционально)

`deploy.yml` — Ansible-плейбук: ставит Docker/UFW/fail2ban, клонирует репо,
генерирует секреты и self-signed серт, поднимает стек и проверяет `/health`.

```bash
ansible-playbook -i inventory deploy.yml
```

Укажите актуальный `repo`/`dest`/`inventory` под ваш сервер.
## Единый запуск web

```bash
gunicorn -c deploy/gunicorn.conf.py app:app
```

Один eventlet-процесс; `web` слушает `8000`, nginx проксирует на `web:8000`, `/socket.io/` передаёт WebSocket.
