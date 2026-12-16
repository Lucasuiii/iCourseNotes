"""Fail-closed encrypted storage and optimistic, forward-only pilot publication."""
from __future__ import annotations
import base64
from contextlib import closing, contextmanager
import errno
import gzip
import hashlib
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
from scripts.validate_db import validate_database
from src.data.database import Database


def command(args, *, cwd=None, env=None, input=None, timeout=None):
    if timeout is None:
        timeout = 600 if list(args[:2]) == ['git', 'push'] else 180
    options = {'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {}
    return subprocess.run(args, cwd=cwd, env=env, input=input, check=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, **options).stdout


def read_command(args, *, cwd=None, env=None, attempts=3, sleep=time.sleep):
    """Network reads only (ls-remote/fetch): a brief outage, e.g. right after waking, is retried."""
    for attempt in range(attempts):
        try:
            return command(args, cwd=cwd, env=env)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            if attempt == attempts-1:
                raise
            sleep(5*3**attempt)


def auth_env():
    env = dict(os.environ)
    token = os.environ.get('GH_TOKEN', '')
    if token:
        env.update(GIT_CONFIG_COUNT='1', GIT_CONFIG_KEY_0='http.https://github.com/.extraheader',
                   GIT_CONFIG_VALUE_0='AUTHORIZATION: basic '+base64.b64encode(('x-access-token:'+token).encode()).decode())
    return env


def snapshot(db, path):
    """Back up through SQLite, including committed WAL pages."""
    path = Path(path)
    if path.exists():
        path.unlink()
    with db._lock, closing(sqlite3.connect(path)) as target:
        db.conn.backup(target)
        target.commit()
    validate_database(str(path))
    return path.read_bytes()


def lecture_snapshot(db, path, course_id, sub_id):
    snapshot(db, path)
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute('PRAGMA foreign_keys=ON')
        conn.execute('DELETE FROM ppt_pages WHERE sub_id != ?', (str(sub_id),))
        conn.execute('DELETE FROM lectures WHERE sub_id != ?', (str(sub_id),))
        conn.execute('DELETE FROM courses WHERE course_id != ?', (str(course_id),))
        conn.execute('DELETE FROM all_courses')
        from src.pipeline.history_refresh import scope_keys
        allowed = scope_keys(str(course_id), str(sub_id))
        conn.execute('DELETE FROM meta WHERE key NOT IN (?, ?, ?, ?)', allowed)
    # DELETE leaves the full catalog's free pages in every single-lecture
    # snapshot. Compact before encryption so failure batches do not multiply
    # the original database size (16 x 32 MiB exceeded the bundle limit).
    with closing(sqlite3.connect(path)) as conn:
        conn.execute('VACUUM')
    validate_database(str(path))
    return Path(path).read_bytes()


def data_revision(*, read=None):
    """Resolve the current data branch, distinguishing an absent ref from a failed read."""
    read = read or read_command
    url = 'https://github.com/' + os.environ['GITHUB_REPOSITORY'] + '.git'
    refs = read(['git', 'ls-remote', '--heads', url, 'refs/heads/data'], env=auth_env()).decode().strip()
    return refs.split()[0] if refs else None


def load_remote(destination):
    """Confirm absence or decode the exact existing data commit; never reset on errors."""
    return load_data_revision(destination, data_revision())


_DEFAULT_LOAD_REMOTE = load_remote


def _cache_lock(path: Path):
    """Cross-platform exclusive lock protecting shared bare Git cache mutations."""
    @contextmanager
    def _locked():
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            if os.name == 'nt':
                import msvcrt
                while True:
                    try:
                        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                        break
                    except OSError as exc:
                        if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                            raise
                        time.sleep(0.05)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)
    return _locked()


def _git_cache_path(url: str) -> Path | None:
    if os.environ.get('ICOURSE_DISABLE_GIT_CACHE') == '1':
        return None
    explicit = os.environ.get('ICOURSE_GIT_CACHE_DIR')
    if explicit:
        base = Path(explicit)
    elif not url.startswith(('https://', 'http://', 'ssh://', 'git@')):
        return None
    elif os.environ.get('ICOURSE_STATE'):
        base = Path(os.environ['ICOURSE_STATE']) / 'git-cache'
    elif os.environ.get('GITHUB_ACTIONS') == 'true':
        return None
    elif os.name == 'nt':
        base = Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData' / 'Local') / 'iCourseNotes' / 'git-cache'
    else:
        base = Path(os.environ.get('XDG_CACHE_HOME') or Path.home() / '.cache') / 'icoursenotes' / 'git-cache'
    if os.name != 'nt':
        base.mkdir(parents=True, exist_ok=True, mode=0o700)
        base.chmod(0o700)
    else:
        base.mkdir(parents=True, exist_ok=True)
    return base / (hashlib.sha256(url.encode('utf-8')).hexdigest()[:16] + '.git')


