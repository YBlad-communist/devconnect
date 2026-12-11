"""Demo data for an empty DevConnect instance.

Usage:
    flask --app app seed-demo
    flask --app app seed-demo --users 20 --projects 10 --reset
    python seed.py --users 20 --projects 10

The command refuses to run with ``FLASK_ENV=production`` unless ``--force`` is
passed, and ``--reset`` only removes accounts owned by this seeder
(``@seed.devconnect.local``), never real users.
"""

import os
import secrets

import click
from sqlalchemy import func

from backend.app.module import (
    DEVELOPER_ROLES,
    Idea,
    Role,
    Technology,
    User,
    db,
)

DEMO_EMAIL_DOMAIN = 'seed.devconnect.local'

# (username, developer_role, tech stack, bio)
DEMO_USERS = [
    ('alex_codes', 'backend', ['Python', 'Flask', 'PostgreSQL', 'Docker'],
     'Backend engineer. I build APIs that stay boring under load.'),
    ('maria_dev', 'fullstack', ['TypeScript', 'React', 'Node.js', 'PostgreSQL'],
     'Fullstack dev, ex-startup. Shipping small things often.'),
    ('denis_rust', 'backend', ['Rust', 'Actix', 'PostgreSQL', 'Linux'],
     'Rust and low-level performance. Currently rewriting everything.'),
    ('olga_ml', 'ml', ['Python', 'PyTorch', 'Hugging Face', 'MLOps'],
     'ML engineer. Recommendation systems and evaluation pipelines.'),
    ('ivan_go', 'backend', ['Go', 'Gin', 'Redis', 'Kubernetes'],
     'Go services, queues, and observability.'),
    ('katya_ui', 'designer', ['Figma', 'UI/UX', 'Tailwind CSS'],
     'Product designer who codes enough to argue with frontend.'),
    ('pavel_devops', 'devops', ['Docker', 'Kubernetes', 'Terraform', 'AWS'],
     'DevOps/SRE. If it is not reproducible, it is not done.'),
    ('nina_mobile', 'mobile', ['Flutter', 'Dart', 'Firebase'],
     'Mobile developer. Flutter for everything, including coffee machines.'),
    ('sergey_qa', 'qa', ['Playwright', 'pytest', 'CI/CD'],
     'QA automation. I break your build before users do.'),
    ('artem_data', 'data-engineer', ['Python', 'SQL', 'ClickHouse', 'Kafka'],
     'Data engineer. Batch is fine, streaming is fun.'),
    ('lena_front', 'frontend', ['Vue', 'TypeScript', 'Vite', 'Tailwind CSS'],
     'Frontend engineer. Accessibility is not optional.'),
    ('max_sec', 'security', ['Linux', 'Python', 'OAuth', 'Nginx'],
     'AppSec. Threat models, secure defaults, and boring auth.'),
    ('vera_js', 'frontend', ['JavaScript', 'React', 'Next.js', 'GraphQL'],
     'React/Next.js. I like design systems and fast pages.'),
    ('boris_game', 'game-dev', ['Godot', 'C#', 'Blender'],
     'Indie game dev. Gameplay first, shaders later.'),
    ('sasha_arch', 'architect', ['Python', 'PostgreSQL', 'Kafka', 'Docker'],
     'Software architect. Boundaries, contracts, and migration plans.'),
    ('yulia_pm', 'pm', ['Notion', 'Jira', 'REST API'],
     'Product manager for developer tools. Roadmaps and user interviews.'),
    ('gleb_embedded', 'embedded', ['C', 'C++', 'Linux', 'Python'],
     'Embedded developer. Firmware, sensors, and too many datasheets.'),
    ('dasha_3d', '3d-artist', ['Blender', 'After Effects'],
     '3D artist for games and product visuals.'),
    ('tim_sre', 'sre', ['Linux', 'Prometheus', 'Grafana', 'Kubernetes'],
     'SRE. SLIs, error budgets, and calm incident reviews.'),
    ('nastya_bot', 'backend', ['Python', 'FastAPI', 'Redis', 'Docker'],
     'Bot and API developer. Automating the boring parts.'),
]

