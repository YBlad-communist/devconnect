import os
import subprocess
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _base_env(**overrides):
    env = os.environ.copy()
    env.update({
        "FLASK_ENV": "production",
        "FLASK_DEBUG": "0",
        "SMTP_HOST": "",
        "DATABASE_URL": "sqlite:///:memory:",
        "REDIS_HOST": "127.0.0.1",
        "REDIS_PORT": "1",
    })
    env.update(overrides)
    return env


def test_production_requires_strong_secret_key():
    for value in ["", "changeme", "short", "a" * 31, "dev-secret-key-change-in-production-123456"]:
        result = subprocess.run(
            [sys.executable, "-c", "import backend.app.main"],
            cwd=REPO_ROOT,
            env=_base_env(SECRET_KEY=value),
            capture_output=True,
            text=True,
            timeout=30,
        )
        output = result.stdout + result.stderr
        assert result.returncode != 0, f"production started with weak SECRET_KEY of length {len(value)}"
        assert "SECRET_KEY" in output
        assert "боевом режиме" in output and "Production requires" in output
        # Never leak the actual configured value in the error.
        assert value not in output if value else True


def test_production_strong_secret_enables_secure_cookies_and_hsts():
    code = r'''
from backend.app.main import app
c = app.test_client()
r = c.get("/health", base_url="https://localhost")
print("SESSION_COOKIE_SECURE=" + str(app.config["SESSION_COOKIE_SECURE"]))
print("REMEMBER_COOKIE_SECURE=" + str(app.config["REMEMBER_COOKIE_SECURE"]))
print("HSTS=" + r.headers.get("Strict-Transport-Security", ""))
print("STATUS=" + str(r.status_code))
'''
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=REPO_ROOT,
        env=_base_env(SECRET_KEY="a" * 32),
        capture_output=True,
        text=True,
        timeout=30,
    )
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert "SESSION_COOKIE_SECURE=True" in output
    assert "REMEMBER_COOKIE_SECURE=True" in output
    assert "STATUS=200" in output
    hsts = [line for line in output.splitlines() if line.startswith("HSTS=")][0][5:]
    assert "max-age=31536000" in hsts
    assert "includeSubDomains" in hsts
    assert "preload" in hsts
    # The configured secret must not be echoed anywhere.
    assert "a" * 32 not in output
