"""Feed, posts, comments, profile, follows, notifications, search and hashtags.

register(app) attaches them to the Flask app: same rules, same endpoint
names (url_for unchanged), no Blueprint prefix.
"""

from datetime import datetime

from flask import (
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user, login_required, logout_user
from sqlalchemy.orm import joinedload

from backend.app.module import (
    Channel,
    Chat,
    Comment,
    DEVELOPER_ROLES,
    Follow,
    Hashtag,
    IDEA_STATUS_LABELS,
    Idea,
    Like,
    Message,
    Notification,
    Post,
    Report,
    Role,
    Technology,
    User,
    extract_and_link_hashtags,
    idea_join_requests,
    safe_save_file,
    sanitize_html,
    validate_url,
)
from database import db

from backend.app.main import (
    FEATURES,
    _valid_github_username,
    csrf_required,
    feature_required,
    limiter,
)

def register(app):

    # ------------------------------
    # Posts and feed
    # ------------------------------
    @app.route('/feed')
    @feature_required('posts')
    @login_required
    def feed():
        page = request.args.get('page', 1, int)
        per_page = 20
        posts = Post.query.options(joinedload(Post.author)).order_by(Post.created_at.desc()).paginate(page=page, per_page=per_page, error_out=False)
        for post in posts.items:
            post.recent_comments = post.comments.order_by(Comment.created_at.desc()).limit(5).all()
        return render_template('feed.html', posts=posts)

    @app.route('/post/create', methods=['POST'])
    @feature_required('posts')
    @login_required
    @limiter.limit("30 per hour")
    @csrf_required
    def create_post():
        content = request.form.get('content', '').strip()
        media_url = media_type = media_name = media_size = None
        if 'media' in request.files:
            media_url, media_type, media_name, media_size = safe_save_file(request.files['media'], 'post')
        if not content and not media_url:
            flash('Post cannot be empty', 'error')
            return redirect(request.referrer or url_for('feed'))
        if len(content) > 10000:
            flash('Post is too long', 'error')
            return redirect(request.referrer or url_for('feed'))
        clean = sanitize_html(content)
        post = Post(content=clean, media_url=media_url, media_type=media_type,
                    media_name=media_name, media_size=media_size, user_id=current_user.id)
        db.session.add(post)
        db.session.flush()
        extract_and_link_hashtags(clean, post)
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
            flash('Error creating post', 'error')
            return redirect(request.referrer or url_for('feed'))
        flash('Post published!', 'success')
        return redirect(url_for('feed'))

    @app.route('/post/<int:post_id>')
    @feature_required('posts')
    @login_required
    def view_post(post_id):
        post = db.session.get(Post, post_id)
        if not post:
            abort(404)
        comments = post.comments.options(joinedload(Comment.author)).order_by(Comment.created_at.desc()).all()
        return render_template('post.html', post=post, comments=comments)

    @app.route('/post/<int:post_id>/like', methods=['POST'])
    @feature_required('posts')
    @login_required
    @limiter.limit("60 per hour")
    @csrf_required
    def like_post(post_id):
        post = db.session.get(Post, post_id)
        if not post:
            return jsonify({'error': 'Post not found'}), 404
        like = Like.query.filter_by(user_id=current_user.id, post_id=post_id).first()
        if like:
            db.session.delete(like)
            liked = False
        else:
            like = Like(user_id=current_user.id, post_id=post_id)
            db.session.add(like)
            liked = True
            if post.user_id != current_user.id:
                notif = Notification(user_id=post.user_id, type='like',
                                      content=f"{current_user.username} liked your post",
                                     link=f"/post/{post_id}")
                db.session.add(notif)
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
            return jsonify({'error': 'Server error'}), 500
        return jsonify({'liked': liked, 'count': post.likes.count()})

    @app.route('/post/<int:post_id>/comment', methods=['POST'])
    @feature_required('posts')
    @login_required
    @limiter.limit("60 per hour")
    @csrf_required
    def add_comment(post_id):
        post = db.session.get(Post, post_id)
        if not post:
            return jsonify({'error': 'Post not found'}), 404
        content = request.form.get('content', '').strip()
        if not content or len(content) > 5000:
            return jsonify({'error': 'Comment empty or too long'}), 400
        comment = Comment(content=sanitize_html(content), user_id=current_user.id, post_id=post_id)
        db.session.add(comment)
        if post.user_id != current_user.id:
            notif = Notification(user_id=post.user_id, type='comment',
                                  content=f"{current_user.username} commented: {content[:50]}",
                                 link=f"/post/{post_id}")
            db.session.add(notif)
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
            return jsonify({'error': 'Server error'}), 500
        return jsonify({
            'success': True,
            'comment': {
                'id': comment.id,
                'content': sanitize_html(content),
                'username': current_user.username,
                'avatar': current_user.avatar,
                'created_at': comment.created_at.strftime('%Y-%m-%d %H:%M')
            }
        })

    @app.route('/comment/<int:comment_id>/delete', methods=['DELETE'])
    @feature_required('posts')
    @login_required
    @csrf_required
    def delete_comment(comment_id):
        comment = db.session.get(Comment, comment_id)
        if not comment:
            return jsonify({'error': 'Comment not found'}), 404
        if comment.user_id != current_user.id and not current_user.is_moderator():
            return jsonify({'error': 'No permission'}), 403
        db.session.delete(comment)
        db.session.commit()
        return jsonify({'success': True})

    @app.route('/post/<int:post_id>/edit', methods=['PUT'])
    @feature_required('posts')
    @login_required
    @limiter.limit("30 per hour")
    @csrf_required
    def edit_post(post_id):
        post = db.session.get(Post, post_id)
        if not post:
            return jsonify({'error': 'Post not found'}), 404
        if post.user_id != current_user.id:
            return jsonify({'error': 'No permission'}), 403
        data = request.get_json(silent=True)
        if not data:
            return jsonify({'error': 'Invalid data format'}), 400
        new_content = data.get('content', '').strip()
        if not new_content:
            return jsonify({'error': 'Content cannot be empty'}), 400
        if len(new_content) > 10000:
            return jsonify({'error': 'Post is too long'}), 400
        post.content = sanitize_html(new_content)
        post.updated_at = datetime.utcnow()
        db.session.commit()
        return jsonify({'success': True, 'content': sanitize_html(new_content)})

    @app.route('/post/<int:post_id>/delete', methods=['DELETE'])
    @feature_required('posts')
    @login_required
    @csrf_required
    def delete_post(post_id):
        post = db.session.get(Post, post_id)
        if not post:
            return jsonify({'error': 'Post not found'}), 404
        if not current_user.can_delete_post(post):
            return jsonify({'error': 'No permission'}), 403
        db.session.delete(post)
        db.session.commit()
        return jsonify({'success': True})

    # ------------------------------
    # Profile
    # ------------------------------
    @app.route('/user/<username>')
    @login_required
    def profile(username):
        user = User.query.filter_by(username=username).first_or_404()
        page = request.args.get('page', 1, int)
        per_page = 20
        tab = request.args.get('tab', 'posts')
        if tab == 'posts' and not FEATURES.get('posts', False):
            tab = 'ideas'
        posts = Post.query.filter_by(user_id=user.id).options(joinedload(Post.author)).order_by(Post.created_at.desc()).paginate(page=page, per_page=per_page, error_out=False)
        if user.is_deleted:
            return render_template('profile_deleted.html', profile_user=user, posts=posts)
        is_following = Follow.query.filter_by(follower_id=current_user.id, followed_id=user.id).first() is not None

        my_ideas = []
        joined_ideas = []
        if tab == 'ideas':
            my_ideas = Idea.query.filter_by(author_id=user.id, is_active=True).order_by(Idea.created_at.desc()).all()
            approved_ids = [r.idea_id for r in db.session.query(idea_join_requests.c.idea_id).filter_by(
                user_id=user.id, status='approved').all()]
            if approved_ids:
                joined_ideas = Idea.query.filter(Idea.id.in_(approved_ids), Idea.is_active == True).all()

        return render_template('profile.html', profile_user=user, posts=posts, is_following=is_following,
                               profile_tab=tab, my_ideas=my_ideas, joined_ideas=joined_ideas,
                               idea_status_labels=IDEA_STATUS_LABELS)

    @app.route('/upload_avatar', methods=['POST'])
    @login_required
    @limiter.limit("10 per hour")
    @csrf_required
    def upload_avatar():
        if 'avatar' not in request.files:
            flash('No file selected', 'error')
            return redirect(url_for('profile', username=current_user.username))
        file = request.files['avatar']
        if not file or file.filename == '':
            flash('No file selected', 'error')
            return redirect(url_for('profile', username=current_user.username))
        url, _, _, _ = safe_save_file(file, f"user_{current_user.id}")
        if url:
            current_user.avatar = url
            db.session.commit()
            flash('Avatar updated!', 'success')
        else:
            flash('Invalid format', 'error')
        return redirect(url_for('profile', username=current_user.username))

    @app.route('/update_profile', methods=['POST'])
    @login_required
    @limiter.limit("30 per hour")
    @csrf_required
    def update_profile():
        bio = request.form.get('bio', '').strip()
        location = request.form.get('location', '').strip()
        website = validate_url(request.form.get('website', '').strip())
        github_username = request.form.get('github_username', '').strip()
        developer_role = request.form.get('developer_role', '').strip() or None
        if developer_role and developer_role not in DEVELOPER_ROLES:
            developer_role = None
        current_user.bio = sanitize_html(bio)
        current_user.location = sanitize_html(location)
        current_user.website = website
        current_user.github_username = github_username if _valid_github_username(github_username) else None
        current_user.developer_role = developer_role
        db.session.commit()
        flash('Profile updated', 'success')
        return redirect(url_for('profile', username=current_user.username))

    @app.route('/profile/edit', methods=['GET', 'POST'])
    @login_required
    @csrf_required
    def profile_edit():
        technologies = Technology.query.order_by(Technology.category, Technology.name).all()
        user_tech_ids = {t.id for t in current_user.tech_stack.all()}
        tech_by_category = {}
        for t in technologies:
            cat = t.category or 'Other'
            tech_by_category.setdefault(cat, []).append(t)
        developer_roles_dict = {}
        for r in Role.query.order_by(Role.name).all():
            if r.name in DEVELOPER_ROLES:
                developer_roles_dict[r.name] = r.label
        if request.method == 'POST':
            bio = request.form.get('bio', '').strip()
            location = request.form.get('location', '').strip()
            website = validate_url(request.form.get('website', '').strip())
            github_username = request.form.get('github_username', '').strip()
            developer_role = request.form.get('developer_role', '').strip() or None
            if developer_role and developer_role not in DEVELOPER_ROLES:
                developer_role = None
            current_user.bio = sanitize_html(bio)
            current_user.location = sanitize_html(location)
            current_user.website = website
            current_user.github_username = github_username if _valid_github_username(github_username) else None
            current_user.developer_role = developer_role
            selected_techs = request.form.getlist('technologies')
            current_user.tech_stack = Technology.query.filter(Technology.id.in_(selected_techs)).all() if selected_techs else []
            db.session.commit()
            flash('Profile updated', 'success')
            return redirect(url_for('profile', username=current_user.username))
        return render_template('profile_edit.html', tech_by_category=tech_by_category,
                               user_tech_ids=user_tech_ids, developer_roles=developer_roles_dict)

    @app.route('/delete_account', methods=['POST'])
    @login_required
    @csrf_required
    def delete_account():
        current_user.anonymize()
        db.session.commit()
        logout_user()
        flash('Account deleted', 'success')
        return redirect(url_for('index'))

    @app.route('/user/<username>/follow', methods=['POST'])
    @feature_required('followers')
    @login_required
    @limiter.limit("30 per hour")
    @csrf_required
    def follow_user(username):
        user = User.query.filter_by(username=username, is_deleted=False).first_or_404()
        if user.id == current_user.id:
            return jsonify({'error': 'Cannot follow yourself'}), 400
        follow = Follow.query.filter_by(follower_id=current_user.id, followed_id=user.id).first()
        if follow:
            db.session.delete(follow)
            following = False
        else:
            follow = Follow(follower_id=current_user.id, followed_id=user.id)
            db.session.add(follow)
            following = True
            notif = Notification(user_id=user.id, type='follow',
                                  content=f"{current_user.username} followed you",
                                 link=f"/user/{current_user.username}")
            db.session.add(notif)
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
            return jsonify({'error': 'Server error'}), 500
        return jsonify({
            'following': following,
            'followers_count': user.followers.count(),
            'following_count': user.following.count()
        })

    @app.route('/notifications')
    @login_required
    def notifications():
        page = request.args.get('page', 1, int)
        per_page = 30
        notifs = Notification.query.filter_by(user_id=current_user.id).order_by(Notification.created_at.desc()).paginate(page=page, per_page=per_page, error_out=False)
        for n in notifs.items:
            if not n.read:
                n.read = True
        db.session.commit()
        return render_template('notifications.html', notifications=notifs)

    @app.route('/api/notifications/poll')
    @login_required
    @limiter.limit("120 per minute")
    def poll_notifications():
        only_type = request.args.get('type', 'message').strip()
        limit = request.args.get('limit', 5, type=int)
        after_id = request.args.get('after_id', type=int)
        q = Notification.query.filter_by(user_id=current_user.id, read=False)
        if only_type:
            q = q.filter(Notification.type == only_type)
        if after_id:
            q = q.filter(Notification.id > after_id)
        items = q.order_by(Notification.id.asc()).limit(max(1, min(limit, 20))).all()
        result = []
        max_id = after_id or 0
        for n in items:
            max_id = max(max_id, n.id)
            result.append({
                'id': n.id, 'type': n.type, 'content': n.content,
                'link': n.link or '', 'created_at': n.created_at.isoformat()
            })
            n.read = True
        if items:
            db.session.commit()
        return jsonify({'items': result, 'max_id': max_id})

    # ------------------------------
    # Search
    # ------------------------------
    @app.route('/search')
    @login_required
    def search():
        q_param = request.args.get('q', '').strip()
        search_type = request.args.get('type', 'all')
        if not q_param:
            return render_template('search.html', users=[], posts=[], ideas=[], channels=[], query='', search_type='all')
        search_param = f'%{q_param}%'
        users, posts, ideas, channels, hashtags = [], [], [], [], []
        if search_type in ('all', 'users'):
            users = User.query.filter(User.username.ilike(search_param), User.is_deleted == False).limit(20).all()
        if search_type in ('all', 'posts') and FEATURES.get('posts', False):
            posts = Post.query.filter(Post.content.ilike(search_param)).options(joinedload(Post.author)).order_by(Post.created_at.desc()).limit(20).all()
        if search_type in ('all', 'ideas'):
            ideas = Idea.query.filter(Idea.title.ilike(search_param) | Idea.description.ilike(search_param), Idea.is_active == True).options(joinedload(Idea.author)).order_by(Idea.created_at.desc()).limit(20).all()
        if search_type in ('all', 'channels'):
            channels = Channel.query.filter(
                (Channel.title.ilike(search_param)) | (Channel.description.ilike(search_param)) | (Channel.name.ilike(search_param))
            ).order_by(Channel.created_at.desc()).limit(20).all()
        ht_q = q_param.lstrip('#')
        if ht_q and FEATURES.get('hashtags', False):
            hashtags = Hashtag.query.filter(Hashtag.name.ilike(f'%{ht_q}%')).order_by(Hashtag.posts_count.desc()).limit(10).all()
        return render_template('search.html', users=users, posts=posts, ideas=ideas, channels=channels,
                               query=q_param, hashtags=hashtags, search_type=search_type)

    # ------------------------------
    # Hashtags
    # ------------------------------
    @app.route('/hashtag/<tag_name>')
    @feature_required('hashtags')
    @login_required
    def hashtag_feed(tag_name):
        tag_name = tag_name.lower().lstrip('#')
        ht = Hashtag.query.filter_by(name=tag_name).first()
        if not ht:
            flash(f'Hashtag #{tag_name} not found', 'error')
            return redirect(url_for('feed'))
        page = request.args.get('page', 1, int)
        posts = ht.posts.order_by(Post.created_at.desc()).paginate(page=page, per_page=20, error_out=False)
        return render_template('hashtag.html', tag=ht, posts=posts)

    @app.route('/api/hashtags/trending')
    @feature_required('hashtags')
    @login_required
    def trending_hashtags():
        tags = Hashtag.query.order_by(Hashtag.posts_count.desc()).limit(15).all()
        return jsonify([{'name': t.name, 'count': t.posts_count} for t in tags])

    @app.route('/api/hashtags/search')
    @feature_required('hashtags')
    @login_required
    def search_hashtags():
        q_param = request.args.get('q', '').strip().lstrip('#')
        if len(q_param) < 1:
            return jsonify([])
        search_param = f'%{q_param}%'
        tags = Hashtag.query.filter(Hashtag.name.ilike(search_param)).order_by(Hashtag.posts_count.desc()).limit(10).all()
        return jsonify([{'name': t.name, 'count': t.posts_count} for t in tags])

    @app.route('/report', methods=['POST'])
    @login_required
    @limiter.limit("10 per hour")
    @csrf_required
    def submit_report():
        target_type = (request.form.get('target_type') or '').strip()
        target_id_raw = (request.form.get('target_id') or '').strip()
        reason = (request.form.get('reason') or '').strip()[:2000]
        if target_type not in {'idea', 'chat_message', 'profile'}:
            return jsonify({'error': 'bad target'}), 400
        try:
            target_id = int(target_id_raw)
        except ValueError:
            return jsonify({'error': 'bad target id'}), 400
        if not reason:
            return jsonify({'error': 'reason required'}), 400

        if target_type == 'idea':
            target = db.session.get(Idea, target_id)
        elif target_type == 'chat_message':
            target = db.session.get(Message, target_id)
            chat = db.session.get(Chat, target.chat_id) if target else None
            if not chat or current_user not in chat.participants:
                return jsonify({'error': 'not found'}), 404
        else:
            target = db.session.get(User, target_id)
            if target and target.id == current_user.id:
                return jsonify({'error': 'cannot report self'}), 400
        if not target:
            return jsonify({'error': 'not found'}), 404

        exists = Report.query.filter_by(reporter_id=current_user.id, target_type=target_type, target_id=target_id).first()
        if exists:
            return jsonify({'error': 'already reported'}), 409
        db.session.add(Report(reporter_id=current_user.id, target_type=target_type, target_id=target_id, reason=reason, status='open'))
        db.session.commit()
        return jsonify({'success': True}), 201