# (title, description, problem, solution, project_type, technologies, roles, repo)
DEMO_PROJECTS = [
    ('OpenSource Radar',
     'A CLI and web dashboard that finds actively maintained open-source projects by language, topic, and contribution friendliness.',
     'Finding a good first issue is noisy and outdated.',
     'Aggregate GitHub metadata, score repositories by activity and onboarding quality, and show a weekly shortlist.',
     'cli', ['Python', 'GitHub Actions', 'PostgreSQL', 'REST API'], ['backend', 'frontend'], 'opensource-radar'),
    ('DeployMate',
     'A self-hosted one-command deploy tool for small teams: build, migrate, health-check, and roll back.',
     'Small teams keep rebuilding the same deploy scripts.',
     'A single binary reads a YAML file, runs Docker Compose, applies migrations, and exposes deployment history.',
     'devops', ['Go', 'Docker', 'Nginx', 'PostgreSQL'], ['devops', 'backend'], 'deploymate'),
    ('TraceLens',
     'A lightweight OpenTelemetry trace viewer for local development with search and slow-span highlighting.',
     'Full observability stacks are too heavy for local debugging.',
     'Collect OTLP traces, store them in SQLite/ClickHouse, and render a fast timeline UI.',
     'saas', ['Go', 'React', 'ClickHouse', 'Docker'], ['backend', 'frontend'], 'tracelens'),
    ('PairQuiz',
     'Real-time pair-programming quizzes for interview prep: shared room, code editor, timer, and scoreboard.',
     'Interview practice alone is less effective than pairing.',
     'WebSocket rooms with a shared editor, server-side test runner, and ELO-style rating.',
     'website', ['TypeScript', 'Node.js', 'WebSocket', 'Redis'], ['fullstack', 'frontend'], 'pairquiz'),
    ('LocalNotes',
     'A local-first markdown notes app with end-to-end encrypted sync and conflict-free merges.',
     'Cloud note apps own your data and break offline.',
     'IndexedDB storage plus CRDT merges; sync only encrypted blobs through a small relay.',
     'app', ['TypeScript', 'React', 'WebCrypto', 'SQLite'], ['frontend', 'backend'], 'localnotes'),
    ('ModelCards',
     'Generate reproducible model cards from training metadata and evaluation runs.',
     'ML teams document models manually and inconsistently.',
     'A Python library that reads experiment metadata, runs fairness checks, and renders a versioned model card.',
     'library', ['Python', 'PyTorch', 'scikit-learn', 'Hugging Face'], ['ml', 'data-engineer'], 'modelcards'),
    ('TinyCache',
     'A Redis-compatible in-memory cache with persistence and a tiny operational footprint.',
     'Redis is great but sometimes too large for edge deployments.',
     'Implement RESP, TTL eviction, AOF snapshots, and a single static binary in Go.',
     'library', ['Go', 'Redis', 'Docker'], ['backend', 'sre'], 'tinycache'),
    ('AccessAudit',
     'A CI-friendly accessibility scanner that reports WCAG violations with screenshots and fix hints.',
     'Accessibility regressions are found late and are hard to prioritize.',
     'Playwright crawls routes, runs axe-core, groups violations, and fails the build by severity.',
     'cli', ['TypeScript', 'Playwright', 'CI/CD'], ['qa', 'frontend'], 'accessaudit'),
    ('GameJamKit',
     'A Godot starter kit with menus, save system, settings, and controller support for 48-hour game jams.',
     'Every game jam starts with the same boilerplate.',
     'A small, documented Godot project with reusable scenes and a save/load module.',
     'game', ['Godot', 'C#', 'Blender'], ['game-dev', 'gamedesigner', 'sound-designer'], 'gamejamkit'),
    ('DevConnect Bot',
     'A community bot that posts new projects, matches contributors by stack, and sends weekly digests.',
     'Communities lose track of new projects and willing contributors.',
     'A bot with slash commands, role matching, and a digest job backed by the DevConnect API.',
     'bot', ['Python', 'FastAPI', 'Redis', 'Docker'], ['backend', 'community-manager'], 'devconnect-bot'),
]


def _password(value):
    value = (value or os.environ.get('SEED_PASSWORD') or '').strip()
    if value:
        if len(value) < 10:
            raise ValueError('SEED_PASSWORD must be at least 10 characters')
        return value
    return secrets.token_urlsafe(12)


def _technology(name):
    tech = Technology.query.filter(func.lower(Technology.name) == name.lower()).first()
    if not tech:
        tech = Technology(name=name, category='tools')
        db.session.add(tech)
        db.session.flush()
    return tech


