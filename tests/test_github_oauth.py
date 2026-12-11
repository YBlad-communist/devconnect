import io
import json
import urllib.parse
import app as app_module
from backend.app.module import User
from conftest import login


class FakeResp:
    def __init__(self, data):
        self.data = json.dumps(data).encode()

    def read(self):
        return self.data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass


def enable_github(monkeypatch):
    # These config values are read by the auth handlers, which now live in
    # backend.app.routes.auth (they import them from backend.app.main by value),
    # so both modules have to be patched.
    from backend.app.routes import auth as auth_routes
    for mod in (app_module, auth_routes):
        monkeypatch.setattr(mod, 'GITHUB_CLIENT_ID', 'cid')
        monkeypatch.setattr(mod, 'GITHUB_CLIENT_SECRET', 'secret')
        monkeypatch.setattr(mod, 'HAS_GITHUB_OAUTH', True)


def test_github_login_redirects_and_sets_state(client, monkeypatch):
    enable_github(monkeypatch)
    rv = client.get('/auth/github', follow_redirects=False)
    assert rv.status_code in (302, 303)
    loc = rv.headers['Location']
    assert 'github.com/login/oauth/authorize' in loc
    qs = urllib.parse.parse_qs(urllib.parse.urlparse(loc).query)
    assert qs['client_id'] == ['cid']
    assert 'state' in qs
    with client.session_transaction() as sess:
        assert sess.get('oauth_github_state') == qs['state'][0]


def test_github_callback_creates_user(client, monkeypatch):
    enable_github(monkeypatch)
    # prime state
    with client.session_transaction() as sess:
        sess['oauth_github_state'] = 'teststate123'

    calls = []

    def fake_urlopen(req, timeout=10):
        url = getattr(req, 'full_url', req.get_full_url())
        calls.append(url)
        if 'access_token' in url:
            return FakeResp({'access_token': 'tok'})
        if url.endswith('/user'):
            return FakeResp({'id': 4242, 'login': 'octocat', 'avatar_url': 'https://a.test/ava.png', 'name': 'Octo Cat', 'email': 'octo@example.com'})
        if url.endswith('/user/emails'):
            return FakeResp([{'email': 'octo@example.com', 'primary': True, 'verified': True}])
        raise AssertionError(url)

    monkeypatch.setattr(urllib.request, 'urlopen', fake_urlopen)
    with app_module.app.test_request_context():
        expected_base = app_module.url_for('github_callback', _external=True)
    # ensure callback request base_url matches
    # use path with host from test client (localhost)
    rv = client.get('/auth/github/callback?code=abc&state=teststate123', follow_redirects=False)
    # if strict redirect_uri check failed due to host, try to detect
    if rv.status_code in (302, 303) and '/login' in rv.headers.get('Location', ''):
        # adjust by calling with correct base via environ override
        with client.session_transaction() as sess:
            sess['oauth_github_state'] = 'teststate123'
        rv = client.get('/auth/github/callback?code=abc&state=teststate123',
                        base_url=expected_base.rsplit('/auth', 1)[0] + '/',
                        follow_redirects=False)
    assert rv.status_code in (302, 303)
    assert '/login' not in rv.headers.get('Location', '')
    user = User.query.filter_by(github_username='octocat').first()
    assert user is not None
    assert user.avatar == 'https://a.test/ava.png'


def test_github_callback_rejects_bad_state(client, monkeypatch):
    enable_github(monkeypatch)
    with client.session_transaction() as sess:
        sess['oauth_github_state'] = 'good'
    rv = client.get('/auth/github/callback?code=abc&state=bad', follow_redirects=True)
    assert rv.status_code == 200
    assert b'Invalid OAuth state' in rv.data or b'error' in rv.data
    assert User.query.filter_by(github_username='octocat').first() is None


