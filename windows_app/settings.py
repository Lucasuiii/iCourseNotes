"""Windows desktop settings, encrypted with current-user DPAPI on Windows."""
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys

from scripts.local_history.storage import atomic, private_dir
from src.runtime.local_setup import DATABASE_KEY, ENV_FIELDS, TEXT_PROVIDER_KEYS, parse_env, validate_input


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REPOSITORY = 'Lucasuiii/iCourseNotes'
DEFAULT_VAD = ROOT / 'assets/models/silero_vad.onnx'


class ClientError(RuntimeError):
    """Safe to display, without command output or service response bodies."""


def default_workspace():
    home = os.environ.get('LOCALAPPDATA')
    return Path(home) / 'iCourseNotes' if home else Path.home() / '.icoursenotes-windows'


def worker_executable():
    executable = Path(sys.executable)
    if os.name == 'nt' and executable.name.lower() == 'pythonw.exe':
        return executable.with_name('python.exe')
    return executable


def _project_file(root, name):
    """An explicitly selected project can contribute files inside its own directory."""
    path = (root / name).resolve()
    if not path.is_relative_to(root):
        raise ValueError('configuration path leaves project')
    if not path.is_file() or path.stat().st_size > 256*1024:
        raise ValueError('unreadable configuration file')
    return path


def _read_project(root):
    config = root/'.local-history-refresh/settings.json'
    values = {}
    options = {}
    defaults = [name for name in ('.env', '.env.local', '.local-history-refresh/app-setup.env') if (root/name).is_file()]
    if config.is_file():
        options = json.loads(_project_file(root, '.local-history-refresh/settings.json').read_text(encoding='utf-8-sig'))
        if not isinstance(options, dict) or not isinstance(options.get('env_files', defaults), list):
            raise ValueError('invalid project settings')
    for name in options.get('env_files', defaults):
        values.update(parse_env(_project_file(root, name).read_text(encoding='utf-8-sig')))
    if options.get('key_file'):
        values[DATABASE_KEY] = _project_file(root, options['key_file']).read_text(encoding='utf-8-sig').strip()
    for old, new in (('StuId', 'STUID'), ('UISPsw', 'UISPSW')):
        if old in values and not values.get(new):
            values[new] = values[old]
    imported = {name: values[name] for name in (*ENV_FIELDS, DATABASE_KEY, 'GITHUB_REPOSITORY') if values.get(name)}
    if values.get('DOUBAO_ASR_ENABLED', '').strip().lower() in ('1', 'true', 'yes'):
        imported['DOUBAO_ASR_ENABLED'] = True
    if values.get('AGY_ENABLED', '').strip().lower() in ('1', 'true', 'yes', 'on'):
        imported['AGY_ENABLED'] = True
    return imported


def suggested_project():
    bases = [Path.home(), Path.home()/'Documents']
    bases.extend(Path(value)/'Documents' for name in ('OneDrive', 'OneDriveConsumer', 'OneDriveCommercial')
                 if (value := os.environ.get(name)))
    paths = [ROOT, *(base/'iCourseNotes' for base in bases)]
    for path in paths:
        if (path/'.env.local').is_file() or (path/'.local-history-refresh/settings.json').is_file():
            return str(path)
    return None


def _encode(raw):
    if os.name == 'nt':
        import win32crypt
        return win32crypt.CryptProtectData(raw, 'iCourseNotes', None, None, None, 1)
    return raw


def _decode(blob):
    if os.name == 'nt':
        import win32crypt
        return win32crypt.CryptUnprotectData(blob, None, None, None, 1)[1]
    return blob


