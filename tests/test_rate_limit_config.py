"""Rate limiting must use a shared Redis backend, not per-worker memory."""

from backend.app.rate_limit import MEMORY_URI, limiter_storage_uri, redis_uri


def test_explicit_storage_uri_wins(monkeypatch):
    monkeypatch.setenv('RATELIMIT_STORAGE_URI', 'rediss://cache.example:6380/0')
    monkeypatch.setenv('REDIS_URL', 'redis://ignored:6379/0')

    assert limiter_storage_uri(testing=False) == 'rediss://cache.example:6380/0'


def test_shared_redis_url_is_used(monkeypatch):
    monkeypatch.delenv('RATELIMIT_STORAGE_URI', raising=False)
    monkeypatch.setenv('REDIS_URL', 'redis://cache.example:6379/0')

    assert limiter_storage_uri(testing=False) == 'redis://cache.example:6379/0'


def test_uri_is_built_from_redis_env_and_password_is_escaped(monkeypatch):
    monkeypatch.delenv('RATELIMIT_STORAGE_URI', raising=False)
    monkeypatch.delenv('REDIS_URL', raising=False)
    monkeypatch.setenv('REDIS_HOST', 'redis-master')
    monkeypatch.setenv('REDIS_PORT', '6380')
    monkeypatch.setenv('REDIS_PASSWORD', 'p@ss/word:1')

    assert limiter_storage_uri(testing=False) == (
        'redis://:p%40ss%2Fword%3A1@redis-master:6380/0'
    )


def test_no_password_builds_plain_uri(monkeypatch):
    monkeypatch.delenv('RATELIMIT_STORAGE_URI', raising=False)
    monkeypatch.delenv('REDIS_URL', raising=False)
    monkeypatch.delenv('REDIS_PASSWORD', raising=False)
    monkeypatch.setenv('REDIS_HOST', 'localhost')
    monkeypatch.setenv('REDIS_PORT', '6379')

    assert redis_uri() == 'redis://localhost:6379/0'


def test_tests_use_memory_and_never_silent_production_memory(monkeypatch):
    monkeypatch.delenv('RATELIMIT_STORAGE_URI', raising=False)
    monkeypatch.delenv('REDIS_URL', raising=False)
    monkeypatch.setenv('REDIS_HOST', 'redis-master')
    monkeypatch.setenv('REDIS_PASSWORD', 'secret')

    assert limiter_storage_uri(testing=True) == MEMORY_URI
    assert limiter_storage_uri(testing=False).startswith('redis://')
