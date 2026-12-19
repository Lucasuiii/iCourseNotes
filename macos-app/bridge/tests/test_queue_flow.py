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
key = os.environ.get('DB_ENCRYPTION_KEY') if os.environ.get('ICOURSE_PERSONAL') == '1' else Path(json.loads(Path('.local-history-refresh/settings.json').read_text())['key_file']).read_text().strip()
s = Store(Path(a.run_dir), key); tag = os.environ['FAKE_TAG']
assert a.campus_mode == ('webvpn' if tag == '2-22' else 'auto')
assert a.mlx_batch_size == ('2' if tag == '2-22' else '8')
assert 'ICOURSE_HANDOUT_API' not in os.environ
if Path(a.env_file).is_file() and 'AGY_ENABLED=true' in Path(a.env_file).read_text():
    from src.ai.agy_provider import normalize_agy_model
    chosen = next(line.split('=', 1)[1] for line in Path(a.env_file).read_text().splitlines() if line.startswith('AGY_MODEL='))
    assert normalize_agy_model(chosen) == chosen
if a.command == 'plan':
    s.save('manifest.enc', {'mlx_batch_size': int(a.mlx_batch_size), 'campus_access': a.campus_mode})
Path(a.env_file).read_text()
if a.command != 'run': sys.exit(0)
progress = s.read('progress.enc') if s.exists('progress.enc') else {'lectures': {}}
state = s.read(tag+'.enc') if s.exists(tag+'.enc') else {'stage': 'asr', 'rows': [], 'spec': {'plan': {'blocks': list(range(12))}, 'audio_seconds': 600}}
try:
    while len(state['rows']) < 12:
        # Deterministic pause point even while the test host is compiling Swift.
        if tag == '1-11' and len(state['rows']) == 4 and not progress['lectures']:
            time.sleep(30)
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