def _rmtree_force(path: Path) -> None:
    """Remove a Git directory tree, clearing Windows read-only object attributes."""
    def _clear_readonly(func, target, _exc):
        try:
            os.chmod(target, stat.S_IWRITE | stat.S_IREAD)
            func(target)
        except OSError:
            pass

    if not path.exists():
        return
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_clear_readonly)
    else:
        shutil.rmtree(path, onerror=_clear_readonly)


def _init_cache_repo(cache_repo: Path, cmd_fn) -> None:
    if os.name != 'nt':
        cache_repo.mkdir(parents=True, exist_ok=True, mode=0o700)
        cache_repo.chmod(0o700)
    else:
        cache_repo.mkdir(parents=True, exist_ok=True)
    cmd_fn(['git', 'init', '--bare', '-q', str(cache_repo)])
    cmd_fn(['git', 'config', 'gc.auto', '0'], cwd=str(cache_repo))


def _ensure_cache_revision(cache_repo: Path, url: str, revision: str, *, read_fn, cmd_fn, env) -> None:
    with _cache_lock(cache_repo.with_suffix('.lock')):
        try:
            if not (cache_repo / 'HEAD').is_file():
                raise ValueError('missing cache HEAD')
            cmd_fn(['git', 'rev-parse', '--git-dir'], cwd=str(cache_repo))
        except (OSError, ValueError, subprocess.CalledProcessError):
            _rmtree_force(cache_repo)
            _init_cache_repo(cache_repo, cmd_fn)
        try:
            cmd_fn(['git', 'cat-file', '-e', f'{revision}^{{commit}}'], cwd=str(cache_repo))
            return
        except subprocess.CalledProcessError:
            pass
        try:
            read_fn(['git', 'fetch', '-q', '--depth=1', url, f'+{revision}:refs/heads/cached'],
                    cwd=str(cache_repo), env=env)
        except subprocess.CalledProcessError:
            # Recover automatically from corrupted cache metadata/shallow state on non-timeout errors.
            _rmtree_force(cache_repo)
            _init_cache_repo(cache_repo, cmd_fn)
            read_fn(['git', 'fetch', '-q', '--depth=1', url, f'+{revision}:refs/heads/cached'],
                    cwd=str(cache_repo), env=env)


def checkout_revision(url: str, revision: str | None, checkout, *, branch: str = 'data',
                      cmd=None, read=None, env=None) -> None:
    """Materialize a writable branch checkout, reusing the local bare Git cache when enabled."""
    cmd_fn = cmd or command
    read_fn = read or cmd_fn
    env = auth_env() if env is None else env
    checkout = Path(checkout)
    if not revision:
        cmd_fn(['git', 'init', '-q', str(checkout)])
        cmd_fn(['git', 'checkout', '-q', '-b', branch], cwd=str(checkout))
        return
    cache_repo = _git_cache_path(url)
    if cache_repo is not None:
        try:
            _ensure_cache_revision(cache_repo, url, revision, read_fn=read_fn, cmd_fn=cmd_fn, env=env)
            cmd_fn(['git', 'init', '-q', str(checkout)])
            (checkout / '.git' / 'objects' / 'info' / 'alternates').write_bytes(
                ((cache_repo / 'objects').resolve().as_posix() + '\n').encode('utf-8')
            )
            shallow = cache_repo / 'shallow'
            if shallow.is_file():
                shallow_lines = set(shallow.read_text(encoding='utf-8', errors='ignore').splitlines())
                if revision in shallow_lines:
                    (checkout / '.git' / 'shallow').write_bytes((revision + '\n').encode('utf-8'))
            cmd_fn(['git', 'update-ref', f'refs/heads/{branch}', revision], cwd=str(checkout))
            cmd_fn(['git', 'checkout', '-q', '-f', branch], cwd=str(checkout))
            return
        except subprocess.TimeoutExpired:
            raise
        except (OSError, subprocess.CalledProcessError):
            _rmtree_force(checkout)
    cmd_fn(['git', 'init', '-q', str(checkout)])
    read_fn(['git', 'fetch', '-q', '--depth=1', url, revision], cwd=str(checkout), env=env)
    cmd_fn(['git', 'checkout', '-q', '-b', branch, 'FETCH_HEAD'], cwd=str(checkout))


