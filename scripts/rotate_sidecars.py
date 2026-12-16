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
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import production_db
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


def _remote_data_head(remote_url: str, *, env: dict[str, str] | None = None) -> str | None:
    out = production_db.command(
        ['git', 'ls-remote', '--heads', remote_url, 'refs/heads/data'],
        env=env,
    ).decode('utf-8').strip()
    return out.split()[0] if out else None


def publish_rotation(
    remote_url: str,
    source_commit: str,
    rotated_db_dir: str | Path,
    rotated_sidecars_dir: str | Path,
    *,
    env: dict[str, str] | None = None,
) -> str:
    """Commit rotated DB/sidecars strictly on top of `source_commit` and refuse concurrent overwrites."""
    if not re.fullmatch(r'(?:[0-9a-f]{40}|[0-9a-f]{64})', str(source_commit or '')):
        raise ValueError('Invalid source commit')
    db_src = Path(rotated_db_dir)
    sidecar_src = Path(rotated_sidecars_dir)
    if not (db_src / 'icourse-index.enc').is_file():
        raise ValueError('Rotated index file is missing')
    shards = sorted((db_src / 'shards').glob('*.db.gz.enc'))
    if not shards:
        raise ValueError('Rotated database contains no shards')

    if _remote_data_head(remote_url, env=env) != source_commit:
        raise RuntimeError('The data branch changed during rotation; refusing to overwrite it.')

    with tempfile.TemporaryDirectory() as tmp:
        deploy_dir = Path(tmp)
        production_db.command(['git', 'init', '-q', str(deploy_dir)], env=env)
        production_db.command(['git', 'fetch', '-q', '--depth=1', remote_url, source_commit], cwd=str(deploy_dir), env=env)
        production_db.command(['git', 'checkout', '-q', '-b', 'data', 'FETCH_HEAD'], cwd=str(deploy_dir), env=env)
        checked_out = production_db.command(['git', 'rev-parse', 'HEAD'], cwd=str(deploy_dir), env=env).decode().strip()
        if checked_out != source_commit:
            raise RuntimeError('Checked out commit does not match SOURCE_COMMIT')

        target_data = deploy_dir / 'data'
        if target_data.exists():
            shutil.rmtree(target_data)
        (target_data / 'shards').mkdir(parents=True, exist_ok=True)
        shutil.copy2(db_src / 'icourse-index.enc', target_data / 'icourse-index.enc')
        for shard in shards:
            shutil.copy2(shard, target_data / 'shards' / shard.name)

        production_db.command(['git', 'add', '-A', 'data/'], cwd=str(deploy_dir), env=env)
        for rel in SIDECAR_PATHS:
            src = sidecar_src / rel
            if src.is_file():
                dst = deploy_dir / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                production_db.command(['git', 'add', rel], cwd=str(deploy_dir), env=env)

        diff = subprocess.run(
            ['git', 'diff', '--cached', '--quiet'],
            cwd=str(deploy_dir),
            env=env,
        )
        if diff.returncode == 0:
            raise RuntimeError('Rotation produced no encrypted changes.')

        production_db.command(
            [
                'git',
                '-c', 'user.name=github-actions[bot]',
                '-c', 'user.email=41898282+github-actions[bot]@users.noreply.github.com',
                'commit', '-q', '-m', 'chore: rotate database encryption key',
            ],
            cwd=str(deploy_dir),
            env=env,
        )
        committed = production_db.command(['git', 'rev-parse', 'HEAD'], cwd=str(deploy_dir), env=env).decode().strip()

        if _remote_data_head(remote_url, env=env) != source_commit:
            raise RuntimeError('The data branch changed during rotation; refusing to overwrite it.')
        production_db.command(['git', 'push', remote_url, 'HEAD:refs/heads/data'], cwd=str(deploy_dir), env=env)
        return committed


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
    if len(args) == 4 and args[0] == 'publish':
        repo = os.environ['GITHUB_REPOSITORY']
        url = f'https://github.com/{repo}.git'
        publish_rotation(url, args[1], args[2], args[3], env=production_db.auth_env())
        return 0
    print(
        'usage: rotate_sidecars.py verify-current <dir> | rotate <src_dir> <dst_dir> | '
        'publish <source_commit> <rotated_db_dir> <rotated_sidecars_dir>',
        file=sys.stderr,
    )
    return 2


if __name__ == '__main__':
    raise SystemExit(main())
