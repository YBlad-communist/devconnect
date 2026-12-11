import os
import re
import time
import secrets
import sqlite3
import logging
import base64
import io
import json
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from functools import wraps
from urllib.parse import urlparse
from dotenv import load_dotenv

# repo root is two levels up from backend/app/
_HERE = os.path.abspath(os.path.dirname(__file__))
REPO_ROOT = os.path.abspath(os.path.join(_HERE, os.pardir, os.pardir))
load_dotenv(os.path.join(REPO_ROOT, '.env'))

# `python app.py` runs this file via runpy with __name__ == '__main__'.
# Alias it under its canonical name so backend/app/routes/* can import
# helpers from backend.app.main (circular import, resolved by execution order).
import sys as _sys
_sys.modules.setdefault('backend.app.main', _sys.modules[__name__])

# nh3 import guard
try:
    import nh3
except ImportError:
    raise RuntimeError(
        "nh3[security] is not installed! Run: pip install 'nh3[security]>=0.2.18'"
    )

from flask import (Flask, render_template, request, jsonify, session,
                   redirect, url_for, flash, g, send_from_directory, abort)
from flask_login import LoginManager, login_user, logout_user, login_required, current_user
from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload, selectinload
from flask_limiter import Limiter, util
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.utils import secure_filename
from flask_talisman import Talisman
try:
    from flask_socketio import SocketIO, emit, join_room, leave_room
    HAS_SOCKETIO = True
except ImportError:
    HAS_SOCKETIO = False
try:
    from flask_caching import Cache
    HAS_CACHING = True
except ImportError:
    HAS_CACHING = False
try:
    from prometheus_flask_exporter import PrometheusMetrics
    HAS_METRICS = True
except ImportError:
    HAS_METRICS = False
try:
    from pythonjsonlogger import jsonlogger
    HAS_JSON_LOG = True
except ImportError:
    HAS_JSON_LOG = False
try:
    import sentry_sdk
    from sentry_sdk.integrations.flask import FlaskIntegration
    HAS_SENTRY = True
except ImportError:
    HAS_SENTRY = False
import redis

from database import db, resolve_database_uri
from backend.app.rate_limit import DEFAULT_LIMITS, limiter_storage_uri
from i18n import translate, get_js_strings, LANGUAGES
from backend.app.module import (User, Post, Like, Comment, Follow, Message, Notification, Chat,
    chat_participants, PinnedMessage, Reaction, EncryptedMessage, PreKey, SignalSession,
    sanitize_html, validate_url, validate_password, Hashtag, post_hashtags, Technology,
    Role, Idea, idea_technologies, idea_roles, user_technologies, idea_likes,
    idea_join_requests, DEVELOPER_ROLES, SKILL_LEVELS, PROJECT_TYPES,
    IDEA_STATUSES, IDEA_STATUS_LABELS,
    Channel, ChannelPost, ChannelPostLike, ChannelPostComment, ChannelInvite,
    channel_members, validate_email, validate_username,
    get_file_type, extract_and_link_hashtags, safe_save_file, Warning,
    EmailLoginCode, NewsEvent)


# ============================================================
# Secret key validation
# ============================================================
_secret_key = os.environ.get('SECRET_KEY')
_WEAK_SECRETS = {
    'dev-secret-key-change-in-production-123456',
    'dev-secret-key', 'changeme', 'change-me', 'change_me', 'secret',
    'secret-key', 'secret_key', 'dev', 'test', 'default', 'password',
    'your-secret-key-here', 'insecure', 'key', 'placeholder',
}
if not _secret_key or _secret_key.strip().lower() in _WEAK_SECRETS or len(_secret_key) < 32:
    if os.environ.get('FLASK_ENV') == 'production':
        raise RuntimeError(
            "SECRET_KEY отсутствует или слишком слабый. В боевом режиме нужен SECRET_KEY "
            "длиной не меньше 32 символов, не из списка слабых значений. "
            "SECRET_KEY is missing or too weak. Production requires a SECRET_KEY "
            "of at least 32 characters that is not a known weak value."
        )
    import warnings
    _secret_key = secrets.token_urlsafe(48)
    warnings.warn(
        "SECRET_KEY is missing or a known/weak value — generated a strong random key. "
        "Sessions will be reset on restart. Set a strong, stable SECRET_KEY in production.",
        stacklevel=2,
    )


# Support Docker Secrets for DB password (shared with Alembic)
def _resolve_db_uri():
    return resolve_database_uri()


BASE_DIR = REPO_ROOT  # keep repo-root paths (e.g. UPLOAD_FOLDER=<repo>/uploads); uploads NOT moved
UPLOAD_FOLDER = os.environ.get('UPLOAD_FOLDER', os.path.join(BASE_DIR, 'uploads'))
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

# ---------------------------------------------------------------------------
# Email delivery (email 2FA login codes). Configured via environment/.env.
# Gmail example: SMTP_HOST=smtp.gmail.com, SMTP_PORT=587, SMTP_USE_TLS=1,
# SMTP_PASSWORD = App Password (Google account -> Security -> 2FA -> App passwords)
# ---------------------------------------------------------------------------
SMTP_HOST = os.environ.get('SMTP_HOST', '')
SMTP_PORT = int(os.environ.get('SMTP_PORT', '587'))
SMTP_USER = os.environ.get('SMTP_USER', '')
SMTP_PASSWORD = os.environ.get('SMTP_PASSWORD', '')
SMTP_FROM = os.environ.get('SMTP_FROM', SMTP_USER)
SMTP_USE_TLS = os.environ.get('SMTP_USE_TLS', '1').lower() in ('1', 'true', 'yes', 'on')
HAS_SMTP = bool(SMTP_HOST and SMTP_USER and SMTP_PASSWORD)

