// AES-256-GCM with PBKDF2-SHA256. Read older OpenSSL CBC envelopes for migration.

window.ICS = window.ICS || {};

var GCM_MAGIC = new TextEncoder().encode("ICSGCM01");
var NEW_ITERATIONS = 100000;
var LEGACY_ITERATIONS = 10000;

function _checkWebCrypto() {
  if (!window.crypto || !window.crypto.subtle) {
    throw new Error(
      "Web Crypto API is not available. Please access this page via HTTPS (GitHub Pages) or http://localhost. " +
      "Current protocol: " + location.protocol + " host: " + location.host
    );
  }
}

async function _sha256Hex(text) {
  _checkWebCrypto();
  var bytes = new TextEncoder().encode(text);
  var digest = await window.crypto.subtle.digest("SHA-256", bytes);
  var arr = new Uint8Array(digest);
  return Array.from(arr).map(function (b) {
    return b.toString(16).padStart(2, "0");
  }).join("");
}

async function _deriveKeyAndIV(password, salt, iterations) {
  _checkWebCrypto();
  var enc = new TextEncoder();
  var baseKey = await window.crypto.subtle.importKey(
    "raw", enc.encode(password), "PBKDF2", false, ["deriveBits"]
  );
  var bits = await window.crypto.subtle.deriveBits(
    { name: "PBKDF2", salt: salt, iterations: iterations, hash: "SHA-256" },
    baseKey, 48 * 8
  );
  var key = await window.crypto.subtle.importKey(
    "raw", bits.slice(0, 32), { name: "AES-CBC" }, false, ["decrypt"]
  );
  return { key: key, iv: new Uint8Array(bits.slice(32, 48)) };
}

async function _gcmKey(password, salt, iterations, operation) {
  var baseKey = await window.crypto.subtle.importKey(
    "raw", new TextEncoder().encode(password), "PBKDF2", false, ["deriveKey"]
  );
  return window.crypto.subtle.deriveKey(
    { name: "PBKDF2", salt, iterations, hash: "SHA-256" },
    baseKey, { name: "AES-GCM", length: 256 }, false, [operation]
  );
}

function _gcmParams(iv, context = "") {
  return { name: "AES-GCM", iv, tagLength: 128,
    additionalData: new TextEncoder().encode("ICSGCM01" + context) };
}

function _isAuthenticated(bytes) {
  return GCM_MAGIC.every((byte, index) => byte === bytes[index]);
}

async function _icsDecrypt(encryptedBytes, password, iterations, requireAuthenticated = false, context = "") {
  iterations = iterations || NEW_ITERATIONS;
  _checkWebCrypto();
  if (_isAuthenticated(encryptedBytes)) {
    if (encryptedBytes.length < 52) throw new Error("Truncated authenticated envelope");
    var key = await _gcmKey(password, encryptedBytes.slice(8, 24), iterations, "decrypt");
    return new Uint8Array(await window.crypto.subtle.decrypt(
      _gcmParams(encryptedBytes.slice(24, 36), context), key, encryptedBytes.slice(36)
    ));
  }
  if (requireAuthenticated || context) throw new Error("Expected an authenticated envelope");
  var headerStr = new TextDecoder().decode(encryptedBytes.slice(0, 8));
  if (headerStr !== "Salted__") {
    throw new Error("Invalid file: missing OpenSSL 'Salted__' header");
  }
  var salt = encryptedBytes.slice(8, 16);
  var ciphertext = encryptedBytes.slice(16);
  var derived = await _deriveKeyAndIV(password, salt, iterations);
  var plainBuffer = await window.crypto.subtle.decrypt(
    { name: "AES-CBC", iv: derived.iv }, derived.key, ciphertext
  );
  return new Uint8Array(plainBuffer);
}

