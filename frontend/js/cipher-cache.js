// IndexedDB is optional and untrusted. Only authenticated, encrypted v5 shards
// enter this store. The current index and all credentials stay out of it.
window.ICS = window.ICS || {};
ICS.cipherCache = (() => {
  const name = "ics-shards-v1:" + location.pathname.replace(/\/index\.html$/, "/");
  const pref = name + ":enabled";
  let disabled = false;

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
          await transaction("readwrite", store => {
            if (enabled()) return store.put(bytes, prefix + sha);
          });
        } catch { /* A full or unavailable cache must not block reading. */ }
      },
      async prune(shas) {
        if (!enabled()) return;
        const keep = new Set(shas.map(sha => prefix + sha));
        try {
          await transaction("readwrite", store => {
            const keys = store.getAllKeys();
            keys.onsuccess = () => {
              for (const key of keys.result) {
                if (typeof key === "string" && key.startsWith(prefix) && !keep.has(key)) store.delete(key);
              }
            };
          });
        } catch {}
      },
    };
  }

  return { enabled, setEnabled, scope, clear: () => transaction("readwrite", store => store.clear()) };
})();