# ---------------------------------------------------------------------------
# GitHub OAuth login (optional). Keys in .env: GITHUB_CLIENT_ID/SECRET.
# ---------------------------------------------------------------------------
GITHUB_CLIENT_ID = os.environ.get('GITHUB_CLIENT_ID', '').strip()
GITHUB_CLIENT_SECRET = os.environ.get('GITHUB_CLIENT_SECRET', '').strip()
HAS_GITHUB_OAUTH = bool(GITHUB_CLIENT_ID and GITHUB_CLIENT_SECRET)

EMAIL_CODE_TTL_SECONDS = 600        # code valid for 10 minutes
EMAIL_CODE_MAX_ATTEMPTS = 5         # wrong entries allowed per code
EMAIL_CODE_RESEND_COOLDOWN = 60     # seconds between sends
ALLOWED_EXTENSIONS = {'png','jpg','jpeg','gif','webp','mp4','webm','ogg','mov','pdf','doc','docx','txt'}


# ============================================================
# Sentry (error tracking) — enable if SENTRY_DSN is set
if HAS_SENTRY:
    sentry_dsn = os.environ.get('SENTRY_DSN', '')
    if sentry_dsn:
        sentry_sdk.init(
            dsn=sentry_dsn,
            integrations=[FlaskIntegration()],
            traces_sample_rate=0.1,
            environment=os.environ.get('FLASK_ENV', 'production'),
        )


# JSON logger for production (stdout)
if HAS_JSON_LOG:
    log_handler = logging.StreamHandler()
    log_handler.setFormatter(jsonlogger.JsonFormatter(
        fmt='%(asctime)s %(name)s %(levelname)s %(message)s',
        datefmt='%Y-%m-%dT%H:%M:%S',
    ))
    logging.basicConfig(level=logging.INFO, handlers=[log_handler])
else:
    logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)
audit_logger = logging.getLogger('audit')
if HAS_JSON_LOG:
    audit_handler = logging.StreamHandler()
    audit_handler.setFormatter(jsonlogger.JsonFormatter(
        fmt='%(asctime)s audit %(message)s',
    ))
    audit_logger.addHandler(audit_handler)
    audit_logger.setLevel(logging.INFO)
    audit_logger.propagate = False
else:
    audit_logger = logger


# ============================================================
# Redis with Sentinel support
# ============================================================
redis_available = False
redis_client = None
REDIS_PASSWORD = os.environ.get('REDIS_PASSWORD', '')
REDIS_SENTINEL_HOSTS = os.environ.get('REDIS_SENTINEL_HOSTS', '')


def _redis_url(db=0):
    """Build a redis:// URL honoring REDIS_HOST/REDIS_PORT/REDIS_PASSWORD."""
    host = os.environ.get('REDIS_HOST', 'localhost')
    port = os.environ.get('REDIS_PORT', '6379')
    if REDIS_PASSWORD:
        from urllib.parse import quote_plus
        return f"redis://:{quote_plus(REDIS_PASSWORD)}@{host}:{port}/{db}"
    return f"redis://{host}:{port}/{db}"
try:
    if REDIS_SENTINEL_HOSTS:
        sentinel_hosts = [
            (part.split(':')[0], int(part.split(':')[1]) if ':' in part else 26379)
            for part in REDIS_SENTINEL_HOSTS.split(',')
        ]
        from redis.sentinel import Sentinel
        sentinel = Sentinel(sentinel_hosts, password=REDIS_PASSWORD or None,
                            socket_connect_timeout=2, decode_responses=True)
        redis_client = sentinel.master_for('mymaster', db=0, password=REDIS_PASSWORD or None)
        redis_client.ping()
        redis_available = True
        logger.info('Connected via Redis Sentinel (%s)', REDIS_SENTINEL_HOSTS)
    else:
        redis_client = redis.Redis(host=os.environ.get('REDIS_HOST', 'localhost'),
                                   port=int(os.environ.get('REDIS_PORT', 6379)),
                                   db=0, decode_responses=True, socket_connect_timeout=2,
                                   password=REDIS_PASSWORD or None)
        redis_client.ping()
        redis_available = True
except redis.ConnectionError:
    logger.warning('Redis not available — in-memory fallback')
except Exception:
    logger.exception('Redis connection error')

# In-memory fallback for brute-force tracking when Redis is down.
# Keyed by f"{ip}:{attempted_username}": one person's failed logins must not
# lock out unrelated accounts sharing the same IP (NAT/CGNAT/office/VPN).
_failed_attempts = {}  # lockout_key -> (count, first_attempt_timestamp)
LOCKOUT_WINDOW_SECONDS = 900
LOCKOUT_MAX_ATTEMPTS = 5


def _lockout_key(ip, username):
    """Composite brute-force key: per-IP AND per attempted account name."""
    safe_user = (username or '').strip().lower()[:64] or '-'
    return f"{ip}:{safe_user}"


def _memory_failed_attempts_get(key):
    entry = _failed_attempts.get(key)
    if not entry:
        return 0
    count, ts = entry
    if time.time() - ts > LOCKOUT_WINDOW_SECONDS:
        _failed_attempts.pop(key, None)
        return 0
    return count


def _memory_failed_attempts_incr(key):
    entry = _failed_attempts.get(key)
    if entry and time.time() - entry[1] <= LOCKOUT_WINDOW_SECONDS:
        _failed_attempts[key] = (entry[0] + 1, entry[1])
    else:
        _failed_attempts[key] = (1, time.time())
    return _failed_attempts[key][0]


def _memory_failed_attempts_delete(key):
    _failed_attempts.pop(key, None)


def _lockout_remaining_seconds(key):
    """Seconds left in the brute-force lockout window; 0 when not locked.
    Locked only when failed attempts reached LOCKOUT_MAX_ATTEMPTS."""
    if redis_available:
        try:
            failed = redis_client.get(f"failed_attempts:{key}")
            if not failed or int(failed) < LOCKOUT_MAX_ATTEMPTS:
                return 0
            ttl = redis_client.ttl(f"failed_attempts:{key}")
            return max(0, int(ttl)) if ttl and ttl > 0 else 0
        except Exception:
            logger.warning('Failed to read lockout TTL for %s', key)
            return 0
    entry = _failed_attempts.get(key)
    if not entry:
        return 0
    count, ts = entry
    if count < LOCKOUT_MAX_ATTEMPTS:
        return 0
    return max(0, LOCKOUT_WINDOW_SECONDS - int(time.time() - ts))


