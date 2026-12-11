"""Regression tests for the SQLite lock fix and last_activity throttling."""

from datetime import datetime, timedelta

from app import app, db
from backend.app.module import User
from conftest import login

SENTINEL = datetime(2020, 1, 1, 0, 0, 0)


def _set_activity(user_id, value):
    user = db.session.get(User, user_id)
    user.last_activity = value
    db.session.commit()
    # The test client reuses this app context; drop stale cached rows so the
    # next request loads the value we just wrote.
    db.session.expire_all()


def _get_activity(user_id):
    db.session.expire_all()
    return db.session.get(User, user_id).last_activity


def test_sqlite_engine_has_busy_timeout():
    options = app.config.get('SQLALCHEMY_ENGINE_OPTIONS') or {}
    assert options.get('connect_args', {}).get('timeout') == 30


def test_static_requests_do_not_write_activity(client, user1):
    login(client, 'alice', 'password123')
    _set_activity(user1.id, SENTINEL)

    response = client.get('/static/css/style.css')

    assert response.status_code == 200
    assert _get_activity(user1.id) == SENTINEL


def test_polling_does_not_write_activity(client, user1):
    login(client, 'alice', 'password123')
    _set_activity(user1.id, SENTINEL)

    response = client.get('/api/notifications/poll?type=message&limit=5&after_id=0')

    assert response.status_code == 200
    assert _get_activity(user1.id) == SENTINEL


def test_activity_is_throttled(client, user1):
    login(client, 'alice', 'password123')
    recent = datetime.utcnow() - timedelta(seconds=10)
    _set_activity(user1.id, recent)
    before = _get_activity(user1.id)

    client.get('/')

    assert _get_activity(user1.id) == before


def test_activity_updates_when_stale(client, user1):
    login(client, 'alice', 'password123')
    old = datetime.utcnow() - timedelta(minutes=5)
    _set_activity(user1.id, old)

    client.get('/')

    assert _get_activity(user1.id) > old
