"""Admin panel and news: moderation, bans, roles, news feed.

register(app) attaches them to the Flask app: same rules, same endpoint
names (url_for unchanged), no Blueprint prefix.
"""

from flask import (
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user, login_required

from backend.app.module import (
    Channel,
    ChannelInvite,
    ChannelPost,
    ChannelPostComment,
    ChannelPostLike,
    Comment,
    Follow,
    Idea,
    Like,
    Message,
    NewsEvent,
    Notification,
    Post,
    Report,
    User,
    Warning,
    channel_members,
    sanitize_html,
)
from database import db

from backend.app.main import (
    FEATURES,
    _mod_required,
    csrf_required,
    feature_required,
)

def register(app):

    # ============================================================
    # News / platform events (FEATURE_NEWS)
    # ============================================================
    @app.route('/news')
    @feature_required('news')
    @login_required
    def news_feed():
        event_type = (request.args.get('type') or '').strip()
        q = NewsEvent.query
        if event_type:
            q = q.filter_by(event_type=event_type)
        events = q.order_by(NewsEvent.created_at.desc()).limit(50).all()
        types = [
            ('project_created', 'Новый проект'),
            ('user_joined_project', 'Присоединился'),
            ('team_assembled', 'Команда собрана'),
            ('site_update', 'Обновление сайта'),
        ]
        return render_template('news.html', events=events, current_type=event_type, types=types)

    @app.route('/admin/news/create', methods=['POST'])
    @login_required
    @csrf_required
    def admin_news_create():
        _mod_required()
        if not FEATURES.get('news', True):
            abort(404)
        title = (request.form.get('title') or '').strip()
        body = (request.form.get('body') or '').strip()
        if not title:
            flash('Title is required', 'error')
            return redirect(url_for('admin_dashboard'))
        ev = NewsEvent(
            event_type='site_update',
            title=sanitize_html(title)[:200],
            body=sanitize_html(body)[:4000] if body else None,
            link=None,
            idea_id=None,
            actor_id=current_user.id,
        )
        db.session.add(ev)
        db.session.commit()
        flash('News event published', 'success')
        return redirect(url_for('admin_dashboard'))

    @app.route('/admin')
    @login_required
    def admin_dashboard():
        _mod_required()
        q = request.args.get('q', '').strip()
        tab = request.args.get('tab', 'all').strip()
        if tab not in ('all', 'banned', 'deleted'):
            tab = 'all'
        query = User.query
        if tab == 'banned':
            query = query.filter_by(is_blocked=True)
        elif tab == 'deleted':
            query = query.filter_by(is_deleted=True)
        if q:
            like = f"%{q}%"
            query = query.filter(db.or_(User.username.ilike(like), User.email.ilike(like)))
        users = query.order_by(User.created_at.desc()).limit(200).all()
        total_users = User.query.count()
        total_posts = Post.query.count()
        total_channels = Channel.query.count()
        total_messages = Message.query.count()
        total_banned = User.query.filter_by(is_blocked=True).count()
        total_deleted = User.query.filter_by(is_deleted=True).count()
        return render_template('admin.html', users=users, q=q, tab=tab,
                               total_users=total_users, total_posts=total_posts,
                               total_channels=total_channels, total_messages=total_messages,
                               total_banned=total_banned, total_deleted=total_deleted)

    @app.route('/admin/user/<int:user_id>/ban', methods=['POST'])
    @login_required
    @csrf_required
    def admin_ban_user(user_id):
        _mod_required()
        user = db.session.get(User, user_id)
        if not user:
            return jsonify({'error': 'User not found'}), 404
        if user.id == current_user.id:
            return jsonify({'error': 'Cannot ban yourself'}), 400
        if user.is_superadmin() and not current_user.is_superadmin():
            return jsonify({'error': 'Cannot ban an admin'}), 403
        user.is_blocked = True
        user.session_version += 1
        db.session.commit()
        return jsonify({'success': True})

    @app.route('/admin/user/<int:user_id>/unban', methods=['POST'])
    @login_required
    @csrf_required
    def admin_unban_user(user_id):
        _mod_required()
        user = db.session.get(User, user_id)
        if not user:
            return jsonify({'error': 'User not found'}), 404
        user.is_blocked = False
        db.session.commit()
        return jsonify({'success': True})

    @app.route('/admin/user/<int:user_id>/warn', methods=['POST'])
    @login_required
    @csrf_required
    def admin_warn_user(user_id):
        _mod_required()
        user = db.session.get(User, user_id)
        if not user:
            return jsonify({'error': 'User not found'}), 404
        if user.id == current_user.id:
            return jsonify({'error': 'Cannot warn yourself'}), 400
        data = request.get_json(silent=True) or {}
        reason = (data.get('reason') or '').strip()
        if not reason:
            return jsonify({'error': 'Reason is required'}), 400
        w = Warning(user_id=user.id, actor_id=current_user.id, reason=sanitize_html(reason)[:2000])
        db.session.add(w)
        db.session.commit()
        return jsonify({'success': True, 'warning_count': user.warning_count()})

    @app.route('/admin/user/<int:user_id>/delete', methods=['POST'])
    @login_required
    @csrf_required
    def admin_delete_user(user_id):
        _mod_required()
        user = db.session.get(User, user_id)
        if not user:
            return jsonify({'error': 'User not found'}), 404
        if user.id == current_user.id:
            return jsonify({'error': 'Cannot delete yourself'}), 400
        if user.is_superadmin() and not current_user.is_superadmin():
            return jsonify({'error': 'Cannot delete an admin'}), 403
        Post.query.filter_by(user_id=user.id).delete(synchronize_session=False)
        Comment.query.filter_by(user_id=user.id).delete(synchronize_session=False)
        Like.query.filter_by(user_id=user.id).delete(synchronize_session=False)
        Message.query.filter_by(sender_id=user.id).delete(synchronize_session=False)
        Notification.query.filter_by(user_id=user.id).delete(synchronize_session=False)
        Follow.query.filter(db.or_(Follow.follower_id == user.id, Follow.followed_id == user.id)).delete(synchronize_session=False)
        db.session.execute(channel_members.delete().where(channel_members.c.user_id == user.id))
        Warning.query.filter_by(user_id=user.id).delete(synchronize_session=False)
        user.anonymize()
        user.is_deleted = True
        user.is_active = False
        user.is_blocked = True
        user.session_version += 1
        db.session.commit()
        return jsonify({'success': True})

    @app.route('/admin/delete/post/<int:post_id>', methods=['POST'])
    @login_required
    @csrf_required
    def admin_delete_post(post_id):
        _mod_required()
        post = db.session.get(Post, post_id)
        if not post:
            return jsonify({'error': 'Post not found'}), 404
        Like.query.filter_by(post_id=post.id).delete(synchronize_session=False)
        Comment.query.filter_by(post_id=post.id).delete(synchronize_session=False)
        db.session.delete(post)
        db.session.commit()
        return jsonify({'success': True})

    @app.route('/admin/delete/comment/<int:comment_id>', methods=['POST'])
    @login_required
    @csrf_required
    def admin_delete_comment(comment_id):
        _mod_required()
        comment = db.session.get(Comment, comment_id)
        if not comment:
            return jsonify({'error': 'Comment not found'}), 404
        db.session.delete(comment)
        db.session.commit()
        return jsonify({'success': True})

    @app.route('/admin/delete/message/<int:message_id>', methods=['POST'])
    @login_required
    @csrf_required
    def admin_delete_message(message_id):
        _mod_required()
        msg = db.session.get(Message, message_id)
        if not msg:
            return jsonify({'error': 'Message not found'}), 404
        db.session.delete(msg)
        db.session.commit()
        return jsonify({'success': True})

    @app.route('/admin/delete/channel/<int:channel_id>', methods=['POST'])
    @login_required
    @csrf_required
    def admin_delete_channel(channel_id):
        _mod_required()
        channel = db.session.get(Channel, channel_id)
        if not channel:
            return jsonify({'error': 'Channel not found'}), 404
        ChannelPostLike.query.filter(
            ChannelPostLike.post_id.in_(db.session.query(ChannelPost.id).filter_by(channel_id=channel.id))
        ).delete(synchronize_session=False)
        ChannelPostComment.query.filter(
            ChannelPostComment.post_id.in_(db.session.query(ChannelPost.id).filter_by(channel_id=channel.id))
        ).delete(synchronize_session=False)
        ChannelPost.query.filter_by(channel_id=channel.id).delete(synchronize_session=False)
        db.session.execute(channel_members.delete().where(channel_members.c.channel_id == channel.id))
        ChannelInvite.query.filter_by(channel_id=channel.id).delete(synchronize_session=False)
        db.session.delete(channel)
        db.session.commit()
        return jsonify({'success': True})

    @app.route('/admin/delete/channel_post/<int:post_id>', methods=['POST'])
    @login_required
    @csrf_required
    def admin_delete_channel_post(post_id):
        _mod_required()
        post = db.session.get(ChannelPost, post_id)
        if not post:
            return jsonify({'error': 'Channel post not found'}), 404
        ChannelPostLike.query.filter_by(post_id=post.id).delete(synchronize_session=False)
        ChannelPostComment.query.filter_by(post_id=post.id).delete(synchronize_session=False)
        db.session.delete(post)
        db.session.commit()
        return jsonify({'success': True})

    @app.route('/admin/block_user/<int:user_id>', methods=['POST'])
    @login_required
    @csrf_required
    def block_user(user_id):
        if current_user.role not in ('admin', 'moderator'):
            return jsonify({'error': 'No permission'}), 403
        user = db.session.get(User, user_id)
        if not user:
            return jsonify({'error': 'User not found'}), 404
        if user.id == current_user.id:
            return jsonify({'error': 'Cannot block yourself'}), 400
        user.is_blocked = True
        db.session.commit()
        return jsonify({'success': True})

    @app.route('/admin/set_role/<int:user_id>', methods=['POST'])
    @login_required
    @csrf_required
    def set_user_role(user_id):
        if not current_user.is_superadmin():
            return jsonify({'error': 'No permission'}), 403
        data = request.get_json(silent=True)
        if not data:
            return jsonify({'error': 'Invalid data format'}), 400
        new_role = data.get('role')
        if new_role not in ['admin', 'moderator', 'betatester', 'default']:
            return jsonify({'error': 'Invalid role'}), 400
        target_user = db.session.get(User, user_id)
        if not target_user:
            return jsonify({'error': 'User not found'}), 404
        if target_user.id == current_user.id:
            return jsonify({'error': 'Cannot change your own role'}), 400
        target_user.role = new_role
        db.session.commit()
        return jsonify({'success': True, 'new_role': new_role})

    @app.route('/admin/reports')
    @login_required
    def admin_reports():
        _mod_required()
        reports = Report.query.order_by(Report.created_at.desc()).all()
        return render_template('admin_reports.html', reports=reports)

    def _load_report(report_id):
        return db.session.get(Report, report_id) or abort(404)

    def _reported_user(report):
        if report.target_type == 'profile':
            return db.session.get(User, report.target_id)
        if report.target_type == 'chat_message':
            msg = db.session.get(Message, report.target_id)
            return db.session.get(User, msg.sender_id) if msg else None
        if report.target_type == 'idea':
            idea = db.session.get(Idea, report.target_id)
            return db.session.get(User, idea.author_id) if idea else None
        return None

    @app.route('/admin/reports/<int:report_id>/close', methods=['POST'])
    @login_required
    @csrf_required
    def admin_report_close(report_id):
        _mod_required()
        report = _load_report(report_id)
        report.status = 'closed'
        db.session.commit()
        return redirect(url_for('admin_reports'))

    @app.route('/admin/reports/<int:report_id>/hide', methods=['POST'])
    @login_required
    @csrf_required
    def admin_report_hide(report_id):
        _mod_required()
        report = _load_report(report_id)
        if report.target_type == 'idea':
            idea = db.session.get(Idea, report.target_id)
            if idea:
                idea.is_active = False
        elif report.target_type == 'chat_message':
            msg = db.session.get(Message, report.target_id)
            if msg:
                msg.content = '[скрыто модератором]'
                msg.media_url = None
        elif report.target_type == 'profile':
            user = db.session.get(User, report.target_id)
            if user:
                user.is_blocked = True
        report.status = 'hidden'
        db.session.commit()
        return redirect(url_for('admin_reports'))

    @app.route('/admin/reports/<int:report_id>/ban', methods=['POST'])
    @login_required
    @csrf_required
    def admin_report_ban(report_id):
        _mod_required()
        report = _load_report(report_id)
        user = _reported_user(report)
        if user:
            user.is_blocked = True
        report.status = 'banned'
        db.session.commit()
        return redirect(url_for('admin_reports'))