def _lockout_gate(key):
    """Return a 429 response while `key` is locked out, else None."""
    retry_after = _lockout_remaining_seconds(key)
    if retry_after <= 0:
        return None
    logger.warning('Lockout %s (%ss remaining)', key, retry_after)
    if request.is_json or request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return jsonify({'error': 'Too many attempts. Try again later.', 'retry_after': retry_after}), 429
    return render_template('login.html', lockout_seconds=retry_after), 429


def _clear_lockout(ip, username):
    """Reset the failure counter after a successful authentication."""
    key = _lockout_key(ip, username)
    if redis_available:
        try:
            redis_client.delete(f"failed_attempts:{key}")
        except Exception:
            logger.warning('Failed to clear failed attempts for %s', key)
    else:
        _memory_failed_attempts_delete(key)


# ---------------------------------------------------------------------------
# Email 2FA: one-time login codes
# ---------------------------------------------------------------------------
def _send_email(to_addr, subject, body):
    """Send a plain-text email via the configured SMTP server."""
    import smtplib
    from email.mime.text import MIMEText
    msg = MIMEText(body, 'plain', 'utf-8')
    msg['From'] = SMTP_FROM
    msg['To'] = to_addr
    msg['Subject'] = subject
    with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=15) as server:
        if SMTP_USE_TLS:
            server.starttls()
        server.login(SMTP_USER, SMTP_PASSWORD)
        server.sendmail(SMTP_FROM, [to_addr], msg.as_string())


def _mask_email(addr):
    """user@example.com -> u***@example.com (safe to show on screen)."""
    if not addr or '@' not in addr:
        return addr or ''
    local, _, domain = addr.partition('@')
    return f"{local[:1]}***@{domain}"


def _generate_and_send_email_code(user):
    """Create a one-time 6-digit code for `user` and email it.
    Previous unused codes are invalidated. Returns True on success."""
    code = f"{secrets.randbelow(1000000):06d}"
    # Invalidation must happen reliably before the new row is added.
    # Query.update() on SQLite can behave oddly when mixed with a
    # pending session.add() on the same table, so we use a raw
    # execute() which issues an immediate, unconditional UPDATE.
    from sqlalchemy import text
    db.session.execute(
        text("UPDATE email_login_codes SET is_used = 1 WHERE user_id = :uid AND is_used = 0"),
        {"uid": user.id},
    )
    db.session.add(EmailLoginCode(
        user_id=user.id,
        code_hash=generate_password_hash(code, method='pbkdf2:sha256', salt_length=16),
        expires_at=datetime.utcnow() + timedelta(seconds=EMAIL_CODE_TTL_SECONDS),
    ))
    db.session.commit()
    try:
        _send_email(
            user.email,
            'DevConnect — your login code',
            f"Hi {user.username},\n\n"
            f"Your DevConnect login code is: {code}\n\n"
            f"It expires in {EMAIL_CODE_TTL_SECONDS // 60} minutes "
            f"and can be used only once.\n"
            f"If you didn't request it, ignore this email.\n",
        )
        audit_logger.info('Email 2FA code sent', extra={'username': user.username})
        return True
    except Exception:
        logger.exception('Failed to send 2FA email to %s', user.email)
        return False


def regenerate_session():
    """Mitigate session fixation by discarding attacker-controlled state.

    The previous implementation copied the old session values back into the
    (client-side, signed cookie) session, so it did not actually clear anything.
    We now fully clear the session and mint a fresh CSRF token.
    """
    # Preserve the user's language preference (validated enum) across the
    # session regeneration that happens on login/logout.
    lang = session.get('lang')
    if lang not in LANGUAGES:
        lang = None
    session.clear()
    session['_csrf_token'] = secrets.token_hex(32)
    if lang:
        session['lang'] = lang


def get_real_ip():
    """Extract the real client IP.

    We intentionally do NOT trust a raw ``X-Forwarded-For`` header — an attacker
    can spoof it to bypass IP-based rate limiting and the brute-force lockout.
    The only trusted source is ``request.remote_addr``. When deployed behind a
    reverse proxy, the ProxyFix middleware (enabled via TRUST_PROXY_HEADERS)
    rewrites ``remote_addr`` from the proxy's header, which the proxy overwrites
    on every request, so it remains non-spoofable by the client.
    """
    return request.remote_addr or '127.0.0.1'


app = Flask(
    __name__,
    root_path=REPO_ROOT,
    instance_path=os.path.join(REPO_ROOT, 'instance'),
    template_folder=os.path.join(REPO_ROOT, 'frontend', 'templates'),
    static_folder=os.path.join(REPO_ROOT, 'frontend', 'static'),
    static_url_path='/static',
)

# Trust reverse-proxy headers ONLY when explicitly configured (behind nginx).
# This keeps request.remote_addr correct while preventing client spoofing.
if os.environ.get('TRUST_PROXY_HEADERS', '').lower() in ('1', 'true', 'yes', 'on'):
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

# Allowed WebSocket origins — never "*" (cross-origin hijacking).
ALLOWED_SOCKET_ORIGINS = [
    o.strip() for o in os.environ.get(
        'SOCKET_ALLOWED_ORIGINS',
        'http://localhost:5000,http://127.0.0.1:5000',
    ).split(',') if o.strip()
]


