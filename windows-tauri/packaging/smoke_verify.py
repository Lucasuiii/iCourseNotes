"""Seed encrypted synthetic notes & annotations, verify isolated RPC, and verify exported PDFs.

Modes:
  smoke_verify.py <workspace> <bundle_root> <python_exe>
  smoke_verify.py --verify-pdfs <pdf_out_dir>
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time

DEFAULT_RPC_TIMEOUT_SECONDS = 150.0


def run_rpc_sequence(cmd, requests, *, cwd=None, env=None, timeout=DEFAULT_RPC_TIMEOUT_SECONDS,
                     shutdown_request=None):
    """Wait for each reply before the next dependent call, including shutdown."""
    import tempfile

    replies = {}
    lines = queue.Queue()
    deadline = time.monotonic() + timeout
    # A file avoids blocking the child on a full stderr pipe.
    with tempfile.TemporaryFile() as errors, subprocess.Popen(
        cmd, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors,
        text=True, encoding='utf-8',
    ) as proc:
        def read_lines():
            try:
                for line in proc.stdout:
                    if line.strip():
                        lines.put(line)
            finally:
                lines.put(None)

        reader = threading.Thread(target=read_lines, daemon=True)
        reader.start()
        try:
            for req in [*requests, *([shutdown_request] if shutdown_request else [])]:
                rid = req['id']
                print(json.dumps(req, ensure_ascii=True), file=proc.stdin, flush=True)
                while True:
                    try:
                        line = lines.get(timeout=max(0, deadline - time.monotonic()))
                    except queue.Empty:
                        raise TimeoutError(f'RPC timed out waiting for response id={rid}') from None
                    if line is None:
                        raise RuntimeError(f'RPC closed stdout before responding to id={rid}')
                    obj = json.loads(line)
                    if obj.get('id') is None and 'method' in obj:
                        continue
                    if obj.get('id') != rid:
                        raise RuntimeError(f"Unexpected RPC response id={obj.get('id')}, expected {rid}")
                    if 'result' not in obj:
                        raise RuntimeError(f"RPC req {rid} failed: {obj.get('error')}")
                    replies[rid] = obj
                    break
            proc.stdin.close()
            rc = proc.wait(timeout=max(0, deadline - time.monotonic()))
            errors.seek(0)
            stderr = errors.read().decode('utf-8', errors='replace')
            if rc:
                raise RuntimeError(f'RPC failed: rc={rc} stderr={stderr}')
            return replies, stderr
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            reader.join(timeout=1)


def verify_pdfs(pdf_dir: Path) -> int:
    from pypdf import PdfReader

    full_path = pdf_dir / 'full.pdf'
    clean_path = pdf_dir / 'clean.pdf'
    merged_path = pdf_dir / 'merged.pdf'
    summary_path = pdf_dir / 'summary.pdf'
    for p in (full_path, clean_path, merged_path, summary_path):
        if not p.is_file() or p.stat().st_size <= 1024:
            raise SystemExit(f'Missing or tiny PDF: {p}')

    full_reader = PdfReader(str(full_path))
    clean_reader = PdfReader(str(clean_path))
    merged_reader = PdfReader(str(merged_path))
    summary_reader = PdfReader(str(summary_path))

    full_text = '\n'.join(page.extract_text() or '' for page in full_reader.pages)
    clean_text = '\n'.join(page.extract_text() or '' for page in clean_reader.pages)
    merged_text = '\n'.join(page.extract_text() or '' for page in merged_reader.pages)
    summary_text = '\n'.join(page.extract_text() or '' for page in summary_reader.pages)

    if 'LECTURE-ALPHA' not in full_text:
        raise SystemExit(f'full.pdf missing LECTURE-ALPHA: {full_text[:300]}')
    if 'TRANSCRIPT-ONLY-TOKEN-7741' not in full_text:
        raise SystemExit(f'full.pdf missing transcript token: {full_text[:500]}')
    if 'ANNOTATION-ONLY-TOKEN-9912' not in full_text:
        raise SystemExit(f'full.pdf missing annotation token: {full_text[:500]}')

    if 'LECTURE-ALPHA' not in clean_text:
        raise SystemExit(f'clean.pdf missing LECTURE-ALPHA: {clean_text[:300]}')
    if 'TRANSCRIPT-ONLY-TOKEN-7741' in clean_text:
        raise SystemExit('clean.pdf unexpectedly contains transcript token')
    if 'ANNOTATION-ONLY-TOKEN-9912' in clean_text:
        raise SystemExit('clean.pdf unexpectedly contains annotation token')

    if len(merged_reader.pages) < 2:
        raise SystemExit(f'merged.pdf expected >=2 pages, got {len(merged_reader.pages)}')
    if 'LECTURE-ALPHA' not in merged_text or 'SPECTRAL-BODY-MARKER-5520' not in merged_text:
        raise SystemExit(f'merged.pdf missing expected text from both lectures: {merged_text[:500]}')
    if len(merged_reader.outline) < 2:
        raise SystemExit(f'merged.pdf expected >=2 bookmarks, got {len(merged_reader.outline)}')

    if 'ANNOTATION-ONLY-TOKEN-9912' not in summary_text:
        raise SystemExit(f'summary.pdf missing annotation token: {summary_text[:500]}')
    if '标记汇总烟雾测试' not in summary_text:
        raise SystemExit(f'summary.pdf missing title: {summary_text[:500]}')

    print('PDF_CONTENT_OK', json.dumps({
        'full_pages': len(full_reader.pages),
        'full_bytes': full_path.stat().st_size,
        'clean_pages': len(clean_reader.pages),
        'clean_bytes': clean_path.stat().st_size,
        'merged_pages': len(merged_reader.pages),
        'merged_bytes': merged_path.stat().st_size,
        'merged_bookmarks': len(merged_reader.outline),
        'summary_pages': len(summary_reader.pages),
        'summary_bytes': summary_path.stat().st_size,
    }))
    return 0


def main() -> int:
    if len(sys.argv) == 3 and sys.argv[1] == '--verify-pdfs':
        return verify_pdfs(Path(sys.argv[2]).resolve())

    if len(sys.argv) != 4:
        print('usage: smoke_verify.py <workspace> <bundle_root> <python_exe>', file=sys.stderr)
        return 2

    ws = Path(sys.argv[1]).resolve()
    bundle = Path(sys.argv[2]).resolve()
    py = str(Path(sys.argv[3]).resolve())

    if not Path(sys.executable).resolve().is_relative_to(bundle):
        raise SystemExit(f'Wrong Python executable (expected inside {bundle}): {sys.executable}')

    # Seed 2 synthetic local notes encrypted via the real windows_app Store + Settings.
    from scripts.local_history.storage import Store
    from windows_app.settings import Settings

    work = Settings(ws)
    key = work.load()['local_key']

    Store(ws / 'jobs' / '2026122401', key).save('note.enc', {
        'id': 'local:2026122401',
        'course_id': '101',
        'course_title': '数据结构',
        'term_label': '2026-2027 秋季学期',
        'title': 'LECTURE-ALPHA 最大流与最小割',
        'date': '2026-12-24',
        'source': 'local',
        'publishable': True,
        'summary': '## 最大流最小割定理\n\nALPHA-BODY-MARKER-1102 网络最大流等于最小割容量。\n\n$$E = mc^2$$',
        'transcript': 'TRANSCRIPT-ONLY-TOKEN-7741 课堂口述推导过程。',
        'figures': {'figures': []},
        'summary_model': 'synthetic-test',
    })
    Store(ws / 'jobs' / '2026122402', key).save('note.enc', {
        'id': 'local:2026122402',
        'course_id': '104',
        'course_title': '线性代数',
        'term_label': '2026-2027 秋季学期',
        'title': 'LECTURE-BETA 特征值与谱分解',
        'date': '2026-12-22',
        'source': 'local',
        'publishable': True,
        'summary': '## 实对称矩阵谱定理\n\nSPECTRAL-BODY-MARKER-5520 任意实对称矩阵可正交对角化。',
        'transcript': 'BETA-TRANSCRIPT-3304',
        'figures': {'figures': []},
        'summary_model': 'synthetic-test',
    })
    Store(ws / 'queue', key).save('queue.enc', {
        'paused': False,
        'jobs': [
            {
                'id': '2026122401',
                'kind': 'file',
                'title': 'LECTURE-ALPHA 最大流与最小割',
                'course_title': '数据结构',
                'date': '2026-12-24',
                'status': 'awaiting_content_review',
            },
            {
                'id': '2026122402',
                'kind': 'file',
                'title': 'LECTURE-BETA 特征值与谱分解',
                'course_title': '线性代数',
                'date': '2026-12-22',
                'status': 'awaiting_content_review',
            },
        ],
    })

    # Verify RPC, has_key parity, real annotation upsert, and export_payload contract.
    reqs = [
        {'jsonrpc': '2.0', 'id': 1, 'method': 'rpc.ping'},
        {'jsonrpc': '2.0', 'id': 2, 'method': 'rpc.info'},
        {'jsonrpc': '2.0', 'id': 3, 'method': 'settings.save', 'params': {'payload': {'ai_profiles': {
            'primary': 's-ds',
            'services': [{
                'id': 's-ds',
                'name': 'DeepSeek',
                'kind': 'deepseek',
                'base': 'https://api.deepseek.com/v1',
                'model': 'deepseek-reasoner',
                'effort': 'high',
                'maxTokens': 8192,
                'key': 'sk-ci-dummy-key',
            }],
            'tasks': {'handout': {'service': 's-ds', 'model': 'deepseek-chat'}},
        }}}},
        {'jsonrpc': '2.0', 'id': 10, 'method': 'settings.get', 'params': {'fast': True}},
        {'jsonrpc': '2.0', 'id': 4, 'method': 'settings.get'},
        {'jsonrpc': '2.0', 'id': 5, 'method': 'env.doctor'},
        {'jsonrpc': '2.0', 'id': 6, 'method': 'notes.list'},
        {'jsonrpc': '2.0', 'id': 7, 'method': 'notes.read', 'params': {'note_id': 'local:2026122401'}},
        {'jsonrpc': '2.0', 'id': 8, 'method': 'annotations.upsert', 'params': {'payload': {
            'note_id': 'local:2026122401',
            'lecture_key': 'local:2026122401',
            'course_id': '101',
            'course_title': '数据结构',
            'lecture_title': 'LECTURE-ALPHA 最大流与最小割',
            'date': '2026-12-24',
            'term_label': '2026-2027 秋季学期',
            'kind': 'highlight',
            'quote': 'ALPHA-BODY-MARKER-1102',
            'note': 'ANNOTATION-ONLY-TOKEN-9912',
            'heading': '最大流最小割定理',
        }}},
    ]
    shutdown_req = {'jsonrpc': '2.0', 'id': 9, 'method': 'rpc.shutdown'}
    rpc_env = dict(os.environ, PYTHONUTF8='1', PYTHONIOENCODING='utf-8')
    try:
        res, stderr_text = run_rpc_sequence(
            [py, '-m', 'windows_app.rpc', '--workspace', str(ws)],
            reqs,
            cwd=bundle,
            env=rpc_env,
            timeout=DEFAULT_RPC_TIMEOUT_SECONDS,
            shutdown_request=shutdown_req,
        )
    except (TimeoutError, RuntimeError) as exc:
        raise SystemExit(str(exc)) from exc

    for i in range(1, 10):
        if i not in res or 'result' not in res[i]:
            raise SystemExit(f'RPC req {i} failed: {res.get(i)} stderr={stderr_text}')

    if res[10]['result']['cuda_env']['state'] != 'pending':
        raise SystemExit('Fast settings did not defer CUDA diagnostics')
    for label, rid in (('fast', 10), ('save', 3), ('get', 4), ('doctor', 5)):
        svc = res[rid]['result']['ai']['services'][0]
        if svc.get('has_key') is not True:
            raise SystemExit(f'{label} has_key mismatch: {svc}')
        if 'key' in svc or 'sk-ci-dummy-key' in json.dumps(res[rid]):
            raise SystemExit(f'{label} leaked secret key')

    cuda_env = res[5]['result'].get('cuda_env') or {}
    if cuda_env.get('state') not in ('not_installed', 'ready', 'cuda_build_no_gpu', 'cpu_torch_mismatch', 'incomplete'):
        raise SystemExit(f'Invalid cuda_env reported by env.doctor: {cuda_env}')

    if len(res[6]['result']) != 2:
        raise SystemExit(f"Expected 2 seeded notes, got: {res[6]['result']}")
    if '最大流最小割定理' not in res[7]['result'].get('summary', ''):
        raise SystemExit(f"Unexpected notes.read summary: {res[7]['result']}")

    print('ISOLATED_RPC_OK', json.dumps({
        'notes': len(res[6]['result']),
        'rpc_python': res[2]['result']['python'],
        'cuda_env_state': cuda_env.get('state'),
    }))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
