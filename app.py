"""Thin compatibility shim (refactor-structure).

Application lives in backend/app/main.py. Keep `from app import app, db`,
`from app import _x`, `gunicorn app:app`, celery, tests working. Runs
`python app.py` or `python -m backend.app.main`.

`sys.modules['app']` is aliased to backend.app.main so `import app as appmod`
returns the real module (monkeypatching appmod._x works).
"""
import runpy
import sys

if __name__ == "__main__":
    runpy.run_module("backend.app.main", run_name="__main__", alter_sys=True)
else:
    from backend.app import main as _main

    # alias: `import app` -> backend.app.main; `from app import app,db` still work
    sys.modules["app"] = _main
    app = _main.app
    db = _main.db
