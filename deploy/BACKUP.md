# Бэкапы и восстановление

Скрипты не импортируют приложение и читают `.env` из корня проекта. Реальные
секреты никуда не пишутся: `pg_dump` берёт URL из `DATABASE_URL`, а если её нет —
теми же `POSTGRES_PASSWORD_FILE`/`POSTGRES_PASSWORD`, что и приложение.

## Что попадает в бэкап

- **База данных** — PostgreSQL: `pg_dump --format=custom`; SQLite: копия через
  `sqlite3.backup()` (файл остаётся консистентным при работающем приложении).
- **Файлы** — `UPLOAD_FOLDER` (приватные файлы чатов, по умолчанию `./uploads`)
  и `STATIC_UPLOADS_FOLDER` (публичные, по умолчанию `./static/uploads`).
- **`manifest.json`** — время, размеры и `sha256`; при восстановлении скрипт
  проверяет контрольные суммы.

Каталог: `backups/devconnect-backup-YYYYMMDD-HHMMSS/`, хранится последние
`--keep` копий (по умолчанию 14).

## Ежедневный бэкап

```bash
# проверить вручную
python scripts/backup.py --out /var/backups/devconnect --keep 14

# cron: каждый день в 03:00
0 3 * * * cd /srv/devconnect && .venv/bin/python scripts/backup.py --out /var/backups/devconnect --keep 14 >> /var/log/devconnect-backup.log 2>&1
```

Для PostgreSQL на сервере должен быть `pg_dump` (`postgresql-client`).
Копии с сервера нужно увозить: `rclone`, `restic` или S3-бакет
(`S3_BACKUP_BUCKET` уже есть в `.env.example`).

### Docker

```bash
docker compose run --rm -v "$PWD/backups:/app/backups" web \
  python scripts/backup.py --out /app/backups --keep 14

docker compose run --rm web python scripts/restore.py \
  /app/backups/devconnect-backup-YYYYMMDD-HHMMSS --yes
```

## Восстановление

1. Остановить приложение (чтобы никто не писал в БД):
   `systemctl stop devconnect` или `docker compose stop web celery-worker celery-beat`.
2. Восстановить:
   ```bash
   python scripts/restore.py backups/devconnect-backup-20261201-030000 --yes
   ```
   Только БД или только файлы: `--db-only`, `--uploads-only`.
   Пути файлов можно задать явно: `--uploads-dir`, `--static-uploads-dir`.
3. Запустить приложение и проверить `GET /health`, вход, одну идею и один чат.

`pg_restore --clean --if-exists` перезаписывает объекты в целевой БД.
Для SQLite файл БД заменяется целиком.

## Проверка бэкапа

Раз в месяц (или перед бетой) восстановить копию в отдельную БД и убедиться,
что приложение стартует:

```bash
export DATABASE_URL=postgresql://devconnect:...@127.0.0.1:5432/devconnect_restore_test
python scripts/restore.py backups/devconnect-backup-... --yes --db-only
```

Бэкап, который ни разу не восстанавливали, бэкапом не считается.
