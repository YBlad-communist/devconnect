"""backup_database must not use a shell, must check returncode and must not swallow errors."""
import sys
from unittest.mock import MagicMock

import pytest

import celery_app


@pytest.fixture
def run(monkeypatch, tmp_path):
    """Mock subprocess.run (creates raw sql file), boto3, and capture call args."""
    captured = {}

    def fake_run(argv, **kwargs):
        captured["argv"] = argv
        captured["kwargs"] = kwargs
        # locate --file target and create a dummy raw SQL file
        if "--file" in argv:
            raw = argv[argv.index("--file") + 1]
            with open(raw, "w") as f:
                f.write("SELECT 1;")
        m = MagicMock()
        m.returncode = 0
        m.stderr = b""
        return m

    monkeypatch.setattr("subprocess.run", fake_run)

    fake_s3 = MagicMock()
    fake_boto3 = MagicMock()
    fake_boto3.client.return_value = fake_s3
    monkeypatch.setitem(sys.modules, "boto3", fake_boto3)

    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pw@localhost/db")
    monkeypatch.setenv("S3_BACKUP_BUCKET", "my-bucket")
    monkeypatch.setattr("tempfile.gettempdir", lambda: str(tmp_path))
    return captured, fake_s3


def test_no_shell_argv_list_and_pg_dump_file(run):
    captured, _ = run
    celery_app.tasks.backup_database()
    argv = captured["argv"]
    assert isinstance(argv, list), "argv must be a list, not a shell string"
    assert captured["kwargs"].get("shell", False) is False, "shell must be False"
    assert argv[0] == "pg_dump"
    assert "--file" in argv
    assert "--clean" in argv and "--if-exists" in argv
    assert "--" in argv, "end-of-options before conninfo"
    # conninfo passed as a single opaque argument
    assert argv[-1] == "postgresql://user:pw@localhost/db"


def test_database_url_injection_is_not_a_shell_command(monkeypatch, run):
    captured, _ = run
    evil = "postgresql://x;touch /tmp/pwned$(id)|sh&&id`id`"
    monkeypatch.setenv("DATABASE_URL", evil)
    celery_app.tasks.backup_database()
    argv = captured["argv"]
    assert captured["kwargs"].get("shell", False) is False
    assert evil in argv, "evil DATABASE_URL is a single argv element"
    assert not isinstance(argv, str)


def test_nonzero_returncode_raises_and_cleans_up(run, monkeypatch, tmp_path):
    captured, _ = run

    def failing_run(argv, **kwargs):
        if "--file" in argv:
            raw = argv[argv.index("--file") + 1]
            with open(raw, "w") as f:
                f.write("partial")
        m = MagicMock(); m.returncode = 1; m.stderr = b"boom"
        return m

    monkeypatch.setattr("subprocess.run", failing_run)
    with pytest.raises(RuntimeError):
        celery_app.tasks.backup_database()
    # raw artifact cleaned up
    leftovers = list(tmp_path.glob("*.sql"))
    assert not leftovers


def test_skips_when_no_bucket_or_db(monkeypatch, run):
    captured, _ = run
    monkeypatch.setenv("S3_BACKUP_BUCKET", "")
    assert celery_app.tasks.backup_database() is None
    assert "argv" not in captured


def test_produces_gzip_and_uploads_to_s3(run, tmp_path):
    _, fake_s3 = run
    celery_app.tasks.backup_database()
    # S3 upload called with a .sql.gz file
    assert fake_s3.upload_file.called
    args, _ = fake_s3.upload_file.call_args
    local_path, bucket, key = args
    assert local_path.endswith(".sql.gz")
    assert bucket == "my-bucket"
    assert key.endswith(".sql.gz")
