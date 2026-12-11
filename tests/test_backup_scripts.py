import json
import sqlite3
import tarfile
from pathlib import Path

import pytest

from scripts.backup import (
    archive_uploads,
    backup_sqlite,
    create_backup,
    prune,
    restore_sqlite,
    restore_uploads,
    sha256_file,
)


def _make_sqlite(path: Path) -> None:
    conn = sqlite3.connect(str(path))
    conn.execute('CREATE TABLE t (id INTEGER PRIMARY KEY, value TEXT)')
    conn.execute("INSERT INTO t (value) VALUES ('hello')")
    conn.commit()
    conn.close()


def test_sqlite_backup_and_restore(tmp_path):
    src = tmp_path / 'app.db'
    _make_sqlite(src)

    dump = tmp_path / 'backup.sqlite'
    backup_sqlite('sqlite:///' + src.as_posix(), dump)
    assert dump.is_file()
    assert len(sha256_file(dump)) == 64

    with sqlite3.connect(str(dump)) as conn:
        assert conn.execute('SELECT value FROM t').fetchone()[0] == 'hello'

    restored = tmp_path / 'restored.db'
    restore_sqlite(dump, 'sqlite:///' + restored.as_posix())
    with sqlite3.connect(str(restored)) as conn:
        assert conn.execute('SELECT value FROM t').fetchone()[0] == 'hello'


def test_uploads_archive_roundtrip(tmp_path):
    uploads = tmp_path / 'uploads'
    static = tmp_path / 'static_uploads'
    (uploads / 'chat_media').mkdir(parents=True)
    (static / 'images').mkdir(parents=True)
    (uploads / 'chat_media' / 'a.bin').write_bytes(b'private')
    (static / 'images' / 'b.png').write_bytes(b'public')

    archive = tmp_path / 'uploads.tar.gz'
    count = archive_uploads({'uploads': uploads, 'static_uploads': static}, archive)
    assert count == 2

    new_uploads = tmp_path / 'restore_private'
    new_static = tmp_path / 'restore_public'
    restored = restore_uploads(archive, new_uploads, new_static)
    assert restored == 2
    assert (new_uploads / 'chat_media' / 'a.bin').read_bytes() == b'private'
    assert (new_static / 'images' / 'b.png').read_bytes() == b'public'


def test_uploads_archive_rejects_path_traversal(tmp_path):
    evil = tmp_path / 'evil.txt'
    evil.write_text('x', encoding='utf-8')
    archive = tmp_path / 'evil.tar.gz'
    with tarfile.open(archive, 'w:gz') as tar:
        tar.add(evil, arcname='uploads/../../evil.txt')

    with pytest.raises(RuntimeError):
        restore_uploads(archive, tmp_path / 'up', tmp_path / 'static')


def test_prune_keeps_latest(tmp_path):
    for name in ('devconnect-backup-20260101-000000', 'devconnect-backup-20260102-000000',
                 'devconnect-backup-20260103-000000'):
        (tmp_path / name).mkdir()
    removed = prune(tmp_path, keep=2)
    assert [p.name for p in removed] == ['devconnect-backup-20260101-000000']
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        'devconnect-backup-20260102-000000', 'devconnect-backup-20260103-000000']


def test_create_backup_manifest(tmp_path, monkeypatch):
    db = tmp_path / 'app.db'
    _make_sqlite(db)
    uploads = tmp_path / 'uploads'
    static = tmp_path / 'static_uploads'
    uploads.mkdir()
    static.mkdir()
    (uploads / 'x.txt').write_text('x', encoding='utf-8')

    monkeypatch.setenv('DATABASE_URL', 'sqlite:///' + db.as_posix())
    monkeypatch.setenv('UPLOAD_FOLDER', str(uploads))
    monkeypatch.setenv('STATIC_UPLOADS_FOLDER', str(static))

    target = create_backup(tmp_path / 'backups', keep=5)
    manifest = json.loads((target / 'manifest.json').read_text(encoding='utf-8'))
    assert manifest['database']['sha256'] == sha256_file(target / 'database.sqlite')
    assert manifest['uploads']['files'] == 1
    assert (target / 'uploads.tar.gz').is_file()


def test_database_url_falls_back_to_secret_file(tmp_path, monkeypatch):
    from scripts.backup import database_url

    monkeypatch.delenv('DATABASE_URL', raising=False)
    monkeypatch.setenv('POSTGRES_PASSWORD', 'secret')
    monkeypatch.setenv('POSTGRES_HOST', 'db')
    monkeypatch.setenv('POSTGRES_USER', 'devconnect')
    monkeypatch.setenv('POSTGRES_DB', 'devconnect')
    monkeypatch.delenv('POSTGRES_PASSWORD_FILE', raising=False)

    assert database_url() == 'postgresql+psycopg2://devconnect:secret@db:5432/devconnect'


def test_libpq_url_strips_sqlalchemy_driver():
    from scripts.backup import libpq_url

    assert libpq_url('postgresql+psycopg2://u:p@h/db') == 'postgresql://u:p@h/db'
    assert libpq_url('postgresql://u:p@h/db') == 'postgresql://u:p@h/db'
    assert libpq_url('sqlite:///x.db') == 'sqlite:///x.db'