def test_github_button_hidden_when_not_configured(client):
    import app as app_module
    from backend.app.routes import auth as auth_routes
    old = app_module.HAS_GITHUB_OAUTH
    auth_old = auth_routes.HAS_GITHUB_OAUTH
    app_module.HAS_GITHUB_OAUTH = False
    auth_routes.HAS_GITHUB_OAUTH = False
    try:
        rv = client.get('/login')
        assert rv.status_code == 200
        assert b'/auth/github' not in rv.data
    finally:
        app_module.HAS_GITHUB_OAUTH = old
        auth_routes.HAS_GITHUB_OAUTH = auth_old


def test_redirect_uri_can_be_pinned_for_proxy(monkeypatch):
    from backend.app.github_oauth import redirect_uri

    monkeypatch.setenv('GITHUB_REDIRECT_URI', 'https://dev.example/auth/github/callback')
    assert redirect_uri('http://internal/auth/github/callback') == (
        'https://dev.example/auth/github/callback')
    monkeypatch.delenv('GITHUB_REDIRECT_URI', raising=False)
    assert redirect_uri('http://internal/auth/github/callback') == (
        'http://internal/auth/github/callback')


def test_exchange_code_surfaces_github_errors(monkeypatch):
    import pytest
    from backend.app.github_oauth import GitHubOAuthError, exchange_code

    def fake_urlopen(req, timeout=10):
        return FakeResp({'error': 'bad_verification_code',
                         'error_description': 'The code passed is incorrect.'})

    monkeypatch.setattr(urllib.request, 'urlopen', fake_urlopen)
    with pytest.raises(GitHubOAuthError):
        exchange_code('bad', 'cid', 'secret', 'https://app/auth/github/callback')


def test_profile_falls_back_to_verified_primary_email(monkeypatch):
    from backend.app.github_oauth import fetch_profile

    def fake_urlopen(req, timeout=10):
        url = getattr(req, 'full_url', req.get_full_url())
        if url.endswith('/user'):
            return FakeResp({'id': 7, 'login': 'octo', 'email': None,
                             'avatar_url': 'https://a/ava.png', 'name': 'Octo'})
        if url.endswith('/user/emails'):
            return FakeResp([
                {'email': 'old@example.com', 'primary': False, 'verified': True},
                {'email': 'octo@example.com', 'primary': True, 'verified': True},
            ])
        raise AssertionError(url)

    monkeypatch.setattr(urllib.request, 'urlopen', fake_urlopen)
    profile = fetch_profile('tok')
    assert profile['login'] == 'octo'
    assert profile['email'] == 'octo@example.com'


def test_oauth_next_survives_the_github_round_trip(client, monkeypatch):
    enable_github(monkeypatch)
    rv = client.get('/auth/github?next=/ideas', follow_redirects=False)
    assert rv.status_code in (302, 303)
    state = urllib.parse.parse_qs(
        urllib.parse.urlparse(rv.headers['Location']).query)['state'][0]
    with client.session_transaction() as sess:
        assert sess.get('oauth_github_next') == '/ideas'
        assert sess.get('oauth_github_state') == state

    def fake_urlopen(req, timeout=10):
        url = getattr(req, 'full_url', req.get_full_url())
        if 'access_token' in url:
            return FakeResp({'access_token': 'tok'})
        if url.endswith('/user'):
            return FakeResp({'id': 99, 'login': 'nextuser',
                             'avatar_url': '', 'name': 'Next', 'email': 'next@example.com'})
        raise AssertionError(url)

    monkeypatch.setattr(urllib.request, 'urlopen', fake_urlopen)
    with app_module.app.test_request_context():
        expected_base = app_module.url_for('github_callback', _external=True)
    rv = client.get(f'/auth/github/callback?code=abc&state={state}',
                    base_url=expected_base.rsplit('/auth', 1)[0] + '/',
                    follow_redirects=False)
    assert rv.status_code in (302, 303)
    assert rv.headers['Location'].endswith('/ideas')
