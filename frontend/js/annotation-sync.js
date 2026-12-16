/* Same authenticated envelope, per-ID ordering and compare-and-swap as annotation_sync.py. */
(function () {
  const path = 'annotations/annotations.enc', maxBytes = 16 * 1024 * 1024, maxNoteLength = 8000;
  const encoder = new TextEncoder();
  const empty = () => ({schema: 1, updated_at: 0, items: Object.create(null)});
  const fields = ['lecture_key','kind','note','tag','quote','formula_tex','heading','prefix','suffix',
    'course_id','course_title','lecture_title','date','term_label','note_id'];
  function validate(doc) {
    if (doc?.schema !== 1 || !Number.isFinite(doc.updated_at ?? 0) || !doc.items || typeof doc.items !== 'object' || Array.isArray(doc.items)) throw Error('Invalid annotations');
    for (const [id, item] of Object.entries(doc.items)) {
      if (!/^[A-Za-z0-9_-]{4,64}$/.test(id) || id !== item?.id || !item.lecture_key ||
          !Number.isFinite(item.updated_at) || item.updated_at <= 0 ||
          ('passages' in item && !validPassages(item.passages)) ||
          ('links' in item && (!Array.isArray(item.links) || item.links.length > 32 ||
            new Set(item.links).size !== item.links.length || item.links.includes(id) ||
            item.links.some(link => typeof link !== 'string' || !/^[A-Za-z0-9_-]{4,64}$/.test(link)))) ||
          ('priority' in item && ![0,1,2].includes(item.priority)) ||
          ('labels' in item && (!Array.isArray(item.labels) || item.labels.length > 5 ||
            new Set(item.labels).size !== item.labels.length ||
            item.labels.some(t => typeof t !== 'string' || !/^[\p{L}\p{N}_·-]{1,16}$/u.test(t)))) ||
          fields.some(key => key in item && typeof item[key] !== 'string') ||
          ('note' in item && Array.from(item.note).length > maxNoteLength) ||
          !Number.isFinite(item.created_at ?? 0) || !Number.isFinite(item.deleted_at ?? 0) ||
          (!item.deleted_at && (!['highlight','formula'].includes(item.kind) || typeof item.quote !== 'string'))) throw Error('Invalid annotation record');
    }
    return doc;
  }
  const passageFields = {note_id:180, heading:300, anchor:128, caption:300, excerpt:200};
  function validPassages(items) {
    if (!Array.isArray(items) || items.length > 12) return false;
    const seen = new Set();
    return items.every(p => {
      if (!p || Object.keys(p).length !== 5 || Object.entries(passageFields).some(([k,n]) =>
        typeof p[k] !== 'string' || Array.from(p[k]).length > n)) return false;
      const key = JSON.stringify([p.note_id,p.heading,p.anchor]);
      if (!p.note_id.trim() || !p.anchor.trim() || seen.has(key)) return false;
      seen.add(key);
      return true;
    });
  }
  function compare(a, b) {
    const main = a.updated_at - b.updated_at || Number(!!a.deleted_at) - Number(!!b.deleted_at);
    if (main) return main;
    // Compare Unicode scalars as Python does, including supplementary characters.
    const chars = r => Array.from(JSON.stringify([...fields.map(k => r[k] || ''), r.priority ?? '', r.labels ?? '', r.links ?? '',
      (r.passages || []).map(p => Object.keys(passageFields).map(k => p[k]))]), c => c.codePointAt(0));
    const left = chars(a), right = chars(b);
    for (let i = 0; i < Math.min(left.length, right.length); i++) {
      if (left[i] !== right[i]) return left[i] - right[i];
    }
    return left.length - right.length || (a.created_at || 0) - (b.created_at || 0) || (a.deleted_at || 0) - (b.deleted_at || 0);
  }
  function merge(a, b) {
    const out = empty();
    for (const doc of [a, b]) {
      out.updated_at = Math.max(out.updated_at, doc.updated_at || 0);
      for (const item of Object.values(doc.items)) {
        const prior = out.items[item.id];
        if (!prior || compare(item, prior) > 0) out.items[item.id] = item;
        out.updated_at = Math.max(out.updated_at, item.updated_at);
      }
    }
    return out;
  }
  async function decode(bytes, key) {
    if (bytes.length > maxBytes) throw Error('Oversized annotations');
    const plain = await ICS.crypto.decrypt(bytes, key, undefined, true, path);
    return validate(JSON.parse(new TextDecoder('utf-8', {fatal:true}).decode(plain)));
  }
  async function encode(doc, key) {
    const bytes = await ICS.crypto.encrypt(encoder.encode(JSON.stringify(validate(doc))), key, undefined, path);
    if (bytes.length > maxBytes) throw Error('Oversized annotations');
    let raw = '';
    for (let i=0; i<bytes.length; i+=8192) raw += String.fromCharCode(...bytes.subarray(i,i+8192));
    return btoa(raw);
  }
  function repository(owner, repo, token, key) {
    if (!/^[\w-]+$/.test(owner) || !/^[\w.-]+$/.test(repo) || /^\.{1,2}$/.test(repo)) throw Error('Invalid repository');
    const root = 'https://api.github.com/repos/' + owner + '/' + repo + '/contents/';
    const url = root + path;
    const headers = _ghHeaders(token);
    async function readFile(filename) {
      const res = await fetch(root + filename + '?ref=data', {headers, cache:'no-store'});
      if (res.status === 404) return {};
      if (!res.ok) throw Error('Annotation read failed');
      const meta = await res.json();
      if (meta.type !== 'file' || !/^[0-9a-f]{40}$/.test(meta.sha) || !(meta.size > 0 && meta.size <= maxBytes)) throw Error('Invalid annotation file');
      const bytes = meta.content ? Uint8Array.from(atob(meta.content), c => c.charCodeAt(0))
        : await ICS.github.fetchBlobBytes(owner, repo, meta.sha, token);
      if (bytes.length > maxBytes) throw Error('Oversized metadata');
      return {sha:meta.sha, bytes};
    }
    async function read() {
      const {sha,bytes} = await readFile(path);
      return {sha,doc:bytes ? await decode(bytes,key) : empty()};
    }
    async function titles() {
      const filename = 'metadata/titles.enc';
      const {bytes} = await readFile(filename);
      if (!bytes) return {};
      const plain = await ICS.crypto.decrypt(bytes,key,undefined,true,filename);
      const doc = JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(plain));
      if (doc?.schema !== 1 || !doc.items || typeof doc.items !== 'object' || Array.isArray(doc.items))
        throw Error('Invalid titles');
      return doc.items;
    }
    async function sync(local) {
      for (let i=0; i<3; i++) {
        const {sha, doc} = await read();
        if (!token.trim()) return doc;
        const merged = merge(doc, local);
        if (Object.values(merged.items).every(x => x === doc.items[x.id])) return merged;
        const content = await encode(merged, key);
        const res = await fetch(url, {method:'PUT',headers:{...headers,'Content-Type':'application/json'},
          body:JSON.stringify({branch:'data', sha, content, message:'Sync encrypted annotations'})});
        if (res.ok) return merged;
        if (![409,422].includes(res.status)) throw Error('Annotation write failed');
      }
      throw Error('Concurrent annotation writes');
    }
    return {read,sync,titles};
  }
  window.ICS.annotationSync = {merge, decode, encode, empty, repository};
})();
