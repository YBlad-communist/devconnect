/*
 * DevConnect E2EE client (WebCrypto).
 *
 * Scheme: ephemeral ECDH P-256 + AES-256-GCM (ECIES-style).
 *   - every user publishes an ECDH public JWK as their identity key;
 *   - the sender generates a throwaway ECDH keypair per message, derives an
 *     AES key from (ephemeral private, recipient identity public) and sends
 *     only ciphertext + IV + ephemeral public key;
 *   - the recipient derives the same AES key from (identity private,
 *     ephemeral public) and decrypts locally.
 *
 * The private identity key never leaves the browser (IndexedDB). The server
 * stores only public keys and opaque ciphertext.
 *
 * Usage:
 *   <script src="/static/js/e2ee.js"></script>
 *   await DevConnectE2EE.ensureIdentity();
 *   await DevConnectE2EE.sendMessage(chatId, recipientId, 'hello');
 *   const plain = await DevConnectE2EE.decryptReceived(envelope);
 */
(function () {
  'use strict';

  const DB_NAME = 'devconnect-e2ee-v1';
  const STORE = 'keys';
  const CURVE = { name: 'ECDH', namedCurve: 'P-256' };
  const AES = { name: 'AES-GCM', length: 256 };
  const memory = new Map();
  let dbPromise = null;

  function openDb() {
    if (dbPromise) return dbPromise;
    dbPromise = new Promise((resolve, reject) => {
      if (!('indexedDB' in window)) return reject(new Error('IndexedDB unavailable'));
      const req = indexedDB.open(DB_NAME, 1);
      req.onupgradeneeded = () => req.result.createObjectStore(STORE);
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error);
    });
    return dbPromise;
  }

  async function idbGet(key) {
    try {
      const db = await openDb();
      return await new Promise((resolve, reject) => {
        const tx = db.transaction(STORE, 'readonly');
        const req = tx.objectStore(STORE).get(key);
        req.onsuccess = () => resolve(req.result);
        req.onerror = () => reject(req.error);
      });
    } catch (e) {
      return memory.get(key);
    }
  }

  async function idbPut(key, value) {
    memory.set(key, value);
    try {
      const db = await openDb();
      await new Promise((resolve, reject) => {
        const tx = db.transaction(STORE, 'readwrite');
        tx.objectStore(STORE).put(value, key);
        tx.oncomplete = () => resolve();
        tx.onerror = () => reject(tx.error);
      });
    } catch (e) {
      /* memory fallback already written */
    }
  }

  function csrfToken() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.content : '';
  }

  async function api(path, options) {
    const opts = options || {};
    const headers = { Accept: 'application/json' };
    if (opts.body !== undefined) headers['Content-Type'] = 'application/json';
    const csrf = csrfToken();
    if (csrf) headers['X-CSRFToken'] = csrf;
    const res = await fetch(path, {
      method: opts.method || 'GET',
      credentials: 'same-origin',
      headers,
      body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
    });
    let payload = null;
    try { payload = await res.json(); } catch (e) { /* empty body */ }
    if (!res.ok) {
      throw new Error((payload && payload.error) || ('HTTP ' + res.status));
    }
    return payload;
  }

  function toBase64(bytes) {
    let binary = '';
    bytes.forEach((b) => { binary += String.fromCharCode(b); });
    return btoa(binary);
  }

  function fromBase64(value) {
    const binary = atob(value);
    const out = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i++) out[i] = binary.charCodeAt(i);
    return out;
  }

  function randomId() {
    if (crypto.randomUUID) return crypto.randomUUID();
    return toBase64(crypto.getRandomValues(new Uint8Array(16)))
      .replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  }

  async function generateIdentity() {
    const pair = await crypto.subtle.generateKey(CURVE, true, ['deriveKey', 'deriveBits']);
    const publicJwk = await crypto.subtle.exportKey('jwk', pair.publicKey);
    const record = { privateKey: pair.privateKey, publicJwk };
    await idbPut('identity', record);
    await api('/api/e2ee/identity-key', {
      method: 'POST',
      body: { public_key: JSON.stringify(publicJwk) },
    });
    return record;
  }

  async function ensureIdentity() {
    const stored = await idbGet('identity');
    if (stored && stored.privateKey) return stored;
    return generateIdentity();
  }

  async function importPublicJwk(jwk) {
    return crypto.subtle.importKey('jwk', jwk, CURVE, false, []);
  }

  async function deriveAes(privateKey, publicJwk) {
    const publicKey = await importPublicJwk(publicJwk);
    return crypto.subtle.deriveKey(
      { name: 'ECDH', public: publicKey },
      privateKey,
      AES,
      false,
      ['encrypt', 'decrypt']
    );
  }

  async function getRecipientBundle(userId) {
    const bundle = await api('/api/e2ee/prekeys/' + encodeURIComponent(userId));
    return {
      identityKey: JSON.parse(bundle.identity_key),
      prekeys: (bundle.prekeys || []).map((p) => ({
        keyId: p.key_id,
        publicKey: JSON.parse(p.public_key),
      })),
    };
  }

  async function publishPrekeys(count) {
    const total = Math.max(1, Math.min(count || 10, 50));
    const used = new Set();
    const prekeys = [];
    for (let i = 0; i < total; i++) {
      const pair = await crypto.subtle.generateKey(CURVE, true, ['deriveKey', 'deriveBits']);
      const publicJwk = await crypto.subtle.exportKey('jwk', pair.publicKey);
      let keyId = crypto.getRandomValues(new Uint32Array(1))[0] & 0x7fffffff;
      while (used.has(keyId)) keyId = (keyId + 1) & 0x7fffffff;
      used.add(keyId);
      await idbPut('prekey:' + keyId, pair.privateKey);
      prekeys.push({ key_id: keyId, public_key: JSON.stringify(publicJwk) });
    }
    return api('/api/e2ee/prekeys', { method: 'POST', body: { prekeys } });
  }

  async function encryptFor(recipientJwk, plaintext) {
    const ephemeral = await crypto.subtle.generateKey(CURVE, true, ['deriveKey', 'deriveBits']);
    const aesKey = await deriveAes(ephemeral.privateKey, recipientJwk);
    const iv = crypto.getRandomValues(new Uint8Array(12));
    const encoded = new TextEncoder().encode(plaintext);
    const ciphertext = await crypto.subtle.encrypt({ name: 'AES-GCM', iv }, aesKey, encoded);
    const ephemeralPublic = await crypto.subtle.exportKey('jwk', ephemeral.publicKey);
    const salt = randomId();
    await idbPut('out:' + salt, { privateKey: ephemeral.privateKey, recipientJwk });
    return {
      ciphertext: toBase64(new Uint8Array(ciphertext)),
      nonce: toBase64(iv),
      ephemeral_key: JSON.stringify(ephemeralPublic),
      salt,
    };
  }

  async function decryptReceived(envelope) {
    const identity = await ensureIdentity();
    const ephemeralPublic = JSON.parse(envelope.ephemeral_key);
    const aesKey = await deriveAes(identity.privateKey, ephemeralPublic);
    const iv = fromBase64(envelope.nonce);
    const plaintext = await crypto.subtle.decrypt(
      { name: 'AES-GCM', iv },
      aesKey,
      fromBase64(envelope.ciphertext)
    );
    return new TextDecoder().decode(plaintext);
  }

  async function decryptSent(envelope) {
    const record = await idbGet('out:' + envelope.salt);
    if (!record) throw new Error('Ephemeral key for this sent message is not on this device');
    const aesKey = await deriveAes(record.privateKey, record.recipientJwk);
    const iv = fromBase64(envelope.nonce);
    const plaintext = await crypto.subtle.decrypt(
      { name: 'AES-GCM', iv },
      aesKey,
      fromBase64(envelope.ciphertext)
    );
    return new TextDecoder().decode(plaintext);
  }

  async function sendMessage(chatId, recipientId, plaintext) {
    const bundle = await getRecipientBundle(recipientId);
    const envelope = await encryptFor(bundle.identityKey, plaintext);
    return api('/api/e2ee/send', {
      method: 'POST',
      body: Object.assign({ chat_id: chatId }, envelope),
    });
  }

  async function getMessages(chatId, since) {
    const query = since ? ('?since=' + encodeURIComponent(since)) : '';
    return api('/api/e2ee/messages/' + encodeURIComponent(chatId) + query);
  }

  window.DevConnectE2EE = {
    ensureIdentity,
    publishPrekeys,
    getRecipientBundle,
    sendMessage,
    decryptReceived,
    decryptSent,
    getMessages,
  };
})();