def _rate_limit_key():
    """Shared IP must not let one user block everyone.

    Authenticated requests are keyed per-user; anonymous per-IP. (Login
    lockout remains per-(IP, account); global per-IP default_limits still
    applies as a coarse safety net.)
    """
    ip = get_real_ip()
    try:
        if current_user and current_user.is_authenticated:
            return f"user:{current_user.id}"
    except Exception:
        pass
    return f"ip:{ip}"


is_testing = os.environ.get('FLASK_ENV') == 'testing'
# Redis is the only correct backend once more than one Gunicorn worker exists:
# in-process counters are per worker, so a "10 per minute" limit multiplies.
_LIMITER_STORAGE_URI = limiter_storage_uri(
    testing=is_testing, redis_password=REDIS_PASSWORD or None)
if not is_testing and _LIMITER_STORAGE_URI.startswith('redis') and not redis_available:
    logger.warning(
        'Rate limiter is configured for Redis (%s) but the initial ping failed; '
        'Flask-Limiter will fall back to per-process memory until Redis recovers.',
        _LIMITER_STORAGE_URI.split('@')[-1],
    )
limiter = Limiter(
    app=app,
    key_func=_rate_limit_key,
    default_limits=[] if is_testing else list(DEFAULT_LIMITS),
    storage_uri=_LIMITER_STORAGE_URI,
    strategy='fixed-window',
    headers_enabled=True,
    # Keep the site available during a Redis outage; the degraded mode is
    # per-process and is logged above instead of being silent.
    in_memory_fallback=list(DEFAULT_LIMITS) if not is_testing else None,
    in_memory_fallback_enabled=not is_testing,
    enabled=not is_testing)


app.config['SECRET_KEY'] = _secret_key
_DB_URI = _resolve_db_uri()
app.config['SQLALCHEMY_DATABASE_URI'] = _DB_URI
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

# SQLite is only the local/dev database, but the app must stay usable with
# concurrent polling requests. WAL + a busy timeout prevents the "database is
# locked" 500s caused by overlapping reads and writes.
if _DB_URI.startswith('sqlite'):
    app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {
        'connect_args': {'timeout': 30},
    }

    @event.listens_for(Engine, 'connect')
    def _sqlite_connect(dbapi_connection, connection_record):
        if not isinstance(dbapi_connection, sqlite3.Connection):
            return
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute('PRAGMA journal_mode=WAL')
            cursor.execute('PRAGMA synchronous=NORMAL')
            cursor.execute('PRAGMA busy_timeout=30000')
        finally:
            cursor.close()
MAX_UPLOAD_MB = int(os.environ.get('MAX_UPLOAD_MB', '16'))
app.config['MAX_CONTENT_LENGTH'] = MAX_UPLOAD_MB * 1024 * 1024
app.config['MAX_DAILY_UPLOAD_MB'] = int(os.environ.get('MAX_DAILY_UPLOAD_MB', '50'))
app.config['CONTACT_EMAIL'] = os.environ.get('CONTACT_EMAIL', '')
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['SESSION_COOKIE_SECURE'] = os.environ.get('FLASK_ENV') == 'production'
app.config['PERMANENT_SESSION_LIFETIME'] = 86400
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
# static-served uploads root (NOT moved); /static/uploads/... served from here.
STATIC_UPLOADS_FOLDER = os.environ.get('STATIC_UPLOADS_FOLDER', os.path.join(REPO_ROOT, 'static', 'uploads'))
app.config['STATIC_UPLOADS_FOLDER'] = STATIC_UPLOADS_FOLDER
app.config['REMEMBER_COOKIE_HTTPONLY'] = True
app.config['REMEMBER_COOKIE_SECURE'] = os.environ.get('FLASK_ENV') == 'production'
app.config['REMEMBER_COOKIE_DURATION'] = timedelta(days=7)
app.config['REMEMBER_COOKIE_SAMESITE'] = 'Lax'
app.config['WTF_CSRF_TIME_LIMIT'] = 3600

# ============================================================
# Feature flags (from .env; see .env.example)
# Disabled by default: DM, AI, followers, hashtags, user post feed.
# The app must start and work without Redis/Grafana/Prometheus/celery.
# ============================================================
def _flag(name, default=False):
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ('1', 'true', 'yes', 'on')


FEATURES = {
    'dm': _flag('FEATURE_DM', False),
    # FEATURE_AI removed (was no-op; no AI functions).
    'followers': _flag('FEATURE_FOLLOWERS', False),
    'hashtags': _flag('FEATURE_HASHTAGS', False),
    'posts': _flag('FEATURE_POSTS', False),
    'news': _flag('FEATURE_NEWS', True),
    'projects': True,   # ideas / team building — core product
    'channels': True,
    'chats': True,      # project/group chats
    'search': True,
    'github': True,
    'auth': True,
    'profile': True,
}
app.config['FEATURES'] = FEATURES


def _feature_enabled(name):
    """Return True when a feature flag is enabled."""
    return app.config['FEATURES'].get(name, False)


def feature_required(*names):
    """Abort with 404 when any listed feature is disabled."""
    def decorator(f):
        @wraps(f)
        def wrapper(*args, **kwargs):
            if not all(_feature_enabled(n) for n in names):
                abort(404)
            return f(*args, **kwargs)
        return wrapper
    return decorator


@app.context_processor
def inject_features():
    return dict(features=FEATURES, github_oauth_enabled=HAS_GITHUB_OAUTH)

db.init_app(app)

# ---------------------------------------------------------------------------
# CSP / Nonce
# ---------------------------------------------------------------------------
@app.context_processor
def inject_csp_nonce():
    return dict(csp_nonce=lambda: getattr(request, 'csp_nonce', ''))

# ---------------------------------------------------------------------------
# i18n (EN/RU)
# ---------------------------------------------------------------------------
@app.context_processor
def inject_i18n():
    lang = session.get('lang', 'en')
    if lang not in LANGUAGES:
        lang = 'en'
    return dict(
        lang=lang,
        t=lambda key, **kw: translate(lang, key, **kw),
        js_strings=get_js_strings(lang),
    )

