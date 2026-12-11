#!/usr/bin/env python3
"""Restore a backup created by ``scripts/backup.py``.

Stop the application before restoring.  The database is overwritten:

    python scripts/restore.py backups/devconnect-backup-20261201-120000 --yes

Use ``--db-only`` or ``--uploads-only`` to restore just one part.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from backup import (  # noqa: E402  (same directory)
    ROOT,
    libpq_url,
    load_dotenv,
    restore_sqlite,
    restore_uploads,
    sha256_file,
    sqlite_path,
)

APPROVED_FLAG = '--yes'


def _verify(backup: Path, entry: dict) -> Path:
    path = backup / entry['file']
    if not path.is_file():
        raise SystemExit(f'missing file: {path}')
    actual = sha256_file(path)
    if actual != entry['sha256']:
        raise SystemExit(f'checksum mismatch for {path.name}: {actual} != {entry["sha256"]}')
    return path


def restore_database(backup: Path, entry: dict, url: str) -> None:
    src = _verify(backup, entry)
    if src.name.endswith('.sqlite'):
        restore_sqlite(src, url)
        print(f'restored SQLite database -> {sqlite_path(url)}')
        return
    if shutil.which('pg_restore') is None:
        raise SystemExit('pg_restore not found; install postgresql-client')
    subprocess.run(
        ['pg_restore', '--clean', '--if-exists', '--no-owner', '--no-privileges',
         '--dbname', libpq_url(url), str(src)],
        check=True,
    )
    print('restored PostgreSQL database')


def main(argv=None) -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description='Restore a DevConnect backup.')
    parser.add_argument('backup', help='backup directory (contains manifest.json)')
    parser.add_argument('--yes', action='store_true', help='confirm overwriting data')
    parser.add_argument('--db-only', action='store_true')
    parser.add_argument('--uploads-only', action='store_true')
    parser.add_argument('--uploads-dir', default=None,
                        help='private uploads folder (default: $UPLOAD_FOLDER or ./uploads)')
    parser.add_argument('--static-uploads-dir', default=None,
                        help='public uploads folder (default: $STATIC_UPLOADS_FOLDER or ./static/uploads)')
    args = parser.parse_args(argv)

    if not args.yes:
        print('Refusing to overwrite data without --yes', file=sys.stderr)
        return 2

    backup = Path(args.backup)
    manifest_path = backup / 'manifest.json'
    if not manifest_path.is_file():
        raise SystemExit(f'manifest.json not found in {backup}')
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))

    url = os.environ.get('DATABASE_URL', '').strip()

    if not args.uploads_only:
        if 'database' not in manifest:
            raise SystemExit('backup has no database part')
        if not url:
            raise SystemExit('DATABASE_URL is not set')
        restore_database(backup, manifest['database'], url)

    if not args.db_only:
        if 'uploads' not in manifest:
            raise SystemExit('backup has no uploads part')
        _verify(backup, manifest['uploads'])
        uploads_dir = Path(args.uploads_dir or os.environ.get('UPLOAD_FOLDER') or ROOT / 'uploads')
        static_dir = Path(args.static_uploads_dir or os.environ.get('STATIC_UPLOADS_FOLDER')
                          or ROOT / 'static' / 'uploads')
        count = restore_uploads(backup / manifest['uploads']['file'], uploads_dir, static_dir)
        print(f'restored {count} uploaded files -> {uploads_dir}, {static_dir}')

    return 0


if __name__ == '__main__':
    raise SystemExit(main())
