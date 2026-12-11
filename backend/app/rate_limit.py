"""Redis-backed rate limiting configuration.

A single ``Limiter`` instance is shared by every Gunicorn worker through Redis.
Without Redis each worker keeps its own counters, so ``10 per minute`` becomes
``10 * workers`` per minute and the limit is effectively broken.

Resolution order:

1. ``RATELIMIT_STORAGE_URI`` (explicit; managed Redis, ``rediss://`` TLS, ...)
2. ``REDIS_URL`` (shared Redis connection string)
3. built from ``REDIS_HOST`` / ``REDIS_PORT`` / ``REDIS_PASSWORD``
4. ``memory://`` only in tests, where limits are disabled deliberately
"""

import os
from urllib.parse import quote_plus

MEMORY_URI = 'memory://'
DEFAULT_LIMITS = ['3000 per hour']


def redis_uri(host=None, port=None, password=None, db=0):
    """Build a redis:// URI with the password percent-encoded."""
    host = host or os.environ.get('REDIS_HOST', 'localhost')
    port = str(port or os.environ.get('REDIS_PORT', '6379'))
    password = password if password is not None else os.environ.get('REDIS_PASSWORD', '')
    if password:
        return f"redis://:{quote_plus(password)}@{host}:{port}/{db}"
    return f"redis://{host}:{port}/{db}"


def limiter_storage_uri(*, testing=None, redis_password=None):
    """Return the storage URI Flask-Limiter should use.

    Tests intentionally return ``memory://`` because the limiter is disabled
    there; production must never silently use the in-process backend.
    """
    explicit = os.environ.get('RATELIMIT_STORAGE_URI', '').strip()
    if explicit:
        return explicit

    if testing is None:
        testing = os.environ.get('FLASK_ENV') == 'testing'
    if testing:
        return MEMORY_URI

    shared = os.environ.get('REDIS_URL', '').strip()
    if shared:
        return shared

    return redis_uri(password=redis_password)
