(() => {
  const emptyEl = document.getElementById('empty');
  const listEl = document.getElementById('list');
  const followBtn = document.getElementById('followup');
  const state = new Map();
  let stickBottom = true, lastFirstId = '', lastTailId = '';
  let followTurnId = '', followRaf = 0, pointerDown = false;
  const ALLOWED_TAGS = new Set(['p','br','hr','h1','h2','h3','h4','h5','h6','ul','ol','li','blockquote','pre','code','em','strong','b','i','u','s','del','sub','sup','mark','small','a','table','thead','tbody','tfoot','tr','th','td','caption','colgroup','col','span','div','dl','dt','dd','kbd','samp','var']);
  const DROP_TAGS = new Set(['script','style','iframe','object','embed','form','input','button','select','textarea','option','optgroup','fieldset','legend','label','svg','math','img','picture','video','audio','source','track','canvas','link','meta','base','frame','frameset','applet','noscript','template','details','summary','dialog']);
  const ALLOWED_ATTR = new Set(['href','title','colspan','rowspan','align','scope','start','type','class']);
  const FORBID_ATTR = ['id','name','style','src','srcset','poster','data','action','formaction','xlink:href','target','download','ping','rel'];
  const ICONS = {
    note: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"><path d="M4 2.5h5.5L12.5 5.5v8h-8.5z"/><path d="M9.5 2.5v3h3"/></svg>',
    copy: '<svg viewBox="0 0 16 16"><rect x="5.5" y="5.5" width="7.5" height="7.5" rx="1.4"/><path d="M10.5 5.5V4a1.4 1.4 0 0 0-1.4-1.4H4A1.4 1.4 0 0 0 2.6 4v5.1A1.4 1.4 0 0 0 4 10.5h1.5"/></svg>',
    fav: '<svg viewBox="0 0 16 16"><path d="M8 2.2l1.8 3.6 4 .6-2.9 2.8.7 4-3.6-1.9-3.6 1.9.7-4L2.2 6.4l4-.6z"/></svg>',
    save: '<svg viewBox="0 0 16 16"><path d="M4 2.3h8a.8.8 0 0 1 .8.8v10.6L8 10.8l-4.8 2.9V3.1a.8.8 0 0 1 .8-.8z"/></svg>',
    retry: '<svg viewBox="0 0 16 16"><path d="M13 8a5 5 0 1 1-1.3-3.4M13 2.8v2.6h-2.6"/></svg>'
  };
  const post = (action, id, value = '') => {
    const h = window.webkit?.messageHandlers?.chat;
    if (h) h.postMessage({ action, id: String(id), value: String(value) });
  };
  // DOMPurify accepts local fragments. Only adapt actual Markdown link
  // destinations in this chat page, never code samples or visible prose.
  const noteLink = /^note:(?:[\w.-]+|(?:data|local):\d+)$/;
  window.marked?.use({
    walkTokens(token) {
      if (token.type === 'link' && noteLink.test(token.href)) token.href = '#' + token.href;
    }
  });
  const safeLink = (raw) => {
    if (typeof raw !== 'string') return '';
    const s = raw.trim();
    if (!s || s.length > 2048 || /[\u0000-\u001f\u007f]/.test(s)) return '';
    if (s.startsWith('#') && noteLink.test(s.slice(1))) return s.slice(1);
    try { const u = new URL(s); return u.protocol === 'https:' && u.hostname && !u.username && !u.password ? u.href : ''; } catch { return ''; }
  };
  const renderSafeMD = (el, text) => {
    const api = window.ICS?.render;
    if (!api?.renderMarkdown) { el.textContent = text || ''; return; }
    let html = String(api.renderMarkdown(text || ''));
    if (window.DOMPurify?.sanitize) {
      html = window.DOMPurify.sanitize(html, { ALLOWED_TAGS: [...ALLOWED_TAGS], ALLOWED_ATTR: [...ALLOWED_ATTR], FORBID_TAGS: [...DROP_TAGS], FORBID_ATTR, ALLOW_DATA_ATTR: false, ALLOW_ARIA_ATTR: false });
    }
    const tpl = document.createElement('template');
    tpl.innerHTML = html;
    tpl.content.querySelectorAll('[class]').forEach(node => node.removeAttribute('class'));
    for (const a of tpl.content.querySelectorAll('a')) {
      const url = safeLink(a.getAttribute('href'));
      a.removeAttribute('href');
      if (!url) continue;
      a.dataset.link = url;
      a.className = 'md-link';
      a.title = a.dataset.link;
      a.tabIndex = 0;
      a.setAttribute('role', 'link');
    }
    for (const tbl of Array.from(tpl.content.querySelectorAll('table'))) {
      const wrap = document.createElement('div');
      wrap.className = 'table-wrap';
      tbl.parentNode.insertBefore(wrap, tbl);
      wrap.appendChild(tbl);
    }
    el.replaceChildren(tpl.content);
    try { api.activateKaTeX?.(el); } catch {}
  };
  const mkChip = (s) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'chip';
    b.dataset.source = String(s.id ?? '');
    if (!s.quote && s.noteID) b.dataset.reference = 'note:' + s.noteID;
    const tip = [s.title, s.heading, s.quote].filter(Boolean).join(' — ').slice(0, 220) || s.noteID || '';
    if (tip) b.title = tip;
    b.innerHTML = ICONS.note + '<span class="chip-t"></span>';
    b.querySelector('.chip-t').textContent = s.replyID ? '追问 · ' + s.quote : s.title || s.noteID || '引用笔记';
    return b;
  };
  const mkBtn = (action, label, icon) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'btn';
    b.dataset.action = action;
    b.title = label;
    b.setAttribute('aria-label', label);
    b.innerHTML = icon;
    return b;
  };
  const createTurn = (id) => {
    const el = document.createElement('article');
    el.className = 'turn';
    el.dataset.turnId = id;
    const uCol = document.createElement('div'); uCol.className = 'user-col';
    const bubble = document.createElement('div'); bubble.className = 'bubble';
    const uChips = document.createElement('div'); uChips.className = 'chips user';
    uCol.append(bubble, uChips);
    const tools = document.createElement('details'); tools.className = 'tools';
    const tSum = document.createElement('summary');
    const tList = document.createElement('ul'); tList.className = 'tool-list';
    const reasoning = document.createElement('div'); reasoning.className = 'reasoning';
    tools.append(tSum, tList, reasoning);
    const ans = document.createElement('div'); ans.className = 'answer';
    const err = document.createElement('div'); err.className = 'error'; err.setAttribute('role', 'alert');
    const refs = document.createElement('div'); refs.className = 'refs';
    const foot = document.createElement('div'); foot.className = 'foot';
    const bCopy = mkBtn('copy', '复制 Markdown', ICONS.copy);
    const bFav = mkBtn('favorite', '收藏', ICONS.fav);
    const bSave = mkBtn('save', '保存为批注', ICONS.save);
    const bRetry = mkBtn('retry', '重试', ICONS.retry);
    const model = document.createElement('span'); model.className = 'model';
    foot.append(bCopy, bFav, bSave, bRetry, model);
    el.append(uCol, tools, ans, err, refs, foot);
    return { el, parts: { bubble, uChips, tools, tSum, tList, reasoning, ans, err, refs, bFav, bRetry, model }, keys: {} };
  };
  const hideFollowUp = () => {
    if (followRaf) { cancelAnimationFrame(followRaf); followRaf = 0; }
    followTurnId = '';
    followBtn.hidden = true;
  };
  const answerOf = (node) => {
    const el = node?.nodeType === 1 ? node : node?.parentElement;
    return el?.closest?.('.answer') || null;
  };
  const katexOf = (node) => {
    const el = node?.nodeType === 1 ? node : node?.parentElement;
    return el?.closest?.('.katex-display') || el?.closest?.('.katex') || null;
  };
  const extractSelectionText = (range, ansEl) => {
    const r = range.cloneRange();
    const startK = katexOf(r.startContainer);
    const endK = katexOf(r.endContainer);
    if (startK && ansEl.contains(startK)) {
      if (startK === endK) r.selectNode(startK);
      else r.setStartBefore(startK);
    }
    if (endK && startK !== endK && ansEl.contains(endK)) {
      r.setEndAfter(endK);
    }
    // Use rendered block boundaries, including rows and fenced code.
    const box = document.createElement('div');
    box.style.cssText = 'position:fixed;left:-99999px;top:0;width:700px';
    box.append(r.cloneContents());
    for (const math of box.querySelectorAll('.katex-display, .katex')) {
      const tex = math.querySelector('annotation[encoding="application/x-tex"]')?.textContent;
      if (!tex) continue;
      const delim = math.classList.contains('katex-display') ? '$$' : '$';
      math.replaceWith(delim + tex + delim);
    }
    document.body.append(box);
    const text = box.innerText.trim();
    box.remove();
    return text;
  };
  window.revealReply = (id, index) => {
    const answer = state.get(id)?.parts.ans;
    if (!answer) return;
    const block = answer.children[index] || answer;
    block.scrollIntoView({block:'center'});
    block.animate([{backgroundColor:'rgba(230,175,30,.3)'}, {backgroundColor:'transparent'}], 1400);
  };
  const resolveFollowUp = () => {
    const sel = window.getSelection();
    if (!sel || sel.isCollapsed || sel.rangeCount !== 1) return null;
    const range = sel.getRangeAt(0);
    const startAns = answerOf(range.startContainer);
    const endAns = answerOf(range.endContainer);
    if (!startAns || startAns !== endAns) return null;
    const turn = startAns.closest('.turn');
    const turnId = turn?.dataset.turnId;
    if (!turnId) return null;
    const rec = state.get(turnId);
    if (!rec || rec.parts.ans !== startAns || !rec.completed || startAns.hidden) return null;
    return { turnId, answer: startAns, range };
  };
  const showFollowUp = () => {
    followRaf = 0;
    const target = resolveFollowUp();
    if (!target) { hideFollowUp(); return; }
    const { range, turnId } = target;
    const bound = range.getBoundingClientRect();
    if (!bound || (!bound.width && !bound.height) || bound.bottom <= 0 || bound.top >= window.innerHeight) {
      hideFollowUp();
      return;
    }
    const rects = [...range.getClientRects()].filter(r => r.width > 1 && r.height > 1);
    const anchor = rects.find(r => r.bottom > 0 && r.top < window.innerHeight) || bound;
    followTurnId = turnId;
    followBtn.hidden = false;
    const btnW = followBtn.offsetWidth || 64;
    const btnH = followBtn.offsetHeight || 26;
    let top = anchor.top - btnH - 8;
    if (top < 8) top = anchor.bottom + 8;
    top = Math.max(8, Math.min(window.innerHeight - btnH - 8, top));
    const left = Math.max(8, Math.min(window.innerWidth - btnW - 8, anchor.left + anchor.width / 2 - btnW / 2));
    followBtn.style.left = Math.round(left) + 'px';
    followBtn.style.top = Math.round(top) + 'px';
  };
  const scheduleFollowUp = () => {
    if (followRaf) return;
    followRaf = requestAnimationFrame(showFollowUp);
  };
  const scrollToEnd = () => { const s = document.scrollingElement; if (s) s.scrollTop = s.scrollHeight; };
  window.addEventListener('scroll', () => { const s = document.scrollingElement; if (s) stickBottom = s.scrollHeight - s.scrollTop - s.clientHeight < 64; }, { passive: true });
  document.addEventListener('scroll', hideFollowUp, { passive: true, capture: true });
  window.addEventListener('resize', hideFollowUp, { passive: true });
  window.addEventListener('blur', () => { pointerDown = false; });
  document.addEventListener('mousedown', (e) => {
    if (e.button !== 0 || followBtn.contains(e.target)) return;
    pointerDown = true;
  });
  window.addEventListener('mouseup', () => {
    if (!pointerDown) return;
    pointerDown = false;
    scheduleFollowUp();
  });
  document.addEventListener('selectionchange', () => {
    const sel = window.getSelection();
    if (!sel || sel.isCollapsed || sel.rangeCount !== 1) { hideFollowUp(); return; }
    if (pointerDown) return;
    scheduleFollowUp();
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && !followBtn.hidden) hideFollowUp();
  });
  followBtn.addEventListener('mousedown', (e) => {
    e.preventDefault();
  });
  followBtn.addEventListener('click', (e) => {
    e.preventDefault();
    e.stopPropagation();
    const target = resolveFollowUp();
    hideFollowUp();
    if (target) {
      const {range, answer, turnId} = target;
      const quote = extractSelectionText(range, answer);
      if (!quote) return;
      const block = [...answer.children].findIndex(node => range.intersectsNode(node));
      post('followUp', turnId, JSON.stringify({quote, block}));
      window.getSelection().removeAllRanges();
    }
  });
  function linkTarget(link) {
    const url = link.dataset.link;
    if (!url.startsWith('note:')) return url;
    const label = link.textContent.trim();
    return !label || /^(出处|来源|参考|原文|笔记|参考笔记|\d+)$/.test(label) ? url : url + '#' + label;
  }
  listEl.addEventListener('click', (e) => {
    const turn = e.target.closest('.turn');
    if (!turn) return;
    const tid = turn.dataset.turnId;
    const link = e.target.closest('[data-link]');
    if (link) { e.preventDefault(); post('link', tid, linkTarget(link)); return; }
    const src = e.target.closest('[data-source]');
    if (src) {
      const cited = src.dataset.reference && [...turn.querySelectorAll('.answer [data-link]')]
        .find(a => a.dataset.link === src.dataset.reference && linkTarget(a) !== a.dataset.link);
      if (cited) post('link', tid, linkTarget(cited));
      else post('source', tid, src.dataset.source);
      return;
    }
    const act = e.target.closest('[data-action]');
    if (act && !act.disabled) post(act.dataset.action, tid, '');
  });
  listEl.addEventListener('keydown', (e) => {
    if (e.key !== 'Enter' && e.key !== ' ') return;
    const link = e.target.closest('[data-link]');
    if (link) { e.preventDefault(); const t = link.closest('.turn'); if (t) post('link', t.dataset.turnId, linkTarget(link)); }
  });
  const renderTurn = (rec, t, isLast, isBusy) => {
    const { parts: p, keys: k } = rec;
    const q = String(t.question ?? '');
    if (k.q !== q) { p.bubble.textContent = q; k.q = q; }
    const srcs = Array.isArray(t.sources) ? t.sources : [];
    const sKey = JSON.stringify(srcs);
    if (k.s !== sKey) { p.uChips.replaceChildren(...srcs.map(mkChip)); p.uChips.hidden = srcs.length === 0; k.s = sKey; }
    const tools = t.tools || [];
    const contextNotes = t.contextNotes || [];
    const reasoning = t.reasoning || '';
    const active = Boolean(isLast && isBusy);
    const activity = active ? t.activity : null;
    const elapsedMS = !active && Number.isInteger(t.elapsedMS) ? t.elapsedMS : null;
    const tKey = JSON.stringify([tools, contextNotes, reasoning, elapsedMS, activity, active, t.reused, t.cachedTokens]);
    if (k.t !== tKey) {
      p.tools.hidden = !tools.length && !contextNotes.length && !reasoning && elapsedMS === null;
      const elapsed = elapsedMS === null ? '' : elapsedMS < 1000 ? '用时不足 1 秒' :
        '用时 ' + Math.round(elapsedMS / 1000) + ' 秒';
      const notes = t.reused ? '已复用上下文' : contextNotes.length && '已读取 ' + contextNotes.length + ' 篇笔记';
      const calls = tools.length && tools.length + ' 次工具调用';
      p.tSum.textContent = activity || (active && tools[tools.length - 1]) ||
        [elapsed, notes, calls, reasoning && '模型推理'].filter(Boolean).join(' · ');
      p.tSum.title = p.tSum.textContent;
      const rows = [...contextNotes.map(title => (t.reused ? '沿用笔记 · ' : '载入笔记 · ') + title), ...tools];
      if (t.reused) rows.unshift('延续当前会话，追问时未重发整篇笔记');
      if (Number.isInteger(t.cachedTokens)) rows.push('服务端缓存命中 ' + t.cachedTokens.toLocaleString() + ' tokens');
      if (!rows.length && !reasoning && elapsed) rows.push('未记录额外工具调用');
      p.tList.hidden = !rows.length;
      p.tList.replaceChildren(...rows.map(x => { const li = document.createElement('li'); li.textContent = x; return li; }));
      p.reasoning.hidden = !reasoning;
      p.reasoning.textContent = reasoning;
      k.t = tKey;
    }
    const ans = String(t.answer ?? '');
    const wait = active && !ans && (!activity || p.tools.hidden);
    const aKey = wait ? '\u0000WAIT' + (activity || '') : ans;
    const ansChanged = k.a !== aKey;
    if (ansChanged) {
      if (wait) { const s = document.createElement('span'); s.className = 'thinking'; s.textContent = activity || '正在思考'; p.ans.replaceChildren(s); }
      else renderSafeMD(p.ans, ans);
      p.ans.hidden = !wait && !ans;
      k.a = aKey;
    }
    const completed = !active && !wait && Boolean(ans.trim());
    rec.completed = completed;
    if (followTurnId === rec.el.dataset.turnId && (!completed || ansChanged)) hideFollowUp();
    const err = t.error ? String(t.error) : '';
    if (k.e !== err) { p.err.textContent = err; p.err.hidden = !err; k.e = err; }
    const refs = Array.isArray(t.references) ? t.references : [];
    const urls = Array.isArray(t.webSources) ? t.webSources : [];
    const rKey = JSON.stringify([refs, urls]);
    if (k.r !== rKey) {
      const chips = refs.map(mkChip);
      for (const raw of urls) {
        let url;
        try { url = new URL(raw); } catch { continue; }
        if (url.protocol !== 'https:' || url.username || url.password) continue;
        const b = document.createElement('button');
        b.className = 'chip'; b.dataset.link = url.href; b.title = url.href;
        b.textContent = url.hostname;
        chips.push(b);
      }
      p.refs.hidden = !chips.length;
      const label = document.createElement('span');
      label.className = 'refs-l'; label.textContent = '参考';
      p.refs.replaceChildren(...(chips.length ? [label, ...chips] : []));
      k.r = rKey;
    }
    const fav = Boolean(t.favorite);
    if (k.f !== fav) { p.bFav.classList.toggle('fav-on', fav); const tip = fav ? '取消收藏' : '收藏'; p.bFav.title = tip; p.bFav.setAttribute('aria-label', tip); k.f = fav; }
    const rState = `${isLast}|${isLast && isBusy}`;
    if (k.rs !== rState) { p.bRetry.hidden = !isLast; p.bRetry.disabled = isLast && isBusy; k.rs = rState; }
    const m = String(t.model ?? '');
    if (k.m !== m) { p.model.textContent = m; p.model.hidden = !m; k.m = m; }
  };
  window.setTheme = (mode) => {
    if (mode === 'dark' || mode === 'light') document.documentElement.dataset.theme = mode;
    else delete document.documentElement.dataset.theme;
  };
  window.update = (turns, busy) => {
    const list = typeof turns === 'string' ? JSON.parse(turns) : turns;
    // Arrays replace the transcript. A single turn only updates the active tail.
    if (!Array.isArray(list)) {
      const rec = state.get(lastTailId);
      if (!rec || list.id !== lastTailId) return;
      renderTurn(rec, list, true, busy);
      if (stickBottom) requestAnimationFrame(scrollToEnd);
      return;
    }
    if (!list.length) {
      hideFollowUp();
      listEl.replaceChildren(); state.clear(); emptyEl.hidden = false; lastFirstId = ''; lastTailId = ''; stickBottom = true; return;
    }
    emptyEl.hidden = true;
    const firstId = String(list[0].id ?? '');
    const tailId = String(list[list.length - 1].id ?? '');
    const isReset = firstId !== lastFirstId;
    const isNewTurn = !state.has(tailId) || tailId !== lastTailId;
    const shouldScroll = isReset || isNewTurn || stickBottom;
    const isBusy = Boolean(busy);
    const seen = new Set();
    list.forEach((t, idx) => {
      const id = String(t.id ?? idx);
      seen.add(id);
      const isLast = idx === list.length - 1;
      let rec = state.get(id);
      if (!rec) { rec = createTurn(id); state.set(id, rec); }
      renderTurn(rec, t, isLast, isBusy);
      const cur = listEl.children[idx];
      if (cur !== rec.el) listEl.insertBefore(rec.el, cur || null);
    });
    for (const [id, rec] of state) { if (!seen.has(id)) { if (followTurnId === id) hideFollowUp(); rec.el.remove(); state.delete(id); } }
    lastFirstId = firstId; lastTailId = tailId;
    if (shouldScroll) { stickBottom = true; requestAnimationFrame(scrollToEnd); }
  };
})();