class Settings:
    def __init__(self, workspace):
        self.root = private_dir(workspace)
        self.path = self.root / 'settings.private'
        if not self.path.exists():
            blob = _encode(json.dumps({'local_key': secrets.token_hex(32), 'values': {}}).encode())
            # Publish an already complete file without overwriting a concurrently created key.
            from tempfile import TemporaryDirectory
            with TemporaryDirectory(dir=self.root) as staging:
                prepared = Path(staging) / 'settings.private'
                atomic(prepared, blob)
                try:
                    os.link(prepared, self.path)
                except FileExistsError:
                    pass

    def load(self):
        if self.path.is_symlink() or (os.name != 'nt' and self.path.stat().st_mode & 0o077):
            raise ClientError('无法读取本机私密设置。')
        try:
            return json.loads(_decode(self.path.read_bytes()))
        except Exception:
            raise ClientError('无法解开本机私密设置。请使用原 Windows 用户。') from None

    def save(self, payload, *, prompts=None):
        if not isinstance(payload, dict):
            raise ClientError('设置格式错误。')
        fields = dict(payload)
        ai = fields.pop('ai_profiles', None)
        workspace_mode = fields.pop('workspace_mode', None)
        if workspace_mode not in (None, 'personal', 'project'):
            raise ClientError('工作区模式无效。')
        mode = fields.pop('local_course_mode', None)
        if mode not in (None, 'follow', 'custom'):
            raise ClientError('本地订阅方式无效。')
        clear = mode == 'custom' and fields.get('COURSE_IDS') == ''
        if clear:
            fields.pop('COURSE_IDS')
        repository = fields.pop('GITHUB_REPOSITORY', '')
        if not isinstance(repository, str):
            raise ClientError('GitHub 仓库格式应为 owner/repo。')
        repository = repository.strip()
        if repository and (not re.fullmatch(r'[A-Za-z0-9-]{1,39}/[A-Za-z0-9_.-]{1,100}', repository)
                           or repository.rsplit('/', 1)[-1] in ('.', '..')):
            raise ClientError('GitHub 仓库格式应为 owner/repo。')
        try:
            changed = validate_input(fields)
        except ValueError as error:
            messages = {'invalid_otp_seed': '请输入验证器的 Base32 密钥。', 'database_key_too_short': '数据库密钥至少需要 32 个字符。',
                        'invalid_courses': '课程 ID 应为数字，使用英文逗号分隔。',
                        'invalid_agy_model': '请选择支持的 Antigravity 模型档位。'}
            raise ClientError(messages.get(str(error), '请核对设置中的输入。')) from None
        current = self.load()
        if ai is not None:
            from windows_app.ai_services import profiles
            current['ai'] = profiles(ai, current.get('ai', {}))
        previous = current['values']
        if previous.get(DATABASE_KEY) and changed.get(DATABASE_KEY, previous[DATABASE_KEY]) != previous[DATABASE_KEY]:
            raise ClientError('当前工作区已关联笔记库。切换数据库密钥请使用新的工作区。')
        updated = previous | changed
        if mode:
            current['local_course_mode'] = mode
        if workspace_mode:
            current['workspace_mode'] = workspace_mode
        if clear:
            updated.pop('COURSE_IDS', None)
        if fields.get('model') == '':
            updated.pop('model', None)
        if repository and repository != previous.get('GITHUB_REPOSITORY', DEFAULT_REPOSITORY):
            if previous.get(DATABASE_KEY):
                raise ClientError('当前工作区已关联笔记库。切换仓库请使用新的工作区。')
            updated['GITHUB_REPOSITORY'] = repository
        if updated.get('DOUBAO_ASR_ENABLED') == 'true' and not updated.get('DOUBAO_ASR_API_KEY'):
            raise ClientError('启用豆包时需要填写豆包 API 密钥。')
        for name in ('model', 'vad_model'):
            if name not in changed:
                continue
            path = Path(changed[name])
            usable = (path.is_dir() and (path / 'config.json').is_file() and any(path.glob('*.safetensors'))
                      if name == 'model' else path.is_file())
            if not path.is_absolute() or not usable:
                raise ClientError('请选择完整的 Qwen 权重目录或有效的 Silero VAD 文件。')
        encoded = _encode(json.dumps(dict(current, values=updated), ensure_ascii=False).encode())
        if prompts is None:
            atomic(self.path, encoded)
            return

        from src.ai import summary_prompts
        try:
            summary_prompts.normalize_config(prompts)
        except ValueError as error:
            raise ClientError(str(error)) from None
        original = self.path.read_bytes()
        atomic(self.path, encoded)
        try:
            summary_prompts.save_config(prompts)
        except Exception as error:
            try:
                atomic(self.path, original)
            except (ValueError, OSError):
                raise ClientError('摘要风格保存失败，原设置未能恢复，请重新检查设置。') from None
            raise ClientError('摘要风格保存失败，已恢复原设置。') from error

    def update_cloud(self, repo, ids):
        current = self.load()
        if repo != self.repository(current['values']) or not re.fullmatch(r'[A-Za-z0-9-]+/[A-Za-z0-9_.-]+', repo):
            raise ClientError('请先保存并确认同步仓库。')
        if ids != '' and not re.fullmatch(r'[0-9]{1,12}(,[0-9]{1,12})*', ids):
            raise ClientError('请检查云端课程 ID。')
        try:
            subprocess.run(['gh', 'secret', 'set', 'COURSE_IDS', '--repo', repo], input=ids.encode(),
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=35, check=True,
                           creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0,
                           env=dict(os.environ, GH_PROMPT_DISABLED='1'))
        except (OSError, subprocess.SubprocessError):
            raise ClientError('未能确认更新。请检查 GitHub 登录和仓库密钥权限。') from None
        current.setdefault('cloud_courses', {})[repo] = ids
        atomic(self.path, _encode(json.dumps(current, ensure_ascii=False).encode()))

    def import_project(self, path):
        try:
            root = Path(path).expanduser().resolve(strict=True)
            incoming = _read_project(root)
        except (OSError, ValueError, TypeError):
            raise ClientError('无法读取这个项目的配置。请检查 .env.local 或选择包含完整配置的项目。') from None
        if not incoming:
            raise ClientError('此目录没有可导入的配置。请选择原项目目录。')
        current = self.load()['values']
        if current.get(DATABASE_KEY) and incoming.get(DATABASE_KEY, current[DATABASE_KEY]) != current[DATABASE_KEY]:
            raise ClientError('这个项目使用另一份数据库密钥。请为它使用独立工作区。')
        if current.get(DATABASE_KEY) and incoming.get('GITHUB_REPOSITORY', self.repository(current)).casefold() != self.repository(current).casefold():
            raise ClientError('这个项目使用另一个笔记库。请为它使用独立工作区。')
        self.save({key: value for key, value in incoming.items() if key not in current})

    @staticmethod
    def repository(values):
        return values.get('GITHUB_REPOSITORY', DEFAULT_REPOSITORY)