# --- Safe URL helpers  ---
_GITHUB_HOSTS = {'github.com', 'www.github.com'}
_GITHUB_USERNAME_RE = re.compile(r'^[A-Za-z0-9-]{1,39}$')


def _normalize_github_url(raw):
    """Return a safe GitHub https URL or ''.

    Strict host (github.com / www.github.com only, not substring), https only,
    no userinfo '@', no backslash, no protocol-relative.
    """
    if not raw or not isinstance(raw, str):
        return ''
    raw = raw.strip()
    if not raw or '\\' in raw or '@' in raw:
        return ''
    if '://' not in raw:
        raw = 'https://' + raw
    try:
        p = urllib.parse.urlparse(raw)
    except ValueError:
        return ''
    if p.scheme != 'https':
        return ''
    host = (p.hostname or '').lower()
    if host not in _GITHUB_HOSTS:
        return ''
    return urllib.parse.urlunparse(('https', host, p.path or '/', p.params, p.query, p.fragment))


def _valid_github_username(value):
    """GitHub username rules: ^[A-Za-z0-9-]{1,39}$."""
    if not value or not isinstance(value, str):
        return False
    return bool(_GITHUB_USERNAME_RE.fullmatch(value.strip()))


def _safe_internal_path(url):
    """Return a safe internal redirect target starting with /x, or None.

    Rejects scheme, netloc, protocol-relative //, backslash, @, ':'.
    """
    if not url or not isinstance(url, str):
        return None
    u = url.strip()
    if not u.startswith('/') or u.startswith('//'):
        return None
    if '\\' in u or '@' in u or ':' in u:
        return None
    try:
        p = urllib.parse.urlparse(u)
    except ValueError:
        return None
    if p.scheme or p.netloc or p.path.startswith('//'):
        return None
    if u.startswith('/\\'):
        return None
    return u

# ---------------------------------------------------------------------------
# Talisman (HTTPS / Security Headers / CSP)
# ---------------------------------------------------------------------------
if not is_testing:
    _is_prod = os.environ.get('FLASK_ENV') == 'production'
    csp = {
        'default-src': "'self'",
        # 'unsafe-inline' removed from script-src; inline <script> uses csp_nonce().
        # inline on*= handlers should be moved into nonce scripts.
        # user-generated content is sanitized server-side (nh3) + auto-escaped (Jinja).
        'script-src': "'self'",
        'style-src': ["'self'", "'unsafe-inline'", "https://cdnjs.cloudflare.com", "https://fonts.googleapis.com"],
        'img-src': "'self' data: https://ui-avatars.com",
        'connect-src': ["'self'", "ws://localhost:5000"],
        'font-src': ["'self'", "https://fonts.gstatic.com", "https://cdnjs.cloudflare.com"],
        'form-action': "'self'",
        'frame-ancestors': "'none'",
        'base-uri': "'self'",
    }
    Talisman(app,
             force_https=_is_prod,
             strict_transport_security=_is_prod,
             strict_transport_security_max_age=31536000,
             strict_transport_security_include_subdomains=True,
             strict_transport_security_preload=True,
             content_security_policy=csp,
             content_security_policy_nonce_in=['script-src'],
             session_cookie_secure=_is_prod,
             referrer_policy='strict-origin-when-cross-origin',
             )

# SocketIO for real-time (optional)
if HAS_SOCKETIO:
    socketio = SocketIO(app, cors_allowed_origins=ALLOWED_SOCKET_ORIGINS, async_mode='eventlet',
                        message_queue=_redis_url(4) if os.environ.get('REDIS_HOST') else None)
else:
    socketio = None

# Prometheus metrics (optional, disabled by default; requires METRICS_TOKEN to scrape)
ENABLE_METRICS = os.environ.get('ENABLE_METRICS', '').lower() in ('1', 'true', 'yes', 'on')
if HAS_METRICS and ENABLE_METRICS:
    metrics = PrometheusMetrics(app, group_by='endpoint')
    metrics.info('devconnect_info', 'DevConnect application info', version='2.0.0')
else:
    metrics = None

# Flask-Caching
if HAS_CACHING:
    app.config['CACHE_TYPE'] = 'RedisCache' if os.environ.get('REDIS_HOST') else 'SimpleCache'
    app.config['CACHE_REDIS_URL'] = _redis_url(3)
    cache = Cache(app)


# ---------------------------------------------------------------------------
# Flask-Login + CSRF validation
# ---------------------------------------------------------------------------
login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'login'
login_manager.session_protection = "strong"


def generate_csrf_token():
    if '_csrf_token' not in session:
        session['_csrf_token'] = secrets.token_hex(32)
    return session['_csrf_token']


def validate_csrf_token():
    token = session.get('_csrf_token')
    if not token:
        return False
    form_token = request.form.get('_csrf_token') or request.headers.get('X-CSRFToken')
    if request.is_json:
        data = request.get_json(silent=True)
        if data:
            form_token = form_token or data.get('_csrf_token')
    return form_token is not None and secrets.compare_digest(token, form_token)


def csrf_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if request.method in ('POST', 'PUT', 'DELETE'):
            if not validate_csrf_token():
                logger.warning('CSRF failed: %s from %s', request.path, request.remote_addr)
                if request.is_json or request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                    return jsonify({'error': 'CSRF token missing'}), 403
                flash('Security check failed. Refresh and try again.', 'error')
                return redirect(request.referrer or url_for('index'))
        return f(*args, **kwargs)
    return decorated_function


app.jinja_env.globals['csrf_token'] = generate_csrf_token
app.jinja_env.globals['now'] = datetime.utcnow


@login_manager.user_loader
def load_user(user_id):
    user = db.session.get(User, int(user_id))
    if user and (user.is_deleted or user.is_blocked):
        return None
    return user


