/* Annotation backlinks are derived from live IDs. Paragraph references keep a short excerpt. */
window.ICS = window.ICS || {};
ICS.annotationLinks = (() => {
  function sameCourse(a,b) {
    if (!a || !b || (a.term_label && b.term_label && a.term_label !== b.term_label)) return false;
    if (a.course_id && b.course_id) return String(a.course_id) === String(b.course_id);
    if (a.lecture_key && a.lecture_key === b.lecture_key) return true;
    return !!a.course_title && a.course_title === b.course_title && !!a.term_label && a.term_label === b.term_label;
  }

  // Stored paragraph references predate course IDs. Their caption starts with the course title.
  function visiblePassages(source) {
    return (source.passages || []).filter(ref => source.course_title &&
      (ref.caption === source.course_title || (ref.caption || '').startsWith(source.course_title+' · ')));
  }

  function caption(a) {
    const label = String(a.heading || a.note || (a.formula_tex ? '$'+a.formula_tex+'$' : a.quote) || '').replace(/\s+/g,' ');
    return [a.course_title, a.date, label].filter(Boolean).join(' · ') || '未命名批注';
  }
  function graph(items) {
    const records = new Map(items.filter(a => a && !a.deleted_at).map(a => [a.id,a]));
    const incoming = new Map();
    for (const a of records.values()) {
      for (const id of a.links || []) {
        if (!sameCourse(a,records.get(id)) || id === a.id) continue;
        if (!incoming.has(id)) incoming.set(id, []);
        incoming.get(id).push(a.id);
      }
    }
    function related(a) {
      const ids = new Set([...(a.links || []), ...(incoming.get(a.id) || [])]);
      ids.delete(a.id);
      return [...ids].map(id => records.get(id)).filter(b => sameCourse(a,b));
    }
    return {records, incoming, related};
  }

  function terms(text) {
    const tokens = new Set();
    for (const word of text.normalize('NFKC').toLowerCase().match(/\p{Script=Han}+|[a-z0-9]+/gu) || []) {
      if (/^[a-z0-9]/.test(word)) {
        if (word.length > 1) tokens.add(word);
      } else {
        for (let i=1; i<word.length; i++) tokens.add(word.slice(i-1,i+1));
      }
    }
    return tokens;
  }
  function rank(records, source, query) {
    const q = query.trim().toLowerCase();
    const text = a => [a.lecture_title,a.heading,a.note,a.quote,a.formula_tex,...(a.labels || [])].join(' ');
    const keys = terms(q || text(source));
    const results = [];
    for (const a of records) {
      const body = text(a);
      const exact = q && [a.course_title,a.date,body].join(' ').toLowerCase().includes(q);
      const words = terms(body);
      let overlap = 0;
      for (const word of keys) if (words.has(word)) overlap++;
      const common = (source.labels || []).filter(t => (a.labels || []).includes(t)).length;
      const score = (exact ? 3 : 0) + overlap / Math.sqrt((keys.size || 1)*(words.size || 1)) + (q ? 0 : common);
      if (q && !score) continue;
      results.push({a, score, same: !!source.course_id && a.course_id === source.course_id});
    }
    return results.sort((x,y) => y.score-x.score || Number(y.same)-Number(x.same) ||
      (y.a.updated_at || 0)-(x.a.updated_at || 0));
  }
  function button(text, click) {
    const el = document.createElement('button');
    el.type = 'button';
    ICS.render.mathPreview(el, text);
    el.onclick = event => {event.stopPropagation(); click();};
    return el;
  }

  function reorder(items, ids, idOf) {
    if (!ids?.length || ids.length > 3 || new Set(ids).size !== ids.length) return items;
    const first = items.slice(0, ids.length);
    if (first.length !== ids.length || !first.every(x => ids.includes(idOf(x)))) return items;
    return ids.map(id => first.find(x => idOf(x) === id)).concat(items.slice(ids.length));
  }

  function picker(root, source, items, note, lookup) {
    const passages = [...(source.passages || [])];
    let mode = 'marks', timer, generation = 0;
    const {records, incoming} = graph(items);
    const chosen = new Set(source.links || []);
    const back = new Set(incoming.get(source.id) || []);
    root.innerHTML = '<div class="ics-chosen"></div><button type="button" class="ics-add-link" aria-expanded="false">＋ 关联批注</button>' +
      '<div class="ics-link-panel" hidden><input type="search" placeholder="搜索本课程的摘录或批注" aria-label="搜索关联批注"><div class="ics-link-results"></div></div>';
    const selected = root.querySelector('.ics-chosen');
    const toggle = root.querySelector('.ics-add-link');
    const panel = root.querySelector('.ics-link-panel');
    const search = panel.querySelector('input');
    const results = panel.querySelector('.ics-link-results');
    const tabs = document.createElement('div');
    if (lookup) {
      tabs.className = 'ics-link-tabs';
      for (const [key, label] of [['marks','批注'],['notes','笔记段落']]) {
        const tab = button(label, () => { mode = key; suggest(); search.focus(); });
        tab.dataset.mode = key;
        tabs.append(tab);
      }
      panel.prepend(tabs);
    }
    function draw() {
      selected.replaceChildren();
      for (const id of chosen) {
        if (!sameCourse(source,records.get(id))) continue;
        const remove = button('↗ ' + caption(records.get(id)) + '  ×', () => {chosen.delete(id); draw();});
        remove.title = '解除关联 · ' + caption(records.get(id));
        selected.append(remove);
      }
      for (const ref of visiblePassages({...source, passages})) {
        const remove = button('§ ' + ref.caption + '  ×', () => {
          passages.splice(passages.indexOf(ref), 1);
          draw();
        });
        remove.title = '解除段落关联 · ' + ref.excerpt;
        selected.append(remove);
      }
      for (const id of back) {
        if (chosen.has(id)) continue;
        const line = document.createElement('div');
        ICS.render.mathPreview(line,'↙ 来自 ' + caption(records.get(id)));
        line.title = '在来源批注中解除关联';
        selected.append(line);
      }
      if (!panel.hidden) suggest();
    }
    function show(open) {
      panel.hidden = !open;
      clearTimeout(timer); generation++;
      toggle.textContent = open ? '收起关联' : (lookup ? '＋ 添加关联' : '＋ 关联批注');
      toggle.setAttribute('aria-expanded', String(open));
      if (open) {search.value = ''; suggest(); search.focus();}
    }
    function renderPassages(notes) {
      results.replaceChildren();
      const clip = (s,n) => Array.from(s || '').slice(0,n).join('');
      for (const hit of notes) {
        if (!hit.noteId || !hit.anchor?.trim() || !source.course_title ||
            hit.courseTitle !== source.course_title) continue;
        const ref = {
          note_id:ICS.noteIdentity.canonical(hit.noteId), heading:clip(hit.heading,300), anchor:clip(hit.anchor,128),
          caption:clip([hit.courseTitle,hit.date,hit.heading || hit.lectureTitle].filter(Boolean).join(' · '),300),
          excerpt:Array.from(hit.excerpt || '').length <= 200 ? hit.excerpt || '' : clip(hit.anchor,128)
        };
        if (passages.some(p => ICS.noteIdentity.canonical(p.note_id) === ref.note_id && p.heading === ref.heading && p.anchor === ref.anchor)) continue;
        const row = button(ref.caption, () => { passages.push(ref); show(false); draw(); note.focus(); });
        const excerpt = document.createElement('span');
        ICS.render.mathPreview(excerpt, hit.excerpt, search.value);
        row.append(excerpt);
        row.title = ref.excerpt;
        results.append(row);
      }
      if (!results.childElementCount) results.textContent = '没有其他匹配段落，试试更短的关键词';
    }
    function suggest(limit = 12) {
      clearTimeout(timer);
      const seq = ++generation;
      const paragraphs = mode === 'notes';
      for (const tab of tabs.children) tab.setAttribute('aria-pressed', String(tab.dataset.mode === mode));
      search.placeholder = paragraphs ? '搜索本课程的关键词或公式' : '搜索本课程的摘录或批注';
      search.setAttribute('aria-label', search.placeholder);
      const query = search.value.trim() || [source.formula_tex || source.quote, note.value, source.heading].filter(Boolean).join(' ').slice(0,300);
      function request(ids, done) {
        if (!lookup || !query) return;
        timer = setTimeout(() => {
          if (seq !== generation || !panel.isConnected || panel.hidden) return;
          lookup(query, ids, !paragraphs, response => {
            if (seq === generation && panel.isConnected && !panel.hidden) done(response);
          });
        }, 200);
      }
      if (paragraphs) {
        if (passages.length >= 12) { results.textContent = '每条批注最多关联 12 个段落'; return; }
        results.textContent = query ? '正在查找段落…' : '输入关键词搜索段落';
        request([], response => {
          if (response.ok === false) results.textContent = '暂时无法查找，请重试';
          else renderPassages(response.notes || []);
        });
        return;
      }
      results.replaceChildren();
      if (chosen.size >= 32) {results.textContent = '每条批注最多关联 32 条'; return;}
      const available = [...records.values()].filter(a => sameCourse(source,a) && a.id !== source.id && !chosen.has(a.id) && !back.has(a.id));
      const ranked = rank(available, {...source,note:note.value}, search.value);
      if (!ranked.length) {results.textContent = '没有匹配的其他批注'; return;}
      const ids = ranked.slice(0,3).filter(r => r.score > 0).map(r => r.a.id);
      if (ids.length > 1) request(ids, response => {
        if (results.contains(document.activeElement)) return;
        const rows = [...results.querySelectorAll('[data-link-id]')].slice(0,ids.length);
        const ordered = reorder(rows, response.annotationIds, el => el.dataset.linkId);
        if (ordered !== rows) group.after(...ordered);
      });
      const group = document.createElement('small');
      group.textContent = search.value ? '搜索结果' : ranked[0].score > 0 ? '相关批注' : '其他批注';
      results.append(group);
      let suggestions = true;
      for (const {a,score} of ranked.slice(0,limit)) {
        if (!search.value && !score && suggestions && ranked[0].score > 0) {
          const other = document.createElement('small');
          other.textContent = '其他批注';
          results.append(other);
          suggestions = false;
        }
        const row = button(caption(a), () => {chosen.add(a.id); show(false); draw(); note.focus();});
        const snippet = document.createElement('span');
        ICS.render.mathPreview(snippet, a.formula_tex ? '$'+a.formula_tex+'$' : a.quote || a.note);
        row.append(snippet);
        row.title = caption(a);
        row.dataset.linkId = a.id;
        results.append(row);
      }
      if (ranked.length > limit) {
        results.append(button('显示更多', () => {
          const top = results.scrollTop;
          suggest(limit + 12);
          results.scrollTop = top;
        }));
      }
    }
    toggle.onclick = () => show(panel.hidden);
    search.oninput = () => suggest();
    search.onkeydown = event => {
      if (event.isComposing || event.metaKey || event.ctrlKey) return;
      if (event.key === 'Enter' || event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        if (event.key === 'Enter') results.querySelector('button')?.click();
        else {show(false); note.focus();}
      }
    };
    note.oninput = event => {
      const end = note.selectionStart;
      if (!event.isComposing && end >= 2 && note.value.slice(end-2,end) === '[[') {
        note.setRangeText('',end-2,end,'end');
        show(true);
      }
    };
    draw();
    show(false);
    return { links: () => [...chosen], passages: () => passages.slice() };
  }

  function attach(container, source, related, navigate, openPassage) {
    const refs = visiblePassages(source);
    if (!related.length && !refs.length) return;
    const details = document.createElement('details');
    details.className = 'ics-links';
    details.open = true;
    details.addEventListener('click', event => event.stopPropagation());
    const summary = document.createElement('summary');
    summary.textContent = '关联 ' + (related.length + refs.length);
    details.append(summary);
    for (const a of related) {
      const arrow = (source.links || []).includes(a.id) ? '↗ ' : '↙ ';
      details.append(button(arrow + caption(a), () => navigate(a)));
    }
    for (const ref of refs) {
      const row = button('§ ' + ref.caption, () => openPassage?.(ref));
      row.disabled = !openPassage;
      const excerpt = document.createElement('span');
      ICS.render.annotationText(excerpt, ref.excerpt);
      row.append(excerpt);
      details.append(row);
    }
    container.append(details);
  }
  return {graph, picker, attach, rank, reorder, sameCourse, visiblePassages};
})();
