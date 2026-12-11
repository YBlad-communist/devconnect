"""Ideas catalogue: creation, joining, roles, status and editing.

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
from flask_login import current_user, login_required
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload

from backend.app.module import (
    Chat,
    IDEA_STATUSES,
    IDEA_STATUS_LABELS,
    Idea,
    NewsEvent,
    Notification,
    PROJECT_TYPES,
    Role,
    Technology,
    User,
    idea_join_requests,
    sanitize_html,
)
from database import db

from backend.app.main import (
    FEATURES,
    PROJECT_TYPE_LABELS,
    _idea_team_stats,
    _normalize_github_url,
    csrf_required,
    limiter,
    logger,
)

def register(app):

    @app.route('/ideas')
    def ideas_feed():
        page = request.args.get('page', 1, int)
        per_page = 20
        sort = request.args.get('sort', 'hot')
        tech_filter = request.args.get('tech', '').strip()
        role_filter = request.args.get('role', '').strip()
        type_filter = request.args.get('type', '').strip()
        status_filter = request.args.get('status', '').strip()
        query = Idea.query.filter_by(is_active=True).options(joinedload(Idea.author))
        if status_filter and status_filter in IDEA_STATUSES:
            query = query.filter_by(status=status_filter)
        elif not status_filter:
            query = query.filter(Idea.status.in_(['open', 'in_progress']))
        if type_filter and type_filter in PROJECT_TYPES:
            query = query.filter_by(project_type=type_filter)
        if tech_filter:
            query = query.filter(Idea.technologies.any(Technology.name == tech_filter))
        if role_filter:
            query = query.filter(Idea.roles_needed.any(Role.name == role_filter))
        query = query.order_by(Idea.created_at.desc())
        ideas = query.paginate(page=page, per_page=per_page, error_out=False)
        technologies = Technology.query.order_by(Technology.name).all()
        roles = Role.query.order_by(Role.name).all()
        for idea in ideas.items:
            idea.team_stats = _idea_team_stats(idea)
            idea.liked_by_user = idea.is_liked_by(current_user) if current_user.is_authenticated else False
        # Sidebar: projects missing 1 person
        missing_one = []
        recent_joined = []
        try:
            candidates = Idea.query.filter_by(is_active=True).filter(Idea.status.in_(['open', 'in_progress'])).order_by(Idea.created_at.desc()).limit(50).all()
            for cand in candidates:
                st = _idea_team_stats(cand)
                cand.team_stats = st
                if st['m'] > 0 and st['missing'] == 1:
                    missing_one.append(cand)
                if len(missing_one) >= 5:
                    pass
            missing_one = missing_one[:5]
            # Recently joined: approved join requests
            recent_rows = db.session.query(idea_join_requests.c.created_at, Idea, User).join(
                Idea, Idea.id == idea_join_requests.c.idea_id
            ).join(User, User.id == idea_join_requests.c.user_id).filter(
                idea_join_requests.c.status == 'approved', Idea.is_active == True
            ).order_by(idea_join_requests.c.created_at.desc()).limit(8).all()
            for joined_at, idea, user in recent_rows:
                recent_joined.append({'idea': idea, 'user': user, 'created_at': joined_at})
        except Exception:
            logger.warning('Failed to compute ideas sidebar', exc_info=True)
        return render_template('ideas.html', ideas=ideas, technologies=technologies,
                               roles=roles, sort=sort, tech_filter=tech_filter, role_filter=role_filter,
                               type_filter=type_filter, status_filter=status_filter,
                               project_types=PROJECT_TYPE_LABELS,
                               idea_statuses=IDEA_STATUSES, idea_status_labels=IDEA_STATUS_LABELS,
                               missing_one=missing_one, recent_joined=recent_joined)

    @app.route('/idea/create', methods=['GET', 'POST'])
    @login_required
    @limiter.limit("20 per hour")
    @csrf_required
    def idea_create():
        technologies = Technology.query.order_by(Technology.category, Technology.name).all()
        roles = Role.query.order_by(Role.name).all()
        tech_by_category = {}
        for t in technologies:
            cat = t.category or 'Other'
            tech_by_category.setdefault(cat, []).append(t)
        if request.method == 'POST':
            title = request.form.get('title', '').strip()
            description = request.form.get('description', '').strip()
            project_type = request.form.get('project_type', 'other').strip()
            github_url = request.form.get('github_url', '').strip()
            selected_techs = request.form.getlist('technologies')
            selected_roles = request.form.getlist('roles')
            save_draft = request.form.get('action') == 'draft'
            if project_type not in PROJECT_TYPES:
                project_type = 'other'
            if github_url:
                github_url = _normalize_github_url(github_url)
            if not title or (not description and not save_draft):
                flash('Title and description are required', 'error')
                return render_template('idea_create.html', tech_by_category=tech_by_category,
                                       roles=roles, project_types=PROJECT_TYPE_LABELS)
            if len(title) > 200:
                flash('Title is too long', 'error')
                return render_template('idea_create.html', tech_by_category=tech_by_category,
                                       roles=roles, project_types=PROJECT_TYPE_LABELS)
            if len(description) > 10000:
                flash('Description is too long', 'error')
                return render_template('idea_create.html', tech_by_category=tech_by_category,
                                       roles=roles, project_types=PROJECT_TYPE_LABELS)
            try:
                idea = Idea(
                    title=sanitize_html(title), description=sanitize_html(description or ''),
                    project_type=project_type, author_id=current_user.id,
                    github_url=github_url or None
                )
                if save_draft and hasattr(idea, 'status'):
                    idea.status = 'draft'
                db.session.add(idea)
                db.session.flush()
                if selected_techs:
                    techs = Technology.query.filter(Technology.id.in_(selected_techs)).all()
                    for t in techs:
                        idea.technologies.append(t)
                if selected_roles:
                    rs = Role.query.filter(Role.id.in_(selected_roles)).all()
                    for r in rs:
                        idea.roles_needed.append(r)
                group_chat = Chat(is_group=True, name=f"Idea Chat: {title[:50]}", admin_id=current_user.id, idea_id=idea.id)
                db.session.add(group_chat)
                group_chat.participants.append(current_user)
                db.session.flush()
                idea.chat_id = group_chat.id
                db.session.commit()
                # Platform news: new project (not for drafts)
                if not save_draft:
                    try:
                        if FEATURES.get('news', True):
                            db.session.add(NewsEvent(
                                event_type='project_created',
                                title=f"Новый проект: {idea.title[:160]}",
                                body=(idea.description or '')[:300],
                                link=url_for('idea_detail', idea_id=idea.id),
                                idea_id=idea.id,
                                actor_id=current_user.id,
                            ))
                            db.session.commit()
                    except Exception:
                        db.session.rollback()
                        logger.warning('Failed to create news event for idea', exc_info=True)
                flash('Черновик сохранён.' if save_draft else 'Idea created! Team chat is available.', 'success')
                return redirect(url_for('idea_detail', idea_id=idea.id))
            except Exception as e:
                db.session.rollback()
                logger.error('Idea create error: %s', e, exc_info=True)
                flash('Error creating idea', 'error')
                return render_template('idea_create.html', tech_by_category=tech_by_category,
                                       roles=roles, project_types=PROJECT_TYPE_LABELS)
        return render_template('idea_create.html', tech_by_category=tech_by_category,
                               roles=roles, project_types=PROJECT_TYPE_LABELS)

    @app.route('/idea/<int:idea_id>')
    @login_required
    def idea_detail(idea_id):
        idea = db.session.get(Idea, idea_id)
        if not idea:
            abort(404)
        if not idea.is_active and (not current_user.is_authenticated or idea.author_id != current_user.id):
            abort(404)
        # drafts visible to author only
        if getattr(idea, 'status', None) == 'draft' and (not current_user.is_authenticated or idea.author_id != current_user.id):
            abort(404)
        idea.liked_by_user = idea.is_liked_by(current_user)
        idea.is_author = idea.author_id == current_user.id
        idea.user_is_member = idea.is_member(current_user)
        idea.has_pending = idea.has_pending_request(current_user)
        members = idea.get_members()
        pending_requests = []
        all_requests = []
        if idea.is_author:
            reqs = idea.get_all_requests()
            for r in reqs:
                user = db.session.get(User, r.user_id)
                if user and not user.is_deleted:
                    entry = {'user': user, 'created_at': r.created_at, 'status': r.status}
                    all_requests.append(entry)
                    if r.status == 'pending':
                        pending_requests.append(entry)
        team_stats = _idea_team_stats(idea)
        return render_template('idea_detail.html', idea=idea, pending_requests=pending_requests,
                               all_requests=all_requests, members=members,
                               project_type_labels=PROJECT_TYPE_LABELS,
                               idea_statuses=IDEA_STATUSES, idea_status_labels=IDEA_STATUS_LABELS,
                               team_stats=team_stats)

    @app.route('/idea/<int:idea_id>/like', methods=['POST'])
    @login_required
    @limiter.limit("60 per hour")
    @csrf_required
    def idea_like(idea_id):
        idea = db.session.get(Idea, idea_id)
        if not idea or not idea.is_active:
            return jsonify({'error': 'Idea is not active'}), 404
        existing = idea.likers.filter_by(id=current_user.id).first()
        if existing:
            idea.likers.remove(existing)
            liked = False
        else:
            idea.likers.append(current_user)
            liked = True
            if idea.author_id != current_user.id:
                notif = Notification(user_id=idea.author_id, type='like',
                                     content=f"{current_user.username} supported your idea",
                                     link=f"/idea/{idea_id}")
                db.session.add(notif)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            existing = idea.likers.filter_by(id=current_user.id).first()
            return jsonify({'liked': bool(existing), 'count': idea.likes_count})
        except Exception:
            db.session.rollback()
            return jsonify({'error': 'Server error'}), 500
        return jsonify({'liked': liked, 'count': idea.likes_count})

    @app.route('/idea/<int:idea_id>/join', methods=['POST'])
    @login_required
    @limiter.limit("10 per hour")
    @csrf_required
    def idea_join_request(idea_id):
        idea = db.session.get(Idea, idea_id)
        if not idea or not idea.is_active:
            return jsonify({'error': 'Idea is not active'}), 404
        if idea.author_id == current_user.id:
            flash('You are the author of this idea', 'info')
            return redirect(url_for('idea_detail', idea_id=idea_id))
        existing = db.session.query(idea_join_requests).filter_by(
            idea_id=idea.id, user_id=current_user.id
        ).first()
        if existing:
            if existing.status == 'pending':
                flash('Request already submitted', 'info')
            elif existing.status == 'approved':
                flash('You are already in the discussion group', 'info')
            else:
                db.session.execute(idea_join_requests.update().where(
                    idea_join_requests.c.idea_id == idea.id,
                    idea_join_requests.c.user_id == current_user.id,
                ).values(status='pending', created_at=datetime.utcnow()))
                notif = Notification(user_id=idea.author_id, type='join_request',
                                     content=f"{current_user.username} wants to join the idea discussion",
                                     link=f"/idea/{idea_id}")
                db.session.add(notif)
                db.session.commit()
                flash('Join request re-sent!', 'success')
            return redirect(url_for('idea_detail', idea_id=idea_id))
        db.session.execute(idea_join_requests.insert().values(
            idea_id=idea.id, user_id=current_user.id, status='pending', created_at=datetime.utcnow()
        ))
        notif = Notification(user_id=idea.author_id, type='join_request',
                             content=f"{current_user.username} wants to join the idea discussion",
                             link=f"/idea/{idea_id}")
        db.session.add(notif)
        db.session.commit()
        flash('Join request sent!', 'success')
        return redirect(url_for('idea_detail', idea_id=idea_id))

    @app.route('/idea/<int:idea_id>/join/cancel', methods=['POST'])
    @login_required
    @csrf_required
    def idea_cancel_join(idea_id):
        idea = db.session.get(Idea, idea_id)
        if not idea:
            abort(404)
        existing = db.session.query(idea_join_requests).filter_by(
            idea_id=idea.id, user_id=current_user.id, status='pending'
        ).first()
        if not existing:
            flash('No pending request', 'info')
            return redirect(url_for('idea_detail', idea_id=idea_id))
        db.session.execute(idea_join_requests.delete().where(
            idea_join_requests.c.idea_id == idea.id,
            idea_join_requests.c.user_id == current_user.id,
        ))
        db.session.commit()
        flash('Request cancelled', 'success')
        return redirect(url_for('idea_detail', idea_id=idea_id))

    @app.route('/idea/<int:idea_id>/join/<int:user_id>/approve', methods=['POST'])
    @login_required
    @csrf_required
    def idea_approve_join(idea_id, user_id):
        idea = db.session.get(Idea, idea_id)
        if not idea:
            abort(404)
        if idea.author_id != current_user.id:
            return jsonify({'error': 'No permission'}), 403
        if user_id == current_user.id:
            return jsonify({'error': 'Cannot approve your own request'}), 400
        db.session.execute(idea_join_requests.update().where(
            idea_join_requests.c.idea_id == idea.id,
            idea_join_requests.c.user_id == user_id,
            idea_join_requests.c.status == 'pending'
        ).values(status='approved'))
        if idea.chat_id:
            chat = db.session.get(Chat, idea.chat_id)
            if chat:
                user = db.session.get(User, user_id)
                if user and user not in chat.participants:
                    chat.participants.append(user)
        notif = Notification(user_id=user_id, type='idea_approved',
                             content=f"Your request to join \"{idea.title[:50]}\" was approved!",
                             link=f"/idea/{idea_id}")
        db.session.add(notif)
        db.session.commit()
        # Platform news: user joined project (+ possible team assembled)
        try:
            if FEATURES.get('news', True):
                joined_user = db.session.get(User, user_id)
                uname = joined_user.username if joined_user else str(user_id)
                db.session.add(NewsEvent(
                    event_type='user_joined_project',
                    title=f"{uname} присоединился к проекту «{idea.title[:120]}»",
                    body=None,
                    link=url_for('idea_detail', idea_id=idea.id),
                    idea_id=idea.id,
                    actor_id=user_id,
                ))
                db.session.commit()
                # "Команда собрана": все роли закрыты — эвристика: есть нужные роли и
                # одобренных участников (без автора) >= числу требуемых ролей.
                roles_needed = list(idea.roles_needed) if hasattr(idea, 'roles_needed') else []
                approved_count = db.session.query(idea_join_requests).filter_by(
                    idea_id=idea.id, status='approved'
                ).count()
                if roles_needed and approved_count >= len(roles_needed):
                    exists = NewsEvent.query.filter_by(event_type='team_assembled', idea_id=idea.id).first()
                    if not exists:
                        db.session.add(NewsEvent(
                            event_type='team_assembled',
                            title=f"Команда собрана: «{idea.title[:140]}»",
                            body=None,
                            link=url_for('idea_detail', idea_id=idea.id),
                            idea_id=idea.id,
                            actor_id=None,
                        ))
                        db.session.commit()
        except Exception:
            db.session.rollback()
            logger.warning('Failed to create join news event', exc_info=True)
        flash('Member added to group', 'success')
        return redirect(url_for('idea_detail', idea_id=idea_id))

    @app.route('/idea/<int:idea_id>/join/<int:user_id>/reject', methods=['POST'])
    @login_required
    @csrf_required
    def idea_reject_join(idea_id, user_id):
        idea = db.session.get(Idea, idea_id)
        if not idea:
            abort(404)
        if idea.author_id != current_user.id:
            return jsonify({'error': 'No permission'}), 403
        db.session.execute(idea_join_requests.update().where(
            idea_join_requests.c.idea_id == idea.id,
            idea_join_requests.c.user_id == user_id,
            idea_join_requests.c.status == 'pending'
        ).values(status='rejected'))
        notif = Notification(user_id=user_id, type='idea_rejected',
                             content=f"Your request to join \"{idea.title[:50]}\" was declined.",
                             link=f"/idea/{idea_id}")
        db.session.add(notif)
        db.session.commit()
        flash('Request rejected', 'success')
        return redirect(url_for('idea_detail', idea_id=idea_id))

    @app.route('/idea/<int:idea_id>/delete', methods=['POST'])
    @login_required
    @limiter.limit("10 per hour")
    @csrf_required
    def idea_delete(idea_id):
        idea = db.session.get(Idea, idea_id)
        if not idea or not idea.is_active:
            abort(404)
        if idea.author_id != current_user.id and current_user.role not in ('admin', 'moderator'):
            abort(403)
        idea.is_active = False
        idea.status = 'archived'
        db.session.commit()
        flash('Idea deleted', 'success')
        return redirect(url_for('ideas_feed'))

    @app.route('/idea/<int:idea_id>/status', methods=['POST'])
    @login_required
    @csrf_required
    def idea_set_status(idea_id):
        idea = db.session.get(Idea, idea_id)
        if not idea or not idea.is_active:
            abort(404)
        if idea.author_id != current_user.id:
            abort(403)
        new_status = request.form.get('status', '').strip()
        if new_status not in IDEA_STATUSES:
            flash('Invalid status', 'error')
            return redirect(url_for('idea_detail', idea_id=idea_id))
        idea.status = new_status
        if new_status == 'archived':
            idea.is_active = False
        elif new_status in ('open', 'in_progress', 'completed'):
            idea.is_active = True
        if new_status in ('completed', 'archived'):
            members = idea.get_members()
            for member in members:
                if member.id != current_user.id:
                    notif = Notification(
                        user_id=member.id, type='idea_status',
                        content=f"Idea \"{idea.title[:50]}\" is now {IDEA_STATUS_LABELS.get(new_status, new_status)}",
                        link=f"/idea/{idea_id}")
                    db.session.add(notif)
        db.session.commit()
        flash(f'Idea status updated to {IDEA_STATUS_LABELS.get(new_status, new_status)}', 'success')
        return redirect(url_for('idea_detail', idea_id=idea_id))

    @app.route('/idea/<int:idea_id>/edit', methods=['GET', 'POST'])
    @login_required
    @limiter.limit("20 per hour")
    @csrf_required
    def idea_edit(idea_id):
        idea = db.session.get(Idea, idea_id)
        if not idea or not idea.is_active:
            abort(404)
        if idea.author_id != current_user.id:
            abort(403)
        technologies = Technology.query.order_by(Technology.category, Technology.name).all()
        roles = Role.query.order_by(Role.name).all()
        tech_by_category = {}
        for t in technologies:
            cat = t.category or 'Other'
            tech_by_category.setdefault(cat, []).append(t)
        user_tech_ids = {t.id for t in idea.technologies}
        user_role_ids = {r.id for r in idea.roles_needed}
        if request.method == 'POST':
            title = request.form.get('title', '').strip()
            description = request.form.get('description', '').strip()
            project_type = request.form.get('project_type', 'other').strip()
            github_url = request.form.get('github_url', '').strip()
            selected_techs = request.form.getlist('technologies')
            selected_roles = request.form.getlist('roles')
            if project_type not in PROJECT_TYPES:
                project_type = 'other'
            if github_url:
                github_url = _normalize_github_url(github_url)
            if not title or not description:
                flash('Title and description are required', 'error')
                return render_template('idea_edit.html', idea=idea, tech_by_category=tech_by_category,
                                       roles=roles, project_types=PROJECT_TYPE_LABELS,
                                       user_tech_ids=user_tech_ids, user_role_ids=user_role_ids)
            if len(title) > 200:
                flash('Title is too long', 'error')
                return render_template('idea_edit.html', idea=idea, tech_by_category=tech_by_category,
                                       roles=roles, project_types=PROJECT_TYPE_LABELS,
                                       user_tech_ids=user_tech_ids, user_role_ids=user_role_ids)
            if len(description) > 10000:
                flash('Description is too long', 'error')
                return render_template('idea_edit.html', idea=idea, tech_by_category=tech_by_category,
                                       roles=roles, project_types=PROJECT_TYPE_LABELS,
                                       user_tech_ids=user_tech_ids, user_role_ids=user_role_ids)
            try:
                idea.title = sanitize_html(title)
                idea.description = sanitize_html(description)
                idea.project_type = project_type
                idea.github_url = github_url or None
                idea.technologies = Technology.query.filter(Technology.id.in_(selected_techs)).all() if selected_techs else []
                idea.roles_needed = Role.query.filter(Role.id.in_(selected_roles)).all() if selected_roles else []
                db.session.commit()
                flash('Idea updated!', 'success')
                return redirect(url_for('idea_detail', idea_id=idea.id))
            except Exception as e:
                db.session.rollback()
                logger.error('Idea edit error: %s', e, exc_info=True)
                flash('Error updating idea', 'error')
        return render_template('idea_edit.html', idea=idea, tech_by_category=tech_by_category,
                               roles=roles, project_types=PROJECT_TYPE_LABELS,
                               user_tech_ids=user_tech_ids, user_role_ids=user_role_ids)

