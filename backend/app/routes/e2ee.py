"""End-to-end encryption key exchange and session endpoints.

register(app) attaches them to the Flask app: same rules, same endpoint
names (url_for unchanged), no Blueprint prefix.
"""

from datetime import datetime

from flask import jsonify, request
from flask_login import current_user, login_required

from backend.app.module import (
    Chat,
    EncryptedMessage,
    PreKey,
    SignalSession,
    User,
    chat_participants,
)
from backend.app.e2ee_crypto import (
    MAX_PREKEYS,
    normalize_public_key,
    validate_envelope,
    validate_prekey,
)
from database import db

from backend.app.main import (
    HAS_SOCKETIO,
    audit_logger,
    csrf_required,
    feature_required,
    limiter,
    socketio,
)

def register(app):

    # ---------------------------------------------------------------------------
    # E2EE Key Exchange
    # ---------------------------------------------------------------------------
    @app.route('/api/e2ee/identity-key', methods=['GET', 'POST'])
    @feature_required('dm')
    @login_required
    @limiter.limit("30 per hour")
    @csrf_required
    def e2ee_identity_key():
        if request.method == 'POST':
            data = request.get_json(silent=True)
            if not data or not data.get('public_key'):
                return jsonify({'error': 'public_key required'}), 400
            public_key = normalize_public_key(data['public_key'])
            if not public_key:
                return jsonify({'error': 'public_key must be a base64 key or public JWK'}), 400
            current_user.identity_public_key = public_key
            db.session.add(current_user)
            db.session.commit()
            audit_logger.info('E2EE identity key set', extra={'username': current_user.username})
            return jsonify({'success': True})
        # GET: return this user's identity key
        if current_user.identity_public_key:
            return jsonify({'public_key': current_user.identity_public_key})
        return jsonify({'error': 'No key set'}), 404

    @app.route('/api/e2ee/prekeys', methods=['POST'])
    @feature_required('dm')
    @login_required
    @limiter.limit("30 per hour")
    @csrf_required
    def e2ee_upload_prekeys():
        data = request.get_json(silent=True)
        if not data or not isinstance(data.get('prekeys'), list):
            return jsonify({'error': 'prekeys list required'}), 400
        if len(data['prekeys']) > MAX_PREKEYS:
            return jsonify({'error': f'at most {MAX_PREKEYS} prekeys per request'}), 400
        seen = set()
        for pk in data['prekeys']:
            if not isinstance(pk, dict):
                return jsonify({'error': 'each prekey must be an object'}), 400
            validated = validate_prekey(pk.get('key_id'), pk.get('public_key'))
            if not validated:
                return jsonify({'error': 'invalid key_id or public_key'}), 400
            key_id, public_key = validated
            if key_id in seen:
                continue
            seen.add(key_id)
            existing = PreKey.query.filter_by(user_id=current_user.id, key_id=key_id).first()
            if not existing:
                db.session.add(PreKey(user_id=current_user.id, key_id=key_id, public_key=public_key))
        db.session.commit()
        return jsonify({'success': True, 'count': len(seen)})

    @app.route('/api/e2ee/prekeys/<int:user_id>', methods=['GET'])
    @feature_required('dm')
    @login_required
    @limiter.limit("60 per hour")
    def e2ee_get_prekeys(user_id):
        user = db.session.get(User, user_id)
        if not user or not user.identity_public_key:
            return jsonify({'error': 'User not found or no key'}), 404
        query = PreKey.query.filter_by(user_id=user_id, is_used=False).order_by(PreKey.key_id)
        consume = request.args.get('consume', '1').lower() not in ('0', 'false', 'no')
        if consume:
            # One-time prekeys are consumed on first fetch. The conditional
            # UPDATE makes two workers racing for the same key safe.
            prekey = query.first()
            prekeys = []
            if prekey:
                claimed = db.session.query(PreKey).filter(
                    PreKey.id == prekey.id, PreKey.is_used.is_(False)
                ).update({'is_used': True}, synchronize_session=False)
                if claimed:
                    prekeys = [prekey]
                db.session.commit()
        else:
            prekeys = query.limit(10).all()
        return jsonify({
            'identity_key': user.identity_public_key,
            'prekeys': [{'key_id': pk.key_id, 'public_key': pk.public_key} for pk in prekeys],
        })

    @app.route('/api/e2ee/send', methods=['POST'])
    @feature_required('dm')
    @login_required
    @limiter.limit("60 per hour")
    @csrf_required
    def e2ee_send():
        data = request.get_json(silent=True)
        if not data or not data.get('chat_id'):
            return jsonify({'error': 'chat_id, ciphertext, nonce, ephemeral_key required'}), 400
        envelope, error = validate_envelope(data)
        if error:
            return jsonify({'error': error}), 400
        chat = db.session.get(Chat, data['chat_id'])
        if not chat or current_user not in chat.participants:
            return jsonify({'error': 'Chat not found'}), 404
        msg = EncryptedMessage(
            chat_id=chat.id,
            sender_id=current_user.id,
            **envelope,
        )
        chat.is_e2ee = True
        db.session.add(msg)
        db.session.commit()
        # Notify via WebSocket
        if HAS_SOCKETIO and socketio:
            socketio.emit('new_encrypted_message', {
                'chat_id': chat.id,
                'message_id': msg.id,
                'sender_id': current_user.id,
                'created_at': msg.created_at.isoformat(),
            }, room=f'chat_{chat.id}')
        return jsonify({'success': True, 'message_id': msg.id})

    @app.route('/api/e2ee/messages/<int:chat_id>')
    @feature_required('dm')
    @login_required
    @limiter.limit("60 per hour")
    def e2ee_messages(chat_id):
        chat = db.session.get(Chat, chat_id)
        if not chat or current_user not in chat.participants:
            return jsonify([]), 404
        since = request.args.get('since')
        query = EncryptedMessage.query.filter_by(chat_id=chat.id)
        if since:
            try:
                query = query.filter(EncryptedMessage.created_at > datetime.fromisoformat(since))
            except ValueError:
                pass
        try:
            limit = max(1, min(int(request.args.get('limit', 100)), 100))
        except (TypeError, ValueError):
            limit = 100
        messages = query.order_by(EncryptedMessage.created_at).limit(limit).all()
        return jsonify([{
            'id': m.id,
            'sender_id': m.sender_id,
            'ciphertext': m.ciphertext,
            'ephemeral_key': m.ephemeral_key,
            'salt': m.salt,
            'nonce': m.nonce,
            'created_at': m.created_at.isoformat(),
            'read_at': m.read_at.isoformat() if m.read_at else None,
        } for m in messages])

    # ---------------------------------------------------------------------------
    # Group E2EE session management
    # ---------------------------------------------------------------------------
    @app.route('/api/e2ee/session', methods=['POST'])
    @feature_required('dm')
    @login_required
    @limiter.limit("30 per hour")
    @csrf_required
    def e2ee_save_session():
        """Save or update a Signal session for a group participant."""
        data = request.get_json(silent=True)
        if not data or not data.get('chat_id') or not data.get('their_identity_key'):
            return jsonify({'error': 'chat_id, their_identity_key required'}), 400
        chat = db.session.get(Chat, data['chat_id'])
        if not chat or current_user not in chat.participants:
            return jsonify({'error': 'Chat not found'}), 404
        session_obj = SignalSession.query.filter_by(
            chat_id=chat.id, user_id=current_user.id
        ).first()
        if session_obj:
            session_obj.their_identity_key = data['their_identity_key']
            session_obj.our_ephemeral_key = data.get('our_ephemeral_key', session_obj.our_ephemeral_key)
            session_obj.session_data = data.get('session_data', session_obj.session_data)
        else:
            session_obj = SignalSession(
                chat_id=chat.id,
                user_id=current_user.id,
                their_identity_key=data['their_identity_key'],
                our_ephemeral_key=data.get('our_ephemeral_key', ''),
                session_data=data.get('session_data', ''),
            )
            db.session.add(session_obj)
        db.session.commit()
        return jsonify({'success': True})

    @app.route('/api/e2ee/session/<int:chat_id>')
    @feature_required('dm')
    @login_required
    @limiter.limit("30 per hour")
    def e2ee_get_session(chat_id):
        """Get the current user's Signal session for a chat."""
        chat = db.session.get(Chat, chat_id)
        if not chat or current_user not in chat.participants:
            return jsonify({'error': 'Chat not found'}), 404
        session_obj = SignalSession.query.filter_by(
            chat_id=chat.id, user_id=current_user.id
        ).first()
        if not session_obj:
            return jsonify({'error': 'No session'}), 404
        return jsonify({
            'their_identity_key': session_obj.their_identity_key,
            'our_ephemeral_key': session_obj.our_ephemeral_key,
            'session_data': session_obj.session_data,
            'created_at': session_obj.created_at.isoformat(),
        })

    @app.route('/api/e2ee/session/<int:chat_id>/delete', methods=['DELETE'])
    @feature_required('dm')
    @login_required
    @limiter.limit("30 per hour")
    @csrf_required
    def e2ee_delete_session(chat_id):
        """Delete the current user's Signal session for a chat."""
        SignalSession.query.filter_by(chat_id=chat_id, user_id=current_user.id).delete()
        db.session.commit()
        return jsonify({'success': True})

    @app.route('/api/e2ee/group-keys/<int:chat_id>')
    @feature_required('dm')
    @login_required
    def e2ee_group_keys(chat_id):
        """Get all participants' identity keys for a group chat (E2EE)."""
        chat = db.session.get(Chat, chat_id)
        if not chat or not chat.is_group or current_user not in chat.participants:
            return jsonify({'error': 'Group chat not found'}), 404
        participants = User.query.join(chat_participants).filter(
            chat_participants.c.chat_id == chat.id,
            User.identity_public_key.isnot(None),
            User.id != current_user.id,
        ).all()
        return jsonify([{
            'user_id': p.id,
            'username': p.username,
            'identity_key': p.identity_public_key,
        } for p in participants])

