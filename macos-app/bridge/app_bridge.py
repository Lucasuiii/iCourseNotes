"""Bridge between the macOS app and the existing local recognition backend.

Every command prints exactly one JSON object on stdout.  Secrets, signed media
URLs, campus responses and private logs are never printed: failures expose only
an exception type name.  The bridge reuses the protected runtime (active source,
shared Python environment, wrapper templates, encrypted Store) and never edits
existing control files except the app-owned markers it creates.
"""
import argparse, base64, contextlib, fcntl, hashlib, importlib, io, json, os, re, shutil, signal, sqlite3, subprocess, sys, tempfile, time
try:
    import tomllib
except ImportError:
    tomllib = None
from datetime import datetime
from pathlib import Path

os.umask(0o077)
HERE = Path(__file__).resolve().parent


class _ModuleGlobals:
    def __getattr__(self, name):
        g = globals()
        if name in g:
            return g[name]
        raise AttributeError(name)

    def __setattr__(self, name, value):
        globals()[name] = value


_SELF = _ModuleGlobals()


def _sibling(name):
    if name in sys.modules:
        return sys.modules[name]
    bridge_dir = str(HERE)
    if bridge_dir not in sys.path:
        sys.path.insert(0, bridge_dir)
    return importlib.import_module(name)
# The app passes the project root (the folder holding work/ and outputs/); the
# fallback supports running the bridge from a checkout next to that folder.
BASE = Path(os.environ.get('ICOURSE_PROJECT_ROOT') or HERE.parents[1]).resolve()
WORK = BASE/'work'
OUTPUTS = BASE/'outputs'
PERSONAL = os.environ.get('ICOURSE_PERSONAL') == '1'
ENGINE = Path(os.environ['ICOURSE_ENGINE_ROOT']) if PERSONAL else BASE
RUNTIME = ENGINE/'work/local-runtime'
BUNDLED = PERSONAL and (ENGINE/'source/revision').is_file()
PY = ENGINE/'python/bin/python3' if BUNDLED else ENGINE/'work/qwen-local-asr-test-env/bin/python'
STATE = WORK/'local-app'
TEMPLATES = HERE/'templates'
LAUNCH = WORK/'local-latest-launch.json'
WORKER_PATTERN = 'python.*-m scripts.local_history_refresh.* run'
ENV = dict(os.environ, DYLD_FALLBACK_LIBRARY_PATH='/opt/homebrew/lib', PYTHONUNBUFFERED='1')
# Git and auxiliary tools must not inherit custom provider keys.
os.environ.pop('ICOURSE_AI_ROUTES', None)
# Stages that only touch local audio/GPU; interrupting a cloud request instead
# leaves an uncertain call that the backend refuses to replay automatically.
LOCAL_STAGES = {'starting', 'authentication', 'source_selection', 'acquisition', 'vad', 'gpu_wait', 'asr'}
PENDING = ('running', 'starting', 'paused', 'failed', 'awaiting_content_review', 'awaiting_review',
           'awaiting_publication', 'publishing', 'published', 'delivered', 'completed', 'blocked_resource')
ID = re.compile(r'^\d{1,12}$')
FIGURE_REF = re.compile(r'!\[([^\]\n]*)\]\(#icourse-figure-([0-9a-f]{64})\)')
EXPORTED_REF = re.compile(r'!\[([^\]\n]*)\]\(([^)\n]*/figures/([0-9a-f]{64})\.jpg)\)')
EXTERNAL_FIGURE_REF = re.compile(r'!\[([^\]\n]*)\]\((?:\./)?(figures/[^)\n]+)\)')
AGY_MODEL = re.compile(r'gemini-4-(?:(?:hydrogen|neon)-(?:low|medium|high|xhigh)|carbon-(?:low|medium|high))')
AGY_TIMEOUT = 720


class Refused(Exception):
    """A deliberate, user-facing refusal; its message is safe to show."""


def out(data):
    sys.stdout.write(json.dumps(data, ensure_ascii=False, allow_nan=False))
    sys.stdout.flush()


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return default


