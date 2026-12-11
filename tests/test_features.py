"""Tests for feature flags (FEATURE_* env vars)."""
import pytest
from conftest import CSRF_TOKEN, login, setup_csrf


@pytest.fixture
def flags_off(monkeypatch, user1, user2):
    """Disable the user-facing features that are OFF by default in production."""
    for f in ('FEATURE_DM', 'FEATURE_FOLLOWERS', 'FEATURE_HASHTAGS', 'FEATURE_POSTS'):
        monkeypatch.setenv(f, '0')
    # reload in-process flags
    import app as app_module
    for f in ('dm', 'followers', 'hashtags', 'posts'):
        app_module.FEATURES[f] = False
    app_module.app.config['FEATURES'] = app_module.FEATURES
    yield app_module
    # restore
    for f in ('dm', 'followers', 'hashtags', 'posts'):
        app_module.FEATURES[f] = True
    app_module.app.config['FEATURES'] = app_module.FEATURES


def test_feed_404_when_posts_disabled(flags_off, client):
    login(client, 'alice', 'password123')
    rv = client.get('/feed')
    assert rv.status_code == 404


def test_post_routes_404_when_posts_disabled(flags_off, client):
    login(client, 'alice', 'password123')
    assert client.get('/post/1').status_code == 404
    setup_csrf(client)
    rv = client.post('/post/create', data={'content': 'hi', '_csrf_token': CSRF_TOKEN})
    assert rv.status_code == 404


def test_follow_404_when_followers_disabled(flags_off, client):
    login(client, 'alice', 'password123')
    setup_csrf(client)
    rv = client.post('/user/bob/follow', data={'_csrf_token': CSRF_TOKEN})
    assert rv.status_code == 404


def test_hashtag_404_when_hashtags_disabled(flags_off, client):
    login(client, 'alice', 'password123')
    assert client.get('/hashtag/python').status_code == 404
    assert client.get('/api/hashtags/trending').status_code == 404


def test_dm_404_when_dm_disabled(flags_off, client):
    login(client, 'alice', 'password123')
    setup_csrf(client)
    rv = client.post('/api/chat/create', data={'username': 'bob', '_csrf_token': CSRF_TOKEN})
    assert rv.status_code == 404


def test_core_routes_stay_on(flags_off, client):
    """Core product routes must keep working with all optional flags off."""
    login(client, 'alice', 'password123')
    assert client.get('/ideas').status_code == 200
    assert client.get('/profile/edit').status_code == 200
    assert client.get('/search?q=al').status_code == 200


def test_index_redirects_to_ideas_when_posts_disabled(flags_off, client):
    login(client, 'alice', 'password123')
    rv = client.get('/')
    assert rv.status_code == 302
    assert '/ideas' in rv.headers.get('Location', '')
