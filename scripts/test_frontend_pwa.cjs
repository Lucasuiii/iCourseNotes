const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {createHash} = require('node:crypto');
const read = path => fs.readFileSync(__dirname + '/../frontend/' + path);
const manifest = JSON.parse(read('manifest.webmanifest'));
const scope = 'https://example.invalid/nested/notes/';
const events = {};
const urls = new Set();
const self = {
  registration: {scope},
  addEventListener(name, handler) { events[name] = handler; },
  clients: {claim() {}},
};
const context = vm.createContext({self, URL, Request, caches: {
  async open() {
    return {
      addAll(requests) {
        for (const request of requests) {
          assert(request.url.startsWith(scope));
          assert.equal(request.credentials, 'omit');
          urls.add(request.url);
        }
      },
      match(url) { return urls.has(url) ? url : undefined; },
    };
  },
}, importScripts(path) { vm.runInContext(read(path).toString(),context); }});
vm.runInContext(read('sw.js').toString(),context);
function handle(url, options={}) {
  let result;
  events.fetch({request:{url:new URL(url,scope).href, method:'GET', headers:new Headers(), ...options},
    respondWith(promise) { result = promise; }});
  return result;
}
(async () => {
  let installed;
  events.install({waitUntil(promise){installed=promise;}});
  await installed;
  assert.equal(manifest.display,'standalone');
  assert.equal(await handle(manifest.start_url,{mode:'navigate'}),scope+'index.html');
  assert.equal(await handle('index.html?from=home',{mode:'navigate'}),scope+'index.html');
  for (const path of ['js/vendor/sql-wasm.wasm',self.shellFiles.find(file=>file.startsWith('reader/reader.js?')),...manifest.icons.map(i=>i.src)]) {
    assert.equal(await handle(path),scope+path);
  }
  const digest=createHash('sha384').update(read('js/vendor/sql-wasm.wasm')).digest('base64');
  assert(read('js/db.js').toString().includes('sha384-'+digest));
  for (const url of ['https://api.github.com/repos/demo','../index.html','data/shard.enc','index.html?private']) {
    assert.equal(handle(url),undefined);
  }
  assert.equal(handle('index.html',{method:'POST'}),undefined);
  assert.equal(handle('index.html',{headers:new Headers({Authorization:'test'})}),undefined);
  console.log('Scoped offline shell, WASM integrity and request isolation passed.');
})().catch(e=>{console.error(e);process.exitCode=1;});
