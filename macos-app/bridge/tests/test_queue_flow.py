"""End-to-end queue / pause / resume test against a simulated backend.

Builds a throwaway project tree (real bridge, real app templates, the real
encrypted Store from the active source) whose `scripts.local_history_refresh`
is a fake that saves one block per 0.3 s and honours SIGINT like the real one.
Run:  work/qwen-local-asr-test-env/bin/python local-app/bridge/tests/test_queue_flow.py
"""
import json, os, shutil, subprocess, sys, tempfile, time
from pathlib import Path

APP = Path(__file__).resolve().parents[2]
REAL = Path(os.environ.get("ICOURSE_PROJECT_ROOT", APP.parent))

FAKE_REFRESH = r'''
import argparse, json, os, sys, time
from pathlib import Path
from scripts.local_history.storage import Store
p = argparse.ArgumentParser(); p.add_argument('--env-file'); p.add_argument('--run-dir'); p.add_argument('--campus-mode')
p.add_argument('--automatic-terms', action='store_true'); p.add_argument('--mlx-batch-size'); p.add_argument('--review-scope')
p.add_argument('--transcript-only', action='store_true')
p.add_argument('command'); p.add_argument('rest', nargs='*'); a, _ = p.parse_known_args()
key = Path(json.loads(Path('.local-history-refresh/settings.json').read_text())['key_file']).read_text().strip()
s = Store(Path(a.run_dir), key); tag = os.environ['FAKE_TAG']
if a.command != 'run': sys.exit(0)
progress = s.read('progress.enc') if s.exists('progress.enc') else {'lectures': {}}
state = s.read(tag+'.enc') if s.exists(tag+'.enc') else {'stage': 'asr', 'rows': [], 'spec': {'plan': {'blocks': list(range(12))}, 'audio_seconds': 600}}
try:
    while len(state['rows']) < 12:
        time.sleep(0.3); state['rows'].append({'chunk_id': len(state['rows']), 'start': 0.0, 'end': 1.0, 'text': 'x'}); s.save(tag+'.enc', state)
    state['stage'] = 'transcript_ready' if a.transcript_only else 'complete'
    if a.transcript_only:
        state['transcript_segments'] = [{'start_ms': 0, 'end_ms': 1000, 'text': '虚构的条件概率课程'}]
        state['recognition_coverage'] = {'missing_seconds': 0}
    s.save(tag+'.enc', state)
    progress['lectures'][tag] = {'status': state['stage']}; s.save('progress.enc', progress)
except KeyboardInterrupt:
    progress['lectures'][tag] = {'status': 'paused'}; progress['status'] = 'paused'; s.save('progress.enc', progress)
'''

FAKE_AGY = r'''
import json, sys
from pathlib import Path
args = sys.argv
request = json.loads(sys.stdin.readline())
assert request['event'] == 'user' and '虚构的条件概率课程' in request['message']['content']
assert args[args.index('--model') + 1] == 'gemini-4-hydrogen-high'
settings = json.loads(args[args.index('--settings') + 1])
assert not settings['useG1Credits'] and 'command(*)' in settings['permissions']['deny']
attempt_file = Path.home()/'agy-attempts'
attempt = int(attempt_file.read_text()) + 1 if attempt_file.exists() else 1
attempt_file.write_text(str(attempt))
if attempt == 1:
    print(json.dumps({'event': 'result', 'result': {'status': 'ERROR', 'error': '429 quota'}}))
    sys.exit(1)
print(json.dumps({'event': 'result', 'result': {'status': 'SUCCESS', 'response': '## 条件概率\n\n虚构成稿。'}}))
'''


def bridge(root, *args):
    out = subprocess.run([str(PY), str(root/'local-app/bridge/app_bridge.py'), *args], capture_output=True, text=True, cwd=root, env=dict(os.environ, ICOURSE_PROJECT_ROOT=str(root)))
    return json.loads(out.stdout)


def wait(pred, timeout=40):
    end = time.time()+timeout
    while time.time() < end:
        v = pred()
        if v: return v
        time.sleep(0.3)
    raise AssertionError('timeout')


