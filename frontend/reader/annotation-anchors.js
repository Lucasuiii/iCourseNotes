/* Text + inline KaTeX selection mapping, anchor migration, and highlight painting. */
window.ICS = window.ICS || {};
window.ICS.annotationAnchors = (() => {
  const S = window.ICS.annotationState;
  const links = window.ICS.annotationLinks;

  function isAnnotatableBlock(el) {
    if (!el || !el.matches) return false;
    if (!el.matches('p, li')) return false;
    if (el.closest('.ics-margin-note, .ics-orphan-box, .note-neighbors, .appendix, #ics-annotation-summary')) return false;
    if (el.tagName === 'LI' && el.querySelector(':scope > p')) return false;
    if (el.querySelector('.summary-figure-button, .katex-display')) {
      return buildCanonicalMap(el).fullText.trim().length > 0;
    }
    return true;
  }

  function enclosingHeading(el) {
    const prose = document.getElementById('prose');
    if (!prose || !prose.contains(el)) return '';
    const callout = el.closest('.callout');
    if (callout) {
      const ch = callout.querySelector(':scope > h3');
      if (ch) return S.normSpace(ch.textContent);
    }
    const headings = Array.from(prose.querySelectorAll('h1, h2, h3, h4, h5, h6'));
    let last = '';
    for (let i = 0; i < headings.length; i++) {
      const h = headings[i];
      if (h.closest('.callout') && !callout) continue;
      const rel = h.compareDocumentPosition(el);
      if (rel & Node.DOCUMENT_POSITION_FOLLOWING) {
        const clone = h.cloneNode(true);
        clone.querySelectorAll('.katex').forEach(k => { k.replaceWith(document.createTextNode(S.texOf(k))); });
        last = S.normSpace(clone.textContent);
      } else {
        break;
      }
    }
    return last;
  }

  function buildCanonicalMap(block) {
    const tokens = [];
    const chunks = [];
    let pos = 0;

    function walk(node) {
      if (node.nodeType === Node.TEXT_NODE) {
        const val = node.data;
        if (!val) return;
        tokens.push({ kind: 'text', node, start: pos, end: pos + val.length, text: val });
        chunks.push(val);
        pos += val.length;
        return;
      }
      if (node.nodeType !== Node.ELEMENT_NODE) return;
      if (node.matches('.ics-inline-tag, .ics-margin-note, .katex-display, ul, ol, button, .summary-figure-button')) return;
      if (node.classList.contains('katex')) {
        const tex = '$' + S.texOf(node) + '$';
        tokens.push({ kind: 'math', el: node, start: pos, end: pos + tex.length, text: tex });
        chunks.push(tex);
        pos += tex.length;
        return;
      }
      for (let c = node.firstChild; c; c = c.nextSibling) walk(c);
    }

    walk(block);
    return { fullText: chunks.join(''), tokens };
  }

  function boundaryToCharOffset(block, map, container, offset, isEnd) {
    const el = container.nodeType === Node.ELEMENT_NODE ? container : container.parentElement;
    const katex = el && el.closest && el.closest('.katex');
    if (katex && block.contains(katex)) {
      for (let i = 0; i < map.tokens.length; i++) {
        if (map.tokens[i].kind === 'math' && map.tokens[i].el === katex) {
          return isEnd ? map.tokens[i].end : map.tokens[i].start;
        }
      }
    }
    if (container.nodeType === Node.TEXT_NODE) {
      for (let j = 0; j < map.tokens.length; j++) {
        if (map.tokens[j].kind === 'text' && map.tokens[j].node === container) {
          return map.tokens[j].start + Math.max(0, Math.min(offset, container.data.length));
        }
      }
    }
    // Element boundary fallback: locate first/last token inside or before child offset
    const probe = document.createRange();
    try {
      probe.setStart(block, 0);
      probe.setEnd(container, offset);
    } catch (e) {
      return isEnd ? map.fullText.length : 0;
    }
    let lastEnd = 0;
    for (let k = 0; k < map.tokens.length; k++) {
      const tk = map.tokens[k];
      const targetNode = tk.kind === 'math' ? tk.el : tk.node;
      try {
        if (probe.comparePoint(targetNode, 0) <= 0) {
          lastEnd = tk.end;
        }
      } catch (e) {}
    }
    return lastEnd;
  }

  function extractSelectionAnchor(currentOpts, allowQuestion = false) {
    const sel = window.getSelection();
    if (!sel || !sel.rangeCount || sel.isCollapsed) return null;
    const prose = document.getElementById('prose');
    if (!prose) return null;
    const range = sel.getRangeAt(0);
    if (!prose.contains(range.commonAncestorContainer)) return null;

    const startEl = range.startContainer.nodeType === 1 ? range.startContainer : range.startContainer.parentElement;
    const endEl = range.endContainer.nodeType === 1 ? range.endContainer : range.endContainer.parentElement;
    let disp = (startEl && startEl.closest && startEl.closest('.katex-display')) ||
               (endEl && endEl.closest && endEl.closest('.katex-display'));
    if (!disp && currentOpts.relatedLookup === true) {
      const root = range.commonAncestorContainer;
      if (root.nodeType === 1) {
        const allDisp = root.querySelectorAll('.katex-display');
        for (let d = 0; d < allDisp.length; d++) {
          try { if (range.intersectsNode(allDisp[d])) { disp = allDisp[d]; break; } } catch (err) {}
        }
      }
    }
    const startBlock = startEl && startEl.closest('p, li');
    const endBlock = endEl && endEl.closest('p, li');
    const dispOnly = !!(disp && startEl && endEl && disp.contains(startEl) && disp.contains(endEl));

    function formulaOnlyAnchor() {
      const tex = S.texOf(disp);
      if (!tex) return null;
      return {
        kind: 'formula',
        formulaOnly: true,
        block: disp,
        heading: enclosingHeading(disp),
        quote: tex,
        formula_tex: tex,
        prefix: '',
        suffix: '',
        rect: disp.getBoundingClientRect()
      };
    }

    // A note mark must stay inside one block. A question can span the whole selection.
    if (allowQuestion && currentOpts.sideQuestion && !dispOnly &&
        (!startBlock || startBlock !== endBlock || !isAnnotatableBlock(startBlock))) {
      let first = null;
      if (startBlock && isAnnotatableBlock(startBlock)) {
        const partial = range.cloneRange();
        partial.setEnd(startBlock, startBlock.childNodes.length);
        first = blockAnchor(startBlock, partial);
      }
      return { ...first, heading: first?.heading || enclosingHeading(startEl),
        multiBlock: true, rect: range.getBoundingClientRect() };
    }
    if (disp && currentOpts.relatedLookup === true && (!startBlock || !isAnnotatableBlock(startBlock) || dispOnly)) {
      return formulaOnlyAnchor();
    }
    if (dispOnly) return null;
    if (!startBlock || startBlock !== endBlock || !isAnnotatableBlock(startBlock)) return null;

    return blockAnchor(startBlock, range) ||
      (disp && currentOpts.relatedLookup === true ? formulaOnlyAnchor() : null);
  }

  function blockAnchor(startBlock, range) {
    const map = buildCanonicalMap(startBlock);
    let s = boundaryToCharOffset(startBlock, map, range.startContainer, range.startOffset, false);
    let e = boundaryToCharOffset(startBlock, map, range.endContainer, range.endOffset, true);
    if (s > e) { const tmp = s; s = e; e = tmp; }
    while (s < e && /\s/.test(map.fullText[s])) s++;
    while (e > s && /\s/.test(map.fullText[e - 1])) e--;
    const quote = map.fullText.slice(s, e);
    if (quote.length < 2) return null;

    return {
      kind: 'highlight',
      block: startBlock,
      heading: enclosingHeading(startBlock),
      quote,
      prefix: map.fullText.slice(Math.max(0, s - 24), s),
      suffix: map.fullText.slice(e, Math.min(map.fullText.length, e + 24)),
      rect: range.getBoundingClientRect()
    };
  }

  function clearReaderSelection() {
    const selection = window.getSelection();
    const root = document.getElementById('content');
    if (!root || !selection?.rangeCount || selection.isCollapsed ||
        !selection.getRangeAt(0).intersectsNode(root)) return false;
    selection.removeAllRanges();
    return true;
  }

  function clearPaintedAnnotations(prose) {
    if (!prose) return;
    prose.querySelectorAll('.katex-display[data-ann-id]').forEach(el => { delete el.dataset.annId; });
    prose.querySelectorAll('.ics-inline-tag, .ics-margin-note, .ics-orphan-box').forEach(n => { n.remove(); });
    prose.querySelectorAll('.ics-user-hl-math').forEach(k => {
      k.classList.remove('ics-user-hl-math', 'ics-active-mark');
      delete k.dataset.annId;
      delete k.dataset.tag;
      delete k.dataset.rank;
    });
    prose.querySelectorAll('mark.ics-user-hl').forEach(m => {
      const parent = m.parentNode;
      while (m.firstChild) parent.insertBefore(m.firstChild, m);
      parent.removeChild(m);
      parent.normalize();
    });
  }

  function findHighlightMatch(blocksMeta, ann, strict = false) {
    let ambiguous = false;
    const quote = ann.quote || '';
    if (!quote) return null;
    let best = null;
    let bestScore = -1;
    const wantHeading = S.normSpace(ann.heading);

    // Tier 1: Exact canonical substring match
    for (let i = 0; i < blocksMeta.length; i++) {
      const bm = blocksMeta[i];
      let from = 0;
      while (from <= bm.map.fullText.length) {
        const idx = bm.map.fullText.indexOf(quote, from);
        if (idx < 0) break;
        let score = 10;
        if (wantHeading && bm.heading === wantHeading) score += 50;
        if (ann.prefix) {
          const pre = bm.map.fullText.slice(Math.max(0, idx - ann.prefix.length), idx);
          if (pre === ann.prefix) score += 20;
          else if (pre.slice(-8) === ann.prefix.slice(-8)) score += 8;
        }
        if (ann.suffix) {
          const suf = bm.map.fullText.slice(idx + quote.length, idx + quote.length + ann.suffix.length);
          if (suf === ann.suffix) score += 20;
          else if (suf.slice(0, 8) === ann.suffix.slice(0, 8)) score += 8;
        }
        if (strict && bm.index === ann.blockIndex) score++;
        if (score === bestScore && best?.bm !== bm) ambiguous = true;
        if (score > bestScore) {
          ambiguous = false;
          bestScore = score;
          best = { bm, start: idx, end: idx + quote.length, fuzzy: false };
        }
        from = idx + 1;
      }
    }
    if (strict) return ambiguous ? null : best;
    if (best) return best;

    // Tier 2: Whitespace-normalized or prefix+suffix fuzzy match within same heading
    const compactQuote = quote.replace(/\s+/g, '');
    if (compactQuote.length >= 6) {
      for (let j = 0; j < blocksMeta.length; j++) {
        const bm2 = blocksMeta[j];
        if (wantHeading && bm2.heading && bm2.heading !== wantHeading) continue;
        const charIndices = [];
        const compactChars = [];
        for (let c = 0; c < bm2.map.fullText.length; c++) {
          if (!/\s/.test(bm2.map.fullText[c])) {
            charIndices.push(c);
            compactChars.push(bm2.map.fullText[c]);
          }
        }
        const compactFull = compactChars.join('');
        const cIdx = compactFull.indexOf(compactQuote);
        if (cIdx >= 0) {
          const realStart = charIndices[cIdx];
          const realEnd = charIndices[cIdx + compactQuote.length - 1] + 1;
          return { bm: bm2, start: realStart, end: realEnd, fuzzy: true };
        }
      }
    }
    return null;
  }

  function quoteBlocks(kind) {
    const selector = kind === 'formula' ? '.katex-display' : 'p, li';
    const blocks = Array.from(document.getElementById('prose').querySelectorAll(selector));
    return kind === 'formula' ? blocks : blocks.filter(isAnnotatableBlock);
  }

  function questionAnchor(anchor) {
    const { kind, heading, quote, prefix, suffix, formula_tex } = anchor;
    return { kind, heading, quote, prefix, suffix, formula_tex, blockIndex: quoteBlocks(kind).indexOf(anchor.block) };
  }

  function locateQuestion(anchor) {
    if (!anchor?.quote) return null;
    const blocks = quoteBlocks(anchor.kind);
    if (anchor.kind === 'formula') {
      const tex = S.normFormula(anchor.formula_tex || anchor.quote);
      const matches = blocks.filter(el => S.normFormula(S.texOf(el)) === tex &&
        (!anchor.heading || enclosingHeading(el) === anchor.heading));
      if (matches.length === 1) return matches[0];
      return matches.includes(blocks[anchor.blockIndex]) ? blocks[anchor.blockIndex] : null;
    }
    const candidates = [];
    blocks.forEach((el, index) => {
      const map = buildCanonicalMap(el);
      if (map.fullText.includes(anchor.quote)) candidates.push({ el, index, map, heading: enclosingHeading(el) });
    });
    return findHighlightMatch(candidates, anchor, true)?.bm.el || null;
  }

  function applyHighlightRange(block, start, end, ann, activePopoverId) {
    const map = buildCanonicalMap(block);
    let lastPainted = null;
    for (let i = 0; i < map.tokens.length; i++) {
      const tk = map.tokens[i];
      if (tk.end <= start || tk.start >= end) continue;
      if (tk.kind === 'math') {
        tk.el.classList.add('ics-user-hl-math');
        if (activePopoverId === ann.id) tk.el.classList.add('ics-active-mark');
        tk.el.dataset.annId = ann.id;
        tk.el.dataset.tag = S.statusOf(ann);
        tk.el.dataset.rank = S.priorityOf(ann);
        lastPainted = tk.el;
      } else if (tk.kind === 'text') {
        const localStart = Math.max(0, start - tk.start);
        const localEnd = Math.min(tk.node.data.length, end - tk.start);
        if (localStart >= localEnd) continue;
        let targetNode = tk.node;
        if (localEnd < targetNode.data.length) targetNode.splitText(localEnd);
        if (localStart > 0) targetNode = targetNode.splitText(localStart);
        const mark = document.createElement('mark');
        mark.className = 'ics-user-hl' + (activePopoverId === ann.id ? ' ics-active-mark' : '');
        mark.dataset.annId = ann.id;
        mark.dataset.tag = S.statusOf(ann);
        mark.dataset.rank = S.priorityOf(ann);
        targetNode.parentNode.insertBefore(mark, targetNode);
        mark.appendChild(targetNode);
        lastPainted = mark;
      }
    }
    if (lastPainted && S.describe(ann)) {
      const badge = document.createElement('span');
      badge.className = 'ics-inline-tag';
      badge.dataset.annId = ann.id;
      badge.dataset.tag = S.statusOf(ann);
      badge.textContent = S.describe(ann, true);
      badge.title = S.describe(ann);
      lastPainted.insertAdjacentElement('afterend', badge);
    }
  }

  function findFormulaMatch(formulasMeta, ann) {
    const want = S.normFormula(ann.formula_tex || ann.quote);
    if (!want) return null;
    const wantHeading = S.normSpace(ann.heading);
    let first = null;
    for (let i = 0; i < formulasMeta.length; i++) {
      const fm = formulasMeta[i];
      if (fm.norm === want) {
        if (!wantHeading || fm.heading === wantHeading) return fm;
        if (!first) first = fm;
      }
    }
    if (first) return first;
    // Fuzzy prefix/substring fallback for slightly reformatted TeX
    if (want.length >= 10) {
      const probe = want.slice(0, Math.min(24, Math.floor(want.length * 0.7)));
      for (let j = 0; j < formulasMeta.length; j++) {
        const fm2 = formulasMeta[j];
        if (wantHeading && fm2.heading && fm2.heading !== wantHeading) continue;
        if (fm2.norm.indexOf(probe) >= 0 || want.indexOf(fm2.norm.slice(0, 18)) >= 0) return fm2;
      }
    }
    return null;
  }

  function buildMarginNoteEl(ann, store, callbacks) {
    const opts = store.currentOpts;
    const graph = store.graph;
    const box = document.createElement('div');
    box.className = 'ics-margin-note';
    box.dataset.annId = ann.id;
    box.dataset.tag = S.statusOf(ann);

    const body = document.createElement('div');
    body.className = 'ics-margin-body';
    const desc = S.describe(ann);
    const prefix = desc ? '<strong class="ics-margin-tag">' + S.esc(desc) + '</strong>' : '';
    const text = ann.note ? '<span class="ics-note-text">' + S.esc(ann.note) + '</span>' : '';
    body.innerHTML = prefix + (prefix && ann.note ? ' · ' : (prefix ? ' ' : '')) + text;
    if (ann.note) ICS.render.annotationText(body.querySelector('.ics-note-text'), ann.note);
    if (!opts.print) links.attach(body, ann, graph.related(ann), callbacks.onNavigate, opts.relatedLookup ? callbacks.onOpenPassage : null);
    box.appendChild(body);

    if (!opts.print && !opts.readOnly) {
      const actions = document.createElement('div');
      actions.className = 'ics-margin-actions';
      if (S.pending(ann)) {
        const resolveBtn = document.createElement('button');
        resolveBtn.type = 'button';
        resolveBtn.className = 'ics-margin-btn ics-margin-good';
        resolveBtn.textContent = '✓ 已掌握';
        resolveBtn.addEventListener('click', e => {
          e.stopPropagation();
          callbacks.onQuickUpdate(ann.id, '已掌握');
        });
        actions.appendChild(resolveBtn);
      }
      const editBtn = document.createElement('button');
      editBtn.type = 'button';
      editBtn.className = 'ics-margin-btn';
      editBtn.textContent = '编辑';
      editBtn.addEventListener('click', e => {
        e.stopPropagation();
        callbacks.onEdit(ann.id);
      });
      actions.appendChild(editBtn);

      const delBtn = document.createElement('button');
      delBtn.type = 'button';
      delBtn.className = 'ics-margin-btn ics-margin-del';
      delBtn.textContent = '删除';
      delBtn.addEventListener('click', e => {
        e.stopPropagation();
        callbacks.onDelete(ann.id);
      });
      actions.appendChild(delBtn);
      box.appendChild(actions);

      box.addEventListener('click', () => callbacks.onEdit(ann.id));
    }
    return box;
  }

  function renderOrphanBox(prose, orphans, currentOpts) {
    if (!orphans.length || currentOpts.print) return;
    const box = document.createElement('section');
    box.className = 'ics-orphan-box';
    let html = '<div class="ics-orphan-title">笔记正文已更新，有 ' + orphans.length + ' 条原批注待重新挂接（不会丢失）：</div><div class="ics-orphan-list">';
    orphans.forEach(o => {
      const desc = S.describe(o);
      const tag = desc ? '<span class="ics-orphan-tag">[' + S.esc(desc) + ']</span> ' : '';
      html += '<div class="ics-orphan-row" data-oid="' + S.esc(o.id) + '">' +
        '<div class="ics-orphan-main">' + tag + '<span class="ics-orphan-quote"></span>' +
          (o.note ? '<div class="ics-orphan-note">' + S.esc(o.note) + '</div>' : '') +
        '</div>' +
        '<div class="ics-orphan-btns">' +
          '<button type="button" data-rebind="' + S.esc(o.id) + '">挂接到正文</button>' +
          '<button type="button" data-odel="' + S.esc(o.id) + '" class="ics-btn-danger">删除</button>' +
        '</div></div>';
    });
    html += '</div>';
    box.innerHTML = html;
    box.querySelectorAll('.ics-orphan-row').forEach((row, i) => {
      const item = orphans[i];
      ICS.render.mathPreview(row.querySelector('.ics-orphan-quote'), item.formula_tex ? '$' + item.formula_tex + '$' : item.quote);
      if (item.note) ICS.render.annotationText(row.querySelector('.ics-orphan-note'), item.note);
    });
    if (currentOpts.readOnly) box.querySelectorAll('.ics-orphan-btns').forEach(n => { n.remove(); });
    prose.insertBefore(box, prose.firstChild);
  }

  function updateHeaderCountChip(store, onOpenSummary) {
    const headMeta = document.querySelector('#content .note-meta');
    if (!headMeta || store.currentOpts.print) return;
    const old = headMeta.querySelector('.ics-meta-ann-chip');
    if (old) old.remove();
    if (!store.lectureItems.length) return;
    const unresolved = store.lectureItems.filter(x => S.pending(x)).length;
    const span = document.createElement('span');
    span.className = 'ics-meta-ann-chip';
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'ics-meta-ann-btn';
    btn.textContent = store.lectureItems.length + ' 条个人标记' + (unresolved ? '（' + unresolved + ' 待复习）' : '');
    btn.addEventListener('click', () => {
      onOpenSummary(store.allItems.length ? store.allItems : store.lectureItems,
        { course: (store.currentNote && store.currentNote.course_title) || 'ALL' });
    });
    span.appendChild(btn);
    headMeta.appendChild(span);
  }

  function paintLectureAnnotations(store, callbacks) {
    const graph = store.rebuildGraph();
    const prose = document.getElementById('prose');
    if (!prose || !store.currentNote) return;
    clearPaintedAnnotations(prose);

    const opts = store.currentOpts;
    if (opts.print && opts.includeAnnotations === false) return;
    if (!store.lectureItems.length) {
      updateHeaderCountChip(store, callbacks.onOpenSummary);
      return;
    }

    const blocks = Array.from(prose.querySelectorAll('p, li')).filter(isAnnotatableBlock);
    const blocksMeta = blocks.map(el => ({ el, heading: enclosingHeading(el), map: buildCanonicalMap(el) }));
    const formulas = Array.from(prose.querySelectorAll('.katex-display'));
    const formulasMeta = formulas.map(el => {
      const tex = S.texOf(el);
      return { el, tex, norm: S.normFormula(tex), heading: enclosingHeading(el) };
    });

    const orphans = [];
    const blockNotes = new Map();
    const matchedHighlights = [];

    store.lectureItems.forEach(ann => {
      if (ann.kind === 'formula') {
        const fm = findFormulaMatch(formulasMeta, ann);
        if (!fm) {
          orphans.push(ann);
          return;
        }
        fm.el.dataset.annId = ann.id;
        const math = fm.el.querySelector('.katex');
        if (math) {
          math.classList.add('ics-user-hl-math');
          math.dataset.annId = ann.id;
          math.dataset.tag = S.statusOf(ann);
          math.dataset.rank = S.priorityOf(ann);
        }
        if (ann.note || S.describe(ann) || (!opts.print && (graph.related(ann).length || links.visiblePassages(ann).length))) {
          const mn = buildMarginNoteEl(ann, store, callbacks);
          mn.classList.add('ics-formula-note');
          fm.el.insertAdjacentElement('afterend', mn);
        }
      } else {
        const hit = findHighlightMatch(blocksMeta, ann);
        if (!hit) {
          orphans.push(ann);
          return;
        }
        matchedHighlights.push({ block: hit.bm.el, start: hit.start, end: hit.end, ann });
        if (ann.note || (!opts.print && (graph.related(ann).length || links.visiblePassages(ann).length))) {
          const arr = blockNotes.get(hit.bm.el) || [];
          arr.push(ann);
          blockNotes.set(hit.bm.el, arr);
        }
      }
    });

    // Paint highlights per block from right to left so character offsets in remaining prefix stay stable
    const byBlock = new Map();
    matchedHighlights.forEach(h => {
      const list = byBlock.get(h.block) || [];
      list.push(h);
      byBlock.set(h.block, list);
    });
    byBlock.forEach((list, block) => {
      list.sort((a, b) => b.start - a.start);
      let lastStart = Infinity;
      list.forEach(item => {
        const end = Math.min(item.end, lastStart);
        if (item.start < end) {
          applyHighlightRange(block, item.start, end, item.ann, store.activePopoverId);
          lastStart = item.start;
        }
      });
    });

    blockNotes.forEach((notes, block) => {
      let anchor = block;
      notes.forEach(ann => {
        const mn = buildMarginNoteEl(ann, store, callbacks);
        if (block.tagName === 'LI') {
          block.appendChild(mn);
        } else {
          anchor.insertAdjacentElement('afterend', mn);
          anchor = mn;
        }
      });
    });

    renderOrphanBox(prose, orphans, opts);
    updateHeaderCountChip(store, callbacks.onOpenSummary);
  }

  function focusAnnotationInCurrentNote(request) {
    if (!request) return false;
    const prose = document.getElementById('prose');
    if (!prose) return false;
    let target = null;
    if (request.annotationId) {
      target = prose.querySelector('[data-ann-id="' + CSS.escape(request.annotationId) + '"]');
    }
    if (!target) return false;
    const y = window.scrollY + target.getBoundingClientRect().top - (S.readerTopOffset() + 90);
    S.scrollTo(y, true);
    const flashEl = target.closest('p, li, .katex-display') || target;
    flashEl.classList.remove('ics-flash-hit');
    void flashEl.offsetWidth;
    flashEl.classList.add('ics-flash-hit');
    return true;
  }

  return {
    isAnnotatableBlock,
    enclosingHeading,
    buildCanonicalMap,
    extractSelectionAnchor,
    questionAnchor,
    locateQuestion,
    clearReaderSelection,
    clearPaintedAnnotations,
    paintLectureAnnotations,
    focusAnnotationInCurrentNote,
  };
})();
