import app as app_module
from app import db
from backend.app.module import NewsEvent, Idea
from conftest import login, CSRF_TOKEN, setup_csrf


def test_news_page_requires_login(client):
    rv = client.get('/news')
    assert rv.status_code in (302, 401)


def test_news_page_lists_events(client, user1):
    db.session.add(NewsEvent(event_type='site_update', title='Update 1', body='body'))
    db.session.add(NewsEvent(event_type='project_created', title='Proj', body=None))
    db.session.commit()
    login(client, 'alice', 'password123')
    rv = client.get('/news')
    assert rv.status_code == 200
    assert b'Update 1' in rv.data


def test_news_filter(client, user1):
    db.session.add(NewsEvent(event_type='site_update', title='SiteUp', body=None))
    db.session.add(NewsEvent(event_type='project_created', title='NewProj', body=None))
    db.session.commit()
    login(client, 'alice', 'password123')
    rv = client.get('/news?type=site_update')
    assert rv.status_code == 200
    assert b'SiteUp' in rv.data
    assert b'NewProj' not in rv.data


def test_project_creation_creates_news_event(client, user1):
    login(client, 'alice', 'password123')
    from conftest import csrf_post
    rv = csrf_post(client, '/idea/create', {'title': 'NewsIdea', 'description': 'desc'}, follow_redirects=True)
    assert rv.status_code == 200
    ev = NewsEvent.query.filter_by(event_type='project_created').first()
    assert ev is not None
    assert 'NewsIdea' in (ev.title or '')


def test_admin_can_create_site_update(client, user1):
    # make alice moderator
    user1.role = 'moderator'
    db.session.commit()
    login(client, 'alice', 'password123')
    setup_csrf(client)
    rv = client.post('/admin/news/create', data={'title': 'Deploy v2', 'body': 'details', '_csrf_token': CSRF_TOKEN}, follow_redirects=True)
    assert rv.status_code == 200
    ev = NewsEvent.query.filter_by(event_type='site_update', title='Deploy v2').first()
    assert ev is not None


def test_news_404_when_disabled(client, user1, monkeypatch):
    import app as app_module
    app_module.FEATURES['news'] = False
    app_module.app.config['FEATURES'] = app_module.FEATURES
    try:
        login(client, 'alice', 'password123')
        rv = client.get('/news')
        assert rv.status_code == 404
    finally:
        app_module.FEATURES['news'] = True
        app_module.app.config['FEATURES'] = app_module.FEATURES
