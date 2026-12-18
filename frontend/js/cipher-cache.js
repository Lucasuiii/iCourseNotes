// IndexedDB is optional and untrusted. Store authenticated v5 shards and
// separately sealed offline records. Never persist keys or plaintext here.
window.ICS = window.ICS || {};
ICS.cipherCache = (() => {
  const name = "ics-shards-v1:" + location.pathname.replace(/\/index\.html$/, "/");
  const pref = name + ":enabled";
  let disabled = false;
  let generation = 0;

  function enabled() {
    try { return !disabled && localStorage.getItem(pref) !== "off"; }
    catch { return false; }
  }

  function setEnabled(value) {
    disabled = !value;
    try { localStorage.setItem(pref, value ? "on" : "off"); } catch {}
    return enabled();
  }

  // Close each connection after the transaction, including on quota errors.
  function transaction(mode, run) {
    return new Promise((resolve, reject) => {
      const open = indexedDB.open(name, 1);
      open.onupgradeneeded = () => open.result.createObjectStore("shards");
      open.onerror = open.onblocked = () => reject(new Error("缓存不可用"));
      open.onsuccess = () => {
        const db = open.result;
        try {
          const tx = db.transaction("shards", mode);
          tx.onabort = () => reject(tx.error);
          const request = run(tx.objectStore("shards"));
          tx.oncomplete = () => resolve(request?.result);
        } catch (error) { reject(error); }
        finally { db.close(); }
      };
    });
  }

  function scope(owner, repo, branch) {
    const opened = generation;
    const prefix = JSON.stringify([owner.toLowerCase(), repo.toLowerCase(), branch]) + ":";
    return {
      async read(sha) {
        if (!enabled()) return;
        try { return await transaction("readonly", store => store.get(prefix + sha)); }
        catch { return; }
      },
      async write(sha, bytes) {
        if (!enabled() || !ICS.crypto.isAuthenticated(bytes)) return;
        try {
          return await transaction("readwrite", store => {
            if (opened === generation && enabled()) return store.put(bytes, prefix + sha);
          }) === prefix + sha;
        } catch { /* A full or unavailable cache must not block reading. */ }
      },
      async seal(kind, password, value) {
        if (!enabled()) return false;
        try {
          const context = "offline/v1/" + prefix + kind;
          const bytes = new TextEncoder().encode(JSON.stringify(value));
          const sealed = await ICS.crypto.encrypt(bytes, password, undefined, context);
          return await transaction("readwrite", store => {
            if (opened === generation && enabled()) return store.put(sealed, prefix + kind);
          }) === prefix + kind;
        } catch { return false; }
      },
      async unseal(kind, password) {
        const bytes = await this.read(kind);
        if (!bytes) return null;
        const context = "offline/v1/" + prefix + kind;
        const decoded = await ICS.crypto.decrypt(bytes, password, undefined, true, context);
        return JSON.parse(new TextDecoder().decode(decoded));
      },
      async prune(shas) {
        if (!enabled()) return;
        const keep = new Set(shas.map(sha => prefix + sha));
        try {
          await transaction("readwrite", store => {
            const keys = store.getAllKeys();
            keys.onsuccess = () => {
              for (const key of keys.result) {
                if (typeof key === "string" && key.startsWith(prefix) && !keep.has(key) &&
                    !(shas.length && key === prefix + "annotations")) store.delete(key);
              }
            };
          });
        } catch {}
      },
    };
  }

  function clear() {
    generation++;
    return transaction("readwrite", store => store.clear());
  }

  return { enabled, setEnabled, scope, clear };
})();
