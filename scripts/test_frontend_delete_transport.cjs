const assert = require('node:assert/strict');
const { webcrypto } = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const { JSDOM } = require('jsdom');
const root = path.resolve(__dirname, '..');
const requestId = '12345678-1234-4234-8234-123456789abc';

async function scenario({
  state = 'active', dbKey = 'synthetic-key-'.repeat(3),
  dispatchStatus = 204, networkFailure = false,
} = {}) {
  const dom = new JSDOM('', { url: 'https://fixture.invalid/', runScripts: 'outside-only' });
  const w = dom.window;
  Object.defineProperty(w, 'crypto', { value: webcrypto });
  w.TextEncoder = TextEncoder;
  w.TextDecoder = TextDecoder;
  for (const filename of ['crypto.js', 'github.js']) {
    w.eval(fs.readFileSync(path.join(root, 'frontend/js', filename), 'utf8'));
  }
  w._newRequestId = () => requestId;
  const requests = [];
  w.fetch = async (url, options = {}) => {
    const method = options.method || 'GET';
    requests.push({ url, method, body: options.body });
    if (method === 'GET' && url.includes('/workflows/')) return { ok: true, json: async () => ({ state }) };
    if (method === 'POST' && url.endsWith('/dispatches')) {
      if (networkFailure) throw Error('POST response lost');
      return { status: dispatchStatus, text: async () => { throw Error('optional response body unreadable'); } };
    }
    throw Error('unexpected request');
  };
  let error;
  try {
    await w.ICS.github.triggerDeleteWorkflow('example', 'notes', 'main', 'synthetic-token', ['10'], [], dbKey);
  } catch (err) {
    error = err;
  } finally {
    dom.window.close();
  }
  return { error, requests };
}

(async () => {
  let result = await scenario({ state: 'disabled_manually' });
  assert.equal(result.error.dispatchOutcome, 'not_sent');
  assert.match(result.error.message, /已停用/);
  assert.equal(result.requests.length, 1, 'Disabled workflow must not dispatch');

  result = await scenario({ dbKey: 'short' });
  assert.equal(result.error.dispatchOutcome, 'not_sent');
  assert.match(result.error.message, /DB_ENCRYPTION_KEY/);
  assert.ok(!result.requests.some(request => request.method === 'POST'));

  for (const dispatchStatus of [400, 401, 403, 404, 409, 422]) {
    result = await scenario({ dispatchStatus });
    assert.equal(result.error.dispatchOutcome, 'rejected');
    assert.equal(result.error.httpStatus, dispatchStatus);
    assert.equal(result.requests.filter(request => request.method === 'POST').length, 1);
  }

  for (const options of [{ networkFailure: true }, { dispatchStatus: 500 }, { dispatchStatus: 503 }, { dispatchStatus: 429 }]) {
    result = await scenario(options);
    assert.equal(result.error.dispatchOutcome, 'unknown');
    assert.equal(result.requests.filter(request => request.method === 'POST').length, 1, 'Unknown POST is never retried');
  }

  for (const dispatchStatus of [200, 204]) {
    result = await scenario({ dispatchStatus });
    assert.equal(result.error, undefined);
    const post = result.requests.find(request => request.method === 'POST');
    const body = JSON.parse(post.body);
    assert.equal(body.ref, 'main');
    assert.deepEqual(Object.keys(body.inputs).sort(), ['request_ciphertext', 'request_id']);
    assert.equal(body.inputs.request_id, requestId);
    assert.equal(Buffer.from(body.inputs.request_ciphertext, 'base64').subarray(0, 8).toString(), 'ICSGCM01');
    assert.equal(result.requests.length, 2);
  }
  console.log('Encrypted preparation, disabled workflow, rejected dispatch and unknown POST classifications passed.');
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
