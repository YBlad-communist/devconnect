"""Demo seeding: 20 profiles + 10 projects, idempotent and non-destructive."""

import pytest

from app import app
from backend.app.module import Idea, User, db
from backend.app.seed import DEMO_PROJECTS, DEMO_USERS, seed_demo_data


def test_seed_creates_requested_demo_rows():
    result = seed_demo_data(20, 10, password='demo-password-123')

    assert result['users'] == 20
    assert result['projects'] == 10
    assert len(DEMO_USERS) == 20
    assert len(DEMO_PROJECTS) == 10

    user = User.query.filter_by(username='alex_codes').one()
    assert user.verified is True
    assert user.github_username == 'alex_codes'
    assert user.check_password('demo-password-123')
    assert user.tech_stack.count() >= 3

    idea = Idea.query.filter_by(title='OpenSource Radar').one()
    assert idea.description
    assert idea.github_url.startswith('https://github.com/')
    assert idea.technologies
    assert idea.roles_needed


def test_seed_is_idempotent():
    first = seed_demo_data(5, 3, password='demo-password-123')
    second = seed_demo_data(5, 3, password='demo-password-123')

    assert first['users_created'] == 5
    assert second['users_created'] == 0
    assert second['projects_created'] == 0
    assert second['users'] == 5
    assert second['projects'] == 3


def test_reset_only_touches_demo_accounts():
    normal = User(username='real_user', email='real@example.com', role='default')
    normal.set_password('password123')
    db.session.add(normal)
    db.session.commit()

    seed_demo_data(4, 2, password='demo-password-123')
    result = seed_demo_data(4, 2, password='demo-password-123', reset=True)

    assert result['users_created'] == 4
    assert User.query.filter_by(username='real_user').one().id == normal.id
    assert User.query.filter_by(email='real@example.com').count() == 1


def test_short_password_is_rejected():
    with pytest.raises(ValueError):
        seed_demo_data(1, 0, password='short')


def test_flask_cli_command_is_registered():
    runner = app.test_cli_runner()
    result = runner.invoke(args=['seed-demo', '--users', '1', '--projects', '1'])
    assert result.exit_code == 0, result.output
    assert 'Demo data ready' in result.output