def _role(name):
    role = Role.query.filter_by(name=name).first()
    if not role:
        role = Role(name=name, label=name.replace('-', ' ').title())
        db.session.add(role)
        db.session.flush()
    return role


def _reset_demo_data():
    demo_ids = [u.id for u in User.query.filter(
        User.email.like(f'%@{DEMO_EMAIL_DOMAIN}')).all()]
    if not demo_ids:
        return 0
    Idea.query.filter(Idea.author_id.in_(demo_ids)).delete(synchronize_session=False)
    User.query.filter(User.id.in_(demo_ids)).delete(synchronize_session=False)
    db.session.commit()
    return len(demo_ids)


def seed_demo_data(users=20, projects=10, *, password=None, reset=False):
    """Create demo accounts and projects. Safe to run repeatedly.

    Returns a summary dict with created/updated counts.
    """
    from backend.app.main import seed_default_data

    seed_default_data()
    if reset:
        _reset_demo_data()

    chosen_users = DEMO_USERS[:max(0, min(int(users), len(DEMO_USERS)))]
    chosen_projects = DEMO_PROJECTS[:max(0, min(int(projects), len(DEMO_PROJECTS)))]
    demo_password = _password(password)

    created_users = 0
    accounts = []
    for username, role, stack, bio in chosen_users:
        email = f'{username}@{DEMO_EMAIL_DOMAIN}'
        user = User.query.filter_by(email=email).first()
        if not user:
            user = User(username=username, email=email, role='default')
            user.set_password(demo_password)
            user.bio = bio
            user.developer_role = role if role in DEVELOPER_ROLES else 'backend'
            user.github_username = username[:39]
            user.avatar = (
                'https://ui-avatars.com/api/?background=random&name='
                + username.replace('_', '+')
            )
            user.verified = True
            user.is_active = True
            db.session.add(user)
            db.session.flush()
            created_users += 1
        user.tech_stack = [_technology(name) for name in stack]
        accounts.append(user)
    db.session.commit()

    created_projects = 0
    for index, (title, description, problem, solution, project_type,
                stack, roles, repo) in enumerate(chosen_projects):
        author = accounts[index % len(accounts)] if accounts else None
        if author is None:
            break
        idea = Idea.query.filter_by(title=title, author_id=author.id).first()
        if not idea:
            idea = Idea(
                title=title,
                description=description,
                problem=problem,
                solution=solution,
                project_type=project_type,
                github_url=f'https://github.com/devconnect-demo/{repo}',
                author_id=author.id,
                status='open',
                is_active=True,
            )
            db.session.add(idea)
            created_projects += 1
        idea.technologies = [_technology(name) for name in stack]
        idea.roles_needed = [_role(name) for name in roles]
    db.session.commit()

    demo_ids = [u.id for u in User.query.filter(
        User.email.like(f'%@{DEMO_EMAIL_DOMAIN}')).all()]
    return {
        'users': len(demo_ids),
        'projects': Idea.query.filter(Idea.author_id.in_(demo_ids)).count() if demo_ids else 0,
        'users_created': created_users,
        'projects_created': created_projects,
        'password': demo_password,
    }


def register_cli(app):
    """Register ``flask seed-demo`` on the application."""

    @app.cli.command('seed-demo')
    @click.option('--users', default=20, show_default=True, type=click.IntRange(0, len(DEMO_USERS)))
    @click.option('--projects', default=10, show_default=True, type=click.IntRange(0, len(DEMO_PROJECTS)))
    @click.option('--reset', is_flag=True, help='Delete only @seed.devconnect.local demo accounts first.')
    @click.option('--force', is_flag=True, help='Allow running with FLASK_ENV=production.')
    def seed_demo_command(users, projects, reset, force):
        """Fill an empty instance with demo profiles and projects."""
        if os.environ.get('FLASK_ENV') == 'production' and not force:
            raise click.ClickException(
                'Refusing to seed production data without --force.')
        result = seed_demo_data(users, projects, reset=reset)
        click.echo(
            f"Demo data ready: {result['users']} users, "
            f"{result['projects']} projects "
            f"(created {result['users_created']} users, "
            f"{result['projects_created']} projects).")
        click.echo(f"Demo password: {result['password']}")