def write_json(path, data):
    path = Path(path); tmp = path.with_name(path.name+'.app-tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2)); tmp.replace(path)


def active_source():
    if BUNDLED:
        return ENGINE/'source'
    info = read_json(RUNTIME/'active-source.json') or {}
    source = Path(info.get('path', RUNTIME/'repo')).resolve()
    source.relative_to(RUNTIME.resolve())
    if not (source/'.git').exists():
        raise Refused('当前源码目录缺少 Git 信息')
    return source


def key():
    if PERSONAL:
        return os.environ['DB_ENCRYPTION_KEY']
    cfg = json.loads((active_source()/'.local-history-refresh/settings.json').read_text())
    return Path(cfg['key_file']).read_text().strip()


def store(root):
    source = str(active_source())
    if source not in sys.path:
        sys.path.insert(0, source)
    from scripts.local_history.storage import Store
    return Store(Path(root), key())


def pid_alive(pid, needle=None):
    if not isinstance(pid, int) or pid <= 0:
        return False
    p = subprocess.run(['ps', '-p', str(pid), '-o', 'stat=,command='], capture_output=True, text=True)
    if p.returncode or p.stdout.lstrip().startswith('Z'):
        return False
    return needle is None or needle in p.stdout


def worker_active():
    return subprocess.run(['pgrep', '-f', WORKER_PATTERN], stdout=subprocess.DEVNULL).returncode == 0


def safe_code(value):
    return str(value) if value is not None and re.fullmatch(r'[A-Za-z0-9_.:/-]{1,120}', str(value)) else None


def number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and value == value else None


def apply_summary_formatting(summary, artifact, course_id, sub_id, date):
    return _sibling('bridge_notes').apply_summary_formatting(_SELF, summary, artifact, course_id, sub_id, date)


def apply_editorial_revision(summary, figures, artifact, course_id, sub_id, date):
    return _sibling('bridge_notes').apply_editorial_revision(_SELF, summary, figures, artifact, course_id, sub_id, date)


# ------------------------------------------------------------------ terms

def note_cache_module():
    source = HERE.parents[1]
    if not (source / 'scripts/local_history/note_cache.py').is_file():
        source = active_source()
    if str(source) not in sys.path:
        sys.path.insert(0, str(source))
    from scripts.local_history import note_cache
    return note_cache


def term_for(course_id, date, known):
    return note_cache_module().term_for(course_id, date, known)


def term_label(code):
    return note_cache_module().term_label(code)


def known_terms():
    return _sibling('bridge_notes').known_terms(_SELF)


# ---------------------------------------------------------------- queue status

ACQUISITION_STEPS = {'waiting_slot', 'playback_url', 'aac_probe', 'aac_decode',
                     'mp4_prepare', 'mp4_fallback', 'mp4_decode', 'audio_decode',
                     'audio_validation'}
REVIEW_STAGES = ('awaiting_content_review', 'awaiting_review', 'awaiting_publication', 'publishing',
                 'publication_failed', 'completed', 'delivered')


def queue_dirs():
    return _sibling('bridge_queue').queue_dirs(_SELF)


def read_acquisition_progress(lecture_dir, phase, execution_started=None):
    return _sibling('bridge_queue').read_acquisition_progress(_SELF, lecture_dir, phase, execution_started)


def lecture_status(item, crypto, queue_entry=None):
    return _sibling('bridge_queue').lecture_status(_SELF, item, crypto, queue_entry)


def queue_snapshot(root, crypto):
    return _sibling('bridge_queue').queue_snapshot(_SELF, root, crypto)


def after_review_status(lectures, current):
    return _sibling('bridge_queue').after_review_status(lectures, current)


def history(root, sub_id, seconds=3600):
    return _sibling('bridge_queue').history(_SELF, root, sub_id, seconds)


def cmd_status(args):
    _sibling('bridge_queue').cmd_status(_SELF, args)


# ----------------------------------------------------------- scan & start

def empty_recognition(control, cid, sid):
    return _sibling('bridge_queue').empty_recognition(_SELF, control, cid, sid)


def supersede_failed(control, new_control):
    _sibling('bridge_queue').supersede_failed(_SELF, control, new_control)


def abandoned_preparation(row):
    return _sibling('bridge_queue').abandoned_preparation(_SELF, row)


def mark_preparation_failed(controls, step):
    _sibling('bridge_queue').mark_preparation_failed(_SELF, controls, step)


def local_controls(cid, sid):
    return _sibling('bridge_queue').local_controls(_SELF, cid, sid)


def blocks_new_run(row):
    return _sibling('bridge_queue').blocks_new_run(_SELF, row)


def summarize_inventory(control):
    return _sibling('bridge_queue').summarize_inventory(_SELF, control)


def cleanup_inventory(control):
    _sibling('bridge_queue').cleanup_inventory(_SELF, control)


def source_identity():
    return _sibling('bridge_queue').source_identity(_SELF)


def cmd_scan(args):
    _sibling('bridge_queue').cmd_scan(_SELF, args)


def cmd_inventory(args):
    _sibling('bridge_queue').cmd_inventory(_SELF, args)


def render_template(text, row, run_name, mode):
    return _sibling('bridge_queue').render_template(text, row, run_name, mode)


def publish_claims(rows):
    return _sibling('bridge_queue').publish_claims(_SELF, rows)


def launch_claims_async(control):
    return _sibling('bridge_queue').launch_claims_async(_SELF, control)


def cmd_publish_claims(args):
    _sibling('bridge_queue').cmd_publish_claims(_SELF, args)


def cmd_start(args):
    _sibling('bridge_queue').cmd_start(_SELF, args)


def launch_queue(control, extra):
    return _sibling('bridge_queue').launch_queue(_SELF, control, extra)


# ----------------------------------------------------------- pause & resume

def queue_control(path):
    return _sibling('bridge_queue').queue_control(_SELF, path)


def cmd_pause(args):
    _sibling('bridge_queue').cmd_pause(_SELF, args)


def cmd_resume(args):
    _sibling('bridge_queue').cmd_resume(_SELF, args)


# ------------------------------------------------------------- notes

def notes_store():
    return _sibling('bridge_notes').notes_store(_SELF)


def library_store():
    return _sibling('bridge_notes').library_store(_SELF)


def external_summary_store():
    return _sibling('bridge_external').external_summary_store(_SELF)


def external_summary_index(storage):
    return _sibling('bridge_external').external_summary_index(storage)


def external_summary_inbox():
    return _sibling('bridge_external').external_summary_inbox(_SELF)


def read_external_file(folder, name, limit):
    return _sibling('bridge_external').read_external_file(_SELF, folder, name, limit)


def external_markdown(folder, markdown=None):
    return _sibling('bridge_external').external_markdown(_SELF, folder, markdown)


def external_summary_inputs(path, *, for_generation=False):
    return _sibling('bridge_external').external_summary_inputs(_SELF, path, for_generation=for_generation)


def save_external_summary(selection, cid, sid, transcript, summary, figures, *, expected_version=None):
    return _sibling('bridge_external').save_external_summary(
        _SELF, selection, cid, sid, transcript, summary, figures, expected_version=expected_version
    )


def cmd_import_external_summary(args):
    _sibling('bridge_external').cmd_import_external_summary(_SELF, args)


def _agy_provider():
    return _sibling('bridge_external')._agy_provider(_SELF)


def agy_executable():
    return _sibling('bridge_external').agy_executable(_SELF)


def external_figure_files(folder):
    return _sibling('bridge_external').external_figure_files(folder)


def agy_summary(executable, model, prompt, *, figures=None):
    return _sibling('bridge_external').agy_summary(_SELF, executable, model, prompt, figures=figures)


def cmd_generate_agy_summary(args):
    _sibling('bridge_external').cmd_generate_agy_summary(_SELF, args)


def cmd_notes_import(args):
    _sibling('bridge_notes').cmd_notes_import(_SELF, args)


def figure_payload(raw_meta):
    return note_cache_module().figure_payload(raw_meta)


def review_payload(raw):
    return note_cache_module().review_payload(raw)


def provider_env():
    _sibling('bridge_notes').provider_env(_SELF)


def remote_lecture(cid, sid):
    return _sibling('bridge_notes').remote_lecture(_SELF, cid, sid)


def cmd_notes_sync(args):
    _sibling('bridge_notes').cmd_notes_sync(_SELF, args)


def publication_status(control):
    return _sibling('bridge_notes').publication_status(_SELF, control)


def local_lectures():
    return _sibling('bridge_notes').local_lectures(_SELF)


def local_note_editions():
    return _sibling('bridge_notes').local_note_editions(_SELF)


def note_with_local_edition(note, editions):
    return _sibling('bridge_notes').note_with_local_edition(note, editions)


def list_with_local_editions(storage, index):
    return _sibling('bridge_notes').list_with_local_editions(_SELF, storage, index)


def cmd_notes_list(args):
    _sibling('bridge_notes').cmd_notes_list(_SELF, args)


def cmd_notes_search_corpus(args):
    _sibling('bridge_notes').cmd_notes_search_corpus(_SELF, args)


def local_note(control):
    return _sibling('bridge_notes').local_note(_SELF, control)


def cmd_note(args):
    _sibling('bridge_notes').cmd_note(_SELF, args)


# ------------------------------------------------- approval, push, remote

def lecture_control(path):
    return _sibling('bridge_publish').lecture_control(_SELF, path)


def cmd_approve(args):
    _sibling('bridge_publish').cmd_approve(_SELF, args)


def cmd_unapprove(args):
    _sibling('bridge_publish').cmd_unapprove(_SELF, args)


def reset_failed_attempt(control):
    _sibling('bridge_publish').reset_failed_attempt(_SELF, control)


def cmd_push(args):
    return _sibling('bridge_publish').cmd_push(_SELF, args)


def install_publisher(control):
    _sibling('bridge_publish').install_publisher(_SELF, control)


def push_lecture(args, control):
    return _sibling('bridge_publish').push_lecture(_SELF, args, control)


def batch_state():
    return _sibling('bridge_publish').batch_state(_SELF)


def cmd_push_batch_status(args):
    _sibling('bridge_publish').cmd_push_batch_status(_SELF, args)


def cmd_push_many(args):
    _sibling('bridge_publish').cmd_push_many(_SELF, args)


def cmd_compare(args):
    _sibling('bridge_publish').cmd_compare(_SELF, args)


def cmd_keep_remote(args):
    _sibling('bridge_publish').cmd_keep_remote(_SELF, args)


def cmd_remote(args):
    _sibling('bridge_publish').cmd_remote(_SELF, args)


# ------------------------------------------------------------------- cloud

UPSTREAM = 'Lucasuiii/iCourseNotes'


def configure_repository():
    global CLOUD_REPOSITORY, STATE, LAUNCH
    base = WORK / 'local-app'
    path = base / 'github-repository'
    try:
        repo = UPSTREAM if PERSONAL else path.read_text().strip()
    except FileNotFoundError:
        repo = UPSTREAM
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}', repo) or repo.lower().endswith('.git'):
        raise Refused('GitHub 仓库格式应为 owner/repo')
    CLOUD_REPOSITORY = UPSTREAM if repo.lower() == UPSTREAM.lower() else repo
    STATE = base
    LAUNCH = WORK / 'local-latest-launch.json'
    if CLOUD_REPOSITORY != UPSTREAM:
        STATE = base / 'repositories' / repo.lower()
        STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
        LAUNCH = STATE / 'launch.json'
    ENV['ICOURSE_REPOSITORY'] = CLOUD_REPOSITORY
    ENV['ICOURSE_STATE'] = str(STATE)


