"""GitHub OAuth helpers (authorization-code flow).

Kept separate from the Flask routes so token exchange, profile fetching and
redirect-URI handling can be unit tested without a live GitHub account.
"""

import json
import os
import urllib.parse
import urllib.request

AUTHORIZE_URL = 'https://github.com/login/oauth/authorize'
TOKEN_URL = 'https://github.com/login/oauth/access_token'
API_URL = 'https://api.github.com'
USER_AGENT = 'DevConnect'


class GitHubOAuthError(Exception):
    """Raised when GitHub rejects the code or returns an invalid profile."""


def redirect_uri(default):
    """Registered callback URL.

    ``GITHUB_REDIRECT_URI`` is required when the app sits behind a reverse
    proxy that rewrites Host/Scheme; otherwise derive it from the request.
    """
    return (os.environ.get('GITHUB_REDIRECT_URI') or '').strip() or default


def _request_json(url, *, data=None, token=None, timeout=10):
    headers = {
        'Accept': 'application/vnd.github+json' if token else 'application/json',
        'User-Agent': USER_AGENT,
    }
    if token:
        headers['Authorization'] = f'Bearer {token}'
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    req = urllib.request.Request(
        url, data=body, headers=headers, method='POST' if body is not None else 'GET')
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode('utf-8')
    try:
        payload = json.loads(raw)
    except ValueError as exc:
        raise GitHubOAuthError('GitHub returned invalid JSON') from exc
    if isinstance(payload, dict) and payload.get('error'):
        raise GitHubOAuthError(str(payload.get('error_description') or payload['error']))
    return payload


def exchange_code(code, client_id, client_secret, callback_url, timeout=10):
    """Exchange the one-time ``code`` for an access token."""
    payload = _request_json(TOKEN_URL, data={
        'client_id': client_id,
        'client_secret': client_secret,
        'code': code,
        'redirect_uri': callback_url,
    }, timeout=timeout)
    token = (payload.get('access_token') or '').strip() if isinstance(payload, dict) else ''
    if not token:
        raise GitHubOAuthError('GitHub did not return an access token')
    return token


def fetch_profile(access_token, timeout=10):
    """Return the authenticated GitHub profile plus a verified email if any."""
    user = _request_json(f'{API_URL}/user', token=access_token, timeout=timeout)
    if not isinstance(user, dict):
        raise GitHubOAuthError('GitHub returned an invalid profile')

    login = (user.get('login') or '').strip()
    gh_id = user.get('id')
    if not login or not gh_id:
        raise GitHubOAuthError('GitHub profile has no login/id')

    email = (user.get('email') or '').strip().lower()
    if not email:
        try:
            emails = _request_json(
                f'{API_URL}/user/emails', token=access_token, timeout=timeout)
        except Exception:
            emails = []
        primary = next(
            (e for e in emails
             if e.get('primary') and e.get('verified')), None) if isinstance(emails, list) else None
        if not primary and isinstance(emails, list):
            primary = next((e for e in emails if e.get('verified')), None)
        if primary:
            email = (primary.get('email') or '').strip().lower()

    return {
        'id': gh_id,
        'login': login,
        'name': (user.get('name') or login).strip(),
        'avatar_url': (user.get('avatar_url') or '').strip(),
        'email': email,
    }
