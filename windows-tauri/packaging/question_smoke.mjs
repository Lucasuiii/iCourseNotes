import { execFileSync, spawn } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';

const [appExe, ws, bundlePy] = process.argv.slice(2);
if (!appExe || !ws || !bundlePy) throw new Error('usage: question_smoke.mjs <appExe> <ws> <bundlePy>');
const runnerTemp = process.env.RUNNER_TEMP;
if (process.env.GITHUB_ACTIONS !== 'true' || !runnerTemp ||
    path.relative(runnerTemp, ws) !== 'smoke-workspace') {
  throw new Error('Only run against the synthetic installer workspace in CI');
}
const LOOKUP_ID = 'local:2026122402', MODEL = 'smoke-model';
const seedPy = [
  'import sys; from pathlib import Path',
  'from windows_app.settings import Settings; from windows_app.rpc_state import WorkspaceState',
  "svc = {'id':'s-loop','name':'LocalSmoke','kind':'openai','base':sys.argv[2],'model':'smoke-model','maxTokens':2048,'key':'sk-smoke-local'}",
  "Settings(Path(sys.argv[1])).save({'ai_profiles':{'primary':'s-loop','services':[svc],'tasks':{'handout':{'service':'s-loop','model':'smoke-model'}}}})",
  "WorkspaceState(Path(sys.argv[1])).save_reader_state({'setup_seen':True,'last_note':'local:2026122401'})",
].join('\n');

let chatCalls = 0, sawNote = false;
const bad = [];
const server = http.createServer((req, res) => {
  const chunks = [];
  req.on('data', (c) => chunks.push(c));
  req.on('end', () => {
    res.setHeader('content-type', 'application/json');
    if (req.method === 'GET' && req.url === '/v1/models') return res.end(JSON.stringify({ data: [{ id: MODEL, context_window: 32768 }] }));
    if (req.method === 'POST' && req.url === '/v1/chat/completions') {
      if (req.headers.authorization !== 'Bearer sk-smoke-local') bad.push('auth');
      const first = ++chatCalls === 1;
      // The second lecture starts outside the prompt. Only an authorized lookup
      // may add its body, and neither lecture's transcript or annotations.
      const prompt = Buffer.concat(chunks).toString('utf8');
      const hasPeer = prompt.includes('SPECTRAL-BODY-MARKER-5520');
      if (first && (!prompt.includes('ALPHA-BODY-MARKER-1102') || hasPeer)) bad.push('initial scope');
      if (/TRANSCRIPT-ONLY-TOKEN|BETA-TRANSCRIPT|ANNOTATION-ONLY-TOKEN|SMOKE-REASON/.test(prompt)) bad.push('private context');
      if (!first && hasPeer) sawNote = true;
      const message = first
        ? { role: 'assistant', reasoning_content: 'SMOKE-REASON-1', content: JSON.stringify({ read: LOOKUP_ID, kind: 'summary', offset: 0 }) }
        : { role: 'assistant', reasoning_content: 'SMOKE-REASON-2', content: 'SMOKE-ANSWER-OK 已完成随读验证。\n<!--sq-title:烟雾验证-->' };
      return res.end(JSON.stringify({ choices: [{ index: 0, message, finish_reason: 'stop' }], usage: { prompt_tokens: 64, completion_tokens: 16 } }));
    }
    bad.push(`${req.method} ${req.url}`); res.statusCode = 404; res.end('{"error":"unexpected"}');
  });
});

const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'icn-sq-wv2-'));
let child, exited, deadline;
try {
  await new Promise((res, rej) => server.once('error', rej).listen(0, '127.0.0.1', res));
  const apiBase = `http://127.0.0.1:${server.address().port}/v1`;
  execFileSync(bundlePy, ['-c', seedPy, ws, apiBase], {
    cwd: path.resolve(bundlePy, '..', '..'), stdio: 'inherit', timeout: 30000,
    env: { ...process.env, PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8' },
  });
  child = spawn(appExe, ['--workspace', ws, '--question-smoke'], {
    stdio: 'inherit',
    env: { ...process.env, WEBVIEW2_USER_DATA_FOLDER: userDataDir, NO_PROXY: '127.0.0.1,localhost,::1' },
  });
  exited = new Promise((resolve, reject) => {
    child.once('error', reject);
    child.once('exit', resolve);
  });
  const code = await Promise.race([exited, new Promise(resolve => {
    deadline = setTimeout(() => resolve('timeout'), 105000);
  })]);
  const stages = { 10: 'page', 11: 'reader', 12: 'model', 13: 'input', 14: 'send',
    15: 'answer', 16: 'details', 17: 'tools or reasoning', 18: 'selection', 19: 'follow-up' };
  if (code !== 0) throw new Error(`WebView2 question check failed at ${stages[code] ?? code}, calls=${chatCalls}`);
  if (chatCalls !== 2 || !sawNote || bad.length) throw new Error(`loopback mismatch: calls=${chatCalls} sawNote=${sawNote} bad=${bad}`);

  console.log('QUESTION_SMOKE_OK', JSON.stringify({ chatCalls, sawNote }));
} finally {
  clearTimeout(deadline);
  if (child?.pid && child.exitCode === null) {
    if (process.platform === 'win32') try { execFileSync('taskkill', ['/PID', String(child.pid), '/T', '/F'], { stdio: 'ignore' }); } catch {}
    else child.kill('SIGKILL');
    await exited;
  }
  server.closeAllConnections?.();
  await new Promise((r) => server.close(r));
  try { fs.rmSync(userDataDir, { recursive: true, force: true }); } catch {}
}
