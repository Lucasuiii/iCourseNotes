import { execFileSync, spawn } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import { createRequire } from 'node:module';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';

const [appExe, ws, bundlePy] = process.argv.slice(2);
if (!appExe || !ws || !bundlePy) throw new Error('usage: question_smoke.mjs <appExe> <ws> <bundlePy>');
const runnerTemp = process.env.RUNNER_TEMP;
if (process.env.GITHUB_ACTIONS !== 'true' || !runnerTemp ||
    path.relative(runnerTemp, ws) !== 'smoke-workspace') {
  throw new Error('Only run against the synthetic installer workspace in CI');
}
const { chromium } = createRequire(path.join(runnerTemp, 'package.json'))('playwright-core');

const LOOKUP_ID = 'local:2026122402', MODEL = 'smoke-model';
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const freePort = () => new Promise((res, rej) => {
  const s = net.createServer().once('error', rej);
  s.listen(0, '127.0.0.1', () => { const { port } = s.address(); s.close((e) => (e ? rej(e) : res(port))); });
});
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
let child, browser, exited, spawnErr;
try {
  await new Promise((res, rej) => server.once('error', rej).listen(0, '127.0.0.1', res));
  const apiBase = `http://127.0.0.1:${server.address().port}/v1`, cdpPort = await freePort();
  execFileSync(bundlePy, ['-c', seedPy, ws, apiBase], {
    cwd: path.resolve(bundlePy, '..', '..'), stdio: 'inherit', timeout: 30000,
    env: { ...process.env, PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8' },
  });
  child = spawn(appExe, ['--workspace', ws], {
    stdio: 'inherit',
    env: { ...process.env, WEBVIEW2_USER_DATA_FOLDER: userDataDir, NO_PROXY: '127.0.0.1,localhost,::1',
      WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS: `--remote-debugging-address=127.0.0.1 --remote-debugging-port=${cdpPort}` },
  });
  child.once('error', (e) => { spawnErr = e; });
  exited = new Promise((r) => child.once('exit', (code, signal) => r({ code, signal })));
  // WebView2 can take time to initialise a new profile. Separate listener
  // readiness from protocol negotiation and keep both on the loopback host.
  const cdpEnd = Date.now() + 60000;
  const host = `127.0.0.1:${cdpPort}`;
  while (true) {
    if (spawnErr) throw spawnErr;
    if (child.exitCode !== null) throw new Error(`app exited early: ${child.exitCode}`);
    try {
      const response = await fetch(`http://${host}/json/version`, { signal: AbortSignal.timeout(2000), redirect: 'error' });
      if (!response.ok) throw new Error(`CDP discovery HTTP ${response.status}`);
      const { webSocketDebuggerUrl } = await response.json();
      const endpoint = new URL(webSocketDebuggerUrl);
      if (endpoint.protocol !== 'ws:' || endpoint.host !== host) throw new Error('Unexpected WebView2 endpoint');
      browser = await chromium.connectOverCDP(endpoint.href, { timeout: 8000 });
      break;
    } catch (error) {
      if (Date.now() > cdpEnd) {
        const profile = fs.existsSync(path.join(userDataDir, 'EBWebView'));
        throw new Error(`WebView2 CDP timeout (profile created: ${profile})`, { cause: error });
      }
      await sleep(300);
    }
  }
  const ctx = browser.contexts()[0];
  const page = ctx.pages().find((p) => /tauri\.localhost/i.test(p.url())) ?? ctx.pages()[0] ?? await ctx.waitForEvent('page', { timeout: 15000 });
  page.setDefaultTimeout(15000);
  await page.getByRole('button', { name: '随读提问', exact: true }).click({ timeout: 30000 });
  await page.getByRole('button', { name: '模型与设置', exact: true }).filter({ hasText: 'LocalSmoke' }).waitFor({ timeout: 20000 });
  await page.getByRole('textbox', { name: '输入问题' }).fill('验证随读提问流程', { timeout: 20000 });
  await page.getByRole('button', { name: '发送', exact: true }).click();
  const frame = page.frameLocator('iframe.question-transcript');
  await frame.locator('.answer').filter({ hasText: 'SMOKE-ANSWER-OK' }).waitFor({ timeout: 45000 });
  await frame.locator('details.tools > summary').click();
  await frame.locator('.reasoning').waitFor({ state: 'visible', timeout: 5000 });
  const err = (await frame.locator('.error').textContent())?.trim() || '';
  const tools = (await frame.locator('.tool-list').textContent()) || '', reason = (await frame.locator('.reasoning').textContent()) || '';
  if (err || !tools.includes('查阅笔记') || !reason.includes('SMOKE-REASON-1') || !reason.includes('SMOKE-REASON-2')) throw new Error(`transcript failed: ${err} | ${tools} | ${reason}`);
  if (chatCalls !== 2 || !sawNote || bad.length) throw new Error(`loopback mismatch: calls=${chatCalls} sawNote=${sawNote} bad=${bad}`);

  // Exercise the shared chat selection bridge with a real rendered answer.
  await frame.locator('.answer').evaluate(el => {
    const selection = el.ownerDocument.getSelection();
    selection.selectAllChildren(el.querySelector('p') ?? el);
  });
  await frame.locator('#followup').click();
  await page.locator('.sq-source-jump').filter({ hasText: 'SMOKE-ANSWER-OK' }).waitFor();
  await page.getByRole('button', { name: '关闭', exact: true }).click();
  const result = await Promise.race([exited, sleep(10000)]);
  if (result?.code !== 0) throw new Error('Application failed to exit cleanly');
  console.log('QUESTION_SMOKE_OK', JSON.stringify({ chatCalls, sawNote }));
} finally {
  await browser?.close().catch(() => {});
  if (child && !spawnErr && child.exitCode === null) {
    if (process.platform === 'win32') try { execFileSync('taskkill', ['/PID', String(child.pid), '/T', '/F'], { stdio: 'ignore' }); } catch {}
    else child.kill('SIGKILL');
    await exited;
  }
  server.closeAllConnections?.();
  await new Promise((r) => server.close(r));
  try { fs.rmSync(userDataDir, { recursive: true, force: true }); } catch {}
}