def bridge(root, *args, payload=None):
    out = subprocess.run([str(PY), str(root/'local-app/bridge/app_bridge.py'), *args], input=json.dumps(payload) if payload else None, capture_output=True, text=True, cwd=root, env=dict(os.environ, ICOURSE_PROJECT_ROOT=str(root)))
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
        personal = '--personal' in sys.argv
        if personal:
            bundled = root/'local-app/engine/source/src/ai'
            bundled.mkdir(parents=True)
            shutil.copy(APP.parent/'src/ai/agy_provider.py', bundled)
        src = rt/'fake-source'; (src/'scripts/local_history').mkdir(parents=True); (src/'.git').mkdir()
        for module in ('storage.py', 'note_cache.py'):
            shutil.copy(SOURCE/'scripts/local_history'/module, src/'scripts/local_history'/module)
        (src/'scripts/__init__.py').write_text(''); (src/'scripts/local_history/__init__.py').write_text('')
        (src/'scripts/local_history_refresh.py').write_text(FAKE_REFRESH)
        (src/'scripts/local_history/providers.py').touch()
        (src/'src').symlink_to(SOURCE/'src', target_is_directory=True)
        (src/'.local-history-refresh').mkdir(); (root/'key').write_text('test-key-not-secret-'+'0'*32)
        (src/'.local-history-refresh/settings.json').write_text(json.dumps({'key_file': str(root/'key'), 'env_files': []}))
        (rt/'active-source.json').write_text(json.dumps({'path': str(src), 'sha': 'test'}))
        os.environ['ICOURSE_QUEUE_POLL'] = '0.25'
        if personal:
            os.environ.update(ICOURSE_PERSONAL='1', ICOURSE_ENGINE_ROOT=str(root),
                              DB_ENCRYPTION_KEY='test-key-not-secret-'+'0'*32, COURSE_IDS='3')
            (src/'.local-history-refresh/settings.json').unlink()
        finished = 'completed' if personal else 'awaiting_content_review'
        # Two prepared lectures in one queue, built the way cmd_start renders templates.
        sys.path.insert(0, str(root/'local-app/bridge')); os.environ['FAKE_TAG'] = 'x'
        q = work/'local-latest-new-test'; q.mkdir()
        sys.path.insert(0, str(SOURCE))
        from scripts.local_history.storage import Store
        targets = []
        for cid, sid in [('1', '11'), ('2', '22')]:
            r = work/f'local-latest-{cid}-{sid}-test'; r.mkdir(); (r/'repo').symlink_to(src)
            Store(r/('lecture-'+sid), (root/'key').read_text()).save(
                'manifest.enc', {'mlx_batch_size': 8 if sid == '11' else 2, 'campus_access': 'auto' if sid == '11' else 'webvpn'})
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
        s = wait(lambda: (lambda x: x if x['status'] == finished and not x['coordinator_alive'] else None)(snap()), 60)
        assert all(l['status'] == finished and l['saved_blocks'] == 12 for l in s['lectures']), s
        st = json.loads((Path(targets[0]['control'])/'execution-status.json').read_text())
        assert st['authorized_resume'] and st['resume_attempt'] == 1, st
        assert (Path(targets[0]['control'])/'app-resume-1-started.json').exists()
        # finished lectures are never rerun
        r = bridge(root, 'resume', '--control', str(q)); assert r['ok'], r
        time.sleep(3); s = snap(); assert s['status'] == finished, s
        assert not (Path(targets[0]['control'])/'app-resume-2-started.json').exists()
        assert not (Path(targets[1]['control'])/'app-resume-1-started.json').exists()
        print('resumed from checkpoint, both lectures complete (12/12), no rerun of finished lectures')
        r = bridge(root, 'pause', '--control', str(q)); assert not r['ok'], r
        print('pause refused when queue idle:', r['message'])

        # New Gemini jobs must reach the same review gate as DeepSeek jobs.
        fake_bin = root/'bin'
        fake_bin.mkdir()
        fake_agy = fake_bin/'agy'
        os.environ['HOME'] = str(root)
        expected = 'gemini-helium-medium' if personal else 'gemini-4-hydrogen-medium'
        fake_agy.write_text(f"#!{Path(sys.executable).resolve()}\nexpected = {expected!r}\n" + """
import json, sys
from pathlib import Path
assert sys.argv[sys.argv.index('--model') + 1] == expected
assert '原始摘要' in sys.stdin.read()
assert Path('page-1.txt').read_text() == 'abc'
print(json.dumps(dict(event='step_update', step_update=dict(step_type='tool',tool_name='read_file',
    state='DONE',tool_info=dict(parameters=dict(path='page-1.txt'))))))
print(json.dumps(dict(event='result',result=dict(status='SUCCESS',
    response=json.dumps([dict(after=1, pages=[1], body='模拟补充')])))))
""")
        fake_agy.chmod(0o700)
        os.environ['PATH'] = str(fake_bin) + os.pathsep + os.environ['PATH']
        os.environ['ICOURSE_QUEUE_POLL'] = '0.2'
        subprocess.run(['git', 'init', '-q', str(src)], check=True)
        # The fake tree already has a .git directory but no commits.
        subprocess.run(['git', '-C', str(src), '-c', 'user.email=fixture@example.test',
                        '-c', 'user.name=Fixture', 'commit', '-q', '--allow-empty', '-m', 'fixture'], check=True)
        sha = subprocess.check_output(['git', '-C', str(src), 'rev-parse', 'HEAD'], text=True).strip()
        (rt/'templates').mkdir()
        for name in ('read_progress.py', 'read_queue.py', 'finalize.py', 'deliver_corrected.py', 'cleanup_completed.py'):
            (rt/'templates'/name).write_text('# unused fixture\n')
        wrapper = root/'local-app/bridge/templates/app_run_once.py'
        wrapper.write_text(wrapper.read_text().replace("env=dict(os.environ,", "env=dict(os.environ,FAKE_TAG=TAG,"))
        q = work/'local-latest-new-gemini-test'
        q.mkdir()
        (q/'repo').symlink_to(src)
        source = {'sha': sha}
        if not personal:
            source['repository'] = 'fixture/notes'
            (work/'local-app').mkdir(exist_ok=True)
            (work/'local-app/github-repository').write_text('fixture/notes')
            (rt/'templates/finalize.py').write_text("URL='https://github.com/Lucasuiii/iCourseNotes.git'")
        (q/'source.json').write_text(json.dumps(source))
        lecture = {'course_id': '3', 'sub_id': '33', 'date': '2026-12-05', 'course_title': '模拟课程'}
        (q/'inventory.json').write_text(json.dumps({'status': 'complete', 'source_sha': sha, 'mode': 'direct',
                                                   'courses': [{'course_id':'3'}], 'unrecognized_available': [lecture]}))
        plan = dict(course='3', model=expected, instructions='', pages=[
            dict(number=1, digest='a'*64, id='12345678-1234-1234-1234-123456789abc', text=True, data='YWJj')])
        if '--api-handout' in sys.argv:
            import threading
            from http.server import BaseHTTPRequestHandler, HTTPServer

            class Handler(BaseHTTPRequestHandler):
                def do_POST(self):
                    assert self.path == '/v1/chat/completions'
                    assert self.headers['Authorization'] == 'Bearer fixture-secret'
                    body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                    assert body['model'] == 'fixture/custom'
                    text = body['messages'][0]['content']
                    assert 'abc' in text and '原始摘要' in text and 'read_file' not in text
                    reply = json.dumps([dict(after=1, pages=[1], body='模拟补充')])
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(json.dumps(dict(choices=[dict(finish_reason='stop', message=dict(content=reply))])).encode())

                def log_message(self, *_):
                    pass

            server = HTTPServer(('127.0.0.1', 0), Handler)
            threading.Thread(target=server.handle_request, daemon=True).start()
            api = dict(kind='openai', id='fixture', base=f'http://127.0.0.1:{server.server_port}/v1', model='fixture/custom')
            plan.update(api=api, model=api['model'], textOnly=True)
            os.environ['ICOURSE_HANDOUT_API'] = json.dumps(dict(api, key='fixture-secret', maxTokens=4096))
        r = bridge(root, 'start', '--control', str(q), '--sub-ids', '33', '--handouts',
                   '--agy-model', expected, payload={'33': plan})
        assert r['ok'] and r['claim'] is not None, r
        target = json.loads((q/'targets.json').read_text())[0]
        control = Path(target['control'])
        (Path(target['output'])/'summary.md').write_text('### 知识点\n原始摘要')
        env = (control/'queue.env').read_text()
        assert 'AGY_ENABLED=true' in env and 'AGY_MODEL=' + expected in env
        if '--api-handout' in sys.argv:
            assert 'fixture-secret' not in env + (q/'handout-routing.json').read_text()
        assert 'SUMMARY_FIGURES=true' in env
        if personal:
            assert r['claim']['status'] == 'skipped'
            assert 'GITHUB_REPOSITORY' not in env and not (control/'app_publish.py').exists()
        else:
            assert (control/'app_publish.py').exists()
            assert 'GITHUB_REPOSITORY=fixture/notes' in env
            assert 'https://github.com/fixture/notes.git' in (control/'finalize.py').read_text()
        selected = json.loads((control/'selection.json').read_text())
        assert 'transcript_only' not in selected and 'agy_model' not in selected
        ready = wait(lambda: (lambda x: x if x['status'] == finished else None)(snap()))
        row = ready['lectures'][0]
        assert row['status'] == finished and row['phase'] == ('complete' if personal else 'independent_review'), row
        assert row['handout_status'] == 'complete', json.loads((control/'execution-status.json').read_text())
        assert not (control/'handouts/handout-request.enc').exists()
        result = bridge(root, 'note', '--control', str(control))
        assert '模拟补充' in result['note']['summary'], result
        assert '模拟补充' not in (Path(target['output'])/'summary.md').read_text()
        print('Gemini pipeline reached', finished, 'with a local handout overlay')

    finally:
        if os.environ.get("KEEP"): print("kept", root)
        else: shutil.rmtree(root, ignore_errors=True)


if __name__ == '__main__':
    main()
