const assert = require('node:assert/strict');
const { createHash } = require('node:crypto');
const { readFileSync } = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = readFileSync(path.join(__dirname, '../frontend/js/db.js'), 'utf8');
const wasm = Buffer.from('0061736d01000000', 'hex');
const integrity = 'sha384-' + createHash('sha384').update(wasm).digest('base64');
let content = Buffer.from('0061736d01000001', 'hex');
let initialized = 0;
let downloads = 0;
const context = vm.createContext({
  window: {
    async initSqlJs({ wasmBinary, locateFile }) {
      assert.equal(locateFile, undefined);
      assert.ok(WebAssembly.validate(wasmBinary));
      initialized++;
      return { ready: true };
    },
  },
  async fetch(url, options) {
    assert.equal(url, 'https://cdnjs.cloudflare.com/ajax/libs/sql.js/1.12.0/sql-wasm.wasm');
    assert.equal(options.credentials, 'omit');
    assert.equal(options.integrity, integrity);
    downloads++;
    return fetch('data:application/wasm;base64,' + content.toString('base64'), options);
  },
});

async function main() {
  assert.match(source, /sha384-R\/MwdqDq6\/VfWyY\+p8u2RAFr\+3gVOgzxeJqDeDxCnpQaVqOc9tEFLu4wdQfoDpb5/);
  vm.runInContext(source.replace(/sha384-[A-Za-z0-9+/]{64}/, integrity), context);
  await assert.rejects(vm.runInContext('_ensureSqlJs()', context));
  assert.equal(initialized, 0, 'Mismatched WASM must never reach SQL.js');
  content = wasm;
  const [first, second] = await Promise.all([
    vm.runInContext('_ensureSqlJs()', context), vm.runInContext('_ensureSqlJs()', context),
  ]);
  assert.equal(first, second);
  assert.equal(downloads, 2, 'Retry after rejection should share a single successful fetch');
  assert.equal(initialized, 1);
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