def _read_blobs_batch(repo_dir: Path, ref: str, paths: list[str], *, cmd_fn) -> dict[str, bytes]:
    """Read multiple blobs from Git in bounded batch calls instead of one subprocess per shard."""
    result: dict[str, bytes] = {}
    for start in range(0, len(paths), 16):
        chunk = paths[start:start + 16]
        payload = ''.join(f'{ref}:{p}\n' for p in chunk).encode('utf-8')
        raw = cmd_fn(['git', 'cat-file', '--batch'], cwd=str(repo_dir), input=payload)
        pos = 0
        for item in chunk:
            nl = raw.find(b'\n', pos)
            if nl < 0:
                raise ValueError(f'Malformed cat-file header for {item}')
            header = raw[pos:nl].decode('utf-8', errors='replace').split(' ')
            if len(header) != 3 or header[1] != 'blob':
                raise ValueError(f'Missing blob {item} in {ref}')
            size = int(header[2])
            pos = nl + 1
            if pos + size + 1 > len(raw):
                raise ValueError(f'Truncated cat-file blob for {item}')
            result[item] = raw[pos:pos + size]
            pos += size + 1
    return result


def _prepare_revision_repo(tmp: str, url: str, revision: str, *, read, env) -> tuple[Path, str]:
    cache_repo = _git_cache_path(url)
    if cache_repo is not None:
        try:
            _ensure_cache_revision(cache_repo, url, revision, read_fn=read, cmd_fn=command, env=env)
            return cache_repo, revision
        except subprocess.TimeoutExpired:
            raise
        except (OSError, subprocess.CalledProcessError):
            _rmtree_force(cache_repo)
    command(['git', 'init', '-q', tmp])
    read(['git', 'fetch', '-q', '--depth=1', url, revision], cwd=tmp, env=env)
    return Path(tmp), 'FETCH_HEAD'


def _data_tree_sha(repo_dir: Path, ref: str) -> str | None:
    out = command(['git', 'ls-tree', ref, '--', 'data'], cwd=str(repo_dir)).decode().strip()
    if not out:
        return None
    parts = out.split()
    return parts[2] if len(parts) >= 3 else None


def _materialize_data_db(repo_dir: Path, ref: str, tmp: str, destination: Path) -> None:
    paths = command(['git', 'ls-tree', '-r', '--name-only', ref, '--', 'data/'], cwd=str(repo_dir)).decode().splitlines()
    if 'data/icourse-index.enc' in paths:
        from src.data.sharder import load_index, reassemble_database
        storage = Path(tmp)/'storage'; (storage/'shards').mkdir(parents=True)
        wanted = ['data/icourse-index.enc'] + [item for item in paths if item.startswith('data/shards/')]
        blobs = _read_blobs_batch(repo_dir, ref, wanted, cmd_fn=command)
        index = storage/'icourse-index.enc'
        index.write_bytes(blobs['data/icourse-index.enc'])
        for item in wanted[1:]:
            (storage/'shards'/Path(item).name).write_bytes(blobs[item])
        password = os.environ['DB_ENCRYPTION_KEY']
        reassemble_database(load_index(index, password), storage/'shards', destination, password)
    else:
        name = next((n for n in ('data/icourse.db.gz.enc', 'data/icourse.db.enc') if n in paths), None)
        if not name:
            raise ValueError('Existing data branch has no recognized database')
        blob = Path(tmp)/'legacy.enc'
        blob.write_bytes(_read_blobs_batch(repo_dir, ref, [name], cmd_fn=command)[name])
        passwords = [(os.environ['DB_ENCRYPTION_KEY'], True)]
        legacy = ((os.environ.get('STUID') or os.environ.get('StuId', ''))
                  +(os.environ.get('UISPSW') or os.environ.get('UISPsw', ''))
                  +os.environ.get('DASHSCOPE_API_KEY', '')+os.environ.get('SMTP_PASSWORD', ''))
        if legacy:
            passwords.append((legacy, False))
        for password, modern in passwords:
            try:
                args = ['openssl', 'enc', '-aes-256-cbc', '-d', '-pbkdf2']
                if modern: args += ['-iter', '100000']
                raw = command(args+['-in', str(blob), '-pass', 'stdin'], input=(password+'\n').encode())
                destination.write_bytes(gzip.decompress(raw) if '.gz.' in name else raw)
                validate_database(str(destination))
                break
            except (subprocess.CalledProcessError, ValueError, sqlite3.DatabaseError, OSError):
                destination.unlink(missing_ok=True)
        else:
            raise ValueError('Existing database could not be decoded')


