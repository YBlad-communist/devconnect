"""Site-wide public endpoints: language switch, robots/security.txt,
health/readiness, favicon, index page and the GitHub repos proxy API.

register(app) attaches them to the Flask app: same rules, same endpoint
names (url_for unchanged), no Blueprint prefix.
"""

import os
import urllib.request

from flask import (
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)
from flask_login import current_user, login_required

from backend.app.module import User
from database import db
from i18n import LANGUAGES

from backend.app.main import (FEATURES, _safe_internal_path, logger)

def register(app):

    @app.route('/rules')
    def rules():
        return render_template('rules.html', contact_email=app.config.get('CONTACT_EMAIL', ''))

    @app.route('/privacy')
    def privacy():
        return render_template('privacy.html', contact_email=app.config.get('CONTACT_EMAIL', ''))

    @app.route('/lang/<code>')
    def set_language(code):
        if code in LANGUAGES:
            session['lang'] = code
        referrer = request.referrer or ''
        target = None
        if referrer:
            try:
                p = urllib.parse.urlparse(referrer)
            except ValueError:
                p = None
            # only same-origin referers; convert to a safe internal path
            if p and (not p.netloc or p.netloc == request.host):
                cand = p.path + (('?' + p.query) if p.query else '')
                target = _safe_internal_path(cand)
        if target:
            return redirect(target)
        return redirect(url_for('index'))

    # ---------------------------------------------------------------------------
    # .well-known / security
    # ---------------------------------------------------------------------------
    @app.route('/.well-known/security.txt')
    def security_txt():
        return send_from_directory(os.path.join(app.static_folder, '.well-known'), 'security.txt', mimetype='text/plain')

    @app.route('/robots.txt')
    def robots_txt():
        return send_from_directory(app.static_folder, 'robots.txt', mimetype='text/plain')

    # ---------------------------------------------------------------------------
    # Health / Readiness
    # ---------------------------------------------------------------------------
    @app.route('/health')
    def health():
        db_ok = False
        try:
            db.session.execute(db.text('SELECT 1'))
            db_ok = True
        except Exception:
            pass
        status = 200 if db_ok else 503
        return jsonify({'status': 'ok' if status == 200 else 'degraded'}), status

    @app.route('/readiness')
    def readiness():
        try:
            db.session.execute(db.text('SELECT 1'))
            return jsonify({'status': 'ready'}), 200
        except Exception:
            return jsonify({'status': 'not ready'}), 503

    @app.route('/favicon.ico')
    def favicon():
        return '', 204

    # ------------------------------
    # Authentication
    # ------------------------------
    @app.route('/')
    def index():
        if not current_user.is_authenticated:
            return render_template('index.html')
        if not FEATURES.get('posts', False):
            return redirect(url_for('ideas_feed'))
        return redirect(url_for('feed'))

    @app.route('/api/github/<username>')
    @login_required
    def github_repos(username):
        import urllib.request, json
        gh_user = User.query.filter_by(github_username=username, is_deleted=False).first()
        if not gh_user:
            return jsonify({'error': 'GitHub username not set'}), 404
        try:
            url = f"https://api.github.com/users/{urllib.parse.quote(username, safe='')}/repos?sort=updated&per_page=10"
            req = urllib.request.Request(url, headers={'User-Agent': 'DevConnect-App'})
            with urllib.request.urlopen(req, timeout=10) as resp:
                repos = json.loads(resp.read().decode())
            result = []
            for r in repos:
                result.append({
                    'name': r['name'], 'description': r.get('description', ''),
                    'language': r.get('language', ''), 'stars': r.get('stargazers_count', 0),
                    'forks': r.get('forks_count', 0), 'url': r['html_url'],
                    'updated_at': r.get('updated_at', '')
                })
            return jsonify({'repos': result, 'username': username})
        except Exception:
            logger.error("GitHub API error for user %s", username, exc_info=True)
            return jsonify({'error': 'Failed to fetch repos'}), 502

