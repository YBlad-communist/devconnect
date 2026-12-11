"""Channels: creation, posts, membership, roles, invites and moderation.

register(app) attaches them to the Flask app: same rules, same endpoint
names (url_for unchanged), no Blueprint prefix.
"""

import secrets

from datetime import datetime, timedelta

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
from sqlalchemy.orm import joinedload

from backend.app.module import (
    Channel,
    ChannelInvite,
    ChannelPost,
    ChannelPostComment,
    ChannelPostLike,
    Notification,
    User,
    channel_members,
    safe_save_file,
    sanitize_html,
)
from database import db

from backend.app.main import (_check_channel_access, csrf_required, limiter)

def register(app):

    # ============================================================
    # CHANNELS
    # ============================================================

    @app.route('/channels')
    @login_required
    def channels_list():
        page = request.args.get('page', 1, int)
        per_page = 20
        q_param = request.args.get('q', '').strip()
        type_filter = request.args.get('type', 'all')
        query = Channel.query
        if q_param:
            search_param = f'%{q_param}%'
            query = query.filter(
                (Channel.title.ilike(search_param)) |
                (Channel.description.ilike(search_param)) |
                (Channel.name.ilike(search_param))
            )
        if type_filter == 'public':
            query = query.filter_by(type='public')
        elif type_filter == 'private':
            query = query.filter_by(type='private')
        channels = query.order_by(Channel.created_at.desc()).paginate(page=page, per_page=per_page, error_out=False)
        my_channels = current_user.owned_channels.all() if current_user.is_authenticated else []
        return render_template('channels.html', channels=channels, my_channels=my_channels,
                               query=q_param, type_filter=type_filter)

    @app.route('/channel/create', methods=['GET', 'POST'])
    @login_required
    @limiter.limit("10 per hour")
    @csrf_required
    def channel_create():
        if request.method == 'POST':
            name = request.form.get('name', '').strip().lower()
            title = request.form.get('title', '').strip()
            description = request.form.get('description', '').strip()
            channel_type = 'public'
            if not name or not title:
                flash('Name and handle are required', 'error')
                return render_template('channel_create.html')
            if not name.replace('_', '').replace('-', '').isalnum():
                flash('Handle can only contain letters, digits, _ and -', 'error')
                return render_template('channel_create.html')
            if len(name) > 50:
                flash('Handle is too long', 'error')
                return render_template('channel_create.html')
            if Channel.query.filter_by(name=name).first():
                flash('Handle is already taken', 'error')
                return render_template('channel_create.html')
            channel = Channel(
                name=name, title=sanitize_html(title),
                description=sanitize_html(description), type=channel_type,
                owner_id=current_user.id
            )
            db.session.add(channel)
            db.session.flush()
            db.session.execute(channel_members.insert().values(
                channel_id=channel.id, user_id=current_user.id,
                role='admin', status='active', joined_at=datetime.utcnow()
            ))
            db.session.commit()
            flash('Channel created!', 'success')
            return redirect(url_for('channel_page', channel_name=name))
        return render_template('channel_create.html')

    @app.route('/channel/<channel_name>')
    @login_required
    def channel_page(channel_name):
        channel = Channel.query.filter_by(name=channel_name).first_or_404()
        if channel.type == 'private':
            membership = channel.get_membership(current_user)
            if not membership or membership.status != 'active':
                if not channel.is_admin(current_user):
                    flash('This is a private channel', 'error')
                    return redirect(url_for('channels_list'))
        page = request.args.get('page', 1, int)
        per_page = 20
        posts = channel.posts.options(joinedload(ChannelPost.author)).order_by(ChannelPost.created_at.desc()).paginate(page=page, per_page=per_page, error_out=False)
        membership = channel.get_membership(current_user)
        is_member = membership and membership.status == 'active'
        is_admin = membership and membership.role == 'admin'
        is_mod = membership and membership.role in ('admin', 'moderator')
        pending_requests = []
        if is_admin and channel.type == 'private':
            pending_requests = db.session.query(
                channel_members.c.user_id, channel_members.c.joined_at
            ).filter_by(channel_id=channel.id, status='pending').all()
        liked_post_ids = set()
        if is_member:
            likes = ChannelPostLike.query.filter(
                ChannelPostLike.post_id.in_([p.id for p in posts.items]),
                ChannelPostLike.user_id == current_user.id
            ).all()
            liked_post_ids = {l.post_id for l in likes}
        return render_template('channel_page.html', channel=channel, posts=posts,
                               membership=membership, is_member=is_member,
                               is_admin=is_admin, is_mod=is_mod,
                               can_post=channel.can_post(current_user),
                               pending_requests=pending_requests,
                               liked_post_ids=liked_post_ids)

    @app.route('/channel/<channel_name>/join', methods=['POST'])
    @login_required
    @limiter.limit("20 per hour")
    @csrf_required
    def channel_join(channel_name):
        channel = Channel.query.filter_by(name=channel_name).first_or_404()
        existing = channel.get_membership(current_user)
        if existing and existing.status == 'active':
            flash('You are already a member', 'info')
            return redirect(url_for('channel_page', channel_name=channel_name))
        if existing and existing.status == 'pending':
            flash('Request already submitted', 'info')
            return redirect(url_for('channel_page', channel_name=channel_name))
        if channel.type == 'public':
            db.session.execute(channel_members.insert().values(
                channel_id=channel.id, user_id=current_user.id,
                role='member', status='active', joined_at=datetime.utcnow()
            ))
            db.session.commit()
            flash('You joined the channel!', 'success')
        else:
            db.session.execute(channel_members.insert().values(
                channel_id=channel.id, user_id=current_user.id,
                role='member', status='pending', joined_at=datetime.utcnow()
            ))
            db.session.commit()
            flash('Join request sent', 'success')
        return redirect(url_for('channel_page', channel_name=channel_name))

    @app.route('/channel/<channel_name>/leave', methods=['POST'])
    @login_required
    @csrf_required
    def channel_leave(channel_name):
        channel = Channel.query.filter_by(name=channel_name).first_or_404()
        membership = channel.get_membership(current_user)
        if not membership:
            return redirect(url_for('channel_page', channel_name=channel_name))
        db.session.execute(channel_members.delete().where(
            channel_members.c.channel_id == channel.id,
            channel_members.c.user_id == current_user.id
        ))
        db.session.commit()
        flash('You left the channel', 'success')
        return redirect(url_for('channels_list'))

    @app.route('/channel/<channel_name>/post', methods=['POST'])
    @login_required
    @limiter.limit("30 per hour")
    @csrf_required
    def channel_post_create(channel_name):
        channel = Channel.query.filter_by(name=channel_name).first_or_404()
        if not channel.can_post(current_user):
            flash('Only members can post', 'error')
            return redirect(url_for('channel_page', channel_name=channel_name))
        content = request.form.get('content', '').strip()
        if not content:
            flash('Post cannot be empty', 'error')
            return redirect(url_for('channel_page', channel_name=channel_name))
        if len(content) > 10000:
            flash('Post is too long', 'error')
            return redirect(url_for('channel_page', channel_name=channel_name))
        media_url = media_type = media_name = media_size = None
        if 'media' in request.files:
            media_url, media_type, media_name, media_size = safe_save_file(request.files['media'], 'ch_post')
        post = ChannelPost(
            channel_id=channel.id, author_id=current_user.id,
            content=sanitize_html(content), media_url=media_url, media_type=media_type,
            media_name=media_name, media_size=media_size
        )
        db.session.add(post)
        db.session.commit()
        flash('Post published!', 'success')
        return redirect(url_for('channel_page', channel_name=channel_name))

    @app.route('/channel/<channel_name>/post/<int:post_id>/like', methods=['POST'])
    @login_required
    @limiter.limit("60 per hour")
    @csrf_required
    def channel_post_like(channel_name, post_id):
        post = db.session.get(ChannelPost, post_id)
        if not post:
            return jsonify({'error': 'Not found'}), 404
        channel = Channel.query.filter_by(name=channel_name).first()
        if not channel or post.channel_id != channel.id:
            return jsonify({'error': 'Not found'}), 404
        if not _check_channel_access(channel):
            return jsonify({'error': 'Not found'}), 404
        existing = ChannelPostLike.query.filter_by(post_id=post_id, user_id=current_user.id).first()
        if existing:
            db.session.delete(existing)
            liked = False
        else:
            db.session.add(ChannelPostLike(post_id=post_id, user_id=current_user.id))
            liked = True
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
            return jsonify({'error': 'Server error'}), 500
        return jsonify({'liked': liked, 'count': post.likes_count})

    @app.route('/channel/<channel_name>/post/<int:post_id>/comment', methods=['POST'])
    @login_required
    @limiter.limit("60 per hour")
    @csrf_required
    def channel_post_comment(channel_name, post_id):
        post = db.session.get(ChannelPost, post_id)
        if not post:
            return jsonify({'error': 'Not found'}), 404
        channel = Channel.query.filter_by(name=channel_name).first()
        if not channel or post.channel_id != channel.id:
            return jsonify({'error': 'Not found'}), 404
        if not _check_channel_access(channel):
            return jsonify({'error': 'Not found'}), 404
        content = request.form.get('content', '').strip()
        if not content or len(content) > 5000:
            return jsonify({'error': 'Invalid content'}), 400
        comment = ChannelPostComment(post_id=post_id, user_id=current_user.id, content=sanitize_html(content))
        db.session.add(comment)
        post.comments_count += 1
        if post.author_id != current_user.id:
            notif = Notification(user_id=post.author_id, type='comment',
                                 content=f"{current_user.username} commented on a post in {channel.title}",
                                 link=f"/channel/{channel_name}#post-{post_id}")
            db.session.add(notif)
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
            return jsonify({'error': 'Server error'}), 500
        return jsonify({
            'success': True,
            'comment': {
                'id': comment.id, 'content': sanitize_html(content),
                'username': current_user.username, 'avatar': current_user.avatar,
                'created_at': comment.created_at.strftime('%Y-%m-%d %H:%M')
            }
        })

    @app.route('/channel/<channel_name>/post/<int:post_id>/delete', methods=['POST'])
    @login_required
    @csrf_required
    def channel_post_delete(channel_name, post_id):
        post = db.session.get(ChannelPost, post_id)
        if not post:
            abort(404)
        channel = Channel.query.filter_by(name=channel_name).first_or_404()
        if post.channel_id != channel.id:
            abort(404)
        if not _check_channel_access(channel):
            return jsonify({'error': 'No permission'}), 403
        if post.author_id != current_user.id and not channel.is_admin(current_user) and not current_user.is_moderator():
            return jsonify({'error': 'No permission'}), 403
        db.session.delete(post)
        db.session.commit()
        flash('Post deleted', 'success')
        return redirect(url_for('channel_page', channel_name=channel_name))

    @app.route('/channel/<channel_name>/edit', methods=['GET', 'POST'])
    @login_required
    @csrf_required
    def channel_edit(channel_name):
        channel = Channel.query.filter_by(name=channel_name).first_or_404()
        if not channel.is_admin(current_user):
            abort(403)
        if request.method == 'POST':
            title = request.form.get('title', '').strip()
            description = request.form.get('description', '').strip()
            channel.title = sanitize_html(title)
            channel.description = sanitize_html(description)
            channel.type = 'public'
            perm = request.form.get('post_permission', 'admins')
            channel.post_permission = perm if perm in ('admins', 'members') else 'admins'
            if 'avatar' in request.files:
                url, _, _, _ = safe_save_file(request.files['avatar'], f"ch_av_{channel.id}")
                if url:
                    channel.avatar_url = url
            if 'cover' in request.files:
                url, _, _, _ = safe_save_file(request.files['cover'], f"ch_cv_{channel.id}")
                if url:
                    channel.cover_url = url
            db.session.commit()
            flash('Channel updated', 'success')
            return redirect(url_for('channel_page', channel_name=channel_name))
        return render_template('channel_edit.html', channel=channel)

    @app.route('/channel/<channel_name>/delete', methods=['POST'])
    @login_required
    @csrf_required
    def channel_delete(channel_name):
        channel = Channel.query.filter_by(name=channel_name).first_or_404()
        if not channel.is_admin(current_user):
            abort(403)
        ChannelPostLike.query.filter(
            ChannelPostLike.post_id.in_(
                db.session.query(ChannelPost.id).filter_by(channel_id=channel.id)
            )
        ).delete(synchronize_session=False)
        ChannelPostComment.query.filter(
            ChannelPostComment.post_id.in_(
                db.session.query(ChannelPost.id).filter_by(channel_id=channel.id)
            )
        ).delete(synchronize_session=False)
        ChannelPost.query.filter_by(channel_id=channel.id).delete(synchronize_session=False)
        db.session.execute(channel_members.delete().where(channel_members.c.channel_id == channel.id))
        ChannelInvite.query.filter_by(channel_id=channel.id).delete(synchronize_session=False)
        db.session.delete(channel)
        db.session.commit()
        flash('Channel deleted', 'success')
        return redirect(url_for('channels_list'))

    @app.route('/channel/<channel_name>/members')
    @login_required
    def channel_members_page(channel_name):
        channel = Channel.query.filter_by(name=channel_name).first_or_404()
        if not channel.has_member(current_user):
            abort(403)
        is_admin = channel.is_admin(current_user)
        members = db.session.query(
            channel_members.c.user_id, channel_members.c.role,
            channel_members.c.status, channel_members.c.joined_at
        ).filter_by(channel_id=channel.id).all()
        member_users = []
        for m in members:
            user = db.session.get(User, m.user_id)
            if user and not user.is_deleted:
                member_users.append({
                    'user': user, 'role': m.role,
                    'status': m.status, 'joined_at': m.joined_at
                })
        return render_template('channel_members.html', channel=channel,
                               member_users=member_users, is_admin=is_admin)

    @app.route('/channel/<channel_name>/member/<int:user_id>/role', methods=['POST'])
    @login_required
    @csrf_required
    def channel_change_role(channel_name, user_id):
        channel = Channel.query.filter_by(name=channel_name).first_or_404()
        if not channel.is_admin(current_user):
            abort(403)
        target = db.session.get(User, user_id)
        if not target:
            abort(404)
        new_role = request.form.get('role', 'member')
        if new_role not in ('admin', 'moderator', 'member'):
            new_role = 'member'
        db.session.execute(channel_members.update().where(
            channel_members.c.channel_id == channel.id,
            channel_members.c.user_id == user_id
        ).values(role=new_role))
        db.session.commit()
        flash(f'Role for {target.username} changed to {new_role}', 'success')
        return redirect(url_for('channel_members_page', channel_name=channel_name))

    @app.route('/channel/<channel_name>/member/<int:user_id>/ban', methods=['POST'])
    @login_required
    @csrf_required
    def channel_ban_member(channel_name, user_id):
        channel = Channel.query.filter_by(name=channel_name).first_or_404()
        if not channel.is_admin(current_user):
            abort(403)
        db.session.execute(channel_members.update().where(
            channel_members.c.channel_id == channel.id,
            channel_members.c.user_id == user_id
        ).values(status='banned'))
        db.session.commit()
        flash('User banned from channel', 'success')
        return redirect(url_for('channel_members_page', channel_name=channel_name))

    @app.route('/channel/<channel_name>/member/<int:user_id>/remove', methods=['POST'])
    @login_required
    @csrf_required
    def channel_remove_member(channel_name, user_id):
        channel = Channel.query.filter_by(name=channel_name).first_or_404()
        if not channel.is_moderator(current_user):
            abort(403)
        db.session.execute(channel_members.delete().where(
            channel_members.c.channel_id == channel.id,
            channel_members.c.user_id == user_id
        ))
        db.session.commit()
        flash('User removed from channel', 'success')
        return redirect(url_for('channel_members_page', channel_name=channel_name))

    @app.route('/channel/<channel_name>/requests/<int:user_id>/approve', methods=['POST'])
    @login_required
    @csrf_required
    def channel_approve_request(channel_name, user_id):
        channel = Channel.query.filter_by(name=channel_name).first_or_404()
        if not channel.is_admin(current_user):
            abort(403)
        db.session.execute(channel_members.update().where(
            channel_members.c.channel_id == channel.id,
            channel_members.c.user_id == user_id,
            channel_members.c.status == 'pending'
        ).values(status='active'))
        db.session.commit()
        flash('Request approved', 'success')
        return redirect(url_for('channel_page', channel_name=channel_name))

    @app.route('/channel/<channel_name>/requests/<int:user_id>/reject', methods=['POST'])
    @login_required
    @csrf_required
    def channel_reject_request(channel_name, user_id):
        channel = Channel.query.filter_by(name=channel_name).first_or_404()
        if not channel.is_admin(current_user):
            abort(403)
        db.session.execute(channel_members.delete().where(
            channel_members.c.channel_id == channel.id,
            channel_members.c.user_id == user_id,
            channel_members.c.status == 'pending'
        ))
        db.session.commit()
        flash('Request rejected', 'success')
        return redirect(url_for('channel_page', channel_name=channel_name))

    @app.route('/channel/<channel_name>/invite/create', methods=['POST'])
    @login_required
    @limiter.limit("20 per hour")
    @csrf_required
    def channel_create_invite(channel_name):
        channel = Channel.query.filter_by(name=channel_name).first_or_404()
        if not channel.is_moderator(current_user):
            abort(403)
        token = secrets.token_urlsafe(32)
        expires_hours = request.form.get('expires_hours', 72, type=int)
        if expires_hours < 1:
            expires_hours = 1
        expires_at = datetime.utcnow() + timedelta(hours=min(expires_hours, 720))
        invite = ChannelInvite(
            channel_id=channel.id, inviter_id=current_user.id,
            token=token, expires_at=expires_at
        )
        db.session.add(invite)
        db.session.commit()
        invite_url = url_for('channel_accept_invite', token=token, _external=True)
        flash(f'Invite link created: {invite_url}', 'success')
        return redirect(url_for('channel_page', channel_name=channel_name))

    @app.route('/channel/invite/<token>')
    @login_required
    def channel_accept_invite(token):
        invite = ChannelInvite.query.filter_by(token=token).first_or_404()
        if invite.used_at:
            flash('Invite already used', 'error')
            return redirect(url_for('channels_list'))
        if invite.expires_at and invite.expires_at < datetime.utcnow():
            flash('Invite expired', 'error')
            return redirect(url_for('channels_list'))
        channel = db.session.get(Channel, invite.channel_id)
        if not channel:
            abort(404)
        existing = channel.get_membership(current_user)
        if existing and existing.status == 'active':
            flash('You are already a member', 'info')
            return redirect(url_for('channel_page', channel_name=channel.name))
        if existing:
            db.session.execute(channel_members.update().where(
                channel_members.c.channel_id == channel.id,
                channel_members.c.user_id == current_user.id
            ).values(status='active'))
        else:
            db.session.execute(channel_members.insert().values(
                channel_id=channel.id, user_id=current_user.id,
                role='member', status='active', joined_at=datetime.utcnow()
            ))
        invite.used_at = datetime.utcnow()
        db.session.commit()
        flash(f'You joined "{channel.title}"!', 'success')
        return redirect(url_for('channel_page', channel_name=channel.name))