def load_data_revision(destination, revision, *, read=None):
    """Decode a previously resolved revision without consulting the moving branch again."""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if revision is None:
        db = Database(str(destination))
        db.conn.close()
        return None
    read = read or read_command
    url = 'https://github.com/' + os.environ['GITHUB_REPOSITORY'] + '.git'
    env = auth_env()
    with tempfile.TemporaryDirectory() as tmp:
        repo_dir, ref = _prepare_revision_repo(tmp, url, revision, read=read, env=env)
        _materialize_data_db(repo_dir, ref, tmp, destination)
    validate_database(str(destination))
    return revision


def load_remote_if_changed(destination, *, current_revision=None, current_data_tree=None, read=None):
    """Skip shard decryption when the commit or `data/` tree SHA matches the cached snapshot."""
    revision = data_revision(read=read)
    if revision is None:
        if current_revision is None and current_data_tree == 'EMPTY':
            return {'revision': None, 'data_tree': 'EMPTY', 'changed': False}
        load_data_revision(destination, None, read=read)
        return {'revision': None, 'data_tree': 'EMPTY', 'changed': True}
    if current_revision is not None and revision == current_revision and current_data_tree is not None:
        return {'revision': revision, 'data_tree': current_data_tree, 'changed': False}

    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    read = read or read_command
    url = 'https://github.com/' + os.environ['GITHUB_REPOSITORY'] + '.git'
    env = auth_env()
    with tempfile.TemporaryDirectory() as tmp:
        repo_dir, ref = _prepare_revision_repo(tmp, url, revision, read=read, env=env)
        data_tree = _data_tree_sha(repo_dir, ref)
        if data_tree is not None and current_data_tree is not None and data_tree == current_data_tree:
            return {'revision': revision, 'data_tree': data_tree, 'changed': False}
        _materialize_data_db(repo_dir, ref, tmp, destination)
    validate_database(str(destination))
    return {'revision': revision, 'data_tree': data_tree, 'changed': True}


def merge_lecture(delta, remote, course_id, sub_id):
    """Preserve newer histories, tombstones and mail receipts; advance this lesson only."""
    from scripts.merge_db import merge_delta
    validate_database(str(delta)); validate_database(str(remote))
    with closing(sqlite3.connect(delta)) as local, local, closing(sqlite3.connect(remote)) as target:
        local.row_factory = target.row_factory = sqlite3.Row
        rows = local.execute('SELECT * FROM lectures').fetchall()
        if len(rows) != 1 or str(rows[0]['sub_id']) != str(sub_id) or str(rows[0]['course_id']) != str(course_id):
            raise ValueError('Publication delta crosses the selected lecture scope')
        if any(str(r[0]) != str(course_id) for r in local.execute('SELECT course_id FROM courses')):
            raise ValueError('Publication delta crosses course scope')
        if any(str(r[0]) != str(sub_id) for r in local.execute('SELECT sub_id FROM ppt_pages')):
            raise ValueError('Publication delta crosses PPT scope')
        from src.pipeline.history_refresh import scope_keys
        if any(r[0] not in scope_keys(str(course_id), str(sub_id))
               for r in local.execute('SELECT key FROM meta')):
            raise ValueError('Publication delta crosses checkpoint scope')
        previous = target.execute('SELECT * FROM lectures WHERE sub_id=?', (str(sub_id),)).fetchone()
        if previous and str(previous['course_id']) != str(course_id):
            raise ValueError('Remote lecture belongs to another course')
        protected = bool(previous and (previous['summary'] or previous['processed_at'] or previous['deleted_at']
                         or (previous['retry_generation'] or 0) > (rows[0]['retry_generation'] or 0)))
        if protected:
            # Copy protected row so the existing additive merger cannot replace
            # a newer published summary with an earlier worker snapshot.
            previous = dict(previous)
            if previous['summary'] == rows[0]['summary'] and not previous['deleted_at']:
                previous['emailed_at'] = previous['emailed_at'] or rows[0]['emailed_at']
                previous['failure_notified_at'] = previous['failure_notified_at'] or rows[0]['failure_notified_at']
            names = list(previous); assignments = ','.join('"'+n+'"=?' for n in names)
            local.execute('UPDATE lectures SET '+assignments+' WHERE sub_id=?', [previous[n] for n in names]+[str(sub_id)])
            local.execute('DELETE FROM meta'); local.execute('DELETE FROM ppt_pages')
    merge_delta(str(delta), str(remote))
    if not protected:
        with closing(sqlite3.connect(remote)) as conn, conn:
            conn.execute('ATTACH DATABASE ? AS delta', (str(delta),))
            conn.execute('''UPDATE ppt_pages SET text=d.text, ocr_status=d.ocr_status,
                         ocr_at=d.ocr_at, dhash=d.dhash FROM delta.ppt_pages d
                         WHERE ppt_pages.sub_id=d.sub_id AND ppt_pages.page_num=d.page_num
                         AND ppt_pages.ocr_status IN ('pending','failed') AND d.ocr_status!='pending'
                         AND NOT EXISTS (SELECT 1 FROM lectures l WHERE l.sub_id=d.sub_id AND l.deleted_at IS NOT NULL)''')
            for key, value in conn.execute('SELECT key,value FROM delta.meta').fetchall():
                if key in ('qwen_pipeline:'+str(sub_id), 'summary_figures:'+str(sub_id), 'summary_review:'+str(sub_id)):
                    conn.execute('INSERT OR REPLACE INTO meta(key,value) VALUES (?,?)', (key, value))
    validate_database(str(remote))


