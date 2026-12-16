#!/usr/bin/env python3
"""Rotate encryption keys for authenticated sidecar files on the data branch.

Sidecars (`annotations/annotations.enc` and `metadata/titles.enc`) share
`DB_ENCRYPTION_KEY` with the sharded SQLite database and bind their path as AAD.
Key rotation must re-encrypt every present sidecar with its original AAD and
verify content equivalence with the new key before publishing atomically.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.local_history import annotation_sync, title_sync
from src.data.crypto_box import decrypt, encrypt

SIDECAR_PATHS = (annotation_sync.PATH, title_sync.PATH)


def _validate_key(key: str, name: str) -> str:
    if not isinstance(key, str) or len(key) < 32:
        raise ValueError(f'{name} must contain at least 32 characters')
    return key


def _validate_sidecar(blob: bytes, *, path: str, key: str) -> tuple[bytes, dict]:
    if len(blob) > annotation_sync.LIMIT:
        raise ValueError(f'{path} exceeds size limit')
    plain = decrypt(blob, key, aad=path.encode('utf-8'), require_authenticated=True)
    if path == annotation_sync.PATH:
        doc = annotation_sync.decode(blob, key)
    elif path == title_sync.PATH:
        doc = json.loads(plain.decode('utf-8'))
        if not isinstance(doc, dict) or doc.get('schema') != 1 or not isinstance(doc.get('items'), dict):
            raise ValueError('Invalid titles schema')
        for item in doc['items'].values():
            if not isinstance(item, dict):
                raise ValueError('Invalid title record')
    else:
        raise ValueError(f'Unsupported sidecar path: {path}')
    return plain, doc


def rotate_sidecar_blob(blob: bytes, *, path: str, current_key: str, new_key: str) -> bytes:
    """Re-encrypt one sidecar with `new_key`, preserving its path AAD and verifying content."""
    if path not in SIDECAR_PATHS:
        raise ValueError(f'Unsupported sidecar path: {path}')
    _validate_key(current_key, 'DB_ENCRYPTION_KEY')
    _validate_key(new_key, 'NEW_DB_ENCRYPTION_KEY')
    if current_key == new_key:
        raise ValueError('Current and new encryption keys must differ')

    plain, doc = _validate_sidecar(blob, path=path, key=current_key)
    rotated = encrypt(plain, new_key, aad=path.encode('utf-8'))
    if len(rotated) > annotation_sync.LIMIT:
        raise ValueError(f'Rotated {path} exceeds size limit')

    verified_plain, verified_doc = _validate_sidecar(rotated, path=path, key=new_key)
    if verified_plain != plain or verified_doc != doc:
        raise ValueError(f'Rotated {path} failed equivalence verification')
    try:
        decrypt(rotated, current_key, aad=path.encode('utf-8'), require_authenticated=True)
    except ValueError:
        pass
    else:
        raise ValueError(f'Rotated {path} remained decryptable with old key')
    try:
        decrypt(rotated, new_key, aad=b'', require_authenticated=True)
    except ValueError:
        pass
    else:
        raise ValueError(f'Rotated {path} did not bind AAD')
    return rotated


def verify_sidecars(input_dir: str | Path, key: str) -> list[str]:
    """Validate every present sidecar under `input_dir` using `key`."""
    _validate_key(key, 'DB_ENCRYPTION_KEY')
    base = Path(input_dir)
    verified: list[str] = []
    for rel in SIDECAR_PATHS:
        target = base / rel
        if not target.is_file():
            continue
        _validate_sidecar(target.read_bytes(), path=rel, key=key)
        verified.append(rel)
    return verified


def rotate_sidecars(
    input_dir: str | Path,
    output_dir: str | Path,
    *,
    current_key: str,
    new_key: str,
) -> list[str]:
    """Rotate every present sidecar under `input_dir` into `output_dir`."""
    src_root = Path(input_dir)
    dst_root = Path(output_dir)
    rotated_paths: list[str] = []
    for rel in SIDECAR_PATHS:
        src = src_root / rel
        if not src.is_file():
            continue
        rotated = rotate_sidecar_blob(
            src.read_bytes(),
            path=rel,
            current_key=current_key,
            new_key=new_key,
        )
        dst = dst_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(rotated)
        rotated_paths.append(rel)
    return rotated_paths


def main() -> int:
    args = sys.argv[1:]
    if len(args) == 2 and args[0] == 'verify-current':
        key = os.environ.get('DB_ENCRYPTION_KEY', '')
        verified = verify_sidecars(args[1], key)
        print(f'Verified {len(verified)} sidecar(s): {", ".join(verified) or "none"}')
        return 0
    if len(args) == 3 and args[0] == 'rotate':
        current_key = os.environ.get('CURRENT_KEY') or os.environ.get('DB_ENCRYPTION_KEY', '')
        new_key = os.environ.get('NEW_DB_ENCRYPTION_KEY', '')
        rotated = rotate_sidecars(args[1], args[2], current_key=current_key, new_key=new_key)
        print(f'Rotated and verified {len(rotated)} sidecar(s): {", ".join(rotated) or "none"}')
        return 0
    print('usage: rotate_sidecars.py verify-current <dir> | rotate <src_dir> <dst_dir>', file=sys.stderr)
    return 2


if __name__ == '__main__':
    raise SystemExit(main())
