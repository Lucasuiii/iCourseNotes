/* Offline summary retrieval for the browser and Qt reader. Never index transcripts here. */
window.ICS = window.ICS || {};
ICS.retrieval = (() => {
  function canonical(id) {
    const s = String(id || '');
    if (/^d\d+$/.test(s)) return 'data:' + s.slice(1);
    if (/^g\d+$/.test(s)) return 'external:' + s.slice(1);
    if (/^aarchive-/.test(s)) return 'archive:' + s.slice(1);
    if (/^l\d+$/.test(s)) return 'mac-local:' + s.slice(1);
    return s;
  }
  function published(id) {
    return /^(?:data|mac-local):(\d+)$/.exec(canonical(id))?.[1] || '';
  }
  const normalize = text => String(text || '').normalize('NFKC').toLowerCase().replace(/\s+/g,' ').trim();
  const display = text => text.replace(/!\[[^\]]*\]\([^)]*\)/g,'').replace(/\[([^\]]+)\]\([^)]*\)/g,'$1')
    .replace(/^(?:>\s*|[-+*]\s+|\d+\.\s+)/,'').replace(/\*\*|\x60/g,'').trim();
  const clean = text => display(text).replace(/\$|\\[()[\]]/g,'');
  const aliases = [/a\.s\.|几乎必然/, /i\.i\.d\.|\biid\b|独立同分布/, /\bclt\b|中心极限定理/,
    /\bwlln\b|弱大数定律/, /\bslln\b|强大数定律/, /\bdct\b|控制收敛定理/, /\bmct\b|单调收敛定理/];
  function tokens(text) {
    const s = normalize(text).replace(/([a-z])[\^_]\{?(\d+)\}?/g,'$1$2');
    const words = [];
    for (const w of s.match(/\p{Script=Han}+|[a-z0-9]+/gu) || []) {
      if (/^[a-z0-9]/.test(w)) words.push(w);
      else for (let i=1; i<w.length; i++) words.push(w.slice(i-1,i+1));
    }
    aliases.forEach((re,i) => { if (re.test(s)) words.push('@'+i); });
    return words;
  }
  function prepare(row) {
    const parts = [], headings = [], topics = new Set();
    let first = true, lines = [], end = '';
    function emit(raw) {
      const preview = display(raw), text = clean(raw);
      if (!text) return;
      const words = tokens(text);
      if (!words.length) return;
      const tf = new Map();
      for (const word of words) tf.set(word,(tf.get(word)||0)+1);
      parts.push({text, preview:preview === text ? null : preview, tf, size:words.length, first, headings:headings.slice()});
      first = false;
    }
    for (const line of row.summary.split(/\r?\n/)) {
      const s = line.trim();
      if (end) {
        lines.push(s);
        if (s.includes(end)) { emit(lines.join('\n')); end = ''; lines = []; }
        continue;
      }
      const h = /^(#{1,6})\s+(.+)/.exec(s);
      if (h) {
        while (headings.length && headings.at(-1).depth >= h[1].length) headings.pop();
        const title = clean(h[2]), terms = new Set(tokens(title));
        headings.push({title, terms, depth:h[1].length});
        for (const word of terms) topics.add(word);
        first = true;
        continue;
      }
      const marker = /^(?:\$\$|\\\[|\x60{3}|~~~|\\begin\{[^}]+\})/.exec(s)?.[0];
      if (marker) {
        const close = marker === '\\[' ? '\\]' : marker.replace('\\begin','\\end');
        if (!s.slice(marker.length).includes(close)) { end = close; lines.push(s); continue; }
      }
      if (s.length <= 320 || marker || /[$\\]/.test(s)) emit(s);
      else for (let i=0; i<s.length; i+=280) emit(s.slice(i,i+320));
    }
    if (lines.length) emit(lines.join('\n'));
    return {row, topics, parts, title:new Set(tokens(row.title))};
  }

  class Index {
    constructor() { this.docs = new Map(); this.generation = 0; }
    async update(rows) {
      const generation = ++this.generation, next = new Map();
      let tick = performance.now();
      for (const row of rows) {
        if (!row.id || !row.summary) continue;
        const old = this.docs.get(row.id);
        next.set(row.id, old && old.row.summary === row.summary && old.row.title === row.title
          ? {...old, row} : prepare(row));
        if (performance.now()-tick > 12) {
          await new Promise(resolve => setTimeout(resolve,0));
          if (generation !== this.generation) return;
          tick = performance.now();
        }
      }
      this.docs = next;
    }
    rank(request) {
      const {sourceNoteId, scope, beforeOnly} = request;
      const src = this.docs.get(sourceNoteId)?.row;
      if ((scope === 'course' || beforeOnly) && !src) return [];
      const query = normalize(request.query).slice(0,180);
      const terms = [...new Set(tokens(query))];
      if (!terms.length) return [];
      const coverage = set => terms.filter(t => set.has(t)).length / terms.length;
      const df = new Map(terms.map(t => [t,0])), pool = [];
      let n=0, length=0;
      for (const doc of this.docs.values()) {
        const row = doc.row;
        if (scope === 'course' && (row.course_id !== src.course_id || row.term !== src.term)) continue;
        if (beforeOnly && (!row.date || !src.date || row.date >= src.date)) continue;
        const boost = 1 + 2*coverage(doc.topics)**2 + 0.35*coverage(doc.title);
        for (const p of doc.parts) {
          n++; length += p.size;
          const common = terms.filter(t => p.tf.has(t));
          for (const t of common) df.set(t,df.get(t)+1);
          if (common.length || p.first) pool.push({p,row,boost,common});
        }
      }
      const ranked = [];
      for (const {p,row,boost,common} of pool) {
        const heading = p.headings.at(-1)?.title || '';
        const sameLecture = row.id === sourceNoteId;
        const quote = normalize(clean(request.sourceQuote || ''));
        const text = normalize(p.text);
        if (sameLecture && quote && (!request.sourceHeading || normalize(heading)===normalize(request.sourceHeading))
          && (text.includes(quote) || quote.includes(text))) continue;
        const depth = p.headings.slice(-3).reverse().map(h => coverage(h.terms));
        const h = Math.max(0,...depth);
        const direct = text.includes(query);
        const named = heading && normalize(heading).includes(query);
        const overlap = common.length + common.filter(t => t.startsWith('@')).length;
        if (!direct && !(p.first && (named || h >= .35)) &&
            (overlap < Math.min(2,terms.length) || overlap/terms.length < .25)) continue;
        let score = (direct ? 6 : 0) + (p.first ? named ? 3 : 1.5*h : 0);
        for (const t of common) {
          const tf = p.tf.get(t);
          score += (t.startsWith('@') ? .5 : 1)*Math.log((n+1)/(df.get(t)+.5))*tf*2.2 /
            (tf+1.2*(.25+.75*p.size*n/length));
        }
        score *= boost + depth.reduce((sum,x,i) => sum+x*[1.2,.6,.3][i],0);
        if (/作业|事项提醒/.test(heading) && !/作业|事项|提醒/.test(query)) score *= .35;
        ranked.push({score,row,p,heading,sameLecture});
      }
      return ranked.sort((a,b)=>b.score-a.score);
    }
    search(request, fullText = false) {
      const notes=[], counts=new Map();
      const query = normalize(request.query).slice(0,180);
      for (const {row,p,heading,sameLecture} of this.rank(request)) {
        const count = counts.get(row.id)||0;
        if (count >= 2) continue;
        const offset = p.text.length <= 120 ? 0 : Math.max(0,p.text.toLowerCase().indexOf(query)-30);
        const excerpt = Array.from(p.text.slice(offset)).slice(0,120).join('');
        notes.push({noteId:row.id,courseTitle:row.course_title,lectureTitle:row.title,date:row.date,
          heading,sameLecture,excerpt:fullText ? p.text : p.preview || excerpt,
          anchor:Array.from(excerpt).slice(0,32).join('')});
        counts.set(row.id,count+1);
        if (notes.length===8) break;
      }
      return notes;
    }
  }

  function locate(root, request) {
    const needle=normalize(request.anchor || request.query), expected=normalize(request.heading);
    if (!needle || !root) return null;
    let section='';
    const matches=[], headings=[];
    for (const block of root.querySelectorAll('h1,h2,h3,h4,h5,h6,p,li,blockquote,pre,td,th')) {
      if (block.matches('li,blockquote') && block.querySelector('p')) continue;
      const copy = block.cloneNode(true);
      copy.querySelectorAll('.ics-inline-tag,.ics-margin-note').forEach(el=>el.remove());
      copy.querySelectorAll('.katex').forEach(el=>el.replaceWith(el.querySelector('annotation')?.textContent || el.textContent));
      const value=normalize(copy.textContent.replace(/\*\*/g,''));
      if (/^H[1-6]$/.test(block.tagName)) {
        section=value;
        if (expected && expected===section) headings.push(block);
      }
      if ((!expected || section===expected) && value.includes(needle)) matches.push(block);
    }
    if (matches.length===1) return {node:matches[0],exact:true};
    return headings.length===1 ? {node:headings[0],exact:false} : null;
  }
  // A reader session owns its index. Closing the library discards plaintext and pending replies.
  let current;
  function reset() { current = null; }
  async function respond(request, rows) {
    const session = current ||= {index:new Index()};
    const reply = {requestId:request.requestId, sourceNoteId:request.sourceNoteId};
    try {
      if (rows === false) throw Error("Could not load summaries");
      if (rows) session.pending = session.index.update(rows);
      await session.pending;
      if (current !== session) return;
      reply.notes = request.annotationsOnly ? [] : session.index.search(request);
      reply.ok = true;
    } catch {
      reply.ok = false;
      reply.message = '暂时无法检索笔记';
    }
    if (current === session) window.ICSAnnotations.receiveRelatedResults(reply);
  }
  return {canonical,published,Index,locate,reset,respond};
})();
