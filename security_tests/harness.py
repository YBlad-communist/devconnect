"""Isolated test harness for Stage 4 (NOT a fix to the app).

- temp test DB, test SECRET_KEY, SMTP+Redis disabled, no real data, no email
- app.run on 127.0.0.1 free port in a background thread
- creates test users userA / userB / admin
- patches app._generate_and_send_email_code (TEST-ONLY) to insert a KNOWN
  one-time code 123456 and return True, so mandatory email-2FA can be tested
  without SMTP. App code is not modified on disk.
"""
import os
import re
import socket
import sys
import tempfile
import threading
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KNOWN_CODE = "123456"

os.environ["FLASK_ENV"] = "development"
os.environ["FLASK_DEBUG"] = "0"
os.environ["SECRET_KEY"] = "test-secret-key-not-real-0123456789abcdef"
os.environ["SMTP_HOST"] = ""
os.environ["SMTP_USER"] = ""
os.environ["SMTP_PASSWORD"] = ""
os.environ["SMTP_FROM"] = ""
os.environ["REDIS_HOST"] = ""
os.environ["REDIS_PASSWORD"] = ""
os.environ["TESTING"] = "1"
# enable all features for full Stage-4 coverage (test-only)
for _f in ("FEATURE_DM", "FEATURE_FOLLOWERS", "FEATURE_HASHTAGS", "FEATURE_POSTS", "FEATURE_NEWS"):
    os.environ[_f] = "1"
_tmp = tempfile.mkdtemp(prefix="devconnect_sec_")
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(_tmp, "test.db").replace("\\", "/")

sys.path.insert(0, REPO)
import app as appmod  # noqa: E402

app = appmod.app
app.config["TESTING"] = True


def _fake_send_code(user):
    from datetime import datetime, timedelta
    from sqlalchemy import text
    from werkzeug.security import generate_password_hash
    appmod.db.session.execute(
        text("UPDATE email_login_codes SET is_used=1 WHERE user_id=:u AND is_used=0"), {"u": user.id})
    appmod.db.session.add(appmod.EmailLoginCode(
        user_id=user.id,
        code_hash=generate_password_hash(KNOWN_CODE, method="pbkdf2:sha256", salt_length=16),
        expires_at=datetime.utcnow() + timedelta(seconds=600)))
    appmod.db.session.commit()
    return True


appmod._generate_and_send_email_code = _fake_send_code
# after step d the email-2FA handlers live in backend.app.routes.auth and hold
# their own reference to the function, so patch it there too
from backend.app.routes import auth as _auth_routes  # noqa: E402

_auth_routes._generate_and_send_email_code = _fake_send_code


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def start():
    """Start server, create users, return (base_url, info)."""
    port = _free_port()
    with app.app_context():
        appmod.db.create_all()
        for uname, email, role in [("userA", "a@example.com", "default"),
                                   ("userB", "b@example.com", "default"),
                                   ("admin", "admin@example.com", "admin")]:
            u = appmod.User(username=uname, email=email, role=role)
            u.set_password("TestPassw0rd!x")
            u.verified = True
            appmod.db.session.add(u)
        appmod.db.session.commit()

    t = threading.Thread(
        target=app.run,
        kwargs=dict(host="127.0.0.1", port=port, debug=False, use_reloader=False, threaded=True),
        daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"
    import requests
    for _ in range(60):
        try:
            if requests.get(base + "/health", timeout=2).status_code in (200, 302):
                break
        except Exception:
            time.sleep(0.25)
    return base, {"db": _tmp, "known_code": KNOWN_CODE}


def login(session, base, username, password="TestPassw0rd!x"):
    """Full login incl. mandatory email-2FA using known test code. Returns bool."""
    r = session.get(base + "/login", timeout=5)
    csrf = _csrf_from(r.text) or session.cookies.get("_csrf_token")
    session.post(base + "/login", data={"username": username, "password": password, "_csrf_token": csrf}, timeout=5)
    # email-2FA step
    r = session.get(base + "/login/email-code", timeout=5)
    csrf2 = _csrf_from(r.text) or csrf
    r2 = session.post(base + "/login/email-code",
                      data={"code": KNOWN_CODE, "_csrf_token": csrf2}, timeout=5)
    # verify logged in
    me = session.get(base + "/", timeout=5)
    return r2.status_code in (200, 302) and _is_logged_in(me.text, base, session)


def _is_logged_in(html, base, session):
    r = session.get(base + "/notifications", timeout=5)
    return r.status_code == 200


def _csrf_from(html):
    m = re.search(r'name="_csrf_token"\s+value="([^"]+)"', html or "") or \
        re.search(r'value="([^"]+)"\s+name="_csrf_token"', html or "")
    return m.group(1) if m else None


def csrf(session, base, path="/login"):
    r = session.get(base + path, timeout=5)
    return _csrf_from(r.text)
