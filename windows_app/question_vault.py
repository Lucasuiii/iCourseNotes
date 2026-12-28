"""Encrypted per-workspace history vault for Windows side questions."""
from __future__ import annotations

from contextlib import contextmanager
import errno
import hashlib
import json
import math
import os
from pathlib import Path
import threading
import time
from typing import Any, Iterator

from src.runtime.files import atomic, private_dir
from windows_app.settings import ClientError, Settings

VAULT_DIR_NAME = 'side-questions'
VAULT_FILE_NAME = 'history.enc'
VAULT_LOCK_NAME = 'history.lock'
MAGIC = b'ISQ1'
NONCE_BYTES = 12
TAG_BYTES = 16
MIN_PAYLOAD_BYTES = len(MAGIC) + NONCE_BYTES + TAG_BYTES
MAX_VAULT_BYTES = 32 * 1024 * 1024
VERSION_CONTEXT = b'icoursenotes-windows-question-vault-v1'
DEFAULT_TITLE = '新对话'
DEFAULT_SCOPE = 'library'
_LOCK_TIMEOUT_SECONDS = 5.0

_STR_FIELDS = ('noteID', 'title', 'draft', 'scope')
_OPT_STR_FIELDS = ('contextID', 'nativeSession')
_LIST_FIELDS = ('sources', 'turns', 'extras')
_BOOL_FIELDS = ('archived', 'explicitlyCreated', 'transcript', 'annotations', 'figures', 'web')


class QuestionVaultError(ClientError):
    """Safe error raised when side-question history cannot be loaded or saved."""


def _workspace_identity(root: Path) -> str:
    return os.path.normcase(str(root.resolve()))


def _derive_key(local_key: Any, workspace_id: str) -> bytes:
    if not isinstance(local_key, str):
        raise QuestionVaultError('工作区密钥无效，无法访问对话历史。')
    try:
        raw_key = bytes.fromhex(local_key)
    except ValueError:
        raise QuestionVaultError('工作区密钥无效，无法访问对话历史。') from None
    if len(raw_key) != 32:
        raise QuestionVaultError('工作区密钥无效，无法访问对话历史。')
    return hashlib.sha256(
        VERSION_CONTEXT + b'\0' + raw_key + b'\0' + workspace_id.encode('utf-8')
    ).digest()


def _aad(workspace_id: str) -> bytes:
    return MAGIC + b'\0' + VERSION_CONTEXT + b'\0' + workspace_id.encode('utf-8')


def _digest(data: bytes) -> bytes:
    return hashlib.sha256(data).digest()


def _validate_item_id(item: dict[str, Any], field_name: str) -> None:
    if 'id' in item and (not isinstance(item['id'], str) or not item['id']):
        raise QuestionVaultError(f'{field_name} 的 id 必须为非空字符串。')


def _validate_thread(thread: Any) -> dict[str, Any]:
    if not isinstance(thread, dict):
        raise QuestionVaultError('对话记录格式无效。')
    _validate_item_id(thread, '对话')
    if 'updated' in thread:
        updated = thread['updated']
        if isinstance(updated, bool) or not isinstance(updated, (int, float)) or not math.isfinite(updated):
            raise QuestionVaultError('对话更新时间格式无效。')
    for field in _STR_FIELDS:
        if field in thread and not isinstance(thread[field], str):
            raise QuestionVaultError('对话文本字段格式无效。')
    for field in _OPT_STR_FIELDS:
        if field in thread and thread[field] is not None and not isinstance(thread[field], str):
            raise QuestionVaultError('对话引用字段格式无效。')
    for field in _LIST_FIELDS:
        if field in thread and not isinstance(thread[field], list):
            raise QuestionVaultError('对话列表字段格式无效。')
    for field in _BOOL_FIELDS:
        if field in thread and not isinstance(thread[field], bool):
            raise QuestionVaultError('对话状态字段格式无效。')
    for source in thread.get('sources', ()):
        if not isinstance(source, dict):
            raise QuestionVaultError('对话引用格式无效。')
        _validate_item_id(source, '引用')
    for turn in thread.get('turns', ()):
        if not isinstance(turn, dict):
            raise QuestionVaultError('对话消息格式无效。')
        _validate_item_id(turn, '消息')
        for ref_key in ('sources', 'references'):
            refs = turn.get(ref_key)
            if refs is not None:
                if not isinstance(refs, list):
                    raise QuestionVaultError('对话引用列表格式无效。')
                for ref in refs:
                    if not isinstance(ref, dict):
                        raise QuestionVaultError('对话引用格式无效。')
                    _validate_item_id(ref, '引用')
    for extra in thread.get('extras', ()):
        if not isinstance(extra, str):
            raise QuestionVaultError('对话补充笔记格式无效。')
    return thread


