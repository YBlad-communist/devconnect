from conftest import CSRF_TOKEN, setup_csrf


def test_registration_without_rules_consent_rejected(client):
    setup_csrf(client)
    rv = client.post('/register', data={
        'username': 'newbetauser',
        'email': 'newbeta@example.com',
        'password': 'Password123!',
        '_csrf_token': CSRF_TOKEN,
    })
    assert rv.status_code in (302, 400, 403)
    from backend.app.module import User
    assert User.query.filter_by(username='newbetauser').first() is None
