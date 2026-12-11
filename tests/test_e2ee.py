"""E2EE API: server stores only validated public keys and opaque ciphertext."""

import base64

from backend.app.module import Chat, EncryptedMessage, PreKey, User, db
from conftest import csrf_json, login


def _key(seed=b'k'):
    return base64.b64encode((seed * 32)[:32]).decode()


def _envelope(**overrides):
    data = {
        'ciphertext': base64.b64encode(b'c' * 48).decode(),
        'nonce': base64.b64encode(b'n' * 12).decode(),
        'ephemeral_key': _key(b'e'),
        'salt': 'msg-123',
    }
    data.update(overrides)
    return data


def _chat(user1, user2):
    chat = Chat(is_group=False)
    chat.participants = [user1, user2]
    db.session.add(chat)
    db.session.commit()
    return chat


def test_identity_key_is_validated_and_stored(client, user1):
    assert login(client, 'alice', 'password123').status_code == 200

    bad = csrf_json(client, '/api/e2ee/identity-key', {'public_key': 'not a key!'})
    assert bad.status_code == 400

    good = csrf_json(client, '/api/e2ee/identity-key', {'public_key': _key()})
    assert good.status_code == 200
    assert User.query.filter_by(username='alice').first().identity_public_key == _key()


def test_prekeys_are_validated_and_consumed_once(client, user1, user2):
    assert login(client, 'alice', 'password123').status_code == 200
    csrf_json(client, '/api/e2ee/identity-key', {'public_key': _key()})
    rv = csrf_json(client, '/api/e2ee/prekeys', {
        'prekeys': [
            {'key_id': 1, 'public_key': _key(b'a')},
            {'key_id': 2, 'public_key': _key(b'b')},
        ],
    })
    assert rv.status_code == 200
    assert rv.get_json()['count'] == 2

    assert login(client, 'bob', 'password123').status_code == 200
    first = client.get(f'/api/e2ee/prekeys/{user1.id}')
    second = client.get(f'/api/e2ee/prekeys/{user1.id}')
    third = client.get(f'/api/e2ee/prekeys/{user1.id}')
    assert len(first.get_json()['prekeys']) == 1
    assert len(second.get_json()['prekeys']) == 1
    assert third.get_json()['prekeys'] == []
    assert PreKey.query.filter_by(user_id=user1.id, is_used=False).count() == 0


def test_invalid_prekey_batch_is_rejected(client, user1):
    assert login(client, 'alice', 'password123').status_code == 200
    too_many = csrf_json(client, '/api/e2ee/prekeys', {
        'prekeys': [{'key_id': i, 'public_key': _key()} for i in range(101)],
    })
    assert too_many.status_code == 400
    invalid = csrf_json(client, '/api/e2ee/prekeys', {
        'prekeys': [{'key_id': 1, 'public_key': 'nope'}],
    })
    assert invalid.status_code == 400


def test_send_stores_ciphertext_only_and_marks_chat_e2ee(client, user1, user2):
    chat = _chat(user1, user2)
    assert login(client, 'alice', 'password123').status_code == 200
    csrf_json(client, '/api/e2ee/identity-key', {'public_key': _key()})
    payload = _envelope()
    rv = csrf_json(client, '/api/e2ee/send', dict(payload, chat_id=chat.id))
    assert rv.status_code == 200

    msg = db.session.get(EncryptedMessage, rv.get_json()['message_id'])
    assert msg.ciphertext == payload['ciphertext']
    assert msg.ephemeral_key == payload['ephemeral_key']
    assert Chat.query.get(chat.id).is_e2ee is True

    listing = client.get(f'/api/e2ee/messages/{chat.id}')
    assert listing.status_code == 200
    item = listing.get_json()[0]
    assert item['ciphertext'] == payload['ciphertext']
    assert 'plaintext' not in item


def test_send_rejects_missing_or_oversize_envelope(client, user1, user2):
    chat = _chat(user1, user2)
    assert login(client, 'alice', 'password123').status_code == 200
    csrf_json(client, '/api/e2ee/identity-key', {'public_key': _key()})

    assert csrf_json(client, '/api/e2ee/send', {
        'chat_id': chat.id,
        'ciphertext': base64.b64encode(b'c' * 48).decode(),
    }).status_code == 400
    assert csrf_json(client, '/api/e2ee/send', dict(
        _envelope(ciphertext=base64.b64encode(b'x' * (64 * 1024 + 1)).decode()),
        chat_id=chat.id,
    )).status_code == 400


def test_outsider_cannot_read_or_send(client, user1, user2):
    chat = _chat(user1, user2)
    outsider = User(username='eve', email='eve@test.com', role='default')
    outsider.set_password('password123')
    db.session.add(outsider)
    db.session.commit()

    assert login(client, 'eve', 'password123').status_code == 200
    assert client.get(f'/api/e2ee/messages/{chat.id}').status_code == 404
    assert csrf_json(client, '/api/e2ee/send', dict(_envelope(), chat_id=chat.id)).status_code == 404