def matches_repository(control):
    if PERSONAL:
        return True
    path = control / 'source.json'
    source = read_json(path) if path.exists() else {}
    return isinstance(source, dict) and str(source.get('repository', UPSTREAM)).lower() == CLOUD_REPOSITORY.lower()


def require_repository(control):
    if not matches_repository(control):
        raise Refused('该任务属于其他仓库，请切回原仓库或重新扫描。')


configure_repository()
CLOUD_WORKFLOW = 'check.yml'
CLOUD_STALE_SECONDS = 26*3600


def github_get(path):
    return _sibling('bridge_cloud').github_get(path)


def iso_time(value):
    return _sibling('bridge_cloud').iso_time(value)


def cloud_health(runs, now):
    return _sibling('bridge_cloud').cloud_health(runs, now)


def cmd_cloud(args):
    _sibling('bridge_cloud').cmd_cloud(_SELF, args)


# ------------------------------------------------------------------- mcp config


def mcp_server_entry(include_type=False):
    return _sibling('bridge_mcp').mcp_server_entry(_SELF, include_type=include_type)


def mcp_toml_snippet(entry):
    return _sibling('bridge_mcp').mcp_toml_snippet(entry)


def mcp_agents_catalog():
    return _sibling('bridge_mcp').mcp_agents_catalog()


