"""Chats and messages API: direct/group chats, reactions, user search.

register(app) attaches them to the Flask app: same rules, same endpoint
names (url_for unchanged), no Blueprint prefix.
"""

import secrets

from datetime import datetime, timedelta

from flask import flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from backend.app.module import (
    Chat,
    Follow,
    Message,
    Notification,
    Reaction,
    User,
    safe_save_file,
    sanitize_html,
)
from database import db

from backend.app.main import (csrf_required, feature_required, limiter)

def register(app):

    # ------------------------------
    # Chats
    # ------------------------------
    @app.route('/chats')
    @login_required
    def chats():
        return render_template('chats.html')

    @app.route('/create_group', methods=['GET', 'POST'])
    @login_required
    @limiter.limit("10 per hour")
    @csrf_required
    def create_group():
        if request.method == 'POST':
            name = request.form.get('name', '').strip()
            if not name:
                flash('Name is required', 'error')
                return redirect(url_for('create_group'))
            chat = Chat(is_group=True, name=name, admin_id=current_user.id)
            db.session.add(chat)
            chat.participants.append(current_user)
            for uname in request.form.getlist('participants'):
                user = User.query.filter_by(username=uname, is_deleted=False).first()
                if user and user != current_user:
                    chat.participants.append(user)
            if 'avatar' in request.files:
                url, _, _, _ = safe_save_file(request.files['avatar'], f"group_{secrets.token_urlsafe(8)}")
                if url:
                    chat.avatar = url
            db.session.commit()
            flash('Group created!', 'success')
            return redirect(url_for('chats'))
        users = User.query.filter(User.id != current_user.id, User.is_deleted == False).limit(50).all()
        return render_template('create_group.html', users=users)

    @app.route('/group/<int:chat_id>/add_members', methods=['POST'])
    @login_required
    @limiter.limit("20 per hour")
    @csrf_required
    def add_group_members(chat_id):
        chat = Chat.query.get_or_404(chat_id)
        if not chat.is_group or chat.admin_id != current_user.id:
            return jsonify({'error': 'Forbidden'}), 403
        usernames = request.form.getlist('usernames')
        added = []
        for uname in usernames:
            user = User.query.filter_by(username=uname, is_deleted=False).first()
            if user and user not in chat.participants:
                chat.participants.append(user)
                added.append(uname)
        db.session.commit()
        flash(f'Added: {", ".join(added)}', 'success')
        return redirect(url_for('chats', chat=chat_id))

    # ------------------------------
    # Chat API
    # ------------------------------
    @app.route('/api/chats')
    @limiter.limit("240 per minute")
    @login_required
    def get_chats():
        user_chats = current_user.chats.order_by(Chat.updated_at.desc()).all()
        result = []
        for chat in user_chats:
            if chat.is_group:
                last = chat.last_message
                result.append({
                    'id': chat.id, 'username': chat.name,
                    'avatar': chat.avatar or "https://ui-avatars.com/api/?background=random&name=Group",
                    'last_message': last.content[:50] if last else '',
                    'last_time': last.created_at.strftime('%d.%m %H:%M') if last else '',
                    'unread': chat.unread_count(current_user), 'is_group': True
                })
            else:
                other = None
                for p in chat.participants:
                    if p.id != current_user.id:
                        other = p
                        break
                if not other:
                    continue
                last = chat.last_message
                result.append({
                    'id': chat.id, 'username': other.username, 'avatar': other.avatar,
                    'last_message': last.content[:50] if last else '',
                    'last_time': last.created_at.strftime('%d.%m %H:%M') if last else '',
                    'unread': chat.unread_count(current_user), 'is_group': False, 'user_id': other.id
                })
        return jsonify(result)

    @app.route('/api/chat/<int:chat_id>/messages')
    @limiter.limit("240 per minute")
    @login_required
    def get_messages(chat_id):
        chat = db.session.get(Chat, chat_id)
        if not chat:
            return jsonify({'error': 'Access denied'}), 403
        if current_user not in chat.participants:
            return jsonify({'error': 'Access denied'}), 403
        after = request.args.get('after', type=float)
        if after:
            after_dt = datetime.fromtimestamp(after)
            messages = chat.messages.filter(Message.created_at > after_dt).order_by(Message.created_at.asc()).all()
        else:
            limit = request.args.get('limit', 30, type=int)
            offset = request.args.get('offset', 0, type=int)
            messages = chat.messages.order_by(Message.created_at.desc()).offset(offset).limit(limit).all()
            messages.reverse()
        for msg in messages:
            if msg.sender_id != current_user.id and not msg.read_at:
                msg.mark_as_read()
        db.session.commit()
        result = []
        for msg in messages:
            reply_data = None
            if msg.reply_to_id:
                replied = db.session.get(Message, msg.reply_to_id)
                if replied:
                    reply_data = {
                        'id': replied.id, 'sender_username': replied.sender.username,
                        'content': replied.content, 'media_type': replied.media_type
                    }
            reactions = Reaction.query.filter_by(message_id=msg.id).all()
            reaction_counts = {}
            for r in reactions:
                reaction_counts[r.reaction] = reaction_counts.get(r.reaction, 0) + 1
            result.append({
                'id': msg.id, 'sender_id': msg.sender_id, 'sender_username': msg.sender.username,
                'sender_avatar': msg.sender.avatar,
                'content': msg.content, 'media_url': msg.media_url,
                'media_type': msg.media_type,
                'media_name': msg.media_name, 'media_size': msg.media_size,
                'created_at': msg.created_at.strftime('%H:%M'),
                'created_at_full': msg.created_at.timestamp(),
                'is_mine': msg.sender_id == current_user.id,
                'is_edited': msg.is_edited, 'edited_at': msg.edited_at.isoformat() if msg.edited_at else None,
                'reply_to': reply_data, 'read_at': msg.read_at.isoformat() if msg.read_at else None,
                'reactions': reaction_counts
            })
        return jsonify(result)

    @app.route('/api/chat/<int:chat_id>/send', methods=['POST'])
    @login_required
    @limiter.limit("60 per hour")
    @csrf_required
    def send_message(chat_id):
        chat = db.session.get(Chat, chat_id)
        if not chat:
            return jsonify({'error': 'Access denied'}), 403
        if current_user not in chat.participants:
            return jsonify({'error': 'Access denied'}), 403
        content = request.form.get('content', '').strip()
        media_url = media_type = media_name = media_size = None
        if 'media' in request.files:
            raw_name, media_type, media_name, media_size = safe_save_file(request.files['media'], f"msg_{secrets.token_urlsafe(8)}", private=True)
            if raw_name:
                media_url = f"/api/chat/{chat_id}/media/{raw_name}"
        reply_to_id = request.form.get('reply_to', type=int)
        if not content and not media_url:
            return jsonify({'error': 'Empty message'}), 400
        msg = Message(content=sanitize_html(content), media_url=media_url, media_type=media_type,
                      media_name=media_name, media_size=media_size,
                      sender_id=current_user.id, chat_id=chat.id)
        if reply_to_id:
            reply_msg = db.session.get(Message, reply_to_id)
            if reply_msg and reply_msg.chat_id == chat_id:
                msg.reply_to_id = reply_to_id
        db.session.add(msg)
        chat.updated_at = datetime.utcnow()
        db.session.commit()
        for p in chat.participants:
            if p.id != current_user.id:
                notif = Notification(user_id=p.id, type='message',
                                      content=f"New message from {current_user.username}",
                                     link=f"/chats?chat={chat.id}")
                db.session.add(notif)
        db.session.commit()
        return jsonify({
            'id': msg.id, 'sender_id': msg.sender_id, 'sender_username': current_user.username,
            'sender_avatar': current_user.avatar, 'content': sanitize_html(content),
            'media_url': media_url, 'media_type': media_type,
            'media_name': media_name, 'media_size': media_size,
            'created_at': msg.created_at.strftime('%H:%M'),
            'created_at_full': msg.created_at.timestamp(),
            'is_mine': True, 'reply_to_id': msg.reply_to_id
        })

    @app.route('/api/chat/<int:chat_id>/edit/<int:message_id>', methods=['PUT'])
    @login_required
    @limiter.limit("30 per hour")
    @csrf_required
    def edit_message(chat_id, message_id):
        msg = db.session.get(Message, message_id)
        if not msg:
            return jsonify({'error': 'Message not found'}), 404
        if msg.sender_id != current_user.id or msg.chat_id != chat_id:
            return jsonify({'error': 'No permission'}), 403
        if datetime.utcnow() - msg.created_at > timedelta(minutes=5):
            return jsonify({'error': 'Edit time expired'}), 403
        data = request.get_json(silent=True)
        if not data:
            return jsonify({'error': 'Invalid data format'}), 400
        new_content = data.get('content', '').strip()
        if not new_content:
            return jsonify({'error': 'Message cannot be empty'}), 400
        msg.content = sanitize_html(new_content)
        msg.is_edited = True
        msg.edited_at = datetime.utcnow()
        db.session.commit()
        return jsonify({'success': True, 'content': sanitize_html(new_content), 'edited_at': msg.edited_at.isoformat()})

    @app.route('/api/chat/<int:chat_id>/delete_message/<int:message_id>', methods=['DELETE'])
    @login_required
    @csrf_required
    def delete_message(chat_id, message_id):
        msg = db.session.get(Message, message_id)
        if not msg:
            return jsonify({'error': 'Message not found'}), 404
        chat = db.session.get(Chat, chat_id)
        if not chat:
            return jsonify({'error': 'Chat not found'}), 404
        if msg.sender_id != current_user.id and not (chat.is_group and chat.admin_id == current_user.id) and not current_user.is_moderator():
            return jsonify({'error': 'No permission'}), 403
        db.session.delete(msg)
        db.session.commit()
        return jsonify({'success': True})

    @app.route('/api/chat/create', methods=['POST'])
    @feature_required('dm')
    @login_required
    @limiter.limit("20 per hour")
    @csrf_required
    def create_chat():
        username = request.form.get('username', '').strip()
        other = User.query.filter_by(username=username, is_deleted=False).first()
        if not other:
            return jsonify({'error': 'User not found'}), 404
        if other.id == current_user.id:
            return jsonify({'error': 'Cannot chat with yourself'}), 400
        existing = Chat.query.filter(
            Chat.participants.any(id=current_user.id),
            Chat.participants.any(id=other.id),
            Chat.is_group == False
        ).first()
        if existing:
            return jsonify({'chat_id': existing.id})
        chat = Chat()
        chat.participants.append(current_user)
        chat.participants.append(other)
        db.session.add(chat)
        db.session.commit()
        return jsonify({'chat_id': chat.id})

    @app.route('/api/chat/<int:chat_id>/delete', methods=['POST'])
    @login_required
    @csrf_required
    def delete_chat(chat_id):
        chat = Chat.query.get_or_404(chat_id)
        if chat.is_group and chat.admin_id != current_user.id:
            return jsonify({'error': 'Only admin can delete group'}), 403
        if not chat.is_group and current_user not in chat.participants:
            return jsonify({'error': 'Access denied'}), 403
        db.session.delete(chat)
        db.session.commit()
        return jsonify({'success': True})

    @app.route('/api/chat/<int:chat_id>/leave', methods=['POST'])
    @login_required
    @csrf_required
    def leave_group(chat_id):
        chat = Chat.query.get_or_404(chat_id)
        if not chat.is_group or current_user not in chat.participants:
            return jsonify({'error': 'Not a member'}), 403
        if current_user.id == chat.admin_id:
            others = [p for p in chat.participants if p.id != current_user.id]
            if others:
                chat.admin_id = others[0].id
            else:
                db.session.delete(chat)
                db.session.commit()
                return jsonify({'success': True})
        chat.participants.remove(current_user)
        db.session.commit()
        return jsonify({'success': True})

    @app.route('/api/group/<int:chat_id>/members')
    @login_required
    def get_group_members(chat_id):
        chat = Chat.query.get_or_404(chat_id)
        if not chat.is_group or current_user not in chat.participants:
            return jsonify({'error': 'Access denied'}), 403
        members = [{'id': u.id, 'username': u.username, 'avatar': u.avatar, 'is_admin': (u.id == chat.admin_id)} for u in chat.participants]
        return jsonify({'members': members, 'current_user_id': current_user.id, 'admin_id': chat.admin_id})

    @app.route('/api/group/<int:chat_id>/remove_member', methods=['POST'])
    @login_required
    @csrf_required
    def remove_group_member(chat_id):
        chat = db.session.get(Chat, chat_id)
        if not chat:
            return jsonify({'error': 'Chat not found'}), 404
        if not chat.is_group or chat.admin_id != current_user.id:
            return jsonify({'error': 'Forbidden'}), 403
        data = request.get_json(silent=True)
        if not data:
            return jsonify({'error': 'Invalid data format'}), 400
        user = db.session.get(User, data.get('user_id'))
        if not user or user not in chat.participants:
            return jsonify({'error': 'User not in group'}), 404
        if user.id == chat.admin_id:
            return jsonify({'error': 'Cannot remove admin'}), 400
        chat.participants.remove(user)
        db.session.commit()
        return jsonify({'success': True})

    @app.route('/api/users/search')
    @feature_required('dm')
    @login_required
    def search_users():
        q_param = request.args.get('q', '').strip()
        if len(q_param) < 2:
            return jsonify([])
        search_param = f'%{q_param}%'
        users = User.query.filter(
            User.username.ilike(search_param), User.id != current_user.id, User.is_deleted == False
        ).limit(10).all()
        return jsonify([{'id': u.id, 'username': u.username, 'avatar': u.avatar} for u in users])

    @app.route('/api/users/search_for_group')
    @feature_required('dm')
    @login_required
    def search_users_for_group():
        q_param = request.args.get('q', '').strip()
        chat_id = request.args.get('chat_id', type=int)
        if len(q_param) < 2:
            return jsonify([])
        search_param = f'%{q_param}%'
        query = User.query.filter(
            User.username.ilike(search_param), User.id != current_user.id, User.is_deleted == False
        )
        if chat_id:
            query = query.filter(~User.chats.any(id=chat_id))
        users = query.limit(20).all()
        return jsonify([{'id': u.id, 'username': u.username, 'avatar': u.avatar} for u in users])

    @app.route('/api/message/<int:message_id>/react', methods=['POST'])
    @login_required
    @limiter.limit("60 per hour")
    @csrf_required
    def add_reaction(message_id):
        data = request.get_json(silent=True)
        if not data:
            return jsonify({'error': 'Неверный формат данных'}), 400
        reaction = data.get('reaction')
        if reaction not in ['\U0001f44d', '\u2764\ufe0f', '\U0001f602', '\U0001f62e', '\U0001f622', '\U0001f621']:
            return jsonify({'error': 'Invalid reaction'}), 400
        existing = Reaction.query.filter_by(user_id=current_user.id, message_id=message_id).first()
        if existing:
            if existing.reaction == reaction:
                db.session.delete(existing)
            else:
                existing.reaction = reaction
        else:
            db.session.add(Reaction(user_id=current_user.id, message_id=message_id, reaction=reaction))
        db.session.commit()
        reactions = Reaction.query.filter_by(message_id=message_id).all()
        reaction_counts = {}
        for r in reactions:
            reaction_counts[r.reaction] = reaction_counts.get(r.reaction, 0) + 1
        return jsonify({'success': True, 'reactions': reaction_counts})

    @app.route('/api/user/<int:user_id>/online')
    @limiter.limit("120 per minute")
    @login_required
    def user_online(user_id):
        user = User.query.get_or_404(user_id)
        if user.id != current_user.id:
            # Only reveal presence to users with a relationship (shared chat or follow).
            shared_chat = Chat.query.filter(
                Chat.participants.any(id=current_user.id),
                Chat.participants.any(id=user.id)
            ).first()
            follow = Follow.query.filter(
                ((Follow.follower_id == current_user.id) & (Follow.followed_id == user.id)) |
                ((Follow.follower_id == user.id) & (Follow.followed_id == current_user.id))
            ).first()
            if not shared_chat and not follow:
                return jsonify({'error': 'Forbidden'}), 403
        is_online = user.last_activity and (datetime.utcnow() - user.last_activity) < timedelta(minutes=5)
        return jsonify({'online': is_online})

    @app.route('/api/chat/<int:chat_id>/info')
    @login_required
    def chat_info(chat_id):
        chat = Chat.query.get_or_404(chat_id)
        if current_user not in chat.participants:
            return jsonify({'error': 'Access denied'}), 403
        return jsonify({
            'is_group': chat.is_group, 'is_admin': chat.is_admin(current_user) if chat.is_group else False,
            'name': chat.name, 'avatar': chat.avatar, 'description': chat.description,
            'member_count': chat.participants.count() if chat.is_group else 0,
        })