def _ensure_local_bin_on_path():
    try:
        local_bin = str(Path.home() / '.local' / 'bin')
    except RuntimeError:
        return
    current = os.environ.get('PATH', '')
    if Path(local_bin).is_dir() and local_bin.casefold() not in current.casefold():
        os.environ['PATH'] = local_bin + os.pathsep + current


def resolve_workspace_mode(settings_or_values=None, workspace_mode=None):
    if workspace_mode in ('personal', 'project'):
        return workspace_mode
    if isinstance(settings_or_values, dict):
        explicit = settings_or_values.get('workspace_mode')
        if explicit in ('personal', 'project'):
            return explicit
        values = (
            settings_or_values.get('values')
            if isinstance(settings_or_values.get('values'), dict)
            else settings_or_values
        )
        return 'project' if values.get(DATABASE_KEY) else 'personal'
    return 'personal'


def diagnostic(values, *, check_gpu=True, ai=None, workspace_mode=None):
    _ensure_local_bin_on_path()
    from windows_app.cuda import CudaUnavailable, cuda_identity, resolve_model
    resolved_mode = resolve_workspace_mode(values, workspace_mode=workspace_mode)
    is_personal = resolved_mode == 'personal'
    missing = []
    gpu = None
    if check_gpu:
        try:
            gpu = cuda_identity()['name']
        except CudaUnavailable:
            missing.append('cuda')
    for tool in ('ffmpeg', 'git', 'gh'):
        if not shutil.which(tool):
            missing.append(tool)
    if importlib.util.find_spec('qwen_asr') is None:
        missing.append('qwen_asr')
    try:
        model = str(resolve_model(values.get('model')))
    except FileNotFoundError:
        model = values.get('model') or ''
        missing.append('qwen_weights')
    vad = Path(values.get('vad_model') or DEFAULT_VAD)
    if not vad.is_file():
        missing.append('vad_model')
    configured = {name for name, value in values.items() if value}
    if is_personal:
        reader_missing = []
        campus_missing = []
        if not {'STUID', 'UISPSW'} <= configured:
            campus_missing.append('campus_credentials')
        rec_extra = [name for name in missing if name not in ('git', 'gh')]
        recognition_missing = list(dict.fromkeys(campus_missing + rec_extra))
    else:
        reader_missing = [name for name in ('git',) if name in missing]
        if DATABASE_KEY not in configured:
            reader_missing.append('database_key')
        campus_missing = reader_missing[:]
        if 'gh' in missing:
            campus_missing.append('gh')
        if not {'STUID', 'UISPSW'} <= configured:
            campus_missing.append('campus_credentials')
        recognition_missing = list(dict.fromkeys(campus_missing+missing))
    from src.ai.agy_provider import find_agy_executable, is_agy_enabled, normalize_agy_model
    agy_available = bool(find_agy_executable())
    agy_enabled = is_agy_enabled(values)
    custom = bool(ai and ai.get('primary') and not agy_enabled)
    if not custom and not configured.intersection(TEXT_PROVIDER_KEYS) and not (agy_enabled and agy_available):
        recognition_missing.append('summary_provider')
    return {'configured': sorted(configured), 'reader_missing': reader_missing,
            'campus_missing': campus_missing, 'recognition_missing': recognition_missing,
            'gpu': gpu, 'missing': missing, 'model_path': model, 'vad_path': str(vad),
            'course_ids': values.get('COURSE_IDS', ''),
            'workspace_mode': resolved_mode,
            'doubao_enabled': values.get('DOUBAO_ASR_ENABLED') == 'true',
            'agy_enabled': agy_enabled, 'agy_available': agy_available,
            'agy_model': normalize_agy_model(values.get('AGY_MODEL')),
            'repository': Settings.repository(values), 'suggested_project': suggested_project()}