# ---------------------------------------------------------------------------
# Before/After request
# ---------------------------------------------------------------------------
# Throttle last_activity writes: polling and static assets must not open a write
# transaction on every request (that was locking SQLite under normal browsing).
_ACTIVITY_UPDATE_INTERVAL = timedelta(seconds=60)
_ACTIVITY_SKIP_PATHS = (
    '/health', '/readiness', '/metrics',
    '/static/', '/api/chats', '/api/notifications/poll',
)


def _touch_last_activity():
    if not current_user.is_authenticated:
        return
    if request.endpoint == 'static' or request.path.startswith(_ACTIVITY_SKIP_PATHS):
        return
    now = datetime.utcnow()
    last = current_user.last_activity
    if last and now - last < _ACTIVITY_UPDATE_INTERVAL:
        return
    current_user.last_activity = now
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        logger.warning('Failed to update last_activity', exc_info=True)


@app.before_request
def before_request():
    g.user = current_user
    # Protect Prometheus metrics: require a valid bearer token (or disable via 403).
    if request.path.rstrip('/') == '/metrics':
        expected = os.environ.get('METRICS_TOKEN', '')
        provided = request.headers.get('Authorization', '')
        if provided.startswith('Bearer '):
            provided = provided[7:]
        if not expected or not provided or provided != expected:
            return jsonify({'error': 'Forbidden'}), 403
    _touch_last_activity()
    # NOTE: brute-force lockout is intentionally NOT enforced here.
    # A global check turned every failed login into a site-wide DoS for
    # everyone behind the same IP (NAT/CGNAT), including authenticated
    # users. The gate lives inside POST /login only.


@app.teardown_appcontext
def teardown_session(exception):
    db.session.remove()


@app.after_request
def after_request(response):
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-XSS-Protection'] = '1; mode=block'
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
    response.headers['Permissions-Policy'] = 'geolocation=(), microphone=(), camera=()'
    # do not disclose server/version banners (prod also: nginx server_tokens off)
    response.headers.pop('Server', None)
    response.headers.pop('X-Powered-By', None)
    response.headers.pop('X-AspNet-Version', None)
    return response

# ---------------------------------------------------------------------------
# WebSocket events (conditional)
if HAS_SOCKETIO and socketio:

    def _socket_is_chat_member(chat_id):
        if not current_user or not current_user.is_authenticated:
            return False
        chat = db.session.get(Chat, chat_id)
        return bool(chat) and current_user in chat.participants

    def _socket_is_dm_disabled(chat_id):
        """Direct-message sockets are closed when FEATURE_DM is off."""
        if _feature_enabled('dm'):
            return False
        chat = db.session.get(Chat, chat_id)
        return bool(chat) and not chat.is_group

    @socketio.on('connect')  # reject unauthenticated socket connections
    def handle_connect(auth=None):
        if not current_user or not current_user.is_authenticated:
            return False
        return True

    @socketio.on('join')
    def handle_join(data):
        chat_id = data.get('chat_id')
        if chat_id and _socket_is_chat_member(chat_id) and not _socket_is_dm_disabled(chat_id):
            join_room(f"chat_{chat_id}")

    @socketio.on('leave')
    def handle_leave(data):
        chat_id = data.get('chat_id')
        if chat_id and _socket_is_chat_member(chat_id):
            leave_room(f"chat_{chat_id}")

    @socketio.on('typing')
    def handle_typing(data):
        chat_id = data.get('chat_id')
        if chat_id and _socket_is_chat_member(chat_id) and not _socket_is_dm_disabled(chat_id):
            emit('typing', {
                'chat_id': chat_id,
                'user_id': current_user.id,
                'username': current_user.username,
            }, room=f"chat_{chat_id}", include_self=False)


# ---------------------------------------------------------------------------
# Error handlers
# ---------------------------------------------------------------------------
@app.errorhandler(404)
def not_found(e):
    return render_template('error.html', error_code=404, message="Page not found"), 404

@app.errorhandler(500)
def internal_error(e):
    db.session.rollback()
    logger.error('Internal server error: %s', e, exc_info=True)
    return render_template('error.html', error_code=500, message="Внутренняя ошибка сервера"), 500

@app.errorhandler(403)
def forbidden(e):
    return render_template('error.html', error_code=403, message="Access denied"), 403

@app.errorhandler(405)
def method_not_allowed(e):
    return render_template('error.html', error_code=405, message="Method not allowed"), 405

@app.errorhandler(Exception)
def handle_exception(e):
    """Global handler — does not expose error details to the client."""
    db.session.rollback()
    logger.error('Unhandled exception: %s', str(e), exc_info=True)
    if request.is_json:
        return jsonify({'error': 'Internal server error'}), 500
    return render_template('error.html', error_code=500, message="Internal server error"), 500

@app.errorhandler(429)
def ratelimit_error(e):
    return jsonify({'error': 'Too many requests'}), 429

# ------------------------------
# IDEAS
# ------------------------------
def _idea_team_stats(idea):
    roles_needed = list(idea.roles_needed) if hasattr(idea, 'roles_needed') else []
    m = len(roles_needed)
    approved = db.session.query(idea_join_requests).filter_by(idea_id=idea.id, status='approved').count()
    n = min(approved, m) if m > 0 else approved
    missing = max(m - approved, 0) if m > 0 else 0
    return {'m': m, 'n': n, 'approved': approved, 'missing': missing, 'roles_needed': roles_needed}

PROJECT_TYPE_LABELS = {
    'game': 'Game', 'website': 'Website', 'app': 'Application',
    'library': 'Library', 'framework': 'Framework', 'cli': 'CLI Tool',
    'api': 'API / Service', 'plugin': 'Plugin', 'bot': 'Bot',
    'saas': 'SaaS', 'browser-ext': 'Browser Extension',
    'desktop': 'Desktop', 'embedded': 'Embedded', 'other': 'Other',
}

def _check_channel_access(channel):
    """For private channels, ensure the current user is an active member."""
    if channel.type == 'private':
        membership = channel.get_membership(current_user)
        if not membership or membership.status != 'active':
            return False
    return True

