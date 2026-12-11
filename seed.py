#!/usr/bin/env python3
"""Fill an empty DevConnect instance with demo profiles and projects.

    python seed.py
    python seed.py --users 20 --projects 10 --reset
    SEED_PASSWORD='demo-password-123' python seed.py

Prefer the Flask CLI in production-like environments:

    flask --app app seed-demo
"""

import argparse
import os
import sys

from backend.app.main import app
from backend.app.seed import DEMO_PROJECTS, DEMO_USERS, seed_demo_data


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--users', type=int, default=20,
                        help=f'number of demo users (max {len(DEMO_USERS)})')
    parser.add_argument('--projects', type=int, default=10,
                        help=f'number of demo projects (max {len(DEMO_PROJECTS)})')
    parser.add_argument('--reset', action='store_true',
                        help='delete @seed.devconnect.local demo accounts first')
    parser.add_argument('--force', action='store_true',
                        help='allow running with FLASK_ENV=production')
    args = parser.parse_args()

    if os.environ.get('FLASK_ENV') == 'production' and not args.force:
        print('Refusing to seed production data without --force.', file=sys.stderr)
        return 1

    with app.app_context():
        result = seed_demo_data(args.users, args.projects, reset=args.reset)

    print(f"Demo data ready: {result['users']} users, {result['projects']} projects "
          f"(created {result['users_created']} users, "
          f"{result['projects_created']} projects).")
    print(f"Demo password: {result['password']}")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
