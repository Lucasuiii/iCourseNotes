const assert = require('node:assert/strict');
const { createHash, webcrypto } = require('node:crypto');
const { gzipSync } = require('node:zlib');
const { readFileSync } = require('node:fs');
const { JSDOM } = require('jsdom');
const { indexedDB } = require('fake-indexeddb');

const password = 'x'.repeat(48);
const blobs = new Map(), entries = [], meta = [];
let active = 0, peak = 0, requests = [], attached = [];
const hash = bytes => createHash('sha256').update(bytes).digest('hex');

function page(storage = indexedDB) {
  const w = new JSDOM('', {url:'https://fixture.github.io/notes/',runScripts:'outside-only'}).window;
  Object.assign(w,{indexedDB:storage, Uint8Array, TextEncoder, TextDecoder, DecompressionStream});
  Object.defineProperty(w,'crypto',{value:webcrypto});
  for (const file of ['crypto','cipher-cache','app-state','app-loader','app-navigation','app-features','app']) {
    w.eval(readFileSync(__dirname + '/../frontend/js/' + file + '.js','utf8'));
  }
  let factory;
  w.Alpine = {data: (_, fn) => factory = fn};
  w.document.dispatchEvent(new w.Event('alpine:init'));
  w.ICS.github = {
    async fetchShardManifest() {
      requests.push('tree');
      return {format:'sharded',index:{sha:'index'},shards:entries};
    },
    async fetchBlobBytes(owner, repo, sha) {
      requests.push(sha);
      peak = Math.max(peak, ++active);
      await new Promise(resolve => setTimeout(resolve,sha === entries[0].sha ? 25 : 5));
      active--;
      return blobs.get(sha);
    }
  };
  w.ICS.db = {initEmpty(){attached = [];}, attachShard(bytes){attached.push(bytes[0]);}, getCourses(){return [];}};
  const app = factory();
  Object.assign(app,{repoOwner:'owner',repoName:'notes',setup:{dbkey:password,token:'dummy'},_toast(){}});
  async function load() {
    requests = [];
    await app.testAndSave(false);
    assert.equal(app.view,'courses',app.setupError);
    assert.deepEqual(attached,[0,1,2,3,4,5]);
    assert.deepEqual(requests.slice(0,2),['tree','index']);
    return requests.slice(2);
  }
  return {w,app,load};
}