# ------------------------------
# Admin & moderation
# ------------------------------
def _mod_required():
    """Admins and moderators only."""
    if not current_user.is_moderator():
        abort(403)

# ------------------------------
# Seed data
# ------------------------------
def seed_default_data():
    default_techs = [
        # Programming Languages
        ('Python', 'language'), ('JavaScript', 'language'), ('TypeScript', 'language'),
        ('C', 'language'), ('C++', 'language'), ('C#', 'language'),
        ('Java', 'language'), ('Kotlin', 'language'), ('Scala', 'language'),
        ('Go', 'language'), ('Rust', 'language'), ('Swift', 'language'),
        ('Ruby', 'language'), ('PHP', 'language'), ('Dart', 'language'),
        ('R', 'language'), ('Lua', 'language'), ('Perl', 'language'),
        ('Haskell', 'language'), ('Elixir', 'language'), ('Clojure', 'language'),
        ('Zig', 'language'), ('Nim', 'language'), ('Assembly', 'language'),
        ('Shell', 'language'), ('SQL', 'language'), ('MATLAB', 'language'),
        ('Groovy', 'language'), ('Objective-C', 'language'), ('F#', 'language'),
        ('VB.NET', 'language'), ('Delphi', 'language'), ('OCaml', 'language'),

        # Backend frameworks and libraries
        ('Flask', 'backend'), ('Django', 'backend'), ('FastAPI', 'backend'),
        ('Node.js', 'backend'), ('Express', 'backend'), ('NestJS', 'backend'),
        ('Spring Boot', 'backend'), ('ASP.NET', 'backend'), ('Ruby on Rails', 'backend'),
        ('Laravel', 'backend'), ('Symfony', 'backend'), ('Phoenix', 'backend'),
        ('Actix', 'backend'), ('Gin', 'backend'), ('Fiber', 'backend'),
        ('Echo', 'backend'), ('Tornado', 'backend'), ('Celery', 'backend'),
        ('gRPC', 'backend'),

        # Frontend frameworks and libraries
        ('React', 'frontend'), ('Vue', 'frontend'), ('Angular', 'frontend'),
        ('Svelte', 'frontend'), ('Next.js', 'frontend'), ('Nuxt', 'frontend'),
        ('jQuery', 'frontend'), ('Tailwind CSS', 'frontend'), ('Bootstrap', 'frontend'),
        ('Webpack', 'frontend'), ('Vite', 'frontend'), ('Astro', 'frontend'),
        ('Remix', 'frontend'), ('SolidJS', 'frontend'), ('Alpine.js', 'frontend'),
        ('Three.js', 'frontend'), ('D3.js', 'frontend'), ('Chart.js', 'frontend'),

        # Mobile development
        ('React Native', 'mobile'), ('Flutter', 'mobile'), ('SwiftUI', 'mobile'),
        ('Jetpack Compose', 'mobile'), ('Xamarin', 'mobile'), ('Ionic', 'mobile'),
        ('Unity', 'mobile'), ('Unreal Engine', 'mobile'), ('Godot', 'mobile'),

        # Databases
        ('PostgreSQL', 'database'), ('MySQL', 'database'), ('SQLite', 'database'),
        ('MongoDB', 'database'), ('Redis', 'database'), ('MariaDB', 'database'),
        ('Cassandra', 'database'), ('Elasticsearch', 'database'), ('Neo4j', 'database'),
        ('DynamoDB', 'database'), ('Firebase', 'database'), ('Supabase', 'database'),
        ('ClickHouse', 'database'), ('TimescaleDB', 'database'), ('InfluxDB', 'database'),

        # DevOps and infrastructure
        ('Docker', 'devops'), ('Kubernetes', 'devops'), ('Terraform', 'devops'),
        ('Ansible', 'devops'), ('CI/CD', 'devops'), ('GitHub Actions', 'devops'),
        ('Jenkins', 'devops'), ('Nginx', 'devops'), ('Traefik', 'devops'),
        ('AWS', 'devops'), ('GCP', 'devops'), ('Azure', 'devops'),
        ('Linux', 'devops'), ('Git', 'devops'), ('Prometheus', 'devops'),
        ('Grafana', 'devops'), ('Vagrant', 'devops'), ('Packer', 'devops'),

        # ML / AI
        ('Machine Learning', 'ml'), ('Deep Learning', 'ml'), ('TensorFlow', 'ml'),
        ('PyTorch', 'ml'), ('scikit-learn', 'ml'), ('Data Science', 'ml'),
        ('NLP', 'ml'), ('Computer Vision', 'ml'), ('OpenCV', 'ml'),
        ('Hugging Face', 'ml'), ('LangChain', 'ml'), ('ONNX', 'ml'),
        ('MLOps', 'ml'), ('LLM', 'ml'), ('RAG', 'ml'),

        # Design
        ('Figma', 'design'), ('UI/UX', 'design'), ('Adobe XD', 'design'),
        ('Sketch', 'design'), ('Photoshop', 'design'), ('Illustrator', 'design'),
        ('Blender', 'design'), ('After Effects', 'design'),

        # Other tools
        ('GraphQL', 'tools'), ('REST API', 'tools'), ('WebSocket', 'tools'),
        ('OAuth', 'tools'), ('JWT', 'tools'), ('WebRTC', 'tools'),
        ('RabbitMQ', 'tools'), ('Kafka', 'tools'), ('Selenium', 'tools'),
        ('Playwright', 'tools'), ('Cypress', 'tools'), ('Jest', 'tools'),
        ('pytest', 'tools'), ('Prettier', 'tools'), ('ESLint', 'tools'),
        ('GitLab', 'tools'), ('Jira', 'tools'), ('Notion', 'tools'),
    ]
    for name, cat in default_techs:
        if not Technology.query.filter_by(name=name).first():
            db.session.add(Technology(name=name, category=cat))
    default_roles = [
        ('backend', 'Backend Developer', 'fa-server'),
        ('frontend', 'Frontend Developer', 'fa-code'),
        ('fullstack', 'Fullstack Developer', 'fa-layer-group'),
        ('ml', 'ML/AI Engineer', 'fa-brain'),
        ('devops', 'DevOps Engineer', 'fa-cogs'),
        ('designer', 'UI/UX Designer', 'fa-palette'),
        ('pm', 'Project Manager', 'fa-tasks'),
        ('mobile', 'Mobile Developer', 'fa-mobile-alt'),
        ('game-dev', 'Game Developer', 'fa-gamepad'),
        ('data-engineer', 'Data Engineer', 'fa-database'),
        ('qa', 'QA Engineer', 'fa-bug'),
        ('security', 'Security Engineer', 'fa-shield-alt'),
        ('architect', 'Software Architect', 'fa-sitemap'),
        ('tech-lead', 'Tech Lead', 'fa-users-cog'),
        ('sre', 'SRE Engineer', 'fa-heartbeat'),
        ('sysadmin', 'System Administrator', 'fa-terminal'),
        ('embedded', 'Embedded Developer', 'fa-microchip'),
        ('gamedesigner', 'Game Designer', 'fa-dice-d20'),
        ('3d-artist', '3D Artist', 'fa-cube'),
        ('animator', 'Animator', 'fa-film'),
        ('sound-designer', 'Sound Designer', 'fa-music'),
        ('narrative-designer', 'Narrative Designer', 'fa-book'),
        ('community-manager', 'Community Manager', 'fa-comments'),
    ]
    for name, label, icon in default_roles:
        if not Role.query.filter_by(name=name).first():
            db.session.add(Role(name=name, label=label, icon=icon))
    db.session.commit()