def publish(delta, course_id=None, sub_id=None, *, baseline_check=None):
    """Normal fast-forward pushes only; on conflict refresh and reapply the scoped delta."""
    def merge(merged, revision):
        if baseline_check is not None:
            baseline_check(merged)
        # merge_lecture may protect/migrate its source: retry against a fresh copy.
        local = merged.with_name('delta.db')
        shutil.copyfile(delta, local)
        if course_id is None:
            from scripts.merge_db import merge_delta
            with closing(sqlite3.connect(local)) as conn:
                if any(conn.execute('SELECT COUNT(*) FROM '+t).fetchone()[0]
                       for t in ('courses', 'lectures', 'ppt_pages')):
                    raise ValueError('Catalog delta contains classroom state')
            merge_delta(str(local), str(merged))
        else:
            merge_lecture(local, merged, course_id, sub_id)
        return True

    update_remote(merge)


def update_remote(update, *, message='chore: publish encrypted Qwen lecture result', verify=False):
    """Apply a database change to the current head, repeating only on confirmed races."""
    from src.data.sharder import replace_shards
    from scripts.parallel_courses import bundle_key
    bundle_key(os.environ['DB_ENCRYPTION_KEY'])
    url = 'https://github.com/'+os.environ['GITHUB_REPOSITORY']+'.git'
    for attempt in range(8):
        with tempfile.TemporaryDirectory(prefix='icourse-publish-') as tmp:
            tmp = Path(tmp); merged = tmp/'merged.db'
            revision = load_remote(merged)
            if not update(merged, revision):
                return revision
            checkout = tmp/'checkout'
            checkout_revision(url, revision, checkout, branch='data', cmd=command, read=read_command, env=auth_env())
            key = os.environ['DB_ENCRYPTION_KEY']
            data = checkout/'data'
            replace_shards(merged, data, key)
            if verify:
                from src.data.sharder import load_index, reassemble_database
                from scripts.verify_db_equivalence import verify_equivalent
                restored = tmp/'restored.db'
                reassemble_database(load_index(data/'icourse-index.enc', key), data/'shards', restored, key)
                verify_equivalent(str(merged), str(restored))
            command(['git', 'add', '-A', 'data'], cwd=checkout)
            if not command(['git', 'diff', '--cached', '--name-only'], cwd=checkout).strip():
                return revision
            command(['git', '-c', 'user.name=github-actions[bot]', '-c',
                     'user.email=41898282+github-actions[bot]@users.noreply.github.com',
                     'commit', '-q', '-m', message], cwd=checkout)
            committed = command(['git', 'rev-parse', 'HEAD'], cwd=checkout).decode().strip()
            try:
                command(['git', 'push', url, 'HEAD:refs/heads/data'], cwd=checkout, env=auth_env())
                return committed
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
                # Reconcile remote state so a timeout or race after landing never replays or falsely fails.
                current = command(['git', 'ls-remote', '--heads', url, 'refs/heads/data'], env=auth_env()).decode().strip()
                current = current.split()[0] if current else None
                if current == committed:
                    return committed
                if isinstance(error, subprocess.TimeoutExpired) or current == revision or (revision and not current):
                    raise
        time.sleep(min(2**attempt, 10))
    raise RuntimeError('Publication conflict retry budget exhausted; encrypted delta retained')