async function _icsEncrypt(plainBytes, password, iterations, context = "") {
  _checkWebCrypto();
  var salt = window.crypto.getRandomValues(new Uint8Array(16));
  var nonce = window.crypto.getRandomValues(new Uint8Array(12));
  var key = await _gcmKey(password, salt, iterations || NEW_ITERATIONS, "encrypt");
  var ciphertext = new Uint8Array(await window.crypto.subtle.encrypt(
    _gcmParams(nonce, context), key, plainBytes
  ));
  var result = new Uint8Array(36 + ciphertext.length);
  result.set(GCM_MAGIC, 0);
  result.set(salt, 8);
  result.set(nonce, 24);
  result.set(ciphertext, 36);
  return result;
}

async function _icsBuildPasswordV2(secrets) {
  return await _sha256Hex("ICSv2:" + secrets.stuid + ":" + secrets.uispsw);
}

function _icsBuildPasswordLegacy(secrets) {
  return secrets.stuid + secrets.uispsw +
         (secrets.dashscope || "") + (secrets.smtp || "");
}

function _icsBuildStoragePassword(secrets) {
  var value = String((secrets && secrets.dbkey) || "").trim();
  if (value.length < 32) {
    throw new Error("DB_ENCRYPTION_KEY must contain at least 32 characters.");
  }
  return value;
}

/* Plaintext sanity validators — mirrors src/crypto_box.py. AES-CBC + PKCS7
   has a ~1/256 chance of accepting a wrong key (the last byte happens to be
   0x01).  Pass one of these to decryptWithFallback so the wrong-key case
   gets rejected and the next key is tried instead of propagating garbage. */
function _icsIsSqlite(pt) {
  if (!pt || pt.length < 16) return false;
  var prefix = "SQLite format 3";
  for (var i = 0; i < prefix.length; i++) {
    if (pt[i] !== prefix.charCodeAt(i)) return false;
  }
  return pt[15] === 0;
}

function _icsIsGzip(pt) {
  return !!pt && pt.length >= 2 && pt[0] === 0x1F && pt[1] === 0x8B;
}

function _icsIsJsonObj(pt) {
  if (!pt) return false;
  for (var i = 0; i < pt.length; i++) {
    var c = pt[i];
    if (c === 0x20 || c === 0x09 || c === 0x0A || c === 0x0D) continue;
    return c === 0x7B || c === 0x5B; // '{' or '['
  }
  return false;
}

async function _icsDecryptWithFallback(encryptedBytes, secrets, validate) {
  try {
    var pwV2 = await _icsBuildPasswordV2(secrets);
    var ptV2 = await _icsDecrypt(encryptedBytes, pwV2, NEW_ITERATIONS);
    if (!validate || validate(ptV2)) {
      return { data: ptV2, version: "v2" };
    }
  } catch (e) {
    if (_isAuthenticated(encryptedBytes)) throw e;
  }
  if (_isAuthenticated(encryptedBytes)) throw new Error("Invalid authenticated plaintext");
  var pwLegacy = _icsBuildPasswordLegacy(secrets);
  var ptLegacy = await _icsDecrypt(encryptedBytes, pwLegacy, LEGACY_ITERATIONS);
  if (validate && !validate(ptLegacy)) {
    throw new Error(
      "Decryption produced bytes that did not pass plaintext validation. " +
      "Wrong credentials?"
    );
  }
  return { data: ptLegacy, version: "legacy" };
}

window.ICS.crypto = {
  decrypt: _icsDecrypt,
  encrypt: _icsEncrypt,
  isAuthenticated: _isAuthenticated,
  buildPassword: _icsBuildPasswordV2,
  buildPasswordV2: _icsBuildPasswordV2,
  buildPasswordLegacy: _icsBuildPasswordLegacy,
  buildStoragePassword: _icsBuildStoragePassword,
  decryptWithFallback: _icsDecryptWithFallback,
  isSqlite: _icsIsSqlite,
  isGzip: _icsIsGzip,
  isJsonObj: _icsIsJsonObj,
  NEW_ITERATIONS: NEW_ITERATIONS,
  LEGACY_ITERATIONS: LEGACY_ITERATIONS,
};