def mcp_config_path():
    return _sibling('bridge_mcp').mcp_config_path()


def mcp_status_payload():
    return _sibling('bridge_mcp').mcp_status_payload(_SELF)


def cmd_mcp_status(args):
    _sibling('bridge_mcp').cmd_mcp_status(_SELF, args)


def cmd_mcp_install(args):
    _sibling('bridge_mcp').cmd_mcp_install(_SELF, args)


def cmd_mcp_uninstall(args):
    _sibling('bridge_mcp').cmd_mcp_uninstall(_SELF, args)


# ------------------------------------------------------------------- main

def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest='command', required=True)
    s = sub.add_parser('status'); s.add_argument('--queue'); s.add_argument('--limit', type=int, default=6)
    s.add_argument('--history-sub'); s.add_argument('--decrypt-all', action='store_true')
    s = sub.add_parser('scan'); s.add_argument('--timeout', type=int, default=900)
    s = sub.add_parser('inventory'); s.add_argument('--control')
    s = sub.add_parser('start'); s.add_argument('--control', required=True); s.add_argument('--sub-ids', required=True)
    provider = s.add_mutually_exclusive_group()
    provider.add_argument('--deepseek', action='store_true')
    provider.add_argument('--agy-model')
    s = sub.add_parser('pause'); s.add_argument('--control', required=True); s.add_argument('--force', action='store_true')
    s.add_argument('--after-current', action='store_true')
    s = sub.add_parser('edit-queue')
    s.add_argument('--control', required=True)
    s.add_argument('--sub-id', required=True)
    s.add_argument('--action', choices=['first','cancel'], required=True)
    s = sub.add_parser('resume'); s.add_argument('--only'); s.add_argument('--control', required=True); s.add_argument('--retry-failed', action='store_true')
    s = sub.add_parser('publish-claims'); s.add_argument('--control', required=True)
    sub.add_parser('notes-sync'); sub.add_parser('notes-list'); sub.add_parser('notes-search-corpus')
    s = sub.add_parser('notes-import'); s.add_argument('--manifest', required=True)
    s = sub.add_parser('import-external-summary'); s.add_argument('--control', required=True)
    s.add_argument('--ready', action='store_true')
    s = sub.add_parser('generate-agy-summary'); s.add_argument('--control', required=True)
    s.add_argument('--model', required=True)
    s = sub.add_parser('note'); s.add_argument('--sub-id'); s.add_argument('--control')
    s.add_argument('--external', action='store_true')
    s = sub.add_parser('approve'); s.add_argument('--control', required=True); s.add_argument('--summary-sha256', required=True)
    s.add_argument('--checks'); s.add_argument('--confirm', action='store_true'); s.add_argument('--notes')
    s = sub.add_parser('unapprove'); s.add_argument('--control', required=True)
    s = sub.add_parser('push'); s.add_argument('--control', required=True); s.add_argument('--email', action='store_true')
    s.add_argument('--dry-run', action='store_true'); s.add_argument('--overwrite-remote'); s.add_argument('--expected-summary')
    s = sub.add_parser('push-many'); s.add_argument('--items', required=True); s.add_argument('--email', action='store_true')
    sub.add_parser('push-batch-status')
    s = sub.add_parser('compare'); s.add_argument('--control', required=True)
    s = sub.add_parser('keep-remote'); s.add_argument('--control', required=True)
    sub.add_parser('remote'); sub.add_parser('cloud')
    sub.add_parser('mcp-status')
    s = sub.add_parser('mcp-install'); s.add_argument('--agent', default='all')
    s = sub.add_parser('mcp-uninstall'); s.add_argument('--agent', default='all')
    args = p.parse_args()
    try:
        if PERSONAL and args.command not in {
            'status', 'scan', 'inventory', 'start', 'pause', 'resume', 'edit-queue', 'notes-list', 'note',
            'notes-import', 'notes-search-corpus', 'import-external-summary', 'generate-agy-summary'
        }:
            raise Refused('个人工作区不连接 GitHub，也不发布笔记。')
        {'status': cmd_status, 'scan': cmd_scan, 'inventory': cmd_inventory, 'start': cmd_start, 'pause': cmd_pause,
         'edit-queue': lambda args: _sibling('bridge_queue').edit_queue(_SELF, args),
         'resume': cmd_resume, 'publish-claims': cmd_publish_claims, 'notes-sync': cmd_notes_sync, 'notes-list': cmd_notes_list, 'note': cmd_note,
         'notes-import': cmd_notes_import, 'notes-search-corpus': cmd_notes_search_corpus,
         'import-external-summary': cmd_import_external_summary,
         'generate-agy-summary': cmd_generate_agy_summary,
         'approve': cmd_approve, 'unapprove': cmd_unapprove, 'push': cmd_push, 'remote': cmd_remote,
         'compare': cmd_compare, 'keep-remote': cmd_keep_remote,
         'push-many': cmd_push_many, 'push-batch-status': cmd_push_batch_status, 'cloud': cmd_cloud,
         'mcp-status': cmd_mcp_status, 'mcp-install': cmd_mcp_install, 'mcp-uninstall': cmd_mcp_uninstall}[args.command](args)
    except Refused as e:
        out({'ok': False, 'message': str(e)})
    except Exception as e:
        # Only the type is shown: upstream messages can carry URLs or credentials.
        out({'ok': False, 'error_type': type(e).__name__})


if __name__ == '__main__':
    main()