(async () => {
  const first = page();
  const {encrypt} = first.w.ICS.crypto;
  async function replace(i) {
    const bytes = await encrypt(gzipSync(Uint8Array.of(i)),password);
    const sha = hash(bytes).slice(0,40), name = String(i);
    entries[i] = {name,sha};
    meta[i] = {name,sha256:hash(bytes)};
    blobs.set(sha,bytes);
  }
  async function publish() {
    blobs.set('index', await encrypt(new TextEncoder().encode(JSON.stringify({version:5,shards:meta})),password));
  }
  for(let i=0;i<6;i++) await replace(i);
  await publish();
  assert.equal((await first.load()).length,6);
  assert.equal(peak,4);
  const {w,app,load} = page();
  assert.deepEqual(await load(),[]);
  const store = w.ICS.cipherCache.scope('owner','notes','data');
  for(const {sha} of entries) assert.deepEqual(await store.read(sha),blobs.get(sha));
  assert.equal(await w.ICS.cipherCache.scope('owner','fork','data').read(entries[0].sha),undefined);
  const offline = (dbkey=password, repo='notes') => w.ICS.appLoader.loadDatabase({
    owner:'owner', repo, branch:'data', creds:{dbkey}, offline:true
  });
  requests = [];
  assert.ok(await offline());
  assert.deepEqual(attached,[0,1,2,3,4,5]);
  const snapshot = await store.read('snapshot');
  assert.ok(w.ICS.crypto.isAuthenticated(snapshot));
  assert(!Buffer.from(snapshot).includes(entries[0].sha));
  await assert.rejects(offline('z'.repeat(48)));
  const fork = w.ICS.cipherCache.scope('owner','fork','data');
  await fork.write('snapshot', snapshot);
  await assert.rejects(offline(password,'fork'), 'a snapshot cannot be replayed across repositories');
  assert.deepEqual(requests,[], 'offline reads must not contact GitHub');
  // Simulate real foreground events and elapsed time without sleeping.
  const live = page();
  const win = live.w, reader = live.app;
  let now = 1_000_000, timer, delay, hidden = false;
  win.Date.now = () => now;
  Object.defineProperty(win.document, 'hidden', {get: () => hidden});
  win.setTimeout = (fn, ms) => { timer = fn; delay = ms; return 1; };
  win.clearTimeout = () => { timer = null; };
  const resume = () => win.document.dispatchEvent(new win.Event('visibilitychange'));
  reader._bindNoteChecks();
  let resolveTree, checks = 0;
  win.ICS.github.fetchShardManifest = () => {
    checks++;
    return new Promise(resolve => { resolveTree = resolve; });
  };
  await reader.testAndSave();
  assert.equal(reader.view,'courses','local startup must not wait for the network');
  assert.equal(checks,1);
  resume();
  assert.equal(checks,1,'overlapping checks coalesce');
  resolveTree({index:{sha:'index'}});
  await Promise.resolve();
  await Promise.resolve();
  assert.equal(reader.notesUpdated,false);
  assert.equal(delay,900000);
  reader.view = 'detail';
  reader.marksDirty = true;
  now += 299999; resume();
  assert.equal(checks,1);
  now++; resume();
  assert.equal(checks,2);
  resolveTree({index:{sha:'next'}});
  await new Promise(resolve => setImmediate(resolve));
  assert(reader.notesUpdated && reader.marksDirty);
  assert.equal(reader.view,'detail');
  now += 900000;
  win.ICS.github.fetchShardManifest = async () => { checks++; throw Error('offline'); };
  await timer();
  assert.equal(checks,3);
  assert(reader.checkFailed && reader.notesUpdated);
  assert.equal(reader.view,'detail');
  hidden = true; now += 900000;
  await timer();
  assert.equal(checks,3);
  hidden = false;
  win.ICS.github.fetchShardManifest = () => new Promise(resolve => {resolveTree = resolve;});
  resume();
  reader.stopNoteChecks();
  resolveTree({index:{sha:'next'}});
  await new Promise(resolve => setImmediate(resolve));
  assert(!reader.notesUpdated && !timer,'late check cannot revive a closed session');
  reader.marksDirty = false;
  reader.useOffline = true;
  win.ICS.github.fetchShardManifest = async () => { checks++; };
  await reader.testAndSave();
  resume();
  assert(reader.offline && !timer);
  assert.equal(checks,3);
  const old = entries[2].sha;
  await replace(2);
  await publish();
  assert.deepEqual(await load(),[entries[2].sha]);
  assert.equal(await store.read(old),undefined);
  await store.write(entries[0].sha,blobs.get(entries[1].sha));
  requests = [];
  await assert.rejects(offline(), /分片缺失或损坏/);
  assert.deepEqual(requests,[], 'offline corruption cannot trigger a network fallback');
  requests = [];
  await app.testAndSave();
  assert.equal(app.view, 'courses');
  assert.deepEqual(requests, ['tree','index',entries[0].sha], 'damaged local startup repairs online');
  app.setup.dbkey = 'w'.repeat(48);
  requests = [];
  await app.testAndSave();
  assert.equal(app.view,'setup');
  assert.deepEqual(requests,['tree','index']);
  app.setup.dbkey = password;
  await app.clearCipherCache();
  await assert.rejects(offline(), /没有完整离线副本/);
  assert.equal((await load()).length,6);
  await app.setCacheEnabled(false);
  assert.equal((await load()).length,6);
  await assert.rejects(offline(), /没有完整离线副本/);
  await app.setCacheEnabled(true);
  assert.equal(await store.read(entries[0].sha),undefined);
  assert.equal((await page(null).load()).length,6);
  blobs.set(entries[0].sha,blobs.get(entries[1].sha));
  await app.testAndSave();
  assert.match(app.setupError,/digest mismatch/);
})().catch(error => {console.error(error); process.exitCode = 1;});
