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
  // These names are often transliterated in Chinese courses. Only use an
  // alternative when that spelling actually occurs in the selected corpus.
  const names = new Map([
    ['黎曼','riemann'], ['柯西','cauchy'], ['勒贝格','lebesgue'], ['拉普拉斯','laplace'],
    ['傅里叶','fourier'], ['泰勒','taylor'], ['贝叶斯','bayes'], ['马尔可夫','markov'],
    ['泊松','poisson'], ['高斯','gauss'], ['欧拉','euler'], ['拉格朗日','lagrange']
  ]);
  const namePattern = new RegExp([...names.keys()].join('|'),'g');
  const vocabulary = text => normalize(text).match(new RegExp('\\b[a-z]{5,28}\\b|' + namePattern.source,'g')) || [];
  function mayExpand(query) {
    return /[a-z]{5}/i.test(query) || [...names.keys()].some(name=>query.includes(name));
  }

  // Shared with the native reader via JavaScriptCore. Never rewrite LaTeX,
  // symbols or an exact term. Two-edit repairs must agree on both ends.
  function resolve(query, vocabulary) {
    if (/[\\$^_={}]/.test(query)) return query;
    const words = new Set(vocabulary);
    if (!words.size) return query;
    function distance(a,b) {
      let row = Array.from({length:b.length+1}, (_,j)=>j);
      for (let i=1; i<=a.length; i++) {
        const next = [i];
        for (let j=1; j<=b.length; j++)
          next.push(Math.min(row[j]+1,next[j-1]+1,row[j-1]+Number(a[i-1]!==b[j-1])));
        row = next;
      }
      return row[b.length];
    }
    const translated = query.replace(namePattern, name =>
      words.has(name) || !words.has(names.get(name)) ? name : names.get(name));
    return translated.replace(/\b[a-z]{5,28}\b/gi, original => {
      const term = original.toLowerCase();
      if (words.has(term)) return original;
      let best = 3, match = null;
      const alternatives = new Map([...names].filter(([cn,en])=>words.has(cn) && !words.has(en)).map(([cn,en])=>[en,cn]));
      for (const word of [...words,...alternatives.keys()]) {
        if (word[0] !== term[0] || Math.abs(word.length-term.length)>2) continue;
        const d = distance(word,term);
        if (d === 2 && (term.length<6 || word.slice(0,2)!==term.slice(0,2) || word.at(-1)!==term.at(-1))) continue;
        if (d < best) { best=d; match=word; }
        else if (d === best) match=null;
      }
      return alternatives.get(match) || match || original;
    });
  }

  // The cosine thresholds are for the pinned quantized BGE encoder only.
  // Preserve the first three lexical candidates for the existing reranker.
  function blend(query, lexical, dense) {
    if (!dense.length || /[\\$^_={}]/.test(query)) return lexical;
    const [first,second] = dense;
    if (!lexical.length && (first[1]<0.70 || (second && first[1]-second[1]<0.04))) return [];
    const head = lexical.slice(0,3);
    const seen = new Set(head);
    for (const [i,score] of dense) {
      if (score < 0.65 || score < first[1]-0.035 || seen.has(i)) continue;
      if (lexical.length && !lexical.includes(i) && score < 0.72) continue;
      seen.add(i);
      if (seen.size >= head.length+2) break;
    }
    return [...seen, ...lexical.filter(i=>!seen.has(i))];
  }

  // Literal search has priority. Only a unique correction can open the
  // fallback, and it must occur in the current course/domain selection.
  function spelling(query, rows) {
    const input = normalize(query).slice(0,180);
    const vocab = new Set();
    for (const row of rows) {
      for (const word of vocabulary(row.summary)) vocab.add(word);
    }
    const corrected = resolve(input, vocab);
    if (corrected === input) return [];
    const terms = vocabulary(corrected).filter(word=>!input.includes(word));
    if (!terms.length) return [];
    return rows.flatMap(row=>{
      const text = row.summary || '';
      const offset = text.toLowerCase().indexOf(terms[0]);
      if (offset < 0 || !terms.every(word => text.toLowerCase().includes(word))) return [];
      return [{id:row.id, excerpt:text.slice(Math.max(0,offset-24),offset+80), corrected}];
    });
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
    const words = new Set(vocabulary([row.title,row.summary].join(' ')));
    return {row, topics, parts, words, title:new Set(tokens(row.title))};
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
      const eligible = Array.from(this.docs.values()).filter(({row}) =>
        (scope !== 'course' || (row.course_id === src.course_id && row.term === src.term)) &&
        (!beforeOnly || (row.date && src.date && row.date < src.date)));
      const input = normalize(request.query).slice(0,180);
      const query = mayExpand(input) ? resolve(input,eligible.flatMap(d=>[...d.words])) : input;
      const repairs = vocabulary(query).filter(word=>!input.includes(word));
      const terms = [...new Set(tokens(query))];
      if (!terms.length) return [];
      const coverage = set => terms.filter(t => set.has(t)).length / terms.length;
      const df = new Map(terms.map(t => [t,0])), pool = [];
      let n=0, length=0;
      for (const doc of eligible) {
        const row = doc.row;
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
        const corrected = repairs.some(word => text.includes(word) ||
          (p.first && (normalize(row.title).includes(word) || p.headings.some(h=>normalize(h.title).includes(word)))));
        const overlap = common.length + common.filter(t => t.startsWith('@')).length;
        if (query !== input && !corrected && !direct) continue;
        if (!corrected && !direct && !(p.first && (named || h >= .35)) &&
            (overlap < Math.min(2,terms.length) || overlap/terms.length < .25)) continue;
        let score = (direct ? 6 : corrected ? 3 : 0) + (p.first ? named ? 3 : 1.5*h : 0);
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
  return {canonical,published,Index,locate,reset,respond,resolve,blend,spelling,mayExpand,vocabulary};
})();
