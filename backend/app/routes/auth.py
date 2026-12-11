"""Authentication: register/login/logout, GitHub OAuth and email 2FA code flow.

register(app) attaches them to the Flask app: same rules, same endpoint
names (url_for unchanged), no Blueprint prefix.
"""

import secrets
import time
import urllib.parse

from datetime import datetime

from flask import (
    abort,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

from backend.app.module import (
    EmailLoginCode,
    User,
    validate_email,
    validate_password,
    validate_username,
)
from database import db

from backend.app.github_oauth import (
    GitHubOAuthError,
    exchange_code,
    fetch_profile,
    redirect_uri as github_redirect_uri,
)

from backend.app.main import (
    EMAIL_CODE_MAX_ATTEMPTS,
    EMAIL_CODE_RESEND_COOLDOWN,
    FEATURES,
    GITHUB_CLIENT_ID,
    GITHUB_CLIENT_SECRET,
    HAS_GITHUB_OAUTH,
    LOCKOUT_MAX_ATTEMPTS,
    LOCKOUT_WINDOW_SECONDS,
    _clear_lockout,
    _generate_and_send_email_code,
    _lockout_gate,
    _lockout_key,
    _mask_email,
    _memory_failed_attempts_incr,
    _safe_internal_path,
    audit_logger,
    csrf_required,
    get_real_ip,
    limiter,
    logger,
    redis_available,
    redis_client,
    regenerate_session,
)

def register(app):

    # ---------------------------------------------------------------------------
    # Email 2FA: verify code / resend
    # ---------------------------------------------------------------------------
    @app.route('/login/email-code', methods=['GET', 'POST'])
    @limiter.limit("20 per hour")
    @csrf_required
    def email_code_verify():
        uid = session.get('email_2fa_user_id')
        if not uid:
            return redirect(url_for('login'))
        user = db.session.get(User, uid)
        if not user:
            session.pop('email_2fa_user_id', None)
            return redirect(url_for('login'))

        if request.method == 'POST':
            code = request.form.get('code', '').strip()
            row = (EmailLoginCode.query.filter_by(user_id=user.id, is_used=False)
                   .order_by(EmailLoginCode.created_at.desc()).first())
            if not row or row.expires_at < datetime.utcnow() or (row.attempts or 0) >= EMAIL_CODE_MAX_ATTEMPTS:
                flash('This code has expired. Request a new one below.', 'error')
                return redirect(url_for('email_code_verify'))
            if check_password_hash(row.code_hash, code):
                row.is_used = True
                db.session.add(row)
                session.pop('email_2fa_user_id', None)
                session.pop('email_2fa_sent_at', None)
                regenerate_session()
                login_user(user, remember=True)
                user.last_login = datetime.utcnow()
                if not user.verified:
                    user.verified = True
                    audit_logger.info('Email verified via login code', extra={'username': user.username})
                db.session.add(user)
                db.session.commit()
                _clear_lockout(get_real_ip(), user.username)
                audit_logger.info('Login via email code OK', extra={'username': user.username})
                flash('Welcome!', 'success')
                return redirect(url_for('ideas_feed') if not FEATURES.get('posts', False) else url_for('feed'))
            row.attempts = (row.attempts or 0) + 1
            db.session.add(row)
            db.session.commit()
            left = EMAIL_CODE_MAX_ATTEMPTS - row.attempts
            flash(f'Invalid code. Attempts left: {left}', 'error')
            audit_logger.warning('Email 2FA wrong code', extra={'user_id': user.id})
        cooldown_left = max(0, EMAIL_CODE_RESEND_COOLDOWN - int(time.time() - session.get('email_2fa_sent_at', 0)))
        return render_template('email_code_verify.html', masked_email=_mask_email(user.email),
                               cooldown=cooldown_left, confirming=not user.verified)

    @app.route('/login/email-code/resend', methods=['POST'])
    @limiter.limit("3 per minute")
    @csrf_required
    def email_code_resend():
        uid = session.get('email_2fa_user_id')
        if not uid:
            return redirect(url_for('login'))
        user = db.session.get(User, uid)
        if not user:
            session.pop('email_2fa_user_id', None)
            return redirect(url_for('login'))
        wait = EMAIL_CODE_RESEND_COOLDOWN - int(time.time() - session.get('email_2fa_sent_at', 0))
        if wait > 0:
            flash(f'Please wait {wait} more seconds before requesting a new code.', 'error')
        elif _generate_and_send_email_code(user):
            session['email_2fa_sent_at'] = time.time()
            flash('A new code has been sent to your email.', 'success')
        else:
            flash('Could not send the email. Try again later.', 'error')
        return redirect(url_for('email_code_verify'))

    @app.route('/auth/github')
    @limiter.limit("20 per hour")
    def github_login():
        if not HAS_GITHUB_OAUTH or not FEATURES.get('auth', True):
            abort(404)
        if current_user.is_authenticated:
            return redirect(url_for('ideas_feed') if not FEATURES.get('posts', False) else url_for('feed'))
        state = secrets.token_urlsafe(32)
        session['oauth_github_state'] = state
        next_page = _safe_internal_path(request.args.get('next', ''))
        if next_page:
            session['oauth_github_next'] = next_page
        redirect_uri = github_redirect_uri(url_for('github_callback', _external=True))
        params = {
            'client_id': GITHUB_CLIENT_ID,
            'redirect_uri': redirect_uri,
            'scope': 'read:user user:email',
            'state': state,
            'allow_signup': 'true',
        }
        return redirect('https://github.com/login/oauth/authorize?' + urllib.parse.urlencode(params))

    @app.route('/auth/github/callback')
    @limiter.limit("30 per hour")
    def github_callback():
        if not HAS_GITHUB_OAUTH or not FEATURES.get('auth', True):
            abort(404)
        if current_user.is_authenticated:
            return redirect(url_for('ideas_feed') if not FEATURES.get('posts', False) else url_for('feed'))
        error = request.args.get('error')
        if error:
            flash('GitHub authorization was cancelled or failed.', 'error')
            return redirect(url_for('login'))
        state = request.args.get('state', '')
        expected = session.pop('oauth_github_state', None)
        if not expected or not state or not secrets.compare_digest(state, expected):
            flash('Invalid OAuth state. Please try again.', 'error')
            return redirect(url_for('login'))
        code = request.args.get('code', '')
        if not code:
            flash('GitHub authorization failed.', 'error')
            return redirect(url_for('login'))

        redirect_uri = github_redirect_uri(url_for('github_callback', _external=True))
        # The code is bound to the callback GitHub was given. Only the path is
        # compared here: behind a trusted reverse proxy the scheme/host in
        # request.base_url may legitimately differ (ProxyFix handles the rest).
        if urllib.parse.urlparse(redirect_uri).path != request.path:
            flash('Invalid redirect URI.', 'error')
            return redirect(url_for('login'))

        try:
            access_token = exchange_code(
                code, GITHUB_CLIENT_ID, GITHUB_CLIENT_SECRET, redirect_uri)
            profile = fetch_profile(access_token)
        except (GitHubOAuthError, OSError, ValueError):
            logger.warning('GitHub OAuth exchange failed', exc_info=True)
            flash('Could not sign in with GitHub. Please try again.', 'error')
            return redirect(url_for('login'))

        gh_login = profile['login']
        gh_id = profile['id']
        gh_avatar = profile['avatar_url']
        gh_name = profile['name']
        email = profile['email']
        if not email or not validate_email(email):
            email = f"gh{gh_id}+{gh_login}@users.noreply.github.invalid".lower()
        if not validate_email(email):
            email = f"gh{gh_id}@users.noreply.github.invalid"

        # Find or create local user
        user = User.query.filter(db.func.lower(User.github_username) == gh_login.lower(), User.is_deleted == False).first()
        if user:
            if gh_avatar:
                user.avatar = gh_avatar[:500]
            user.github_username = gh_login[:39]
            db.session.commit()
        else:
            # ensure unique email
            if User.query.filter_by(email=email).first():
                email = f"gh{gh_id}.{secrets.token_hex(4)}@users.noreply.github.invalid"
            # ensure unique username
            base = gh_login[:32] if validate_username(gh_login) else f"gh_{gh_id}"
            if not validate_username(base):
                base = f"gh_{gh_id}"
            candidate = base[:32]
            n = 1
            while User.query.filter_by(username=candidate).first():
                suffix = str(n)
                candidate = (base[:32 - len(suffix)] + suffix)
                n += 1
            user = User(username=candidate, email=email, role='default')
            user.set_password(secrets.token_urlsafe(32))
            user.github_username = gh_login[:39]
            if gh_avatar:
                user.avatar = gh_avatar[:500]
            if hasattr(user, 'bio') and gh_name and not getattr(user, 'bio', None):
                pass  # keep bio empty; name shown via username/github
            user.verified = ('noreply.github.invalid' not in email)
            db.session.add(user)
            try:
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                # race/unique conflict fallback: try to find by email
                user = User.query.filter_by(email=email).first()
                if not user:
                    flash('Could not create account from GitHub.', 'error')
                    return redirect(url_for('login'))

        if user.is_blocked or user.is_deleted:
            flash('Invalid username or password', 'error')
            return redirect(url_for('login'))

        next_page = (_safe_internal_path(session.pop('oauth_github_next', ''))
                     or _safe_internal_path(request.args.get('next', '')) or '')
        regenerate_session()
        login_user(user, remember=True)
        audit_logger.info('Login via GitHub OAuth OK', extra={'username': user.username, 'github': gh_login, 'ip': get_real_ip()})
        return redirect(next_page or (url_for('ideas_feed') if not FEATURES.get('posts', False) else url_for('feed')))

    @app.route('/register', methods=['GET', 'POST'])
    @limiter.limit("10 per minute")
    @csrf_required
    def register():
        if current_user.is_authenticated:
            return redirect(url_for('feed'))
        if request.method == 'POST':
            if request.form.get('accept_rules') not in ('on', '1', 'true', 'yes'):
                flash('Нужно подтвердить согласие с правилами и политикой конфиденциальности / You must accept the rules and privacy policy.', 'error')
                return redirect(url_for('register'))
            username = request.form.get('username', '').strip()
            email = request.form.get('email', '').strip().lower()
            password = request.form.get('password', '')
            if not username or not email or not password:
                flash('All fields are required', 'error')
                return redirect(url_for('register'))
            if not validate_username(username):
                flash('Username must be 3-32 characters: letters, digits, _ and -', 'error')
                return redirect(url_for('register'))
            if not validate_email(email):
                flash('Invalid email address', 'error')
                return redirect(url_for('register'))
            valid_pw, pw_msg = validate_password(password)
            if not valid_pw:
                flash(pw_msg, 'error')
                return redirect(url_for('register'))
            if User.query.filter_by(username=username).first():
                flash('Registration failed, please try again.', 'error')
                return redirect(url_for('register'))
            if User.query.filter_by(email=email).first():
                flash('Registration failed, please try again.', 'error')
                return redirect(url_for('register'))
            user = User(username=username, email=email,
                        password_hash=generate_password_hash(password, method='pbkdf2:sha256', salt_length=16),
                        avatar=f"https://ui-avatars.com/api/?background=random&name={username}",
                        role='default')
            db.session.add(user)
            db.session.commit()
            audit_logger.info('New registration', extra={'username': username, 'ip': get_real_ip()})
            # Email confirmation is mandatory: send a code before first login.
            session['email_2fa_user_id'] = user.id
            session['email_2fa_sent_at'] = time.time()
            if not _generate_and_send_email_code(user):
                session.pop('email_2fa_user_id', None)
                flash('Account created, but we could not send the confirmation email. Try logging in later.', 'warning')
                return redirect(url_for('login'))
            flash('Almost done! We sent a confirmation code to your email.', 'info')
            return redirect(url_for('email_code_verify'))
        return render_template('register.html')

    @app.route('/login', methods=['GET', 'POST'])
    @limiter.limit("10 per minute")
    @csrf_required
    def login():
        if current_user.is_authenticated:
            return redirect(url_for('feed'))
        if request.method == 'POST':
            username = request.form.get('username', '').strip()
            password = request.form.get('password', '')
            real_ip = get_real_ip()

            # Brute-force gate: only this IP's attempts for THIS account are locked.
            resp = _lockout_gate(_lockout_key(real_ip, username))
            if resp:
                return resp

            user = User.query.filter_by(username=username, is_deleted=False).first()
            if user and user.is_blocked:
                audit_logger.info('Login attempt on blocked account', extra={'username': username, 'ip': real_ip})
                flash('Invalid username or password', 'error')
                return redirect(url_for('login'))

            if user and check_password_hash(user.password_hash, password):
                audit_logger.info('Login password OK', extra={'username': username, 'ip': real_ip})
                regenerate_session()
                # Mandatory email 2FA for everyone: send a one-time code.
                session['email_2fa_user_id'] = user.id
                session['email_2fa_sent_at'] = time.time()
                if not _generate_and_send_email_code(user):
                    session.pop('email_2fa_user_id', None)
                    flash('Could not send the code email. Try again later.', 'error')
                    return redirect(url_for('login'))
                if not user.verified:
                    flash('We sent a confirmation code to your email to verify your account.', 'info')
                return redirect(url_for('email_code_verify'))
            else:
                audit_logger.info('Login failed', extra={'username': username, 'ip': real_ip})
                lock_key = _lockout_key(real_ip, username)
                if redis_available:
                    try:
                        failed = redis_client.incr(f"failed_attempts:{lock_key}")
                        redis_client.expire(f"failed_attempts:{lock_key}", LOCKOUT_WINDOW_SECONDS)
                        if int(failed) >= LOCKOUT_MAX_ATTEMPTS:
                            audit_logger.warning('Brute-force threshold reached', extra={'key': lock_key, 'attempts': failed})
                    except Exception:
                        logger.warning('Failed to track failed attempts for key %s', lock_key)
                else:
                    failed = _memory_failed_attempts_incr(lock_key)
                    if failed >= LOCKOUT_MAX_ATTEMPTS:
                        audit_logger.warning('Brute-force threshold reached (memory)', extra={'key': lock_key, 'attempts': failed})
                flash('Invalid username or password', 'error')
        return render_template('login.html')

    @app.route('/logout', methods=['POST'])
    @login_required
    @csrf_required
    def logout():
        logout_user()
        return redirect(url_for('index'))