def main():
    global SOURCE, PY
    SOURCE = Path(json.loads((REAL/'work/local-runtime/active-source.json').read_text())['path'])
    PY = REAL/'work/qwen-local-asr-test-env/bin/python'
    root = Path(tempfile.mkdtemp(prefix='icourse-app-test-'))
    try:
        work = root/'work'; rt = work/'local-runtime'
        (work/'qwen-local-asr-test-env/bin').mkdir(parents=True)
        (work/'qwen-local-asr-test-env/bin/python').symlink_to(PY)
        shutil.copytree(APP/'bridge', root/'local-app/bridge')
        src = rt/'fake-source'; (src/'scripts/local_history').mkdir(parents=True); (src/'.git').mkdir()
        shutil.copy(SOURCE/'scripts/local_history/storage.py', src/'scripts/local_history/storage.py')
        (src/'scripts/__init__.py').write_text(''); (src/'scripts/local_history/__init__.py').write_text('')
        (src/'scripts/local_history_refresh.py').write_text(FAKE_REFRESH)
        (src/'src').symlink_to(SOURCE/'src', target_is_directory=True)
        (src/'.local-history-refresh').mkdir(); (root/'key').write_text('test-key-not-secret-'+'0'*32)
        (src/'.local-history-refresh/settings.json').write_text(json.dumps({'key_file': str(root/'key'), 'env_files': []}))
        (rt/'active-source.json').write_text(json.dumps({'path': str(src), 'sha': 'test'}))
        # Two prepared lectures in one queue, built the way cmd_start renders templates.
        sys.path.insert(0, str(root/'local-app/bridge')); os.environ['FAKE_TAG'] = 'x'
        q = work/'local-latest-new-test'; q.mkdir()
        targets = []
        for cid, sid in [('1', '11'), ('2', '22')]:
            r = work/f'local-latest-{cid}-{sid}-test'; r.mkdir(); (r/'repo').symlink_to(src)
            text = (APP/'bridge/templates/app_run_once.py').read_text()
            for k, v in {'@@RUN_NAME@@': r.name, '@@COURSE_ID@@': cid, '@@SUB_ID@@': sid, '@@DAY@@': '2026-10-30', '@@COURSE_TITLE@@': 'T'+cid}.items():
                text = text.replace(k, v)
            # the fake backend needs to know the tag; also skip macmon/caffeinate side effects
            text = text.replace("env=dict(os.environ,", "env=dict(os.environ,FAKE_TAG=TAG,")
            (r/'app_run_once.py').write_text(text); (r/'queue.env').write_text('')
            (r/'selection.json').write_text(json.dumps({'course_id': cid, 'sub_id': sid, 'date': '2026-10-30', 'course_title': 'T'+cid}))
            targets.append({'course_id': cid, 'sub_id': sid, 'course_title': 'T'+cid, 'date': '2026-10-30', 'control': str(r), 'output': str(root/'outputs'/r.name)})
        (q/'targets.json').write_text(json.dumps(targets)); shutil.copy(APP/'bridge/templates/app_queue.py', q/'app_queue.py')
        env = dict(os.environ, DYLD_FALLBACK_LIBRARY_PATH='/opt/homebrew/lib')
        log = open(q/'coordinator-private.log', 'ab')
        subprocess.Popen([str(PY), str(q/'app_queue.py')], cwd=root, env=env, stdout=log, stderr=log, start_new_session=True)

        def snap():
            return bridge(root, 'status', '--queue', str(q))['queues'][0]
        wait(lambda: (snap()['lectures'][0].get('saved_blocks') or 0) >= 3)
        s = snap(); assert s['status'] == 'running' and s['coordinator_alive'], s
        print('running, blocks', s['lectures'][0]['saved_blocks'], 'stage', s['lectures'][0]['stage'], 'safe', s['lectures'][0]['safe_to_pause'])
        r = bridge(root, 'pause', '--control', str(q)); assert r['ok'] and r['signalled_worker'], r
        s = wait(lambda: (lambda x: x if x['status'] == 'paused' and not x['coordinator_alive'] else None)(snap()))
        first = s['lectures'][0]; assert first['status'] == 'paused' and 3 <= first['saved_blocks'] < 12, first
        assert s['lectures'][1]['status'] == 'pending', s['lectures'][1]
        print('paused at', first['saved_blocks'], 'blocks; second lecture untouched')
        r = bridge(root, 'resume', '--control', str(q)); assert r['ok'], r
        s = wait(lambda: (lambda x: x if x['status'] == 'awaiting_content_review' and not x['coordinator_alive'] else None)(snap()), 60)
        assert all(l['status'] == 'awaiting_content_review' and l['saved_blocks'] == 12 for l in s['lectures']), s
        st = json.loads((Path(targets[0]['control'])/'execution-status.json').read_text())
        assert st['authorized_resume'] and st['resume_attempt'] == 1, st
        assert (Path(targets[0]['control'])/'app-resume-1-started.json').exists()
        # finished lectures are never rerun
        r = bridge(root, 'resume', '--control', str(q)); assert r['ok'], r
        time.sleep(3); s = snap(); assert s['status'] == 'awaiting_content_review', s
        assert not (Path(targets[0]['control'])/'app-resume-2-started.json').exists()
        assert not (Path(targets[1]['control'])/'app-resume-1-started.json').exists()
        print('resumed from checkpoint, both lectures complete (12/12), no rerun of finished lectures')
        r = bridge(root, 'pause', '--control', str(q)); assert not r['ok'], r
        print('pause refused when queue idle:', r['message'])

        # Use the normal bridge entry to start a new Gemini lecture. The fake CLI
        # reports quota exhaustion once, then returns Markdown on explicit retry.
        fake_home = root/'fake-home'
        fake_agy = fake_home/'.local/bin/agy'
        fake_agy.parent.mkdir(parents=True)
        fake_agy.write_text(f'#!{PY}\n'+FAKE_AGY)
        fake_agy.chmod(0o700)
        os.environ['HOME'] = str(fake_home)
        os.environ['ICOURSE_QUEUE_POLL'] = '0.2'
        subprocess.run(['git', 'init', '-q', str(src)], check=True)
        # The fake tree already has a .git directory but no commits.
        subprocess.run(['git', '-C', str(src), '-c', 'user.email=fixture@example.test',
                        '-c', 'user.name=Fixture', 'commit', '-q', '--allow-empty', '-m', 'fixture'], check=True)
        sha = subprocess.check_output(['git', '-C', str(src), 'rev-parse', 'HEAD'], text=True).strip()
        (rt/'templates').mkdir()
        for name in ('read_progress.py', 'read_queue.py'):
            (rt/'templates'/name).write_text('# unused fixture\n')
        wrapper = root/'local-app/bridge/templates/app_run_once.py'
        wrapper.write_text(wrapper.read_text().replace("env=dict(os.environ,", "env=dict(os.environ,FAKE_TAG=TAG,"))
        q = work/'local-latest-new-gemini-test'
        q.mkdir()
        (q/'repo').symlink_to(src)
        (q/'source.json').write_text(json.dumps({'sha': sha}))
        lecture = {'course_id': '3', 'sub_id': '33', 'date': '2026-12-05', 'course_title': '模拟课程'}
        (q/'inventory.json').write_text(json.dumps({'status': 'complete', 'source_sha': sha, 'mode': 'direct',
                                                   'unrecognized_available': [lecture]}))
        r = bridge(root, 'start', '--control', str(q), '--sub-ids', '33',
                   '--agy-model', 'gemini-4-hydrogen-high')
        assert r['ok'] and r['claim'] is None, r
        failed = wait(lambda: (lambda x: x if x['status'] == 'finished_with_failures' else None)(snap()))
        row = failed['lectures'][0]
        assert row['status'] == 'failed' and row['phase'] == 'agy_summary' and '额度' in row['summary_error'], row
        transcript = Path(row['output'])/'transcript.md'
        assert '虚构的条件概率课程' in transcript.read_text()
        stamp = transcript.stat().st_mtime_ns
        r = bridge(root, 'resume', '--control', str(q), '--retry-failed'); assert r['ok'], r
        complete = wait(lambda: (lambda x: x if x['status'] == 'completed' else None)(snap()))
        assert complete['lectures'][0]['summary_version']
        assert transcript.stat().st_mtime_ns == stamp
        assert not (Path(row['control'])/'app-resume-1-started.json').exists()
        note = bridge(root, 'note', '--sub-id', '33', '--external')['note']
        assert '虚构成稿' in note['summary'] and '虚构的条件概率课程' in note['transcript'], note
        assert (fake_home/'agy-attempts').read_text() == '2'
        print('Gemini 自动成稿、额度错误、复用转录重试与本地笔记回读通过')
        print('OK')
    finally:
        if os.environ.get("KEEP"): print("kept", root)
        else: shutil.rmtree(root, ignore_errors=True)


if __name__ == '__main__':
    main()
