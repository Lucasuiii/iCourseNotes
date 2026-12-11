"""AES-256-GCM storage envelope with read compatibility for OpenSSL AES-CBC.

GCM layout: 8-byte version magic, 16-byte random PBKDF2 salt, 12-byte
random nonce, ciphertext and 16-byte authentication tag. The magic and any
caller-supplied context are authenticated as associated data.
"""

from __future__ import annotations

import hashlib
import os
from typing import Callable

from Crypto.Cipher import AES
from Crypto.Hash import SHA256
from Crypto.Protocol.KDF import PBKDF2
from Crypto.Util.Padding import unpad

GCM_MAGIC = b"ICSGCM01"
GCM_SALT_SIZE = 16
NONCE_SIZE = 12
TAG_SIZE = 16
CBC_MAGIC = b"Salted__"
CBC_SALT_SIZE = 8
KEY_SIZE = 32
IV_SIZE = 16
KEY_IV_SIZE = KEY_SIZE + IV_SIZE  # 48
NEW_ITERATIONS = 100_000
LEGACY_ITERATIONS = 10_000


# ── Plaintext sanity validators ────────────────────────────────────────
# AES-CBC + PKCS7 has a ~1/256 chance of accepting a wrong key (the last
# byte of the garbled plaintext happens to be 0x01).  Without a sanity
# check the random bytes get propagated downstream and either crash with
# an unhelpful error or, worse, malfunction silently.  Pass one of these
# to ``decrypt_with_fallback(validate=...)`` to reject false positives so
# the next key is tried instead.

def is_sqlite(pt: bytes) -> bool:
    """Legacy single-file uncompressed sqlite db."""
    return len(pt) >= 16 and pt[:16] == b"SQLite format 3" + bytes([0])


def is_gzip(pt: bytes) -> bool:
    """Gzipped sqlite (legacy compressed db, or a decrypted shard)."""
    return len(pt) >= 2 and pt[:2] == bytes([0x1F, 0x8B])


def is_json_obj(pt: bytes) -> bool:
    """Encrypted index plaintext is a JSON object/array."""
    s = pt.lstrip()
    return bool(s) and s[:1] in (b"{", b"[")


def derive_new_password(stuid: str, uispsw: str) -> str:
    """Derive the v2 password string from stuid + uispsw.

    Stable, deterministic, 64 hex chars. Used as the input to PBKDF2.
    """
    raw = f"ICSv2:{stuid}:{uispsw}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def derive_legacy_password(stuid: str, uispsw: str,
                           dashscope: str, smtp: str) -> str:
    """Derive the legacy password string (4 concatenated env values)."""
    return f"{stuid}{uispsw}{dashscope}{smtp}"


def _derive_key_iv(password: str, salt: bytes,
                   iterations: int) -> tuple[bytes, bytes]:
    keyiv = PBKDF2(
        password.encode("utf-8"),
        salt,
        dkLen=KEY_IV_SIZE,
        count=iterations,
        hmac_hash_module=SHA256,
    )
    return keyiv[:KEY_SIZE], keyiv[KEY_SIZE:]


def _gcm_cipher(password: str, salt: bytes, nonce: bytes, iterations: int, aad: bytes):
    key = PBKDF2(password.encode("utf-8"), salt, dkLen=KEY_SIZE,
                 count=iterations, hmac_hash_module=SHA256)
    return AES.new(key, AES.MODE_GCM, nonce=nonce, mac_len=TAG_SIZE).update(GCM_MAGIC + aad)


def encrypt(plaintext: bytes, password: str, iterations: int = NEW_ITERATIONS,
            *, aad: bytes = b"") -> bytes:
    salt = os.urandom(GCM_SALT_SIZE)
    nonce = os.urandom(NONCE_SIZE)
    ciphertext, tag = _gcm_cipher(password, salt, nonce, iterations, aad).encrypt_and_digest(plaintext)
    return GCM_MAGIC + salt + nonce + ciphertext + tag


def decrypt(blob: bytes, password: str, iterations: int = NEW_ITERATIONS,
            *, aad: bytes = b"", require_authenticated: bool = False) -> bytes:
    if blob.startswith(GCM_MAGIC):
        salt_end = len(GCM_MAGIC) + GCM_SALT_SIZE
        nonce_end = salt_end + NONCE_SIZE
        if len(blob) < nonce_end + TAG_SIZE:
            raise ValueError("Truncated authenticated envelope")
        cipher = _gcm_cipher(password, blob[len(GCM_MAGIC):salt_end],
                             blob[salt_end:nonce_end], iterations, aad)
        return cipher.decrypt_and_verify(blob[nonce_end:-TAG_SIZE], blob[-TAG_SIZE:])

    salt_end = len(CBC_MAGIC) + CBC_SALT_SIZE
    if (aad or require_authenticated or not blob.startswith(CBC_MAGIC)
            or len(blob) < salt_end + AES.block_size):
        raise ValueError("Unexpected encryption envelope")
    key, iv = _derive_key_iv(password, blob[len(CBC_MAGIC):salt_end], iterations)
    return unpad(AES.new(key, AES.MODE_CBC, iv).decrypt(blob[salt_end:]), AES.block_size)


def decrypt_with_fallback(blob: bytes, *, stuid: str, uispsw: str,
                          dashscope: str = "",
                          smtp: str = "",
                          validate: Callable[[bytes], bool] | None = None,
                          ) -> tuple[bytes, str]:
    """Try v2 password first, fall back to legacy.

    Returns (plaintext, version_used) where version_used is "v2" or "legacy".
    Caller can use the version to decide whether to re-encrypt with the new key.

    If ``validate`` is given, the decrypted plaintext must satisfy
    ``validate(pt) -> True``; otherwise the v2 attempt is rejected and the
    legacy key is tried.  If the legacy key also fails validation, raises
    ValueError.  Without a validator a wrong key has ~1/256 chance of
    decrypting to garbage with valid PKCS7 padding — the validator catches
    that case using a magic-byte check.

    Raises ValueError if neither password produces a valid plaintext.
    """
    new_pw = derive_new_password(stuid, uispsw)
    try:
        pt = decrypt(blob, new_pw, NEW_ITERATIONS)
        if validate is None or validate(pt):
            return pt, "v2"
    except ValueError:
        if blob.startswith(GCM_MAGIC):
            raise
    if blob.startswith(GCM_MAGIC):
        raise ValueError("Authenticated plaintext did not pass validation")
    legacy_pw = derive_legacy_password(stuid, uispsw, dashscope, smtp)
    pt = decrypt(blob, legacy_pw, LEGACY_ITERATIONS)
    if validate is not None and not validate(pt):
        raise ValueError(
            "decryption produced bytes that did not pass plaintext validation"
        )
    return pt, "legacy"
