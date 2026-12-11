"""Run a production stage and emit sanitized status for GitHub Actions."""
from contextlib import redirect_stderr, redirect_stdout
import io
import shutil
import sys
import os

from scripts import sharded_qwen_pilot as shards
from scripts.production import artifacts, finalization, planning, preparation, publishing, recognition
from scripts.production.diagnostics import failure_code


def main():
    os.environ['QWEN_PRODUCTION_TASK'] = 'true'
    mode = sys.argv[1]
    if mode == 'clean':
        shutil.rmtree(artifacts.root(), ignore_errors=True); return
    # Existing components log private course names. Keep their output inside
    # the process; only the enclosing workflow gets sanitized completion info.
    try:
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            {'plan': planning.plan, 'prepare': preparation.prepare, 'worker': recognition.worker,
             'gather': finalization.gather,
             'publish': publishing.publish_result, 'deliver': publishing.deliver, 'finalize': publishing.finalize}[mode]()
    except Exception as error:
        from scripts.coordination_transport import diagnostic
        audit = {'mode': mode if mode in ('plan', 'prepare', 'worker', 'gather', 'publish', 'deliver', 'finalize') else 'unknown',
                 'error_code': failure_code(error)}
        if diagnostic(error): audit['coordination'] = diagnostic(error)
        if isinstance(getattr(error, 'auth_failure_diagnostics', None), dict):
            from src.api.webvpn import authentication_failure
            audit['authentication'] = authentication_failure(error)
            audit['error_code'] = audit['authentication']['failure']
        try: artifacts.out('pipeline-failure.json').write_bytes(shards.encoded(audit))
        except Exception: pass  # Preserve the processing exception on a full disk.
        raise
    print(f'Production pilot {mode} completed', flush=True)


def cli():
    try: main()
    except Exception as error:
        if len(sys.argv) > 1 and sys.argv[1] == 'prepare':
            try:
                if not artifacts.out('prepare-failure.json').exists():
                    preparation.preparation_failure_audit({}, {}, error)
            except Exception:
                pass
        print(f'Production pilot failed ({type(error).__name__}, {failure_code(error)}); private details withheld', flush=True)
        raise SystemExit(1)
