"""Validation for end-to-end encrypted payloads.

The server never receives private keys and never attempts decryption: these
helpers only check that a client-supplied key/envelope is well formed and
bounded, so a malicious client cannot store megabytes of garbage or smuggle a
private key into the database.
"""

import base64
import binascii
import json
import re

MAX_IDENTITY_KEY_CHARS = 4096
MAX_PREKEYS = 100
MAX_CIPHERTEXT_BYTES = 64 * 1024
MAX_CIPHERTEXT_CHARS = 96 * 1024
MAX_NONCE_BYTES = 32
MAX_SALT_CHARS = 128

_B64_CHARS = re.compile(r'^[A-Za-z0-9+/_-]+={0,2}$')
_HEX_CHARS = re.compile(r'^[0-9a-fA-F]+$')
_SALT_CHARS = re.compile(r'^[A-Za-z0-9_.:-]*$')
_PRIVATE_JWK_FIELD = 'd'


def _decode_b64(value, max_chars):
    """Decode standard or URL-safe base64, returning None on any error."""
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw or len(raw) > max_chars or not _B64_CHARS.fullmatch(raw):
        return None
    padded = raw + '=' * (-len(raw) % 4)
    try:
        return base64.b64decode(padded, validate=True)
    except (binascii.Error, ValueError):
        pass
    try:
        return base64.urlsafe_b64decode(padded)
    except (binascii.Error, ValueError):
        return None


def _parse_public_jwk(value):
    """Accept an EC/OKP public JWK; strip any private ``d`` field."""
    try:
        jwk = json.loads(value) if isinstance(value, str) else value
    except (TypeError, ValueError):
        return None
    if not isinstance(jwk, dict):
        return None
    if jwk.get('kty') not in ('EC', 'OKP'):
        return None
    if not isinstance(jwk.get('crv'), str) or not isinstance(jwk.get('x'), str):
        return None
    raw_x = _decode_b64(jwk['x'], 1024)
    if not raw_x or not 16 <= len(raw_x) <= 512:
        return None
    public = {k: v for k, v in jwk.items() if k != _PRIVATE_JWK_FIELD}
    return public


def normalize_public_key(value):
    """Return a canonical public key string, or None when invalid.

    Supports either a base64-encoded raw public key (X25519, 32 bytes) or a
    JWK JSON object (WebCrypto ECDH P-256). Private material is always dropped.
    """
    if not isinstance(value, str):
        return None
    candidate = value.strip()
    if not candidate:
        return None
    if candidate.startswith('{'):
        jwk = _parse_public_jwk(candidate)
        if not jwk:
            return None
        return json.dumps(jwk, separators=(',', ':'), sort_keys=True)
    raw = _decode_b64(candidate, MAX_IDENTITY_KEY_CHARS)
    if raw and 16 <= len(raw) <= 512:
        return candidate
    return None


def validate_prekey(key_id, public_key):
    """Return ``(key_id, normalized_key)`` or None."""
    if isinstance(key_id, bool) or not isinstance(key_id, int):
        return None
    if not 0 <= key_id <= 2 ** 31 - 1:
        return None
    normalized = normalize_public_key(public_key)
    if not normalized:
        return None
    return key_id, normalized


def _decode_nonce(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not 8 <= len(value) <= 128:
        return None
    raw = _decode_b64(value, 128)
    if raw and 8 <= len(raw) <= MAX_NONCE_BYTES:
        return raw
    if _HEX_CHARS.fullmatch(value) and len(value) % 2 == 0:
        try:
            raw = bytes.fromhex(value)
        except ValueError:
            raw = b''
        if 8 <= len(raw) <= MAX_NONCE_BYTES:
            return raw
    return None


def validate_envelope(data):
    """Validate an encrypted message envelope.

    Returns ``(normalized_envelope, error)``. Ciphertext and nonce must be
    decodable; the plaintext is never present and cannot be recovered here.
    """
    if not isinstance(data, dict):
        return None, 'JSON object required'

    ciphertext = data.get('ciphertext')
    raw_ct = _decode_b64(ciphertext, MAX_CIPHERTEXT_CHARS)
    if not raw_ct or not 16 <= len(raw_ct) <= MAX_CIPHERTEXT_BYTES:
        return None, 'ciphertext must be 16 bytes .. 64 KiB of base64'

    nonce = data.get('nonce')
    if _decode_nonce(nonce) is None:
        return None, 'nonce must be 8..32 bytes (base64 or hex)'

    ephemeral_key = normalize_public_key(data.get('ephemeral_key'))
    if not ephemeral_key:
        return None, 'ephemeral_key must be a base64 key or public JWK'

    salt = data.get('salt') or ''
    if not isinstance(salt, str) or len(salt) > MAX_SALT_CHARS or not _SALT_CHARS.fullmatch(salt):
        return None, 'salt must be at most 128 URL-safe characters'

    return {
        'ciphertext': ciphertext.strip(),
        'nonce': nonce.strip(),
        'ephemeral_key': ephemeral_key,
        'salt': salt.strip(),
    }, None
