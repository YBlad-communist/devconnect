"""Production Gunicorn config for DevConnect (Flask-SocketIO + eventlet)."""

import os

# Flask-SocketIO requires one eventlet worker; scaling uses a message queue, not workers.
workers = 1
worker_class = "eventlet"

# Docker default is 0.0.0.0:8000; Procfile/platform $PORT is honored and not overwritten.
host = os.environ.get("BIND_HOST", os.environ.get("HOST", "0.0.0.0"))
port = int(os.environ.get("PORT", os.environ.get("BIND_PORT", "8000")))
bind = os.environ.get("BIND", f"{host}:{port}")

backlog = 2048
worker_connections = 1000
timeout = int(os.environ.get("GUNICORN_TIMEOUT", "120"))
keepalive = 5
graceful_timeout = 30
max_requests = 1000
max_requests_jitter = 50
# Eventlet + SQLAlchemy: the app must be imported *after* the worker calls
# eventlet.monkey_patch(). With preload_app the DB engine and its threading
# locks are created in the unpatched master process and then reused by
# greenlets after fork, which fails with "cannot notify on un-acquired lock".
preload_app = False

# Reduce info leakage; nginx `server_tokens off` is authoritative.
server_header = " "
forwarded_allow_ips = os.environ.get("FORWARDED_ALLOW_IPS", "127.0.0.1")

# Logging; never log request bodies or secrets.
accesslog = "-"
errorlog = "-"
loglevel = os.environ.get("GUNICORN_LOGLEVEL", "info")
