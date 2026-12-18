/* Encrypted shard manifest and legacy database loading for the web frontend. */
window.ICS = window.ICS || {};
window.ICS.appLoader = (() => {
  async function gunzip(compressedBytes) {
    const ds = new DecompressionStream("gzip");
    const writer = ds.writable.getWriter();
    writer.write(compressedBytes);
    writer.close();
    const chunks = [];
    const reader = ds.readable.getReader();
    while (true) {
      const r = await reader.read();
      if (r.done) break;
      chunks.push(r.value);
    }
    const total = chunks.reduce((s, c) => s + c.length, 0);
    const result = new Uint8Array(total);
    let offset = 0;
    for (let i = 0; i < chunks.length; i++) {
      result.set(chunks[i], offset);
      offset += chunks[i].length;
    }
    return result;
  }

  async function checkDigest(bytes, expected) {
    const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
    return Array.from(hash, b => b.toString(16).padStart(2, "0")).join("") === expected;
  }

  async function fetchShard(owner, repo, entry, meta, cache, token, offline) {
    const expected = meta.sha256;
    if ((cache || expected !== undefined) && !/^[0-9a-f]{64}$/.test(expected || "")) {
      throw new Error("Invalid shard digest for " + entry.name);
    }
    // A blob SHA only locates a candidate. Verify against the authenticated
    // online index or its sealed offline copy before decrypting.
    const hit = await cache?.read(entry.sha);
    if (hit instanceof Uint8Array && await checkDigest(hit, expected)) {
      return { bytes: hit, cached: true };
    }
    if (offline) throw new Error("离线分片缺失或损坏，请联网重新同步。");
    const bytes = await ICS.github.fetchBlobBytes(owner, repo, entry.sha, token);
    if (expected && !await checkDigest(bytes, expected)) {
      throw new Error("Shard digest mismatch: " + entry.name);
    }
    return { bytes, cached: false };
  }

  async function fetchAndDecryptIndex(owner, repo, indexSha, password, token) {
    const indexEnc = await ICS.github.fetchBlobBytes(owner, repo, indexSha, token);
    const indexBytes = await ICS.crypto.decrypt(indexEnc, password, ICS.crypto.NEW_ITERATIONS);
    if (!ICS.crypto.isJsonObj(indexBytes)) {
      throw new Error("Shard index decrypted to non-JSON bytes — wrong key?");
    }
    const index = JSON.parse(new TextDecoder().decode(indexBytes));
    const version = index?.version ?? 0;
    if (!Array.isArray(index?.shards) || !Number.isInteger(version) || version < 0 || version > 5 ||
        (version === 5) !== ICS.crypto.isAuthenticated(indexEnc)) {
      throw new Error("Invalid shard index version or envelope");
    }
    return index;
  }

  async function loadFromShardManifest(manifest, index, owner, repo, branch, password, token, progress, offline = false) {
    const cache = ICS.cipherCache.scope(owner, repo, branch);
    const authenticated = index.version === 5;
    const entries = index.shards.map(meta => {
      const entry = manifest.shards.find(s => s.name === meta.name);
      if (!entry) throw new Error("Shard listed in index but missing from tree: " + meta.name);
      return entry;
    });
    let complete = authenticated && ICS.cipherCache.enabled() && entries.length > 0;
    const pending = [];
    let next = 0, hits = 0;
    function fill() {
      while (next < entries.length && pending.length < 4) {
        const i = next++;
        pending.push(fetchShard(owner, repo, entries[i], index.shards[i], authenticated ? cache : null, token, offline)
          .catch(error => ({ error })));
      }
    }
    fill();
    progress("正在初始化笔记库…");
    await ICS.db.initEmpty();
    for (const [i, entry] of entries.entries()) {
      const count = (i + 1) + "/" + entries.length;
      progress("正在读取分片 " + count + " · 已命中缓存 " + hits + " 个");
      const result = await pending.shift();
      if ("error" in result) throw result.error;
      fill();
      if (result.cached) hits++;
      progress((result.cached ? "正在解密本地缓存 " : "正在解密下载内容 ") + count);
      const compressed = await ICS.crypto.decrypt(result.bytes, password, ICS.crypto.NEW_ITERATIONS, authenticated);
      if (!ICS.crypto.isGzip(compressed)) throw new Error("Invalid compressed shard: " + entry.name);
      const write = authenticated && !result.cached ? cache.write(entry.sha, result.bytes) : null;
      const bytes = await gunzip(compressed);
      progress("正在合并笔记 " + count);
      await ICS.db.attachShard(bytes);
      if (!result.cached && !(await write)) complete = false;
    }
    if (offline) return;
    const savedAt = Date.now();
    // A missing or corrupt local copy can never replace the online trust decision.
    const shards = entries.map(({name, sha}, i) => ({name, sha, sha256: index.shards[i].sha256}));
    await cache.prune(authenticated ? shards.map(s => s.sha) : []);
    if (complete && await cache.seal("snapshot", password, { savedAt, shards, index: manifest.index })) return savedAt;
  }

  async function loadFromLegacyBlob(manifest, owner, repo, creds, token) {
    const encBytes = await ICS.github.fetchBlobBytes(owner, repo, manifest.legacy.sha, token);
    const validator = manifest.legacy.compressed ? ICS.crypto.isGzip : ICS.crypto.isSqlite;
    const decrypted = await ICS.crypto.decrypt(
      encBytes, ICS.crypto.buildStoragePassword(creds), ICS.crypto.NEW_ITERATIONS,
    );
    if (!validator(decrypted)) {
      throw new Error("Database decryption failed validation — wrong DB_ENCRYPTION_KEY?");
    }
    let bytes = decrypted;
    if (manifest.legacy.compressed) bytes = await gunzip(bytes);
    await ICS.db.initDB(bytes);
  }

  // Compare immutable blob identities only. No downloads or writes to the active SQLite reader.
  function versionOf(manifest) {
    return manifest.legacy?.sha || manifest.index?.sha || null;
  }

  async function loadDatabase({ owner, repo, branch, creds, onProgress, offline = false, preferLocal = false }) {
    const progress = typeof onProgress === "function" ? onProgress : () => {};
    const password = ICS.crypto.buildStoragePassword(creds);
    async function restore() {
      progress("正在验证离线副本…");
      const snapshot = await ICS.cipherCache.scope(owner, repo, branch).unseal("snapshot", password);
      if (!snapshot?.shards?.length || !Number.isFinite(snapshot.savedAt)) {
        throw new Error("没有完整离线副本，请先联网解锁并启用缓存。");
      }
      await loadFromShardManifest(snapshot, {version:5, shards:snapshot.shards},
        owner, repo, branch, password, null, progress, true);
      return { savedAt: snapshot.savedAt, version: versionOf(snapshot), local: true };
    }
    if (offline) return restore();
    if (preferLocal && ICS.cipherCache.enabled()) {
      try { return await restore(); }
      catch { /* Missing, rotated or damaged copy: rebuild from the online index. */ }
    }
    progress("正在检查云端版本…");
    const manifest = await ICS.github.fetchShardManifest(owner, repo, branch, creds.token);
    if (manifest.format === "sharded") {
      progress("正在验证密钥和笔记索引…");
      const index = await fetchAndDecryptIndex(owner, repo, manifest.index.sha, password, creds.token);
      const savedAt = await loadFromShardManifest(manifest, index, owner, repo, branch, password, creds.token, progress);
      return { savedAt, version: versionOf(manifest) };
    } else {
      progress("正在下载并解密旧版数据库…");
      await loadFromLegacyBlob(manifest, owner, repo, creds, creds.token);
      await ICS.cipherCache.scope(owner, repo, branch).prune([]);
      return { version: versionOf(manifest) };
    }
  }

  return { loadDatabase, versionOf };
})();