def has_content(thread: dict[str, Any]) -> bool:
    """Match Swift SQThread.hasContent to drop blank unstarted drafts."""
    note_id = thread.get('noteID', '')
    context_id = thread.get('contextID')
    draft = thread.get('draft', '')
    title = thread.get('title', DEFAULT_TITLE)
    scope = thread.get('scope', DEFAULT_SCOPE)
    return bool(
        thread.get('turns')
        or thread.get('sources')
        or (isinstance(draft, str) and draft.strip())
        or title != DEFAULT_TITLE
        or thread.get('extras')
        or (context_id is not None and context_id != note_id)
        or scope != DEFAULT_SCOPE
        or thread.get('transcript')
        or thread.get('annotations')
        or thread.get('figures')
        or thread.get('web')
    )


def _normalize_threads(threads: Any) -> list[dict[str, Any]]:
    if not isinstance(threads, list):
        raise QuestionVaultError('对话历史必须为列表。')
    result: list[dict[str, Any]] = []
    for item in threads:
        thread = _validate_thread(item)
        if has_content(thread):
            result.append(thread)
    return result


class QuestionVault:
    """Per-workspace authenticated-encrypted store for side-question threads."""

    def __init__(self, workspace: Path | str):
        self.root = Path(workspace).expanduser()
        self.directory = self.root / VAULT_DIR_NAME
        self.path = self.directory / VAULT_FILE_NAME
        self.lock_path = self.directory / VAULT_LOCK_NAME
        self._settings_path = self.root / 'settings.private'
        self._thread_lock = threading.Lock()
        self._unlocked = False
        self._revision: bytes | None = None

    def _check_no_symlinks(self) -> None:
        for candidate in (self.root, self.directory, self.path, self.lock_path, self._settings_path):
            if candidate.is_symlink():
                raise QuestionVaultError('对话存储路径不能为符号链接。')

    def _workspace_key(self, *, create_settings: bool) -> tuple[bytes, str]:
        if not self._settings_path.exists():
            if not create_settings:
                raise QuestionVaultError('找不到工作区密钥，原对话文件已保留。')
        try:
            settings = Settings(self.root)
            loaded = settings.load()
        except ClientError as exc:
            raise QuestionVaultError(str(exc)) from None
        except (OSError, ValueError):
            raise QuestionVaultError('无法读取工作区密钥，原对话文件已保留。') from None
        workspace_id = _workspace_identity(self.root)
        return _derive_key(loaded.get('local_key'), workspace_id), workspace_id

    @contextmanager
    def _file_lock(self) -> Iterator[None]:
        self._check_no_symlinks()
        flags = os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0)
        try:
            fd = os.open(self.lock_path, flags, 0o600)
        except OSError:
            raise QuestionVaultError('无法锁定对话存储文件。') from None
        locked = False
        try:
            if os.name == 'nt':
                import msvcrt

                deadline = time.monotonic() + _LOCK_TIMEOUT_SECONDS
                while True:
                    try:
                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                        locked = True
                        break
                    except OSError as exc:
                        if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                            raise
                        if time.monotonic() >= deadline:
                            raise QuestionVaultError('对话存储正被其他进程占用。') from None
                        time.sleep(0.02)
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_EX)
                locked = True
            yield
        except QuestionVaultError:
            raise
        except OSError:
            raise QuestionVaultError('无法访问对话存储锁。') from None
        finally:
            if locked and os.name == 'nt':
                import msvcrt

                try:
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            os.close(fd)

    def _read_ciphertext(self) -> bytes | None:
        self._check_no_symlinks()
        try:
            stat = self.path.stat()
        except FileNotFoundError:
            return None
        except OSError:
            raise QuestionVaultError('无法读取对话文件。') from None
        if stat.st_size > MAX_VAULT_BYTES:
            raise QuestionVaultError('对话文件超出大小限制，原文件已保留。')
        try:
            return self.path.read_bytes()
        except OSError:
            raise QuestionVaultError('无法读取对话文件。') from None

    def _decrypt(self, payload: bytes, key: bytes, workspace_id: str) -> list[dict[str, Any]]:
        if len(payload) < MIN_PAYLOAD_BYTES or not payload.startswith(MAGIC):
            raise QuestionVaultError('无法解密对话记录，原文件已保留。')
        from cryptography.exceptions import InvalidTag
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        nonce_start = len(MAGIC)
        nonce_end = nonce_start + NONCE_BYTES
        nonce = payload[nonce_start:nonce_end]
        ciphertext = payload[nonce_end:]
        try:
            plaintext = AESGCM(key).decrypt(nonce, ciphertext, _aad(workspace_id))
        except (InvalidTag, ValueError):
            raise QuestionVaultError('无法解密对话记录，请确认原工作区和 Windows 用户。原文件已保留。') from None
        try:
            decoded = json.loads(plaintext.decode('utf-8'))
        except (UnicodeDecodeError, ValueError):
            raise QuestionVaultError('对话记录内容损坏，原文件已保留。') from None
        return _normalize_threads(decoded)

    def _encrypt(self, threads: list[dict[str, Any]], key: bytes, workspace_id: str) -> bytes:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        try:
            plaintext = json.dumps(
                threads, ensure_ascii=False, separators=(',', ':'), allow_nan=False
            ).encode('utf-8')
        except (TypeError, ValueError):
            raise QuestionVaultError('对话记录无法序列化。') from None
        nonce = os.urandom(NONCE_BYTES)
        ciphertext = AESGCM(key).encrypt(nonce, plaintext, _aad(workspace_id))
        payload = MAGIC + nonce + ciphertext
        if len(payload) > MAX_VAULT_BYTES:
            raise QuestionVaultError('对话记录超出大小限制。')
        return payload

    def _load_locked(self) -> list[dict[str, Any]]:
        self._unlocked = False
        self._check_no_symlinks()
        if not self.path.exists():
            self._revision = None
            self._unlocked = True
            return []
        with self._file_lock():
            payload = self._read_ciphertext()
            if payload is None:
                self._revision = None
                self._unlocked = True
                return []
            key, workspace_id = self._workspace_key(create_settings=False)
            threads = self._decrypt(payload, key, workspace_id)
            self._revision = _digest(payload)
            self._unlocked = True
            return threads

    def load(self) -> list[dict[str, Any]]:
        """Decrypt and return non-empty threads, keeping the file intact on failure."""
        with self._thread_lock:
            return self._load_locked()

    def save(self, threads: list[dict[str, Any]]) -> None:
        """Filter empty drafts and atomically persist encrypted threads."""
        cleaned = _normalize_threads(threads)
        with self._thread_lock:
            self._check_no_symlinks()
            if not self._unlocked:
                self._load_locked()
            if not cleaned and not self.path.exists():
                return
            try:
                private_dir(self.directory)
            except (OSError, ValueError):
                raise QuestionVaultError('无法创建对话存储目录。') from None
            with self._file_lock():
                disk = self._read_ciphertext()
                disk_revision = _digest(disk) if disk is not None else None
                if disk_revision != self._revision:
                    raise QuestionVaultError('对话文件已被更改，未覆盖磁盘记录。')
                key, workspace_id = self._workspace_key(create_settings=disk is None)
                payload = self._encrypt(cleaned, key, workspace_id)
                try:
                    atomic(self.path, payload)
                except (OSError, ValueError):
                    raise QuestionVaultError('对话记录保存失败，原文件已保留。') from None
                self._revision = _digest(payload)
                self._unlocked = True
