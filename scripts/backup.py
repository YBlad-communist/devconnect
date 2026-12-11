#!/usr/bin/env python3
"""Create a consistent backup of the DevConnect database and uploaded files.

PostgreSQL is backed up with ``pg_dump --format=custom`` (restore with
``pg_restore``).  SQLite is copied through the sqlite3 backup API so the file
stays consistent while the app is running.

Usage (cron-friendly, reads ``.env`` from the project root)::

    python scripts/backup.py
    python scripts/backup.py --out /var/backups/devconnect --keep 14

Environment:
    DATABASE_URL          app database URL (required)
    UPLOAD_FOLDER         private uploads (chat media); default ./uploads
    STATIC_UPLOADS_FOLDER public uploads; default ./static/uploads
    BACKUP_DIR            destination; default ./backups
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKUP_PREFIX = 'devconnect-backup-'


def load_dotenv(path: Path = ROOT / '.env') -> None:
    """Minimal .env loader: existing environment always wins."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding='utf-8', errors='replace').splitlines():
        line = raw.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        key, value = line.split('=', 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def database_url() -> str:
    """DATABASE_URL or the same secret-based resolution the app uses."""
    url = (os.environ.get('DATABASE_URL') or '').strip()
    if url:
        return url
    sys.path.insert(0, str(ROOT))
    from database import resolve_database_uri  # local import: backup stays lightweight
    return resolve_database_uri('')


def libpq_url(url: str) -> str:
    """Strip SQLAlchemy driver suffixes; pg_dump/pg_restore only know libpq."""
    for prefix in ('postgresql+psycopg2://', 'postgresql+psycopg://'):
        if url.startswith(prefix):
            return 'postgresql://' + url[len(prefix):]
    return url


def sqlite_path(url: str) -> Path:
    if not url.startswith('sqlite:'):
        raise ValueError('not a sqlite URL')
    raw = url.split('sqlite:///', 1)[-1]
    path = Path(raw)
    if not path.is_absolute():
        path = ROOT / path
    return path


def backup_sqlite(url: str, dest: Path) -> None:
    src_path = sqlite_path(url)
    if not src_path.is_file():
        raise FileNotFoundError(f'SQLite database not found: {src_path}')
    src = sqlite3.connect(f'file:{src_path.as_posix()}?mode=ro', uri=True)
    dst = sqlite3.connect(str(dest))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def backup_postgres(url: str, dest: Path) -> None:
    if shutil.which('pg_dump') is None:
        raise RuntimeError('pg_dump not found; install postgresql-client')
    subprocess.run(
        ['pg_dump', '--format=custom', '--no-owner', '--no-privileges',
         '--file', str(dest), libpq_url(url)],
        check=True,
    )


def backup_database(url: str, dest: Path) -> None:
    if url.startswith('sqlite:'):
        backup_sqlite(url, dest)
    else:
        backup_postgres(url, dest)


def restore_sqlite(src: Path, url: str) -> None:
    dest_path = sqlite_path(url)
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    if dest_path.exists():
        dest_path.unlink()
    shutil.copy2(src, dest_path)


def archive_uploads(paths: dict[str, Path], dest: Path) -> int:
    """Write ``uploads/...`` and ``static_uploads/...`` into one tar.gz."""
    count = 0
    with tarfile.open(dest, 'w:gz') as archive:
        for arc_root, folder in paths.items():
            if not folder.is_dir():
                continue
            for item in sorted(folder.rglob('*')):
                if item.is_file():
                    archive.add(item, arcname=f'{arc_root}/{item.relative_to(folder).as_posix()}')
                    count += 1
    return count


def _safe_join(root: Path, relative: str) -> Path:
    candidate = (root / relative).resolve()
    root_resolved = root.resolve()
    if root_resolved != candidate and root_resolved not in candidate.parents:
        raise RuntimeError(f'unsafe path in archive: {relative}')
    return candidate


def restore_uploads(archive_path: Path, uploads_dir: Path, static_dir: Path) -> int:
    """Extract ``uploads/`` and ``static_uploads/`` into their real folders."""
    restores = {'uploads': uploads_dir, 'static_uploads': static_dir}
    count = 0
    with tarfile.open(archive_path, 'r:gz') as archive:
        for member in archive.getmembers():
            if member.issym() or member.islnk() or not member.isfile():
                continue
            top, _, relative = member.name.partition('/')
            if top not in restores or not relative:
                continue
            dest_root = restores[top]
            dest = _safe_join(dest_root, relative)
            dest.parent.mkdir(parents=True, exist_ok=True)
            source = archive.extractfile(member)
            if source is None:
                continue
            with source, dest.open('wb') as out:
                shutil.copyfileobj(source, out)
            count += 1
    return count


def prune(backup_dir: Path, keep: int) -> list[Path]:
    if keep <= 0:
        return []
    backups = sorted(
        (p for p in backup_dir.iterdir()
         if p.is_dir() and p.name.startswith(BACKUP_PREFIX)),
        key=lambda p: p.name,
    )
    removed = []
    for old in backups[:-keep]:
        shutil.rmtree(old, ignore_errors=True)
        removed.append(old)
    return removed


def create_backup(out_dir: Path, keep: int, include_db: bool = True,
                  include_uploads: bool = True) -> Path:
    url = database_url()
    if include_db and not url:
        raise SystemExit('DATABASE_URL is not set (and POSTGRES_PASSWORD_FILE is unavailable)')

    stamp = datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')
    target = out_dir / f'{BACKUP_PREFIX}{stamp}'
    target.mkdir(parents=True, exist_ok=False)

    manifest: dict = {'created_at': datetime.now(timezone.utc).isoformat()}

    if include_db:
        db_file = target / ('database.sqlite' if url.startswith('sqlite:') else 'database.dump')
        backup_database(url, db_file)
        manifest['database'] = {
            'file': db_file.name,
            'sha256': sha256_file(db_file),
            'size': db_file.stat().st_size,
        }

    if include_uploads:
        uploads_dir = Path(os.environ.get('UPLOAD_FOLDER') or ROOT / 'uploads')
        static_dir = Path(os.environ.get('STATIC_UPLOADS_FOLDER') or ROOT / 'static' / 'uploads')
        uploads_file = target / 'uploads.tar.gz'
        files = archive_uploads({'uploads': uploads_dir, 'static_uploads': static_dir}, uploads_file)
        manifest['uploads'] = {
            'file': uploads_file.name,
            'sha256': sha256_file(uploads_file),
            'size': uploads_file.stat().st_size,
            'files': files,
            'paths': {'uploads': str(uploads_dir), 'static_uploads': str(static_dir)},
        }

    (target / 'manifest.json').write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding='utf-8'
    )
    removed = prune(out_dir, keep)
    for old in removed:
        print(f'pruned {old}', file=sys.stderr)
    return target


def main(argv=None) -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description='Back up the DevConnect database and uploads.')
    parser.add_argument('--out', default=os.environ.get('BACKUP_DIR', str(ROOT / 'backups')))
    parser.add_argument('--keep', type=int, default=int(os.environ.get('BACKUP_KEEP', '14')),
                        help='how many backup directories to keep (default: 14)')
    parser.add_argument('--skip-db', action='store_true')
    parser.add_argument('--skip-uploads', action='store_true')
    args = parser.parse_args(argv)

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    target = create_backup(out_dir, args.keep,
                           include_db=not args.skip_db,
                           include_uploads=not args.skip_uploads)
    print(target)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
