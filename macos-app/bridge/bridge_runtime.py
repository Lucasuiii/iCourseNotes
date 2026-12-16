"""Per-workspace paths, storage and process boundaries shared by bridge commands."""
import contextlib
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys


class Refused(Exception):
    pass


class Workspace:
    Refused = Refused
    HERE = Path(__file__).resolve().parent
    TEMPLATES = HERE / 'templates'
    UPSTREAM = 'Lucasuiii/iCourseNotes'
    WORKER_PATTERN = 'python.*-m scripts.local_history_refresh.* run'
    ID = re.compile(r'^\d{1,12}$')
    AGY_MODEL = re.compile(r'gemini-4-(?:(?:hydrogen|neon)-(?:low|medium|high|xhigh)|carbon-(?:low|medium|high))')

    def __init__(self, root=None):
        self.BASE = Path(root or os.environ.get('ICOURSE_PROJECT_ROOT') or self.HERE.parents[1]).resolve()
        self.WORK = self.BASE / 'work'
        self.OUTPUTS = self.BASE / 'outputs'
        self.PERSONAL = os.environ.get('ICOURSE_PERSONAL') == '1'
        self.ENGINE = Path(os.environ['ICOURSE_ENGINE_ROOT']) if self.PERSONAL else self.BASE
        self.RUNTIME = self.ENGINE / 'work/local-runtime'
        self.BUNDLED = self.PERSONAL and (self.ENGINE / 'source/revision').is_file()
        self.PY = self.ENGINE / ('python/bin/python3' if self.BUNDLED else 'work/qwen-local-asr-test-env/bin/python')
        self.ENV = dict(os.environ, DYLD_FALLBACK_LIBRARY_PATH='/opt/homebrew/lib', PYTHONUNBUFFERED='1')
        self.ENV.pop('ICOURSE_AI_ROUTES', None)
        self.configure_repository()

    @staticmethod
    def out(data):
        sys.stdout.write(json.dumps(data, ensure_ascii=False, allow_nan=False))
        sys.stdout.flush()

    @staticmethod
    def read_json(path, default=None):
        try:
            return json.loads(Path(path).read_text())
        except (OSError, ValueError):
            return default

    @staticmethod
    def write_json(path, data):
        path = Path(path); tmp = path.with_name(path.name+'.app-tmp')
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2)); tmp.replace(path)

    def active_source(self):
        if self.BUNDLED:
            return self.ENGINE/'source'
        info = self.read_json(self.RUNTIME/'active-source.json') or {}
        source = Path(info.get('path', self.RUNTIME/'repo')).resolve()
        source.relative_to(self.RUNTIME.resolve())
        if not (source/'.git').exists():
            raise Refused('当前源码目录缺少 Git 信息')
        return source

    def key(self):
        if self.PERSONAL:
            return os.environ['DB_ENCRYPTION_KEY']
        cfg = json.loads((self.active_source()/'.local-history-refresh/settings.json').read_text())
        return Path(cfg['key_file']).read_text().strip()

    def ensure_active_source(self) -> Path:
        source = self.active_source()
        if str(source) not in sys.path:
            sys.path.insert(0, str(source))
        return source

    @contextlib.contextmanager
    def lecture_lock(self, control: Path, busy_message: str = '这堂课正在处理，请稍后重试'):
        with (Path(control) / 'app-push.lock').open('a') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise self.Refused(busy_message) from None
            yield

    def publication_retryable(self, control: Path, publication: dict, *, check_pid: bool = False) -> bool:
        if not isinstance(publication, dict):
            return False
        if (
            publication.get('status') != 'failed'
            or (Path(control) / 'notes-publication.json').exists()
            or publication.get('mail_reserved')
        ):
            return False
        if check_pid and self.pid_alive(publication.get('pid'), 'app_publish.py'):
            return False
        return True

    def store(self, root):
        self.ensure_active_source()
        from scripts.local_history.storage import Store
        return Store(Path(root), self.key())

    @staticmethod
    def pid_alive(pid, needle=None):
        if not isinstance(pid, int) or pid <= 0:
            return False
        p = subprocess.run(['ps', '-p', str(pid), '-o', 'stat=,command='], capture_output=True, text=True)
        if p.returncode or p.stdout.lstrip().startswith('Z'):
            return False
        return needle is None or needle in p.stdout

    def worker_active(self):
        return subprocess.run(['pgrep', '-f', self.WORKER_PATTERN], stdout=subprocess.DEVNULL).returncode == 0

    @staticmethod
    def safe_code(value):
        return str(value) if value is not None and re.fullmatch(r'[A-Za-z0-9_.:/-]{1,120}', str(value)) else None

    @staticmethod
    def number(value):
        return value if isinstance(value, (int, float)) and not isinstance(value, bool) and value == value else None

    def note_cache_module(self):
        source = self.HERE.parents[1]
        if not (source / 'scripts/local_history/note_cache.py').is_file():
            source = self.active_source()
        if str(source) not in sys.path:
            sys.path.insert(0, str(source))
        from scripts.local_history import note_cache
        return note_cache

    def term_for(self, course_id, date, known):
        return self.note_cache_module().term_for(course_id, date, known)

    def term_label(self, code):
        return self.note_cache_module().term_label(code)

    def lecture_title(self, raw, fallback):
        return self.note_cache_module().lecture_title(raw, fallback)

    def figure_payload(self, raw_meta):
        return self.note_cache_module().figure_payload(raw_meta)

    def review_payload(self, raw):
        return self.note_cache_module().review_payload(raw)

    def configure_repository(self):
        base = self.WORK / 'local-app'
        path = base / 'github-repository'
        try:
            repo = self.UPSTREAM if self.PERSONAL else path.read_text().strip()
        except FileNotFoundError:
            repo = self.UPSTREAM
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}', repo) or repo.lower().endswith('.git'):
            raise Refused('GitHub 仓库格式应为 owner/repo')
        self.CLOUD_REPOSITORY = self.UPSTREAM if repo.lower() == self.UPSTREAM.lower() else repo
        self.STATE = base
        self.LAUNCH = self.WORK / 'local-latest-launch.json'
        if self.CLOUD_REPOSITORY != self.UPSTREAM:
            self.STATE = base / 'repositories' / repo.lower()
            self.STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
            self.LAUNCH = self.STATE / 'launch.json'
        self.ENV['ICOURSE_REPOSITORY'] = self.CLOUD_REPOSITORY
        self.ENV['ICOURSE_STATE'] = str(self.STATE)

    def matches_repository(self, control):
        if self.PERSONAL:
            return True
        path = control / 'source.json'
        source = self.read_json(path) if path.exists() else {}
        return isinstance(source, dict) and str(source.get('repository', self.UPSTREAM)).lower() == self.CLOUD_REPOSITORY.lower()

    def require_repository(self, control):
        if not self.matches_repository(control):
            raise Refused('该任务属于其他仓库，请切回原仓库或重新扫描。')

    def known_terms(self):
        s = self.notes_store()
        return (s.read('index.enc').get('course_terms') or {}) if s.exists('index.enc') else {}

    def notes_store(self):
        self.STATE.mkdir(mode=0o700, exist_ok=True)
        return self.store(self.STATE / ('personal-notes' if self.PERSONAL else 'notes-cache'))

    def library_store(self):
        self.STATE.mkdir(mode=0o700, exist_ok=True)
        return self.store(self.STATE / 'imported-notes')

    def annotations_store(self):
        self.STATE.mkdir(mode=0o700, exist_ok=True)
        return self.store(self.STATE / 'annotations')

    def annotations_module(self, name='annotations'):
        module_name = 'scripts.local_history.' + name
        relative = f'scripts/local_history/{name}.py'
        existing = sys.modules.get(module_name)
        if existing is not None:
            return existing
        candidate = next(
            (p for p in (
                self.HERE.parent / relative,
                self.HERE.parents[1] / relative,
            ) if p.is_file()),
            None,
        )
        if candidate is None:
            candidate = self.active_source() / relative
        spec = importlib.util.spec_from_file_location(module_name, candidate)
        if spec is None or spec.loader is None:
            raise ImportError(f'Unable to load annotations module from {candidate}')
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        spec.loader.exec_module(module)
        return module

    def provider_env(self):
        """Load the configured private env files for GitHub/data access; nothing is printed."""
        source = self.ensure_active_source()
        os.chdir(source)
        from scripts.local_history_refresh import load_env
        cfg = json.loads((source / '.local-history-refresh/settings.json').read_text())
        with open(os.devnull, 'w') as sink, contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            for path in cfg['env_files']:
                load_env(path)
        os.environ.update(GITHUB_REPOSITORY=self.CLOUD_REPOSITORY, DB_ENCRYPTION_KEY=self.key())

    def lecture_control(self, path):
        control = Path(path).resolve()
        control.relative_to(self.WORK.resolve())
        if not (control / 'selection.json').exists():
            raise self.Refused('不是本地课次目录')
        self.require_repository(control)
        return control


def render_template(text, row, run_name):
    substitutions = {'@@RUN_NAME@@': run_name, '@@COURSE_ID@@': row['course_id'], '@@SUB_ID@@': row['sub_id'],
                     '@@DAY@@': row['date'], '@@COURSE_TITLE@@': row['course_title'].replace('\\', '\\\\').replace("'", "\\'")}
    for k, v in substitutions.items():
        text = text.replace(k, v)
    return text
