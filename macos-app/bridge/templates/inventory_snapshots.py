"""Encrypted, incremental storage for immutable inventory snapshots."""
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import zlib

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from scripts.local_history.storage import Store, atomic, private_dir

CHUNK_SIZE = 4096
DIRECTORY = 'inventory-snapshots'
REFERENCE = 'inventory-snapshot.json'
LEGACY = 'inventory-baseline.db.enc'


def _seal(cipher, content, purpose):
    nonce = os.urandom(12)
    return nonce+cipher.encrypt(nonce,zlib.compress(content,level=1),purpose)


def _open(cipher, sealed, purpose):
    return zlib.decompress(cipher.decrypt(sealed[:12],sealed[12:],purpose))


def _cipher(password):
    return AESGCM(sha256(b'icourse-inventory-snapshots-v1\0'+password.encode()).digest())


def _database(state):
    directory = private_dir(Path(state)/DIRECTORY)
    path = directory/'snapshots.sqlite'
    if path.is_symlink():
        raise ValueError('Inventory storage must not be a symlink')
    return path


def _store(path, cipher, raw, identity):
    fd = os.open(path,os.O_CREAT|os.O_WRONLY|os.O_NOFOLLOW,0o600)
    os.close(fd)
    with closing(sqlite3.connect(path,timeout=45)) as db:
        db.execute('pragma page_size=16384')
        db.execute('pragma synchronous=full')
        with db:
            db.execute('begin immediate')
            db.execute('create table if not exists blocks (id blob primary key, payload blob not null) without rowid')
            db.execute('create table if not exists snapshots (id blob primary key, manifest blob not null) without rowid')
            if db.execute('select 1 from snapshots where id=?',(identity,)).fetchone():
                return 0

            chunks = {}
            ordered = []
            for start in range(0,len(raw),CHUNK_SIZE):
                chunk = raw[start:start+CHUNK_SIZE]
                digest = sha256(chunk).digest()
                chunks.setdefault(digest,chunk)
                ordered.append(digest)
            existing = set()
            ids = list(chunks)
            # Keep below SQLite's limit even on older system builds.
            for start in range(0,len(ids),500):
                batch = ids[start:start+500]
                params = ','.join('?' for _ in batch)
                existing.update(row[0] for row in db.execute(f'select id from blocks where id in ({params})',batch))
            pending = [(digest,_seal(cipher,chunks[digest],b'block:'+digest))
                       for digest in ids if digest not in existing]
            db.executemany('insert into blocks values (?,?)',pending)
            manifest = _seal(cipher,b''.join(ordered),b'snapshot:'+identity)
            db.execute('insert into snapshots values (?,?)',(identity,manifest))
            return len(pending)


def _restore(path, cipher, identity):
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=45)) as db:
        row = db.execute('select manifest from snapshots where id=?',(identity,)).fetchone()
        if not row:
            raise ValueError('Inventory snapshot is missing')
        manifest = _open(cipher,row[0],b'snapshot:'+identity)
        if not manifest or len(manifest)%32:
            raise ValueError('Invalid inventory snapshot manifest')
        raw = bytearray()
        for start in range(0,len(manifest),32):
            digest = manifest[start:start+32]
            row = db.execute('select payload from blocks where id=?',(digest,)).fetchone()
            if not row:
                raise ValueError('Inventory snapshot block is missing')
            raw.extend(_open(cipher,row[0],b'block:'+digest))
    if sha256(raw).digest()!=identity:
        raise ValueError('Inventory snapshot content changed')
    return bytes(raw)


def save_snapshot(reference_path, state, password, raw, revision):
    if not raw.startswith(b'SQLite format 3\0'):
        raise ValueError('Invalid SQLite inventory snapshot')
    identity = sha256(raw).digest()
    path = _database(state)
    cipher = _cipher(password)
    new_blocks = _store(path,cipher,raw,identity)
    if _restore(path,cipher,identity)!=raw:
        raise ValueError('Inventory snapshot readback changed')
    reference = {'schema':1,'sha256':identity.hex(),'revision':revision}
    atomic(Path(reference_path),json.dumps(reference).encode())
    return new_blocks


def read_snapshot(reference, state, password, revision):
    record = json.loads(reference.read_text())
    identity = record.get('sha256')
    if record.get('schema')!=1 or not re.fullmatch('[0-9a-f]{64}',identity or ''):
        raise ValueError('Invalid inventory snapshot reference')
    if record['revision']!=revision:
        raise ValueError('Inventory snapshot reference belongs to another revision')
    return _restore(_database(state),_cipher(password),bytes.fromhex(identity))


def save_inventory(control, state, password, raw, revision):
    return save_snapshot(Path(control)/REFERENCE,state,password,raw,revision)


def read_inventory(control, state, password):
    """Load either a shared reference or a frozen scan from the old app."""
    control = Path(control)
    reference = control/REFERENCE
    if not reference.exists():
        return Store(control/'recovery',password).read_bytes(LEGACY)
    inventory = json.loads((control/'inventory.json').read_text())
    return read_snapshot(reference,state,password,inventory['baseline_revision'])