# ------------------------------
# Start
# ------------------------------
def init_db():
    """Create missing tables and add columns to very old databases.

    Fresh databases are created from the models.  Existing databases normally
    get their schema from Alembic (``alembic upgrade head``); the additive
    statements below are a safety net for pre-Alembic databases and use
    dialect-correct DDL so they also work on PostgreSQL.
    """
    from sqlalchemy import inspect, text

    inspector = inspect(db.engine)
    if not inspector.get_table_names():
        db.create_all()
        logger.info('Database tables created via db.create_all()')
        return

    dialect = db.engine.dialect.name
    bool_true = 'TRUE' if dialect == 'postgresql' else '1'
    bool_false = 'FALSE' if dialect == 'postgresql' else '0'
    datetime_type = 'TIMESTAMP' if dialect == 'postgresql' else 'DATETIME'

    existing = {
        name: {col['name'] for col in inspector.get_columns(name)}
        for name in inspector.get_table_names()
    }

    additions = [
        ('ideas', 'github_url', 'VARCHAR(500)'),
        ('ideas', 'is_active', f'BOOLEAN DEFAULT {bool_true}'),
        ('ideas', 'problem', 'TEXT'),
        ('ideas', 'solution', 'TEXT'),
        ('ideas', 'status', "VARCHAR(20) DEFAULT 'open'"),
        ('users', 'github_username', 'VARCHAR(39)'),
        ('users', 'developer_role', 'VARCHAR(20)'),
        ('users', 'verified', f'BOOLEAN DEFAULT {bool_false}'),
        ('users', 'is_deleted', f'BOOLEAN DEFAULT {bool_false}'),
        ('users', 'deleted_at', datetime_type),
        ('posts', 'media_name', 'VARCHAR(255)'),
        ('posts', 'media_size', 'BIGINT'),
        ('messages', 'media_name', 'VARCHAR(255)'),
        ('messages', 'media_size', 'BIGINT'),
        ('channel_posts', 'media_name', 'VARCHAR(255)'),
        ('channel_posts', 'media_size', 'BIGINT'),
        ('channels', 'post_permission', "VARCHAR(20) DEFAULT 'admins'"),
    ]

    with db.engine.begin() as conn:
        for table, column, ddl in additions:
            if table not in existing or column in existing[table]:
                continue
            conn.execute(text(f'ALTER TABLE {table} ADD COLUMN {column} {ddl}'))
            logger.info('Added %s column to %s table', column, table)

    # Ensure any new models (warnings, reports, ...) exist on existing databases
    db.create_all()
    logger.info('Ensured new tables exist (db.create_all)')

# --- Route handlers, split by topic under backend/app/routes/ (step d) ---
# Each module exposes register(app); handlers keep their original rules and
# endpoint names, so url_for() and redirects are unchanged.
from backend.app.routes import (
    admin, auth, channels, chats, e2ee, ideas, media, public, posts,
)

for _routes in (public, auth, e2ee, posts, ideas, channels, chats, admin, media):
    _routes.register(app)

# CLI: `flask --app app seed-demo` (demo profiles/projects for an empty instance)
from backend.app.seed import register_cli as _register_seed_cli
_register_seed_cli(app)

if __name__ == '__main__':
    # NOTE: `python app.py` is a DEVELOPMENT convenience, NOT production.
    # Production must use gunicorn + nginx (see deploy/), not
    # app.run, with FLASK_ENV=production and FLASK_DEBUG=0
    try:
        from werkzeug.serving import WSGIRequestHandler

        class NoServerWSGIRequestHandler(WSGIRequestHandler):  # hide Server banner
            server_version = ''
            sys_version = ''

            def version_string(self):
                return ''

        _handler = NoServerWSGIRequestHandler
    except Exception:
        _handler = None

    with app.app_context():
        init_db()
        seed_default_data()
    _run_kwargs = dict(host='0.0.0.0', port=5000, debug=False, threaded=True)
    if _handler is not None:
        _run_kwargs['request_handler'] = _handler
    app.run(**_run_kwargs)

# Auto-initialization for WSGI servers (gunicorn etc.)
with app.app_context():
    init_db()
