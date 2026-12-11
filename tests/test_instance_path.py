"""All launch modes must use the same instance directory (and SQLite file)."""

from pathlib import Path

from app import app

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_instance_path_is_repo_root_instance():
    assert Path(app.instance_path).resolve() == (REPO_ROOT / 'instance').resolve()
