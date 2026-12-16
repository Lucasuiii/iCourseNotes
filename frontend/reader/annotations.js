/* Personal highlights, formula understandings, anchor migration, and course summary
 * for the shared reader (macOS, Windows and GitHub Pages). */
(function () {
  var MAX_NOTE_LENGTH = 8000;
  function charLength(s) { return Array.from(String(s || '')).length; }
  var esc = function (s) { return window.ICS.render.escapeHtmlText(s == null ? '' : s); };
  // Read the original single-tag format without rewriting old records on load.
  function statusOf(a) {
    if (['没看懂', '需要重做', '待复习'].includes(a.tag)) return '待复习';
    return a.tag === '已掌握' ? '已掌握' : '';
  }
  function priorityOf(a) { return a.priority ?? (a.tag === '考试重点' ? 1 : 0); }
  function pending(a) { return statusOf(a) === '待复习'; }
  function describe(a, compact) {
    const rank = priorityOf(a);
    const level = compact ? '★'.repeat(rank) : ['', '★ 重点', '★★ 核心'][rank];
    const labels = (a.labels || []).map(label => '#' + label);
    if (compact && labels.length > 1) labels.splice(1, labels.length - 1, '+' + (labels.length - 1));
    return [level, statusOf(a), ...labels].filter(Boolean).join(compact ? ' ' : ' · ');
  }

  function knownLabels() {
    return [...new Set(allItems.filter(a => !a.deleted_at).flatMap(a => a.labels || []))];
  }

  var currentNote = null;
  var currentOpts = {};
  var lectureItems = [];
  var allItems = [];
  var hiddenMode = false;
  var summaryOpen = false;
  var summaryFilter = { course: 'ALL', status: 'ALL', query: '', label: '', rank: 0 };

  var pendingAnchor = null;
  var activePopoverId = null;
  var modalState = null;
  var rebindItem = null;
  var hoveredFormula = null;
  var toastTimer = 0;
  var lookupSeq = 0;
  var lookupState = null;
  var lookupTimer = 0;

  var dom = {};
  const links = window.ICS.annotationLinks;
  let graph = links.graph([]);

  function post(msg) {
    if (window.ICS.webMarks) return window.ICS.webMarks.receive(msg);
    try { window.webkit.messageHandlers.ics.postMessage(msg); } catch (e) {}
  }

  function texOf(el) {
    if (!el) return '';
    var a = el.querySelector('annotation[encoding="application/x-tex"]');
    return a ? a.textContent.trim() : (el.textContent || '').trim();
  }

  function normSpace(s) {
    return String(s || '').normalize('NFKC').replace(/\s+/g, ' ').trim();
  }

  function normFormula(s) {
    return String(s || '').normalize('NFKC').replace(/\s+/g, '');
  }

  function lectureKeyOf(noteObj, readerID) {
    if (noteObj && noteObj.sub_id) return String(noteObj.sub_id).trim();
    var nid = String((noteObj && noteObj.id) || readerID || '').trim();
    if (!nid) return '';
    var prefixes = ['data:', 'archive:', 'external:'];
    for (var i = 0; i < prefixes.length; i++) {
      if (nid.indexOf(prefixes[i]) === 0) return nid.slice(prefixes[i].length);
    }
    if (nid.length > 1 && 'dgl'.indexOf(nid[0]) >= 0 && /^\d+$/.test(nid.slice(1))) return nid.slice(1);
    if (nid.indexOf('aarchive-') === 0) return nid.slice(1);
    return nid;
  }

  function ensureChrome() {
    if (dom.ready) return;
    dom.ready = true;

    dom.summary = document.createElement('section');
    dom.summary.id = 'ics-annotation-summary';
    dom.summary.className = 'ics-summary-view';
    dom.summary.hidden = true;
    document.getElementById('page').appendChild(dom.summary);

    dom.selectionBar = document.createElement('div');
    dom.selectionBar.className = 'ics-float-pill';
    dom.selectionBar.hidden = true;
    dom.selectionBar.innerHTML =
      '<button type="button" data-act="hl" class="ics-pill-accent">高亮</button>' +
      '<span class="ics-pill-sep ics-ann-sep">|</span>' +
      '<button type="button" data-act="tag" data-rank="1" title="重点">★ 重点</button>' +
      '<button type="button" data-act="tag" data-rank="2" title="核心">★★ 核心</button>' +
      '<button type="button" data-act="tag" data-tag="待复习" class="ics-pill-warn">待复习</button>' +
      '<button type="button" data-act="note" class="ics-pill-primary">+ 批注</button>' +
      '<span class="ics-pill-sep ics-related-sep" hidden>|</span>' +
      '<button type="button" data-act="related" class="ics-pill-related" hidden>查找相关内容</button>';
    document.body.appendChild(dom.selectionBar);

    dom.popover = document.createElement('div');
    dom.popover.className = 'ics-float-pill';
    dom.popover.hidden = true;
    dom.popover.innerHTML =
      '<button type="button" data-rank="1" title="重点，再点取消">★ 重点</button>' +
      '<button type="button" data-rank="2" title="核心，再点取消">★★ 核心</button>' +
      '<button type="button" data-ptag="待复习">待复习</button>' +
      '<button type="button" data-ptag="已掌握">✓ 已掌握</button>' +
      '<span class="ics-pill-sep">|</span>' +
      '<button type="button" data-pop="edit">✎ 批注</button>' +
      '<button type="button" data-pop="del" class="ics-pill-danger" title="Backspace / Delete">删除</button>';
    document.body.appendChild(dom.popover);

    dom.formulaGhost = document.createElement('button');
    dom.formulaGhost.type = 'button';
    dom.formulaGhost.className = 'ics-formula-ghost';
    dom.formulaGhost.hidden = true;
    document.body.appendChild(dom.formulaGhost);

    dom.formulaLookup = document.createElement('button');
    dom.formulaLookup.type = 'button';
    dom.formulaLookup.className = 'ics-formula-ghost ics-formula-lookup';
    dom.formulaLookup.textContent = '查找相关内容';
    dom.formulaLookup.hidden = true;
    document.body.appendChild(dom.formulaLookup);

    dom.relatedPopover = document.createElement('section');
    dom.relatedPopover.className = 'ics-related-popover';
    dom.relatedPopover.setAttribute('role', 'dialog');
    dom.relatedPopover.setAttribute('aria-label', '相关内容');
    dom.relatedPopover.hidden = true;
    document.body.appendChild(dom.relatedPopover);

    dom.rebindBanner = document.createElement('div');
    dom.rebindBanner.className = 'ics-rebind-toast';
    dom.rebindBanner.hidden = true;
    document.body.appendChild(dom.rebindBanner);

    dom.toast = document.createElement('div');
    dom.toast.className = 'ics-mini-toast';
    dom.toast.hidden = true;
    document.body.appendChild(dom.toast);

    dom.dialog = document.createElement('dialog');
    dom.dialog.className = 'ics-ann-dialog';
    dom.dialog.setAttribute('aria-labelledby', 'ics-modal-title');
    dom.dialog.innerHTML =
      '<form method="dialog" class="ics-ann-form">' +
        '<div class="ics-ann-head">' +
          '<h3 id="ics-modal-title">个人批注</h3>' +
          '<div class="ics-rank" role="group" aria-label="重要程度">' +
            '<button type="button" data-rank="1" title="重点，再点取消" aria-label="重点">☆</button>' +
            '<button type="button" data-rank="2" title="核心，再点取消" aria-label="核心">☆</button>' +
          '</div>' +
          '<select id="ics-modal-tags" aria-label="复习状态"><option value="">无状态</option><option>待复习</option><option>已掌握</option></select>' +
        '</div>' +
        '<div id="ics-modal-quote" class="ics-ann-quote"></div>' +
        '<textarea id="ics-modal-input" rows="5" autofocus aria-label="我的批注" placeholder="写下你的理解，公式可用 $…$ 或 $$…$$"></textarea>' +
        '<div id="ics-note-preview" class="ics-note-text" aria-label="公式预览" hidden></div>' +
        '<div id="ics-modal-error" class="ics-ann-error" role="alert" hidden></div>' +
        '<div class="ics-label-field"><input id="ics-labels" aria-label="自定义标签" placeholder="＋ 标签，用空格分隔" autocomplete="off" maxlength="180">' +
          '<div id="ics-label-suggestions"></div></div>' +
        '<div class="ics-link-picker"></div>' +
        '<div class="ics-ann-foot">' +
          '<button type="button" id="ics-modal-del" class="ics-btn-danger" hidden>删除标记</button>' +
          '<div class="ics-ann-foot-right">' +
            '<button type="button" data-close="1" class="ics-btn-ghost">取消</button>' +
            '<button type="submit" class="ics-btn-solid">保存</button>' +
          '</div>' +
        '</div>' +
      '</form>';
    document.body.appendChild(dom.dialog);

    bindEvents();
  }

  function setModalError(msg) {
    var err = document.getElementById('ics-modal-error');
    var input = document.getElementById('ics-modal-input');
    if (err) {
      err.textContent = msg || '';
      err.hidden = !msg;
    }
    if (input && typeof input.setCustomValidity === 'function') {
      input.setCustomValidity(msg || '');
    }
  }

  function showToast(text) {
    ensureChrome();
    clearTimeout(toastTimer);
    dom.toast.textContent = text;
    dom.toast.hidden = false;
    toastTimer = setTimeout(function () { dom.toast.hidden = true; }, 1600);
  }

  /* ---- Canonical block text & range mapping (supports inline KaTeX & bold terms) ---- */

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
    var prose = document.getElementById('prose');
    if (!prose || !prose.contains(el)) return '';
    var callout = el.closest('.callout');
    if (callout) {
      var ch = callout.querySelector(':scope > h3');
      if (ch) return normSpace(ch.textContent);
    }
    var headings = Array.from(prose.querySelectorAll('h1, h2, h3, h4, h5, h6'));
    var last = '';
    for (var i = 0; i < headings.length; i++) {
      var h = headings[i];
      if (h.closest('.callout') && !callout) continue;
      var rel = h.compareDocumentPosition(el);
      if (rel & Node.DOCUMENT_POSITION_FOLLOWING) {
        var clone = h.cloneNode(true);
        clone.querySelectorAll('.katex').forEach(function (k) { k.replaceWith(document.createTextNode(texOf(k))); });
        last = normSpace(clone.textContent);
      } else {
        break;
      }
    }
    return last;
  }

  function buildCanonicalMap(block) {
    var tokens = [];
    var chunks = [];
    var pos = 0;

    function walk(node) {
      if (node.nodeType === Node.TEXT_NODE) {
        var val = node.data;
        if (!val) return;
        tokens.push({ kind: 'text', node: node, start: pos, end: pos + val.length, text: val });
        chunks.push(val);
        pos += val.length;
        return;
      }
      if (node.nodeType !== Node.ELEMENT_NODE) return;
      if (node.matches('.ics-inline-tag, .ics-margin-note, .katex-display, ul, ol, button, .summary-figure-button')) return;
      if (node.classList.contains('katex')) {
        var tex = '$' + texOf(node) + '$';
        tokens.push({ kind: 'math', el: node, start: pos, end: pos + tex.length, text: tex });
        chunks.push(tex);
        pos += tex.length;
        return;
      }
      for (var c = node.firstChild; c; c = c.nextSibling) walk(c);
    }

    walk(block);
    return { fullText: chunks.join(''), tokens: tokens };
  }

  function boundaryToCharOffset(block, map, container, offset, isEnd) {
    var el = container.nodeType === Node.ELEMENT_NODE ? container : container.parentElement;
    var katex = el && el.closest && el.closest('.katex');
    if (katex && block.contains(katex)) {
      for (var i = 0; i < map.tokens.length; i++) {
        if (map.tokens[i].kind === 'math' && map.tokens[i].el === katex) {
          return isEnd ? map.tokens[i].end : map.tokens[i].start;
        }
      }
    }
    if (container.nodeType === Node.TEXT_NODE) {
      for (var j = 0; j < map.tokens.length; j++) {
        if (map.tokens[j].kind === 'text' && map.tokens[j].node === container) {
          return map.tokens[j].start + Math.max(0, Math.min(offset, container.data.length));
        }
      }
    }
    // Element boundary fallback: locate first/last token inside or before child offset
    var probe = document.createRange();
    try {
      probe.setStart(block, 0);
      probe.setEnd(container, offset);
    } catch (e) {
      return isEnd ? map.fullText.length : 0;
    }
    var lastEnd = 0;
    for (var k = 0; k < map.tokens.length; k++) {
      var tk = map.tokens[k];
      var targetNode = tk.kind === 'math' ? tk.el : tk.node;
      try {
        if (probe.comparePoint(targetNode, 0) <= 0) {
          lastEnd = tk.end;
        }
      } catch (e) {}
    }
    return lastEnd;
  }

  function extractSelectionAnchor() {
    var sel = window.getSelection();
    if (!sel || !sel.rangeCount || sel.isCollapsed) return null;
    var prose = document.getElementById('prose');
    if (!prose) return null;
    var range = sel.getRangeAt(0);
    if (!prose.contains(range.commonAncestorContainer)) return null;

    var startEl = range.startContainer.nodeType === 1 ? range.startContainer : range.startContainer.parentElement;
    var endEl = range.endContainer.nodeType === 1 ? range.endContainer : range.endContainer.parentElement;
    var disp = (startEl && startEl.closest && startEl.closest('.katex-display')) ||
               (endEl && endEl.closest && endEl.closest('.katex-display'));
    if (!disp && currentOpts.relatedLookup === true) {
      var allDisp = prose.querySelectorAll('.katex-display');
      for (var d = 0; d < allDisp.length; d++) {
        try { if (range.intersectsNode(allDisp[d])) { disp = allDisp[d]; break; } } catch (err) {}
      }
    }
    var startBlock = startEl && startEl.closest('p, li');
    var endBlock = endEl && endEl.closest('p, li');
    var dispOnly = !!(disp && startEl && endEl && disp.contains(startEl) && disp.contains(endEl));
    function formulaOnlyAnchor() {
      var tex = texOf(disp);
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
    if (disp && currentOpts.relatedLookup === true && (!startBlock || !isAnnotatableBlock(startBlock) || dispOnly)) {
      return formulaOnlyAnchor();
    }
    if (dispOnly) return null;
    if (!startBlock || startBlock !== endBlock || !isAnnotatableBlock(startBlock)) return null;

    var map = buildCanonicalMap(startBlock);
    var s = boundaryToCharOffset(startBlock, map, range.startContainer, range.startOffset, false);
    var e = boundaryToCharOffset(startBlock, map, range.endContainer, range.endOffset, true);
    if (s > e) { var tmp = s; s = e; e = tmp; }
    while (s < e && /\s/.test(map.fullText[s])) s++;
    while (e > s && /\s/.test(map.fullText[e - 1])) e--;
    var quote = map.fullText.slice(s, e);
    if (quote.length < 2) {
      return disp && currentOpts.relatedLookup === true ? formulaOnlyAnchor() : null;
    }

    return {
      kind: 'highlight',
      block: startBlock,
      heading: enclosingHeading(startBlock),
      quote: quote,
      prefix: map.fullText.slice(Math.max(0, s - 24), s),
      suffix: map.fullText.slice(e, Math.min(map.fullText.length, e + 24)),
      rect: range.getBoundingClientRect()
    };
  }

  /* ---- DOM Highlight Painting (non-destructive to KaTeX & strong.lead) ---- */

  function clearPaintedAnnotations(prose) {
    if (!prose) return;
    prose.querySelectorAll('.katex-display[data-ann-id]').forEach(el => { delete el.dataset.annId; });
    prose.querySelectorAll('.ics-inline-tag, .ics-margin-note, .ics-orphan-box').forEach(function (n) { n.remove(); });
    prose.querySelectorAll('.ics-user-hl-math').forEach(function (k) {
      k.classList.remove('ics-user-hl-math', 'ics-active-mark');
      delete k.dataset.annId;
      delete k.dataset.tag;
      delete k.dataset.rank;
    });
    prose.querySelectorAll('mark.ics-user-hl').forEach(function (m) {
      var parent = m.parentNode;
      while (m.firstChild) parent.insertBefore(m.firstChild, m);
      parent.removeChild(m);
      parent.normalize();
    });
  }

  function findHighlightMatch(blocksMeta, ann) {
    var quote = ann.quote || '';
    if (!quote) return null;
    var best = null;
    var bestScore = -1;
    var wantHeading = normSpace(ann.heading);

    // Tier 1: Exact canonical substring match
    for (var i = 0; i < blocksMeta.length; i++) {
      var bm = blocksMeta[i];
      var from = 0;
      while (from <= bm.map.fullText.length) {
        var idx = bm.map.fullText.indexOf(quote, from);
        if (idx < 0) break;
        var score = 10;
        if (wantHeading && bm.heading === wantHeading) score += 50;
        if (ann.prefix) {
          var pre = bm.map.fullText.slice(Math.max(0, idx - ann.prefix.length), idx);
          if (pre === ann.prefix) score += 20;
          else if (pre.slice(-8) === ann.prefix.slice(-8)) score += 8;
        }
        if (ann.suffix) {
          var suf = bm.map.fullText.slice(idx + quote.length, idx + quote.length + ann.suffix.length);
          if (suf === ann.suffix) score += 20;
          else if (suf.slice(0, 8) === ann.suffix.slice(0, 8)) score += 8;
        }
        if (score > bestScore) {
          bestScore = score;
          best = { bm: bm, start: idx, end: idx + quote.length, fuzzy: false };
        }
        from = idx + 1;
      }
    }
    if (best) return best;

    // Tier 2: Whitespace-normalized or prefix+suffix fuzzy match within same heading
    var compactQuote = quote.replace(/\s+/g, '');
    if (compactQuote.length >= 6) {
      for (var j = 0; j < blocksMeta.length; j++) {
        var bm2 = blocksMeta[j];
        if (wantHeading && bm2.heading && bm2.heading !== wantHeading) continue;
        // Map compact indices back to fullText indices
        var charIndices = [];
        var compactChars = [];
        for (var c = 0; c < bm2.map.fullText.length; c++) {
          if (!/\s/.test(bm2.map.fullText[c])) {
            charIndices.push(c);
            compactChars.push(bm2.map.fullText[c]);
          }
        }
        var compactFull = compactChars.join('');
        var cIdx = compactFull.indexOf(compactQuote);
        if (cIdx >= 0) {
          var realStart = charIndices[cIdx];
          var realEnd = charIndices[cIdx + compactQuote.length - 1] + 1;
          return { bm: bm2, start: realStart, end: realEnd, fuzzy: true };
        }
      }
    }
    return null;
  }

  function applyHighlightRange(block, start, end, ann) {
    var map = buildCanonicalMap(block);
    var lastPainted = null;
    for (var i = 0; i < map.tokens.length; i++) {
      var tk = map.tokens[i];
      if (tk.end <= start || tk.start >= end) continue;
      if (tk.kind === 'math') {
        tk.el.classList.add('ics-user-hl-math');
        if (activePopoverId === ann.id) tk.el.classList.add('ics-active-mark');
        tk.el.dataset.annId = ann.id;
        tk.el.dataset.tag = statusOf(ann);
        tk.el.dataset.rank = priorityOf(ann);
        lastPainted = tk.el;
      } else if (tk.kind === 'text') {
        var localStart = Math.max(0, start - tk.start);
        var localEnd = Math.min(tk.node.data.length, end - tk.start);
        if (localStart >= localEnd) continue;
        var targetNode = tk.node;
        if (localEnd < targetNode.data.length) targetNode.splitText(localEnd);
        if (localStart > 0) targetNode = targetNode.splitText(localStart);
        var mark = document.createElement('mark');
        mark.className = 'ics-user-hl' + (activePopoverId === ann.id ? ' ics-active-mark' : '');
        mark.dataset.annId = ann.id;
        mark.dataset.tag = statusOf(ann);
        mark.dataset.rank = priorityOf(ann);
        targetNode.parentNode.insertBefore(mark, targetNode);
        mark.appendChild(targetNode);
        lastPainted = mark;
      }
    }
    if (lastPainted && describe(ann)) {
      var badge = document.createElement('span');
      badge.className = 'ics-inline-tag';
      badge.dataset.annId = ann.id;
      badge.dataset.tag = statusOf(ann);
      badge.textContent = describe(ann, true);
      badge.title = describe(ann);
      lastPainted.insertAdjacentElement('afterend', badge);
    }
  }

  function findFormulaMatch(formulasMeta, ann) {
    var want = normFormula(ann.formula_tex || ann.quote);
    if (!want) return null;
    var wantHeading = normSpace(ann.heading);
    var first = null;
    for (var i = 0; i < formulasMeta.length; i++) {
      var fm = formulasMeta[i];
      if (fm.norm === want) {
        if (!wantHeading || fm.heading === wantHeading) return fm;
        if (!first) first = fm;
      }
    }
    if (first) return first;
    // Fuzzy prefix/substring fallback for slightly reformatted TeX
    if (want.length >= 10) {
      var probe = want.slice(0, Math.min(24, Math.floor(want.length * 0.7)));
      for (var j = 0; j < formulasMeta.length; j++) {
        var fm2 = formulasMeta[j];
        if (wantHeading && fm2.heading && fm2.heading !== wantHeading) continue;
        if (fm2.norm.indexOf(probe) >= 0 || want.indexOf(fm2.norm.slice(0, 18)) >= 0) return fm2;
      }
    }
    return null;
  }

  function buildMarginNoteEl(ann) {
    var box = document.createElement('div');
    var isLong = !currentOpts.print && !(graph.related(ann).length || links.visiblePassages(ann).length) && (ann.note || '').length > 110;
    box.className = 'ics-margin-note' + (isLong ? ' ics-collapsed' : '');
    box.dataset.annId = ann.id;
    box.dataset.tag = statusOf(ann);

    var body = document.createElement('div');
    body.className = 'ics-margin-body';
    var prefix = describe(ann) ? '<strong class="ics-margin-tag">' + esc(describe(ann)) + '</strong>' : '';
    var text = ann.note ? '<span class="ics-note-text">' + esc(ann.note) + '</span>' : '';
    body.innerHTML = prefix + (prefix && ann.note ? ' · ' : (prefix ? ' ' : '')) + text;
    if (ann.note) ICS.render.annotationText(body.querySelector('.ics-note-text'), ann.note);
    if (!currentOpts.print) links.attach(body, ann, graph.related(ann), navigateToMark, currentOpts.relatedLookup ? openPassage : null);
    box.appendChild(body);

    if (!currentOpts.print && !currentOpts.readOnly) {
      var actions = document.createElement('div');
      actions.className = 'ics-margin-actions';
      if (pending(ann)) {
        var resolveBtn = document.createElement('button');
        resolveBtn.type = 'button';
        resolveBtn.className = 'ics-margin-btn ics-margin-good';
        resolveBtn.textContent = '✓ 已掌握';
        resolveBtn.addEventListener('click', function (e) {
          e.stopPropagation();
          quickUpdateTag(ann.id, '已掌握');
        });
        actions.appendChild(resolveBtn);
      }
      var editBtn = document.createElement('button');
      editBtn.type = 'button';
      editBtn.className = 'ics-margin-btn';
      editBtn.textContent = '编辑';
      editBtn.addEventListener('click', function (e) {
        e.stopPropagation();
        openEditDialog(ann.id);
      });
      actions.appendChild(editBtn);

      var delBtn = document.createElement('button');
      delBtn.type = 'button';
      delBtn.className = 'ics-margin-btn ics-margin-del';
      delBtn.textContent = '删除';
      delBtn.addEventListener('click', function (e) {
        e.stopPropagation();
        deleteById(ann.id);
      });
      actions.appendChild(delBtn);
      box.appendChild(actions);

      box.addEventListener('click', function () {
        if (box.classList.contains('ics-collapsed')) {
          box.classList.remove('ics-collapsed');
        } else {
          openEditDialog(ann.id);
        }
      });
    }
    return box;
  }

  function renderOrphanBox(prose, orphans) {
    if (!orphans.length || currentOpts.print) return;
    var box = document.createElement('section');
    box.className = 'ics-orphan-box';
    var html = '<div class="ics-orphan-title">笔记正文已更新，有 ' + orphans.length + ' 条原批注待重新挂接（不会丢失）：</div><div class="ics-orphan-list">';
    orphans.forEach(function (o) {
      var tag = describe(o) ? '<span class="ics-orphan-tag">[' + esc(describe(o)) + ']</span> ' : '';
      html += '<div class="ics-orphan-row" data-oid="' + esc(o.id) + '">' +
        '<div class="ics-orphan-main">' + tag + '<span class="ics-orphan-quote"></span>' +
          (o.note ? '<div class="ics-orphan-note">' + esc(o.note) + '</div>' : '') +
        '</div>' +
        '<div class="ics-orphan-btns">' +
          '<button type="button" data-rebind="' + esc(o.id) + '">挂接到正文</button>' +
          '<button type="button" data-odel="' + esc(o.id) + '" class="ics-btn-danger">删除</button>' +
        '</div></div>';
    });
    html += '</div>';
    box.innerHTML = html;
    box.querySelectorAll('.ics-orphan-row').forEach((row, i) => {
      const item = orphans[i];
      ICS.render.mathPreview(row.querySelector('.ics-orphan-quote'), item.formula_tex ? '$'+item.formula_tex+'$' : item.quote);
      if (item.note) ICS.render.annotationText(row.querySelector('.ics-orphan-note'), item.note);
    });
    if (currentOpts.readOnly) box.querySelectorAll(".ics-orphan-btns").forEach(function (n) { n.remove(); });
    prose.insertBefore(box, prose.firstChild);
  }

  function updateHeaderCountChip() {
    var headMeta = document.querySelector('#content .note-meta');
    if (!headMeta || currentOpts.print) return;
    var old = headMeta.querySelector('.ics-meta-ann-chip');
    if (old) old.remove();
    if (!lectureItems.length) return;
    var unresolved = lectureItems.filter(function (x) { return pending(x); }).length;
    var span = document.createElement('span');
    span.className = 'ics-meta-ann-chip';
    var btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'ics-meta-ann-btn';
    btn.textContent = lectureItems.length + ' 条个人标记' + (unresolved ? '（' + unresolved + ' 待复习）' : '');
    btn.addEventListener('click', function () {
      openSummary(allItems.length ? allItems : lectureItems, { course: (currentNote && currentNote.course_title) || 'ALL' });
    });
    span.appendChild(btn);
    headMeta.appendChild(span);
  }

  function paintLectureAnnotations() {
    graph = links.graph(allItems);
    var prose = document.getElementById('prose');
    if (!prose || !currentNote) return;
    clearPaintedAnnotations(prose);

    if (currentOpts.print && currentOpts.includeAnnotations === false) return;
    if (!lectureItems.length) {
      updateHeaderCountChip();
      return;
    }

    var blocks = Array.from(prose.querySelectorAll('p, li')).filter(isAnnotatableBlock);
    var blocksMeta = blocks.map(function (el) {
      return { el: el, heading: enclosingHeading(el), map: buildCanonicalMap(el) };
    });

    var formulas = Array.from(prose.querySelectorAll('.katex-display'));
    var formulasMeta = formulas.map(function (el) {
      var tex = texOf(el);
      return { el: el, tex: tex, norm: normFormula(tex), heading: enclosingHeading(el) };
    });

    var orphans = [];
    var blockNotes = new Map();
    var matchedHighlights = [];

    lectureItems.forEach(function (ann) {
      if (ann.kind === 'formula') {
        var fm = findFormulaMatch(formulasMeta, ann);
        if (!fm) {
          orphans.push(ann);
          return;
        }
        fm.el.dataset.annId = ann.id;
        const math = fm.el.querySelector('.katex');
        if (math) {
          math.classList.add('ics-user-hl-math');
          math.dataset.annId = ann.id;
          math.dataset.tag = statusOf(ann);
          math.dataset.rank = priorityOf(ann);
        }
        if (ann.note || describe(ann) || (!currentOpts.print && (graph.related(ann).length || links.visiblePassages(ann).length))) {
          var mn = buildMarginNoteEl(ann);
          mn.classList.add('ics-formula-note');
          fm.el.insertAdjacentElement('afterend', mn);
        }
      } else {
        var hit = findHighlightMatch(blocksMeta, ann);
        if (!hit) {
          orphans.push(ann);
          return;
        }
        matchedHighlights.push({ block: hit.bm.el, start: hit.start, end: hit.end, ann: ann });
        if (ann.note || (!currentOpts.print && (graph.related(ann).length || links.visiblePassages(ann).length))) {
          var arr = blockNotes.get(hit.bm.el) || [];
          arr.push(ann);
          blockNotes.set(hit.bm.el, arr);
        }
      }
    });

    // Paint highlights per block from right to left so character offsets in remaining prefix stay stable
    var byBlock = new Map();
    matchedHighlights.forEach(function (h) {
      var list = byBlock.get(h.block) || [];
      list.push(h);
      byBlock.set(h.block, list);
    });
    byBlock.forEach(function (list, block) {
      list.sort(function (a, b) { return b.start - a.start; });
      var lastStart = Infinity;
      list.forEach(function (item) {
        // Avoid nested corrupting splits on overlapping ranges; paint non-overlapping cleanly
        var end = Math.min(item.end, lastStart);
        if (item.start < end) {
          applyHighlightRange(block, item.start, end, item.ann);
          lastStart = item.start;
        }
      });
    });

    blockNotes.forEach(function (notes, block) {
      var anchor = block;
      notes.forEach(function (ann) {
        var mn = buildMarginNoteEl(ann);
        if (block.tagName === 'LI') {
          block.appendChild(mn);
        } else {
          anchor.insertAdjacentElement('afterend', mn);
          anchor = mn;
        }
      });
    });

    renderOrphanBox(prose, orphans);
    updateHeaderCountChip();
  }

  /* ---- CRUD & Sync with Native Host ---- */

  function makePayload(fields) {
    var lkey = lectureKeyOf(currentNote, currentOpts.readerID);
    return {
      id: fields.id || ('ann_' + Date.now().toString(36) + '_' + Math.random().toString(36).slice(2, 8)),
      lecture_key: fields.lecture_key || lkey,
      note_id: fields.note_id || String(currentOpts.readerID || (currentNote && currentNote.id) || ''),
      course_id: fields.course_id || String((currentNote && currentNote.course_id) || ''),
      course_title: fields.course_title || String((currentNote && currentNote.course_title) || ''),
      lecture_title: fields.lecture_title || String((currentNote && currentNote.title) || ''),
      date: fields.date || String((currentNote && currentNote.date) || ''),
      term_label: fields.term_label || String((currentNote && currentNote.term_label) || ''),
      kind: fields.kind || 'highlight',
      heading: fields.heading || '',
      quote: fields.quote || '',
      prefix: fields.prefix || '',
      suffix: fields.suffix || '',
      formula_tex: fields.formula_tex || '',
      tag: fields.tag || '',
      priority: fields.priority || 0,
      labels: fields.labels || [],
      note: fields.note || ''
    };
  }

  function upsertLocalAndPost(item) {
    if (currentOpts.readOnly) return;
    var lkey = lectureKeyOf(currentNote, currentOpts.readerID);
    var idx = lectureItems.findIndex(function (x) { return x.id === item.id; });
    if (item.lecture_key === lkey) {
      if (idx >= 0) lectureItems[idx] = item;
      else lectureItems.push(item);
    }
    var gIdx = allItems.findIndex(function (x) { return x.id === item.id; });
    if (gIdx >= 0) allItems[gIdx] = item;
    else allItems.push(item);

    post({ type: 'annotationUpsert', item: item });
    paintLectureAnnotations();
    if (summaryOpen) renderSummaryView();
  }

  function deleteById(id) {
    if (currentOpts.readOnly) return;
    lectureItems = lectureItems.filter(function (x) { return x.id !== id; });
    allItems = allItems.filter(function (x) { return x.id !== id; });
    if (activePopoverId === id) hidePopover();
    post({ type: 'annotationDelete', id: id });
    paintLectureAnnotations();
    if (summaryOpen) renderSummaryView();
  }

  function quickUpdateTag(id, nextTag, rank) {
    var target = allItems.find(function (x) { return x.id === id; }) ||
                 lectureItems.find(function (x) { return x.id === id; });
    if (!target) return;
    var updated = Object.assign({}, target, {
      tag: nextTag ?? statusOf(target),
      priority: rank === priorityOf(target) ? 0 : (rank ?? priorityOf(target)),
      updated_at: Date.now() / 1000
    });
    upsertLocalAndPost(updated);
  }

  /* ---- Floating Popovers & Dialog ---- */

  function readerTopOffset() {
    return parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--reader-top')) || 0;
  }

  function positionFloating(el, rect) {
    el.hidden = false;
    var minTop = readerTopOffset() + 8;
    var w = el.offsetWidth || 310;
    var h = el.offsetHeight || 36;
    var left = Math.max(12, Math.min(window.innerWidth - w - 12, rect.left + rect.width / 2 - w / 2));
    var top = rect.top - h - 10;
    if (top < minTop) top = Math.min(window.innerHeight - h - 10, rect.bottom + 10);
    el.style.left = Math.round(left) + 'px';
    el.style.top = Math.round(Math.max(minTop, top)) + 'px';
  }

  function positionRelatedPopover(el, rect) {
    el.hidden = false;
    var minTop = readerTopOffset() + 10;
    var w = Math.min(390, Math.max(280, window.innerWidth - 24));
    el.style.width = w + 'px';
    var h = el.offsetHeight || 260;
    var left = Math.max(12, Math.min(window.innerWidth - w - 12, rect.left + rect.width / 2 - w / 2));
    var top = rect.bottom + 10;
    if (top + h > window.innerHeight - 12) {
      var above = rect.top - h - 10;
      if (above >= minTop) top = above;
      else top = Math.max(minTop, window.innerHeight - h - 12);
    }
    el.style.left = Math.round(left) + 'px';
    el.style.top = Math.round(Math.max(minTop, top)) + 'px';
  }

  function hideRelatedPopover() {
    clearTimeout(lookupTimer);
    lookupTimer = 0;
    lookupState = null;
    if (dom.relatedPopover) dom.relatedPopover.hidden = true;
  }

  function hideFormulaActions() {
    if (dom.formulaGhost) dom.formulaGhost.hidden = true;
    if (dom.formulaLookup) dom.formulaLookup.hidden = true;
  }

  function configureSelectionBarForAnchor(anchor) {
    var showRelated = currentOpts.relatedLookup === true;
    var formulaOnly = currentOpts.readOnly || !!(anchor && anchor.formulaOnly);
    dom.selectionBar.querySelectorAll('[data-act="hl"], [data-act="tag"], [data-act="note"], .ics-ann-sep').forEach(function (el) {
      el.hidden = formulaOnly;
    });
    var relBtn = dom.selectionBar.querySelector('[data-act="related"]');
    var relSep = dom.selectionBar.querySelector('.ics-related-sep');
    if (relBtn) relBtn.hidden = !showRelated;
    if (relSep) relSep.hidden = !showRelated || formulaOnly;
  }

  function cleanLookupQuery(anchor) {
    var raw = anchor.kind === 'formula' ? (anchor.formula_tex || anchor.quote || '') : (anchor.quote || '');
    return normSpace(raw.replace(/\$\$/g, ' ').replace(/\$/g, ' ')).slice(0, 260);
  }

  function rankRelatedAnnotations(query, sourceQuote, sourceHeading, beforeOnly) {
    var lkey = lectureKeyOf(currentNote, currentOpts.readerID);
    var curCourseId = String((currentNote && currentNote.course_id) || '');
    const source = {...currentNote, lecture_key:lkey};
    var curDate = String((currentNote && currentNote.date) || '');
    var normSelf = normFormula(sourceQuote);
    var normSelfHead = normSpace(sourceHeading);

    var candidates = [];
    var seenIds = new Set();
    for (var i = 0; i < allItems.length; i++) {
      var a = allItems[i];
      if (!a || a.deleted_at || !a.id || seenIds.has(a.id)) continue;
      if (!links.sameCourse(source,a)) continue;
      if (beforeOnly && curDate) {
        if (!a.date || a.date >= curDate) continue;
      }
      if (a.lecture_key === lkey) {
        var aNorm = normFormula(a.formula_tex || a.quote || '');
        var aHead = normSpace(a.heading || '');
        if (normSelf && aNorm && (aNorm === normSelf || aNorm.indexOf(normSelf) >= 0 || normSelf.indexOf(aNorm) >= 0) &&
            (!normSelfHead || !aHead || normSelfHead === aHead)) {
          continue;
        }
      }
      seenIds.add(a.id);
      candidates.push(a);
    }
    var ranked = links.rank(candidates, { course_id: curCourseId, labels: [] }, query);
    return ranked.filter(function (r) { return r.score > 0; }).slice(0, 6).map(function (r) {
      return { item: r.a, sameLecture: r.a.lecture_key === lkey };
    });
  }

  function renderRelatedPopover() {
    if (!lookupState || !dom.relatedPopover) return;
    var st = lookupState;
    dom.relatedPopover.replaceChildren();

    var head = document.createElement('div');
    head.className = 'ics-related-head';
    var titleWrap = document.createElement('div');
    titleWrap.className = 'ics-related-title-wrap';
    var title = document.createElement('strong');
    title.textContent = '相关内容';
    var qChip = document.createElement('span');
    qChip.className = 'ics-related-query';
    ICS.render.mathPreview(qChip, st.anchor.kind === 'formula' ? '$' + (st.anchor.formula_tex || st.query) + '$' : st.displayQuery);
    qChip.title = st.query;
    titleWrap.append(title, qChip);

    var closeBtn = document.createElement('button');
    closeBtn.type = 'button';
    closeBtn.className = 'ics-related-close';
    closeBtn.textContent = '×';
    closeBtn.setAttribute('aria-label', '关闭');
    closeBtn.onclick = hideRelatedPopover;
    head.append(titleWrap, closeBtn);

    var controls = document.createElement('div');
    controls.className = 'ics-related-controls';
    var scopeGroup = document.createElement('div');
    scopeGroup.className = 'ics-related-scopes';
    [
      { id: 'course', label: '当前课程' },
      { id: 'all', label: '全部笔记' }
    ].forEach(function (opt) {
      var b = document.createElement('button');
      b.type = 'button';
      b.textContent = opt.label;
      if (st.scope === opt.id) b.className = 'active';
      b.onclick = function () {
        if (st.scope === opt.id) return;
        openRelatedLookup(st.anchor, st.rect, { scope: opt.id, beforeOnly: st.beforeOnly });
      };
      scopeGroup.appendChild(b);
    });
    controls.appendChild(scopeGroup);

    if (currentNote && currentNote.date) {
      var beforeLabel = document.createElement('label');
      beforeLabel.className = 'ics-related-before';
      var beforeCheck = document.createElement('input');
      beforeCheck.type = 'checkbox';
      beforeCheck.checked = !!st.beforeOnly;
      beforeCheck.onchange = function () {
        openRelatedLookup(st.anchor, st.rect, { scope: st.scope, beforeOnly: !!beforeCheck.checked });
      };
      var beforeSpan = document.createElement('span');
      beforeSpan.textContent = '仅看此前课次';
      beforeLabel.append(beforeCheck, beforeSpan);
      controls.appendChild(beforeLabel);
    }

    var body = document.createElement('div');
    body.className = 'ics-related-body';

    if (st.loading) {
      var loadingEl = document.createElement('div');
      loadingEl.className = 'ics-related-status';
      loadingEl.textContent = '正在查找相关内容…';
      body.appendChild(loadingEl);
    } else if (st.error) {
      var errEl = document.createElement('div');
      errEl.className = 'ics-related-status ics-related-error';
      errEl.textContent = st.error;
      body.appendChild(errEl);
    } else if (!st.notes.length && !st.annotations.length) {
      var emptyEl = document.createElement('div');
      emptyEl.className = 'ics-related-status';
      emptyEl.textContent = '未找到匹配的相关笔记或批注';
      body.appendChild(emptyEl);
      if (st.scope === 'course' || st.beforeOnly) {
        var widenBtn = document.createElement('button');
        widenBtn.type = 'button';
        widenBtn.className = 'ics-related-widen';
        widenBtn.textContent = '放宽到全部笔记';
        widenBtn.onclick = function () {
          openRelatedLookup(st.anchor, st.rect, { scope: 'all', beforeOnly: false });
        };
        body.appendChild(widenBtn);
      }
    } else {
      if (st.notes.length) {
        var nHead = document.createElement('div');
        nHead.className = 'ics-related-group';
        nHead.textContent = '相关笔记';
        body.appendChild(nHead);

        st.notes.forEach(function (item) {
          var rowBtn = document.createElement('button');
          rowBtn.type = 'button';
          rowBtn.className = 'ics-related-item';

          var meta = document.createElement('div');
          meta.className = 'ics-related-meta';
          meta.textContent = [
            item.courseTitle || '',
            item.date || '',
            item.sameLecture ? '本讲其他段落' : '',
            item.heading || item.lectureTitle || ''
          ].filter(Boolean).join(' · ');

          var excerpt = document.createElement('div');
          excerpt.className = 'ics-related-excerpt';
          ICS.render.mathPreview(excerpt, item.excerpt, st.query);

          rowBtn.append(meta, excerpt);
          rowBtn.onclick = function () {
            var retPos = window.ICSApp && window.ICSApp.currentPosition ? window.ICSApp.currentPosition() : null;
            var q = st.query;
            hideRelatedPopover();
            post({
              type: 'openRelatedTarget',
              noteId: String(item.noteId || ''),
              heading: String(item.heading || ''),
              anchor: String(item.anchor || ''),
              query: q,
              returnPosition: retPos
            });
          };
          body.appendChild(rowBtn);
        });
      }

      if (st.annotations.length) {
        var aHead = document.createElement('div');
        aHead.className = 'ics-related-group';
        aHead.textContent = '我的批注';
        body.appendChild(aHead);

        st.annotations.forEach(function (entry) {
          var a = entry.item;
          var rowBtn = document.createElement('button');
          rowBtn.type = 'button';
          rowBtn.className = 'ics-related-item';

          var meta = document.createElement('div');
          meta.className = 'ics-related-meta';
          meta.textContent = [
            a.course_title || a.course_id || '',
            a.date || '',
            entry.sameLecture ? '本讲其他标记' : '',
            a.heading || '',
            describe(a)
          ].filter(Boolean).join(' · ');

          var snippet = document.createElement('div');
          snippet.className = 'ics-related-excerpt';
          var qText = a.formula_tex ? '$' + a.formula_tex + '$' : a.quote || '';
          ICS.render.mathPreview(snippet, a.note ? (qText + ' — ' + a.note) : qText);

          rowBtn.append(meta, snippet);
          rowBtn.onclick = function () {
            var retPos = window.ICSApp && window.ICSApp.currentPosition ? window.ICSApp.currentPosition() : null;
            hideRelatedPopover();
            post({
              type: 'openAnnotationTarget',
              annotationId: String(a.id || ''),
              lectureKey: String(a.lecture_key || ''),
              noteId: String(a.note_id || ''),
              courseId: String(a.course_id || ''),
              heading: String(a.heading || ''),
              quote: String(a.quote || ''),
              returnPosition: retPos
            });
          };
          body.appendChild(rowBtn);
        });
      }
    }

    dom.relatedPopover.append(head, controls, body);
    positionRelatedPopover(dom.relatedPopover, st.rect);
  }

  function openRelatedLookup(anchor, rect, overrides) {
    if (!currentNote || currentOpts.relatedLookup !== true || currentOpts.print) return;
    ensureChrome();
    hideSelectionBar();
    hidePopover();
    hideFormulaActions();
    clearTimeout(lookupTimer);

    var query = cleanLookupQuery(anchor);
    if (!query) {
      showToast('请先选择文字或公式');
      return;
    }

    var requestId = 'rel_' + (++lookupSeq) + '_' + Date.now().toString(36);
    var sourceNoteId = String(currentOpts.readerID || (currentNote && currentNote.id) || '');
    var sourceLectureKey = lectureKeyOf(currentNote, currentOpts.readerID);
    var scope = (overrides && overrides.scope) || (currentNote.course_id ? 'course' : 'all');
    var beforeOnly = !!(overrides && overrides.beforeOnly);
    var sourceHeading = anchor.heading || '';
    var sourceQuote = anchor.quote || '';

    var matchedAnns = rankRelatedAnnotations(query, sourceQuote, sourceHeading, beforeOnly);
    lookupState = {
      requestId: requestId,
      sourceNoteId: sourceNoteId,
      sourceLectureKey: sourceLectureKey,
      query: query,
      displayQuery: query.length > 32 ? query.slice(0, 32) + '…' : query,
      sourceHeading: sourceHeading,
      sourceQuote: sourceQuote,
      scope: scope,
      beforeOnly: beforeOnly,
      rect: rect || { left: window.innerWidth / 2 - 40, top: 120, width: 80, height: 24, bottom: 144 },
      loading: true,
      error: null,
      notes: [],
      annotations: matchedAnns,
      anchor: anchor
    };
    renderRelatedPopover();

    lookupTimer = setTimeout(function () {
      if (lookupState && lookupState.requestId === requestId && lookupState.loading) {
        lookupState.loading = false;
        lookupState.error = '查找相关内容超时，请重试';
        renderRelatedPopover();
      }
    }, 15000);

    post({
      type: 'lookupRelated',
      requestId: requestId,
      query: query,
      sourceNoteId: sourceNoteId,
      sourceLectureKey: sourceLectureKey,
      sourceHeading: sourceHeading,
      sourceQuote: sourceQuote,
      scope: scope,
      beforeOnly: beforeOnly,
      annotationIds: matchedAnns.slice(0,3).map(entry => entry.item.id)
    });
  }

  let pickerRequest;
  function lookupLink(query, annotationIds, annotationsOnly, done) {
    clearTimeout(pickerRequest?.timer);
    const requestId = 'link_' + (++lookupSeq);
    const sourceNoteId = currentOpts.readerID;
    const source = modalState.item || modalState;
    const timer = setTimeout(() => {
      if (pickerRequest?.requestId === requestId) { pickerRequest = null; done({ok:false}); }
    }, 15000);
    pickerRequest = {requestId, sourceNoteId, done, timer};
    post({type:'lookupRelated', requestId, sourceNoteId, query, annotationIds, annotationsOnly,
      scope:'course', sourceHeading:source.heading || '', sourceQuote:source.quote || ''});
  }

  function openPassage(ref) {
    if (summaryOpen) closeSummary();
    post({type:'openRelatedTarget', noteId:ICS.retrieval.canonical(ref.note_id), heading:ref.heading, anchor:ref.anchor,
      returnPosition:window.ICSApp?.currentPosition?.()});
  }

  function receiveRelatedResults(payload) {
    if (pickerRequest && payload?.requestId === pickerRequest.requestId) {
      const req = pickerRequest;
      pickerRequest = null;
      clearTimeout(req.timer);
      if (modalState && req.sourceNoteId === currentOpts.readerID && payload.sourceNoteId === req.sourceNoteId) req.done(payload);
      return;
    }
    if (!payload || !lookupState || !currentNote) return;
    if (payload.requestId !== lookupState.requestId) return;
    var activeNoteId = String(currentOpts.readerID || (currentNote && currentNote.id) || '');
    if (payload.sourceNoteId && payload.sourceNoteId !== activeNoteId) return;
    clearTimeout(lookupTimer);
    lookupTimer = 0;
    lookupState.loading = false;
    if (payload.ok === false) {
      lookupState.error = String(payload.message || '查找失败');
      lookupState.notes = [];
    } else {
      lookupState.annotations = links.reorder(lookupState.annotations, payload.annotationIds, entry => entry.item.id);
      lookupState.error = null;
      lookupState.notes = Array.isArray(payload.notes) ? payload.notes : [];
    }
    renderRelatedPopover();
  }

  let selectionTimer;
  function clearReaderSelection() {
    const selection = window.getSelection();
    const root = document.getElementById('content');
    if (!root || !selection?.rangeCount || selection.isCollapsed ||
        !selection.getRangeAt(0).intersectsNode(root)) return false;
    selection.removeAllRanges();
    hideSelectionBar();
    return true;
  }

  function hideSelectionBar() {
    clearTimeout(selectionTimer);
    if (dom.selectionBar) dom.selectionBar.hidden = true;
    pendingAnchor = null;
  }

  function openPopover(id, anchorEl) {
    if (currentOpts.readOnly) return;
    ensureChrome();
    hideSelectionBar();
    var item = lectureItems.find(function (x) { return x.id === id; });
    if (!item) return;
    activePopoverId = id;
    paintLectureAnnotations();

    dom.popover.querySelectorAll('[data-ptag]').forEach(function (btn) {
      btn.classList.toggle('active', statusOf(item) === btn.dataset.ptag);
    });
    dom.popover.querySelectorAll('[data-rank]').forEach(function (btn) {
      btn.classList.toggle('active', priorityOf(item) === Number(btn.dataset.rank));
    });
    var live = document.querySelector('[data-ann-id="' + CSS.escape(id) + '"]') || anchorEl;
    if (live) positionFloating(dom.popover, live.getBoundingClientRect());
  }

  function hidePopover() {
    if (!dom.popover) return;
    var had = activePopoverId !== null;
    activePopoverId = null;
    dom.popover.hidden = true;
    if (had && !summaryOpen) paintLectureAnnotations();
  }

  function openCreateDialog(anchor, initialTag) {
    if (currentOpts.readOnly) return;
    ensureChrome();
    hideSelectionBar();
    hidePopover();
    modalState = {
      mode: 'create',
      kind: anchor.kind,
      heading: anchor.heading,
      quote: anchor.quote,
      prefix: anchor.prefix || '',
      suffix: anchor.suffix || '',
      formula_tex: anchor.formula_tex || '',
      tag: initialTag || '',
      note: ''
    };
    presentDialog();
  }

  function openEditDialog(id) {
    if (currentOpts.readOnly) return;
    ensureChrome();
    hideSelectionBar();
    hidePopover();
    var item = allItems.find(function (x) { return x.id === id; }) ||
               lectureItems.find(function (x) { return x.id === id; });
    if (!item) return;
    modalState = { mode: 'edit', item: item, tag: item.tag || '', note: item.note || '' };
    presentDialog();
  }

  function presentDialog() {
    var item = modalState.mode === 'edit' ? modalState.item : modalState;
    var isFormula = item.kind === 'formula';
    document.getElementById('ics-modal-title').textContent = isFormula ? '公式理解' : '个人批注';
    var quote = document.getElementById('ics-modal-quote');
    quote.classList.toggle('ics-ann-math', isFormula);
    // Keep the original anchor intact. Only the preview gets math delimiters.
    ICS.render.annotationText(quote, isFormula ? '$$' + (item.formula_tex || item.quote) + '$$' : item.quote);
    var input = document.getElementById('ics-modal-input');
    input.value = modalState.note || '';
    setModalError('');
    document.getElementById('ics-modal-del').hidden = modalState.mode !== 'edit';
    modalState.tag = statusOf(item);
    modalState.priority = priorityOf(item);
    document.getElementById('ics-modal-tags').value = modalState.tag;
    const labels = document.getElementById('ics-labels');
    labels.value = (item.labels || []).map(label => '#' + label).join(' ');
    labels.setCustomValidity('');
    const current = makePayload({});
    const source = modalState.mode === 'edit' ? {...item} : {...current, ...item};
    if (source.lecture_key === current.lecture_key && links.sameCourse(current,source)) {
      source.course_id ||= current.course_id;
      source.course_title ||= current.course_title;
      source.term_label ||= current.term_label;
    }
    const lookup = currentOpts.relatedLookup && links.sameCourse(current,source) ? lookupLink : null;
    modalState.selectedLinks = links.picker(dom.dialog.querySelector('.ics-link-picker'), source, allItems, input, lookup);
    renderRank();
    suggestLabels();
    dom.dialog.showModal();
    quote.scrollTop = quote.scrollLeft = 0;
    fitNoteInput();
    previewNote();
  }

  function renderRank() {
    dom.dialog.querySelectorAll('[data-rank]').forEach(btn => {
      const level = Number(btn.dataset.rank);
      btn.textContent = modalState.priority >= level ? '★' : '☆';
      btn.setAttribute('aria-pressed', String(modalState.priority === level));
    });
  }

  function labelValues(input) {
    return [...new Set(input.value.split(/[\s,，、#]+/u).filter(Boolean))];
  }

  function suggestLabels() {
    const field = document.getElementById('ics-labels');
    const list = document.getElementById('ics-label-suggestions');
    list.replaceChildren();
    const chosen = labelValues(field);
    if (chosen.length >= 5) return;
    knownLabels().filter(t => !chosen.includes(t)).slice(0, 5).forEach(t => {
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = '#' + t;
      button.onclick = () => {
        field.value = [...chosen, t].map(label => '#' + label).join(' ') + ' ';
        field.setCustomValidity('');
        field.focus();
        suggestLabels();
      };
      list.appendChild(button);
    });
  }

  function resetEditor() {
    clearTimeout(pickerRequest?.timer);
    clearTimeout(previewTimer);
    pickerRequest = modalState = null;
    if (!dom.dialog) return;
    dom.dialog.querySelector('.ics-link-picker').replaceChildren();
    const note = document.getElementById('ics-modal-input');
    note.oninput = null;
    note.value = '';
    setModalError('');
    document.getElementById('ics-labels').value = '';
    document.getElementById('ics-modal-tags').value = '';
    for (const id of ['ics-modal-quote', 'ics-label-suggestions', 'ics-note-preview'])
      document.getElementById(id).replaceChildren();
  }

  let previewTimer;
  function previewNote() {
    const preview = document.getElementById('ics-note-preview');
    const value = document.getElementById('ics-modal-input').value;
    preview.replaceChildren();
    if (value && /[$]|\\[([]/.test(value)) ICS.render.annotationText(preview, value);
    preview.hidden = !preview.querySelector('.katex');
  }

  function fitNoteInput() {
    var input = document.getElementById('ics-modal-input');
    const top = input.scrollTop;
    const atEnd = input.selectionEnd === input.value.length;
    input.style.height = 'auto';
    input.style.height = input.scrollHeight + 'px';
    input.scrollTop = atEnd && input === document.activeElement ? input.scrollHeight : top;
  }

  /* ---- Rebind Mode for Orphaned Annotations ---- */

  function startRebind(id) {
    var item = lectureItems.find(function (x) { return x.id === id; });
    if (!item) return;
    rebindItem = item;
    dom.rebindBanner.innerHTML =
      '<span>正在重新挂接：「<span class="ics-rebind-quote"></span>」— 请划选新文字或点击目标段落/公式</span>' +
      '<button type="button" id="ics-cancel-rebind">取消 (Esc)</button>';
    ICS.render.mathPreview(dom.rebindBanner.querySelector('.ics-rebind-quote'), item.formula_tex ? '$'+item.formula_tex+'$' : item.quote);
    dom.rebindBanner.hidden = false;
    document.getElementById('ics-cancel-rebind').onclick = cancelRebind;
  }

  function cancelRebind() {
    rebindItem = null;
    if (dom.rebindBanner) dom.rebindBanner.hidden = true;
  }

  /* ---- Course Summary View (Inside Reader, Warm-Paper + KaTeX) ---- */

  function openSummary(items, options) {
    ensureChrome();
    hideSelectionBar();
    hidePopover();
    dom.formulaGhost.hidden = true;
    if (Array.isArray(items)) allItems = items.slice();
    if (options && options.course) summaryFilter.course = options.course;
    if (options && options.status) {
      summaryFilter.status = options.status;
      summaryFilter.label = '';
      summaryFilter.rank = 0;
    }

    summaryOpen = true;
    var content = document.getElementById('content');
    var empty = document.getElementById('empty');
    var toc = document.getElementById('toc');
    if (content) content.hidden = true;
    if (empty) empty.hidden = true;
    if (toc) toc.hidden = true;
    dom.summary.hidden = false;
    renderSummaryView(!!(options && options.print));
    if (!(options && options.print)) window.scrollTo(0, 0);
  }

  function closeSummary() {
    if (!summaryOpen) return;
    summaryOpen = false;
    if (dom.summary) dom.summary.hidden = true;
    var content = document.getElementById('content');
    var empty = document.getElementById('empty');
    var toc = document.getElementById('toc');
    if (currentNote) {
      if (content) content.hidden = false;
      if (window.ICSApp && typeof window.ICSApp.layout === 'function') window.ICSApp.layout();
      else if (toc && document.querySelectorAll('#prose h1, #prose h2, #prose h3, #prose h4').length) toc.hidden = false;
      paintLectureAnnotations();
    } else if (empty) {
      empty.hidden = false;
    }
    post({ type: 'summaryViewChanged', open: false });
  }

  function filteredSummaryItems(ignoreStatus) {
    var q = normSpace(summaryFilter.query).toLowerCase();
    return allItems.filter(function (a) {
      if (!a || a.deleted_at) return false;
      var cTitle = a.course_title || a.course_id || '未命名课程';
      if (summaryFilter.course !== 'ALL' && cTitle !== summaryFilter.course && a.course_id !== summaryFilter.course) return false;
      if (!ignoreStatus && summaryFilter.status === 'UNRESOLVED' && !pending(a)) return false;
      if (!ignoreStatus && summaryFilter.status === '已掌握' && statusOf(a) !== '已掌握') return false;
      if (summaryFilter.rank && priorityOf(a) !== summaryFilter.rank) return false;
      if (summaryFilter.label && !(a.labels || []).includes(summaryFilter.label)) return false;
      if (q) {
        var hay = normSpace([a.course_title, a.lecture_title, a.heading, a.quote, a.note, describe(a)].join(' ')).toLowerCase();
        if (hay.indexOf(q) < 0) return false;
      }
      return true;
    });
  }

  function renderSummaryView(forPrint) {
    var courses = [];
    allItems.forEach(function (a) {
      if (!a || a.deleted_at) return;
      var c = a.course_title || a.course_id || '未命名课程';
      if (courses.indexOf(c) < 0) courses.push(c);
    });
    courses.sort();
    if (summaryFilter.course !== 'ALL' && courses.indexOf(summaryFilter.course) < 0) {
      summaryFilter.course = 'ALL';
    }

    const labels = knownLabels();
    if (!labels.includes(summaryFilter.label)) summaryFilter.label = '';
    var unresolvedTotal = filteredSummaryItems(true).filter(pending).length;
    var items = filteredSummaryItems().sort((a, b) => priorityOf(b) - priorityOf(a));
    var titleText = summaryFilter.course === 'ALL' ? '全部课程标记汇总' : (summaryFilter.course + ' · 标记汇总');

    var headerHtml =
      '<header class="note-head">' +
        '<div class="note-kicker">跨课复习索引</div>' +
        '<h1 class="note-title">' + esc(titleText) + '</h1>' +
        '<div class="note-meta">' +
          '<span>当前筛选 ' + items.length + ' 条</span>' +
          '<span>待复习 ' + unresolvedTotal + ' 条</span>' +
        '</div>' +
      '</header>';

    var controlsHtml = forPrint ? '' :
      '<div class="ics-sum-toolbar">' +
        '<div class="ics-sum-row">' +
          '<select id="ics-sum-course" class="ics-sum-select">' +
            '<option value="ALL">全部课程（' + courses.length + ' 门）</option>' +
            courses.map(function (c) {
              return '<option value="' + esc(c) + '"' + (summaryFilter.course === c ? ' selected' : '') + '>' + esc(c) + '</option>';
            }).join('') +
          '</select>' +
          '<select id="ics-sum-rank" class="ics-sum-select" aria-label="重要程度"><option value="0">全部星级</option><option value="1">★ 重点</option><option value="2">★★ 核心</option></select>' +
          (labels.length ? '<select id="ics-sum-label" class="ics-sum-select" aria-label="自定义标签"><option value="">全部标签</option>' +
            labels.map(label => '<option value="' + esc(label) + '">#' + esc(label) + '</option>').join('') + '</select>' : '') +
          '<input id="ics-sum-search" type="search" class="ics-sum-search" placeholder="搜索摘录、公式或批注…" value="' + esc(summaryFilter.query) + '">' +
          '<div class="ics-sum-spacer"></div>' +
          (currentNote ? '<button type="button" id="ics-sum-back" class="ics-sum-btn">← 返回正文</button>' : '') +
        '</div>' +
        '<div class="ics-sum-row">' +
          '<div class="ics-sum-pills">' +
            [
              { k: 'ALL', label: '全部' },
              { k: 'UNRESOLVED', label: '待复习 (' + unresolvedTotal + ')' },
              { k: '已掌握', label: '✓ 已掌握' }
            ].map(function (p) {
              return '<button type="button" data-sfilter="' + esc(p.k) + '" class="ics-sum-pill' + (summaryFilter.status === p.k ? ' active' : '') + '">' + esc(p.label) + '</button>';
            }).join('') +
          '</div>' +
          '<div class="ics-sum-spacer"></div>' +
          '<button type="button" id="ics-sum-export-md" class="ics-sum-btn" ' + (!items.length ? 'disabled' : '') + '>导出清单 Markdown…</button>' +
          '<button type="button" id="ics-sum-export-pdf" class="ics-sum-btn" ' + (!items.length ? 'disabled' : '') + '>导出清单 PDF…</button>' +
        '</div>' +
      '</div>';

    var cardsHtml = '';
    if (!items.length) {
      cardsHtml = '<div class="ics-sum-empty">没有符合当前筛选条件的批注。</div>';
    } else {
      cardsHtml = '<div class="ics-sum-list">' + items.map(function (a) {
        var lecInfo = [a.course_title || a.course_id, a.date, a.lecture_title].filter(Boolean).join(' · ');
        var secInfo = a.heading ? ' · ' + a.heading : '';
        var quoteBlock = a.kind === 'formula'
          ? '<div class="ics-sum-quote ics-sum-formula">$$' + esc(a.formula_tex || a.quote) + '$$</div>'
          : '<div class="ics-sum-quote">「' + esc(a.quote) + '」</div>';
        var actions = forPrint || currentOpts.readOnly ? '' :
          '<div class="ics-sum-card-actions">' +
            (pending(a) ? '<button type="button" data-sresolve="' + esc(a.id) + '" class="ics-margin-good">✓ 已掌握</button>' : '') +
            '<button type="button" data-sedit="' + esc(a.id) + '">编辑</button>' +
            '<button type="button" data-sdel="' + esc(a.id) + '" class="ics-margin-del">删除</button>' +
          '</div>';
        return '<article class="ics-sum-card" data-sid="' + esc(a.id) + '">' +
          '<div class="ics-sum-card-head">' +
            '<span class="ics-sum-course-label">' + esc(lecInfo + secInfo) + '</span>' +
            '<div class="ics-sum-head-right">' +
              (describe(a) ? '<span class="ics-sum-tag" data-tag="' + esc(statusOf(a)) + '">' + esc(describe(a)) + '</span>' : '') +
              actions +
            '</div>' +
          '</div>' +
          quoteBlock +
          (a.note ? '<div class="ics-sum-note">' + esc(a.note) + '</div>' : '') +
        '</article>';
      }).join('') + '</div>';
    }

    dom.summary.innerHTML = headerHtml + controlsHtml + cardsHtml;
    const related = links.graph(allItems);
    if (!forPrint) dom.summary.querySelectorAll('.ics-sum-card').forEach(card => {
      const item = related.records.get(card.dataset.sid);
      if (item) links.attach(card, item, related.related(item), navigateToMark, currentOpts.relatedLookup ? openPassage : null);
    });
    dom.summary.querySelectorAll('.ics-sum-quote, .ics-sum-note, .ics-sum-course-label').forEach(el =>
      ICS.render.annotationText(el, el.textContent));

    if (forPrint) {
      post({ type: 'printReady', katexErrors: dom.summary.querySelectorAll('.katex-error').length, figures: 0 });
      return;
    }

    post({ type: 'summaryViewChanged', open: true });

    var cSel = document.getElementById('ics-sum-course');
    if (cSel) cSel.onchange = function () { summaryFilter.course = cSel.value; renderSummaryView(false); };
    for (const key of ['rank', 'label']) {
      const select = document.getElementById('ics-sum-' + key);
      if (!select) continue;
      select.value = String(summaryFilter[key] || (key === 'rank' ? 0 : ''));
      select.onchange = () => {
        summaryFilter[key] = key === 'rank' ? Number(select.value) : select.value;
        renderSummaryView(false);
      };
    }
    var sInp = document.getElementById('ics-sum-search');
    if (sInp) sInp.oninput = function () {
      summaryFilter.query = sInp.value;
      var pos = sInp.selectionStart;
      renderSummaryView(false);
      var nextInp = document.getElementById('ics-sum-search');
      if (nextInp) { nextInp.focus(); try { nextInp.setSelectionRange(pos, pos); } catch (e) {} }
    };
    var backBtn = document.getElementById('ics-sum-back');
    if (backBtn) backBtn.onclick = closeSummary;

    var expMd = document.getElementById('ics-sum-export-md');
    if (expMd) expMd.onclick = function () {
      post({
        type: 'exportAnnotationSummary',
        format: 'markdown',
        title: titleText,
        course: summaryFilter.course === 'ALL' ? '' : summaryFilter.course,
        status: summaryFilter.status,
        items: items
      });
    };
    var expPdf = document.getElementById('ics-sum-export-pdf');
    if (expPdf) expPdf.onclick = function () {
      post({
        type: 'exportAnnotationSummary',
        format: 'pdf',
        title: titleText,
        course: summaryFilter.course === 'ALL' ? '' : summaryFilter.course,
        status: summaryFilter.status,
        items: items
      });
    };
  }

  /* ---- Jump & Flash ---- */

  function navigateToMark(ann) {
    if (currentNote && ann.lecture_key === lectureKeyOf(currentNote, currentOpts.readerID)) {
      if (summaryOpen) closeSummary();
      if (!focusAnnotationInCurrentNote({annotationId: ann.id})) showToast('原文位置已变化，请重新挂接批注');
      return;
    }
    post({type: 'openAnnotationTarget', annotationId: ann.id, lectureKey: ann.lecture_key,
      noteId: ann.note_id || '', courseId: ann.course_id || '', heading: ann.heading || '', quote: ann.quote || ''});
  }

  function focusAnnotationInCurrentNote(request) {
    if (!request) return false;
    var prose = document.getElementById('prose');
    if (!prose) return false;
    var target = null;
    if (request.annotationId) {
      target = prose.querySelector('[data-ann-id="' + CSS.escape(request.annotationId) + '"]');
    }
    if (!target) return false;
    var y = window.scrollY + target.getBoundingClientRect().top - (readerTopOffset() + 90);
    window.scrollTo({ top: Math.max(0, y), behavior: 'smooth' });
    var flashEl = target.closest('p, li, .katex-display') || target;
    flashEl.classList.remove('ics-flash-hit');
    void flashEl.offsetWidth;
    flashEl.classList.add('ics-flash-hit');
    return true;
  }

  /* ---- Event Wiring ---- */

  function bindEvents() {
    // Selection toolbar buttons
    dom.selectionBar.addEventListener('mousedown', function (e) { e.preventDefault(); });
    dom.selectionBar.addEventListener('click', function (e) {
      var btn = e.target.closest('button');
      if (!btn || !pendingAnchor) return;
      var act = btn.dataset.act;
      if (act === 'hl' || act === 'tag') {
        var item = makePayload({
          kind: 'highlight',
          heading: pendingAnchor.heading,
          quote: pendingAnchor.quote,
          prefix: pendingAnchor.prefix,
          suffix: pendingAnchor.suffix,
          tag: btn.dataset.tag || '',
          priority: Number(btn.dataset.rank || 0),
          note: ''
        });
        window.getSelection().removeAllRanges();
        hideSelectionBar();
        upsertLocalAndPost(item);
      } else if (act === 'note') {
        var anchorCopy = Object.assign({}, pendingAnchor);
        window.getSelection().removeAllRanges();
        openCreateDialog(anchorCopy, '');
      } else if (act === 'related') {
        var relAnchor = Object.assign({}, pendingAnchor);
        var relRect = relAnchor.rect;
        window.getSelection().removeAllRanges();
        openRelatedLookup(relAnchor, relRect);
      }
    });

    // Inline popover buttons on existing highlight
    dom.popover.addEventListener('mousedown', function (e) { e.preventDefault(); });
    dom.popover.addEventListener('click', function (e) {
      var tagBtn = e.target.closest('[data-ptag], [data-rank]');
      if (tagBtn && activePopoverId) {
        var id = activePopoverId;
        hidePopover();
        const tag = tagBtn.dataset.ptag;
        quickUpdateTag(id, tagBtn.classList.contains('active') && tag ? '' : tag,
                       tagBtn.dataset.rank ? Number(tagBtn.dataset.rank) : undefined);
        return;
      }
      var popBtn = e.target.closest('[data-pop]');
      if (!popBtn || !activePopoverId) return;
      var targetId = activePopoverId;
      if (popBtn.dataset.pop === 'del') {
        deleteById(targetId);
      } else if (popBtn.dataset.pop === 'edit') {
        openEditDialog(targetId);
      }
    });

    // Dialog events
    dom.dialog.addEventListener('close', () => {
      if (!dom.dialog.open) resetEditor();
    });
    const field = document.getElementById('ics-labels');
    field.oninput = () => { field.setCustomValidity(''); suggestLabels(); };
    dom.dialog.querySelectorAll('[data-rank]').forEach(btn => {
      btn.onclick = () => {
        const rank = Number(btn.dataset.rank);
        modalState.priority = modalState.priority === rank ? 0 : rank;
        renderRank();
      };
    });
    document.getElementById('ics-modal-input').addEventListener('input', function () {
      fitNoteInput();
      var noteLen = charLength(this.value.trim());
      if (noteLen > MAX_NOTE_LENGTH) {
        setModalError('批注正文不能超过 ' + MAX_NOTE_LENGTH + ' 字（当前 ' + noteLen + ' 字），请精简后再保存。');
      } else {
        setModalError('');
      }
      clearTimeout(previewTimer);
      previewTimer = setTimeout(previewNote, 120);
    });
    document.getElementById('ics-modal-tags').addEventListener('change', function () {
      modalState.tag = this.value;
    });
    dom.dialog.addEventListener('click', function (e) {
      if (e.target === dom.dialog || e.target.closest('[data-close]')) dom.dialog.close();
    });
    document.getElementById('ics-modal-del').addEventListener('click', function () {
      if (modalState && modalState.mode === 'edit') {
        var id = modalState.item.id;
        dom.dialog.close();
        deleteById(id);
      }
    });
    dom.dialog.addEventListener('keydown', function (e) {
      if (!e.isComposing && e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
        e.preventDefault();
        dom.dialog.querySelector('form').requestSubmit();
      }
    });
    dom.dialog.querySelector('form').addEventListener('submit', function (e) {
      e.preventDefault();
      if (!modalState) return;
      var input = document.getElementById('ics-modal-input');
      var noteVal = input.value.trim();
      var noteLen = charLength(noteVal);
      if (noteLen > MAX_NOTE_LENGTH) {
        var msg = '批注正文不能超过 ' + MAX_NOTE_LENGTH + ' 字（当前 ' + noteLen + ' 字），请精简后再保存。';
        setModalError(msg);
        if (typeof input.reportValidity === 'function') input.reportValidity();
        showToast(msg);
        input.focus();
        return;
      }
      const labels = labelValues(field);
      if (labels.length > 5 || labels.some(t => !/^[\p{L}\p{N}_·-]{1,16}$/u.test(t))) {
        field.setCustomValidity('最多 5 个标签，每个限 16 个字，可用中英文、数字、下划线、间隔号或短横线。');
        field.reportValidity();
        return;
      }
      var saved;
      if (modalState.mode === 'edit') {
        saved = Object.assign({}, modalState.item, {
          tag: modalState.tag, priority: modalState.priority, labels: labels,
          note: noteVal,
          updated_at: Date.now() / 1000
        });
      } else {
        saved = makePayload({
          kind: modalState.kind,
          heading: modalState.heading,
          quote: modalState.quote,
          prefix: modalState.prefix,
          suffix: modalState.suffix,
          formula_tex: modalState.formula_tex,
          tag: modalState.tag, priority: modalState.priority, labels: labels,
          note: noteVal
        });
      }
      saved.links = modalState.selectedLinks.links();
      saved.passages = modalState.selectedLinks.passages();
      dom.dialog.close();
      upsertLocalAndPost(saved);
    });

    // Click handling in article (existing highlights, orphan rebind, summary cards)
    document.addEventListener('click', function (e) {
      if ((!currentNote && !summaryOpen) || currentOpts.print) return;

      // Summary view clicks
      if (summaryOpen && dom.summary.contains(e.target)) {
        var pill = e.target.closest('[data-sfilter]');
        if (pill) {
          summaryFilter.status = pill.dataset.sfilter;
          renderSummaryView(false);
          return;
        }
        var resBtn = e.target.closest('[data-sresolve]');
        if (resBtn) { e.stopPropagation(); quickUpdateTag(resBtn.dataset.sresolve, '已掌握'); return; }
        var edBtn = e.target.closest('[data-sedit]');
        if (edBtn) { e.stopPropagation(); openEditDialog(edBtn.dataset.sedit); return; }
        var dlBtn = e.target.closest('[data-sdel]');
        if (dlBtn) { e.stopPropagation(); deleteById(dlBtn.dataset.sdel); return; }
        var card = e.target.closest('.ics-sum-card');
        if (card) {
          var ann = allItems.find(function (x) { return x.id === card.dataset.sid; });
          if (!ann) return;
          navigateToMark(ann);
        }
        return;
      }

      // Orphan box actions
      var rebindBtn = e.target.closest('[data-rebind]');
      if (rebindBtn) { startRebind(rebindBtn.dataset.rebind); return; }
      var odelBtn = e.target.closest('[data-odel]');
      if (odelBtn) { deleteById(odelBtn.dataset.odel); return; }

      // Rebind target click
      if (rebindItem) {
        var disp = e.target.closest('#prose .katex-display');
        if (disp) {
          var tex = texOf(disp);
          var updatedF = Object.assign({}, rebindItem, {
            kind: 'formula',
            heading: enclosingHeading(disp),
            quote: tex,
            formula_tex: tex,
            prefix: '',
            suffix: '',
            updated_at: Date.now() / 1000
          });
          cancelRebind();
          upsertLocalAndPost(updatedF);
          showToast('已重新挂接到该公式');
          return;
        }
        var blk = e.target.closest('#prose p, #prose li');
        if (blk && isAnnotatableBlock(blk)) {
          var selAnchor = extractSelectionAnchor();
          var map = buildCanonicalMap(blk);
          var nextQuote = selAnchor ? selAnchor.quote : map.fullText.slice(0, Math.min(48, map.fullText.length));
          var updatedP = Object.assign({}, rebindItem, {
            kind: 'highlight',
            heading: enclosingHeading(blk),
            quote: nextQuote,
            prefix: selAnchor ? selAnchor.prefix : '',
            suffix: selAnchor ? selAnchor.suffix : '',
            updated_at: Date.now() / 1000
          });
          window.getSelection().removeAllRanges();
          cancelRebind();
          upsertLocalAndPost(updatedP);
          showToast('已重新挂接到该段落');
          return;
        }
      }

      // Existing highlight click -> open lightweight inline popover
      var hl = e.target.closest('.ics-user-hl, .ics-user-hl-math, .ics-inline-tag');
      if (hl && hl.dataset.annId && !hiddenMode) {
        var sel = window.getSelection();
        if (sel && !sel.isCollapsed) return;
        openPopover(hl.dataset.annId, hl);
      }
    });

    function selectionUI(target) {
      return [dom.selectionBar, dom.popover, dom.relatedPopover, dom.dialog].some(el => el?.contains(target));
    }
    function finishSelection(e) {
      if (selectionUI(e.target) || e.button > 0) return;
      clearTimeout(selectionTimer);
      selectionTimer = setTimeout(() => {
        if (!currentNote || (currentOpts.readOnly && !currentOpts.relatedLookup) || currentOpts.print ||
            summaryOpen || hiddenMode || rebindItem || dom.dialog.open) return;
        const anchor = extractSelectionAnchor();
        if (!anchor) return hideSelectionBar();
        hidePopover();
        pendingAnchor = anchor;
        configureSelectionBarForAnchor(anchor);
        positionFloating(dom.selectionBar, anchor.rect);
      }, 10);
    }
    document.addEventListener('selectionchange', () => {
      if (window.getSelection()?.isCollapsed) hideSelectionBar();
      else hideFormulaActions();
    });
    document.addEventListener('mouseup', finishSelection);
    document.addEventListener('keyup', e => {
      if (e.shiftKey && e.key.startsWith('Arrow')) finishSelection(e);
    });
    document.addEventListener('mousedown', function (e) {
      if (!(e.target instanceof Element)) return;
      if (!selectionUI(e.target)) {
        hideSelectionBar();
        // WebKit can keep the old selection when the next click hits a
        // non-selectable gutter. Let the browser start a fresh drag normally.
        if (e.button === 0 && !e.shiftKey && !e.ctrlKey && e.detail <= 1 &&
            !e.target.closest('input,textarea,select,[contenteditable],button,a')) clearReaderSelection();
      }
      if (dom.popover && !dom.popover.hidden && !dom.popover.contains(e.target) &&
          !e.target.closest('.ics-user-hl, .ics-user-hl-math, .ics-inline-tag')) {
        hidePopover();
      }
      if (dom.relatedPopover && !dom.relatedPopover.hidden && !dom.relatedPopover.contains(e.target) &&
          !(dom.selectionBar && dom.selectionBar.contains(e.target)) &&
          !(dom.formulaLookup && dom.formulaLookup.contains(e.target))) {
        hideRelatedPopover();
      }
    });

    // Display formula subtle hover ghost pill (zero permanent buttons!)
    document.addEventListener('mousemove', function (e) {
      if (!currentNote || (currentOpts.readOnly && !currentOpts.relatedLookup) || !dom.formulaGhost || currentOpts.print || summaryOpen || hiddenMode || (dom.dialog && dom.dialog.open)) return;
      if (e.buttons || !window.getSelection()?.isCollapsed) return hideFormulaActions();
      if (e.target === dom.formulaGhost || dom.formulaGhost.contains(e.target) ||
          (dom.formulaLookup && (e.target === dom.formulaLookup || dom.formulaLookup.contains(e.target)))) return;
      var disp = e.target.closest && e.target.closest('#prose .katex-display');
      if (!disp) {
        hoveredFormula = null;
        hideFormulaActions();
        return;
      }
      hoveredFormula = disp;
      var prose = document.getElementById('prose');
      var pr = prose.getBoundingClientRect();
      var dr = disp.getBoundingClientRect();
      var existingId = disp.dataset.annId;
      dom.formulaGhost.textContent = existingId ? '✎ 编辑理解' : '✎ 批注';
      dom.formulaGhost.hidden = !!currentOpts.readOnly;
      var gw = currentOpts.readOnly ? 0 : dom.formulaGhost.offsetWidth || 64;
      var ghostLeft = Math.min(window.innerWidth - gw - 10, Math.round(pr.right - gw));
      var ghostTop = Math.max(readerTopOffset() + 8, Math.round(dr.top + dr.height / 2 - 13));
      dom.formulaGhost.style.left = ghostLeft + 'px';
      dom.formulaGhost.style.top = ghostTop + 'px';
      if (dom.formulaLookup) {
        if (currentOpts.relatedLookup === true) {
          dom.formulaLookup.hidden = false;
          var lw = dom.formulaLookup.offsetWidth || 88;
          dom.formulaLookup.style.left = Math.max(10, ghostLeft - lw - 6) + 'px';
          dom.formulaLookup.style.top = ghostTop + 'px';
        } else {
          dom.formulaLookup.hidden = true;
        }
      }
    }, { passive: true });

    if (dom.formulaLookup) {
      dom.formulaLookup.addEventListener('click', function (e) {
        e.stopPropagation();
        if (!hoveredFormula) return;
        var tex = texOf(hoveredFormula);
        if (!tex) return;
        var rect = hoveredFormula.getBoundingClientRect();
        openRelatedLookup({
          kind: 'formula',
          formulaOnly: true,
          heading: enclosingHeading(hoveredFormula),
          quote: tex,
          formula_tex: tex
        }, rect);
      });
    }

    dom.formulaGhost.addEventListener('click', function (e) {
      e.stopPropagation();
      if (!hoveredFormula) return;
      var existingId = hoveredFormula.dataset.annId;
      if (existingId && lectureItems.some(function (x) { return x.id === existingId; })) {
        openEditDialog(existingId);
      } else {
        var tex = texOf(hoveredFormula);
        openCreateDialog({
          kind: 'formula',
          heading: enclosingHeading(hoveredFormula),
          quote: tex,
          formula_tex: tex
        }, '');
      }
    });

    // Double-click display formula also opens formula understanding
    document.addEventListener('dblclick', function (e) {
      if (!currentNote || currentOpts.readOnly || currentOpts.print || summaryOpen || hiddenMode) return;
      var disp = e.target.closest && e.target.closest('#prose .katex-display');
      if (!disp) return;
      window.getSelection().removeAllRanges();
      var existingId = disp.dataset.annId;
      if (existingId && lectureItems.some(function (x) { return x.id === existingId; })) {
        openEditDialog(existingId);
      } else {
        var tex = texOf(disp);
        openCreateDialog({
          kind: 'formula',
          heading: enclosingHeading(disp),
          quote: tex,
          formula_tex: tex
        }, '');
      }
    });

    window.addEventListener('scroll', function () {
      hideFormulaActions();
      hideSelectionBar();
      if (dom.popover && !dom.popover.hidden && activePopoverId) {
        var live = document.querySelector('[data-ann-id="' + CSS.escape(activePopoverId) + '"]');
        if (live) positionFloating(dom.popover, live.getBoundingClientRect());
        else hidePopover();
      }
    }, { passive: true });

    // Keyboard shortcuts: Backspace/Delete deletes active mark; M toggles immersive mode; Esc closes overlays
    window.addEventListener('keydown', function (e) {
      if (e.isComposing || (dom.dialog && dom.dialog.open)) return;
      var inField = e.target instanceof Element && e.target.closest('input, textarea, select, [contenteditable]');
      if (e.key === 'Escape') {
        if (!inField && clearReaderSelection()) { e.preventDefault(); return; }
        if (dom.relatedPopover && !dom.relatedPopover.hidden) { hideRelatedPopover(); e.preventDefault(); return; }
        if (rebindItem) { cancelRebind(); e.preventDefault(); return; }
        if (activePopoverId) { hidePopover(); e.preventDefault(); return; }
        if (summaryOpen && currentNote) { closeSummary(); e.preventDefault(); return; }
      }
      if (inField) return;
      if (activePopoverId && (e.key === 'Backspace' || e.key === 'Delete')) {
        e.preventDefault();
        deleteById(activePopoverId);
        return;
      }
      if (!e.metaKey && !e.ctrlKey && !e.altKey && !e.shiftKey && (e.key === 'm' || e.key === 'M')) {
        if (!currentNote || summaryOpen || currentOpts.print) return;
        var sel = window.getSelection();
        if (sel && !sel.isCollapsed) return;
        e.preventDefault();
        toggleVisibility();
      }
    });
  }

  function toggleVisibility(force) {
    hiddenMode = typeof force === 'boolean' ? force : !hiddenMode;
    document.documentElement.classList.toggle('hide-annotations', hiddenMode);
    hideSelectionBar();
    hidePopover();
    hideRelatedPopover();
    hideFormulaActions();
    post({ type: 'annotationsVisibility', hidden: hiddenMode });
    showToast(hiddenMode ? '已暂时隐藏个人批注（按 M 恢复）' : '已显示个人批注');
    return hiddenMode;
  }

  /* ---- Public API hooked by note.js and native bridges ---- */

  window.ICSAnnotations = {
    describe: describe,
    showToast: showToast,
    receiveRelatedResults: receiveRelatedResults,
    onNoteRendered: function (noteObj, opts) {
      ensureChrome();
      if (dom.dialog && dom.dialog.open) dom.dialog.close();
      cancelRebind();
      hideSelectionBar();
      hidePopover();
      hideRelatedPopover();
      hideFormulaActions();
      if (summaryOpen) {
        summaryOpen = false;
        dom.summary.hidden = true;
        post({ type: 'summaryViewChanged', open: false });
      }
      currentNote = noteObj;
      currentOpts = opts || {};
      var lkey = lectureKeyOf(noteObj, currentOpts.readerID);
      if (Array.isArray(currentOpts.allAnnotations)) {
        allItems = currentOpts.allAnnotations.filter(function (x) { return x && !x.deleted_at; });
      }
      if (Array.isArray(currentOpts.annotations)) {
        lectureItems = currentOpts.annotations.filter(function (x) { return x && !x.deleted_at; });
      } else {
        lectureItems = allItems.filter(function (x) { return x.lecture_key === lkey; });
      }
      paintLectureAnnotations();
      if (currentOpts.request && currentOpts.request.annotationId) {
        setTimeout(function () { focusAnnotationInCurrentNote(currentOpts.request); }, 60);
      }
    },

    setAnnotations: function (items) {
      ensureChrome();
      allItems = Array.isArray(items) ? items.filter(function (x) { return x && !x.deleted_at; }) : [];
      if (currentNote) {
        var lkey = lectureKeyOf(currentNote, currentOpts.readerID);
        lectureItems = allItems.filter(function (x) { return x.lecture_key === lkey; });
        if (!summaryOpen) paintLectureAnnotations();
      }
      if (summaryOpen) renderSummaryView(false);
    },

    openSummary: function (items, options) {
      openSummary(items, options || {});
    },

    closeSummary: closeSummary,

    toggleSummary: function (items, options) {
      if (summaryOpen) closeSummary();
      else openSummary(items, options || {});
    },

    loadSummaryForPrint: function (items, title) {
      ensureChrome();
      currentNote = null;
      currentOpts = { print: true };
      document.documentElement.classList.add('print');
      allItems = Array.isArray(items) ? items : [];
      summaryFilter = { course: title || 'ALL', status: 'ALL', query: '', label: '', rank: 0 };
      if (title && !allItems.some(function (a) { return (a.course_title || a.course_id) === title; })) {
        summaryFilter.course = 'ALL';
      }
      openSummary(allItems, { print: true, course: summaryFilter.course, status: 'ALL' });
      var h1 = dom.summary.querySelector('.note-title');
      if (h1 && title) h1.textContent = title;
    },

    focusAnnotation: focusAnnotationInCurrentNote,

    toggleVisibility: toggleVisibility,

    clear: function () {
      if (dom.dialog && dom.dialog.open) dom.dialog.close();
      cancelRebind();
      hideSelectionBar();
      hidePopover();
      hideRelatedPopover();
      hideFormulaActions();
      if (summaryOpen) closeSummary();
      currentNote = null;
      lectureItems = [];
      allItems = [];
      graph = links.graph([]);
      if (dom.summary) dom.summary.replaceChildren();
      currentOpts = {};
      hoveredFormula = null;
      summaryFilter = { course: 'ALL', status: 'ALL', query: '', label: '', rank: 0 };
      dom.relatedPopover?.replaceChildren();
      clearTimeout(toastTimer);
      if (dom.toast) { dom.toast.hidden = true; dom.toast.replaceChildren(); }
      resetEditor();
    }
  };
})();
