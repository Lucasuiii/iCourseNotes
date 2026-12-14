/* Single-page reader. Swift calls ICSApp.load(note) per lecture and
 * ICSApp.setScale(x) for the font size. Homework stays inside the article as a
 * callout; transcripts are folded at the end. */
(function () {
  var note = null, opts = {};
  var content = document.getElementById('content');
  var empty = document.getElementById('empty');
  var toc = document.getElementById('toc');
  var bar = document.getElementById('progress');
  var tocToggle = document.getElementById('toc-toggle');
  var page = document.getElementById('page');
  var neighbors = {};
  var pageScrollFrame = 0;
  var scrollFrame = 0;
  var scrollPendingFromUser = false;
  var resizeFrame = 0;
  var readerHeads = [];
  var tocItems = [];
  var lastActiveTocId = null;
  var tocCurrentLabel = tocToggle ? tocToggle.querySelector('.toc-current') : null;
  var expandedOutline = false;
  var positionTimer = 0;
  var positionDirty = false;
  var progressFadeTimer = 0;
  var lastTocDrawerState = '';
  var esc = function (s) { return window.ICS.render.escapeHtmlText(s == null ? '' : s); };

  function post(message) {
    try { window.webkit.messageHandlers.ics.postMessage(message); } catch (e) {}
  }

  var WEEK = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'];
  function weekday(iso) { var d = new Date(iso + 'T12:00:00'); return isNaN(d) ? '' : WEEK[d.getDay()]; }
  function chineseDate(iso) { var p = String(iso || '').split('-'); return p.length === 3 ? Number(p[1]) + ' 月 ' + Number(p[2]) + ' 日' : iso; }

  function header() {
    var figs = (note.figures && note.figures.figures) || [];
    var session = (note.title || '').replace(note.date || '', '').trim();
    var imported = note.source === 'archive';
    var meta = imported ? [esc(note.term_label)] : [esc(note.date) + ' ' + weekday(note.date)];
    if (imported && note.date) meta.push(esc(note.date) + ' ' + weekday(note.date));
    if (figs.length) meta.push(figs.length + ' 张课堂配图');
    if (note.figures && note.figures.status && note.figures.status !== 'complete')
      meta.push('<span class="warn">配图' + (note.figures.status === 'failed' ? '未生成' : '状态 ' + esc(note.figures.status)) + '</span>');
    if (note.review && note.review.status === 'passed') meta.push('<span class="good">理论审核通过</span>');
    else if (note.review && note.review.status === 'revised') meta.push('<span class="quiet">按审核意见修订一次</span>');
    if (note.coverage && note.coverage.missing_seconds) meta.push('<span class="warn">识别缺口 ' + note.coverage.missing_seconds + ' 秒</span>');
    meta.push(note.source === 'external' ? '外部成稿' : imported ? '本地导入' : note.source === 'local' ? '本机结果' : '已发布');
    if (imported && note.order_inferred) meta.push('推定课序');
    return '<header class="note-head"><div class="note-kicker">' + esc(note.course_title) + '</div>' +
      '<h1 class="note-title">' + (note.date ? chineseDate(note.date) + (session ? '　' + esc(session) : '') : esc(session)) + '</h1>' +
      '<div class="note-meta">' + meta.map(function (m) { return '<span>' + m + '</span>'; }).join('') + '</div></header>';
  }

  /* A bold run that opens a block and ends with a colon is a lead-in label, not a key term. */
  function markLeadIns(root) {
    root.querySelectorAll('p > strong:first-child, li > strong:first-child').forEach(function (s) {
      var before = s.previousSibling;
      if (before && before.nodeType === 3 && before.textContent.trim()) return;
      var after = s.nextSibling, text = s.textContent.trim();
      var colon = /[：:]$/.test(text) || (after && after.nodeType === 3 && /^\s*[：:]/.test(after.textContent));
      if (colon && text.length <= 14) s.classList.add('lead');
    });
  }

  /* Wrap "课程事项提醒" and "尚需确认的内容" sections (h3 + following siblings) in callouts. */
  function callouts(root) {
    Array.from(root.querySelectorAll(':scope > h3')).forEach(function (h) {
      var kind = /课程事项提醒/.test(h.textContent) ? 'callout' : /尚需确认/.test(h.textContent) ? 'callout pending' : null;
      if (!kind) return;
      if (/课程事项提醒/.test(h.textContent)) h.textContent = '作业与课程事项';
      var box = document.createElement('section'); box.className = kind;
      h.parentNode.insertBefore(box, h);
      var node = h;
      while (node && !(node !== h && node.tagName === 'H3')) { var next = node.nextSibling; box.appendChild(node); node = next; }
    });
  }

  var TEX_SYMBOLS = {
    Rightarrow: '⇒', Leftarrow: '⇐', Leftrightarrow: '⇔', iff: '⇔', implies: '⇒',
    to: '→', rightarrow: '→', leftarrow: '←', leftrightarrow: '↔', mapsto: '↦',
    uparrow: '↑', downarrow: '↓', nearrow: '↗', searrow: '↘',
    le: '≤', leq: '≤', ge: '≥', geq: '≥', ne: '≠', neq: '≠',
    approx: '≈', equiv: '≡', sim: '∼', simeq: '≃', cong: '≅', propto: '∝',
    pm: '±', mp: '∓', times: '×', cdot: '·', div: '÷', circ: '∘',
    oplus: '⊕', otimes: '⊗', infty: '∞', partial: '∂', nabla: '∇',
    forall: '∀', exists: '∃', neg: '¬', lnot: '¬', land: '∧', wedge: '∧', lor: '∨', vee: '∨',
    cup: '∪', cap: '∩', setminus: '∖', subset: '⊂', subseteq: '⊆', supset: '⊃', supseteq: '⊇',
    'in': '∈', notin: '∉', emptyset: '∅', varnothing: '∅',
    sum: '∑', prod: '∏', 'int': '∫', bigcup: '⋃', bigcap: '⋂', sqcup: '⊔', bigsqcup: '⨆',
    perp: '⊥', parallel: '∥', angle: '∠', triangle: '△', ldots: '…', dots: '…', cdots: '…', mid: '|', ell: 'ℓ',
    alpha: 'α', beta: 'β', gamma: 'γ', delta: 'δ', epsilon: 'ε', varepsilon: 'ε',
    zeta: 'ζ', eta: 'η', theta: 'θ', vartheta: 'θ', iota: 'ι', kappa: 'κ',
    lambda: 'λ', mu: 'μ', nu: 'ν', xi: 'ξ', pi: 'π', varpi: 'ϖ',
    rho: 'ρ', varrho: 'ρ', sigma: 'σ', varsigma: 'ς', tau: 'τ', upsilon: 'υ',
    phi: 'φ', varphi: 'φ', chi: 'χ', psi: 'ψ', omega: 'ω',
    Gamma: 'Γ', Delta: 'Δ', Theta: 'Θ', Lambda: 'Λ', Xi: 'Ξ',
    Pi: 'Π', Sigma: 'Σ', Phi: 'Φ', Psi: 'Ψ', Omega: 'Ω'
  };
  var TEX_BB = { R: 'ℝ', N: 'ℕ', Z: 'ℤ', Q: 'ℚ', C: 'ℂ', E: '𝔼', P: 'ℙ', '1': '1' };
  var TEX_CAL = { A: '𝒜', B: 'ℬ', C: '𝒞', F: 'ℱ', G: '𝒢', H: 'ℋ', L: 'ℒ', N: '𝒩', O: '𝒪', P: '𝒫', S: '𝒮' };
  var TEX_SUP = { '0': '⁰', '1': '¹', '2': '²', '3': '³', '4': '⁴', '5': '⁵', '6': '⁶', '7': '⁷', '8': '⁸', '9': '⁹', '+': '⁺', '-': '⁻', '(': '⁽', ')': '⁾', n: 'ⁿ', i: 'ⁱ', p: 'ᵖ', k: 'ᵏ', T: 'ᵀ', '*': '∗' };
  var TEX_SUB = { '0': '₀', '1': '₁', '2': '₂', '3': '₃', '4': '₄', '5': '₅', '6': '₆', '7': '₇', '8': '₈', '9': '₉', '+': '₊', '-': '₋', '(': '₍', ')': '₎', a: 'ₐ', e: 'ₑ', i: 'ᵢ', j: 'ⱼ', k: 'ₖ', m: 'ₘ', n: 'ₙ', p: 'ₚ', r: 'ᵣ', s: 'ₛ', t: 'ₜ', x: 'ₓ' };

  function mapScript(str, table) {
    var out = '';
    for (var i = 0; i < str.length; i++) {
      if (!table[str[i]]) return null;
      out += table[str[i]];
    }
    return out;
  }

  function prettyTex(tex) {
    var s = String(tex || '').trim();
    if (!s) return '';
    s = s.replace(/\\\{/g, '\uE000').replace(/\\\}/g, '\uE001');
    s = s.replace(/\\(?:left|right|bigl?|bigr?|Bigl?|Bigr?|biggl?|biggr?)(?![A-Za-z])/g, '');
    s = s.replace(/\\(?:quad|qquad|,|;|:|!| )/g, ' ');
    s = s.replace(/\\frac\s*\{([^{}]+)\}\s*\{([^{}]+)\}/g, '$1/$2');
    s = s.replace(/\\sqrt\s*\{([^{}]+)\}/g, '√($1)');
    s = s.replace(/\\mathbb\s*\{([A-Za-z0-9])\}/g, function (_, c) { return TEX_BB[c] || c; });
    s = s.replace(/\\mathcal\s*\{([A-Za-z])\}/g, function (_, c) { return TEX_CAL[c] || c; });
    s = s.replace(/\\(?:text|mathrm|mathbf|boldsymbol|mathit|mathsf|operatorname|bar|overline|hat|tilde|vec|underline)\s*\{([^{}]*)\}/g, '$1');
    s = s.replace(/\\([A-Za-z]+)/g, function (full, name) { return TEX_SYMBOLS[name] != null ? TEX_SYMBOLS[name] : full; });
    s = s.replace(/\^\{([^{}]+)\}|\^([A-Za-z0-9*])/g, function (_, grp, ch) {
      var raw = grp != null ? grp : ch;
      var mapped = mapScript(raw, TEX_SUP);
      return mapped != null ? mapped : '^' + raw;
    });
    s = s.replace(/_\{([^{}]+)\}|_([A-Za-z0-9])/g, function (_, grp, ch) {
      var raw = grp != null ? grp : ch;
      var mapped = mapScript(raw, TEX_SUB);
      return mapped != null ? mapped : '_' + raw;
    });
    s = s.replace(/[{}]/g, '').replace(/\uE000/g, '{').replace(/\uE001/g, '}').replace(/\s+/g, ' ').trim();
    return s;
  }

  function tocHeadingText(node) {
    var copy = node.cloneNode(true);
    copy.querySelectorAll('.ics-inline-tag,.ics-margin-note').forEach(el => el.remove());
    copy.querySelectorAll('.katex').forEach(function (formula) {
      formula.replaceWith(document.createTextNode(prettyTex(texOf(formula))));
    });
    return (copy.textContent || '').replace(/\*\*/g, '').replace(/\s+/g, ' ').trim();
  }

  function blockText(node) {
    var copy = node.cloneNode(true);
    copy.querySelectorAll('.ics-inline-tag,.ics-margin-note').forEach(el => el.remove());
    copy.querySelectorAll('.katex').forEach(function (formula) {
      formula.replaceWith(document.createTextNode(texOf(formula)));
    });
    return (copy.textContent || '').replace(/\*\*/g, '').replace(/\s+/g, ' ').trim();
  }

  function buildToc(root) {
    readerHeads = Array.from(root.querySelectorAll('h1, h2, h3, h4, h5, h6')).map(function (node, index) {
      node.id = 'sec-' + index;
      return {node: node, heading: blockText(node), label: tocHeadingText(node), level: Number(node.tagName[1])};
    });
    if (opts.print || !readerHeads.length) { toc.hidden = true; layout(); return; }
    drawOutline();
  }

  function drawOutline() {
    var shallow = readerHeads.filter(function (item) { return item.level <= 3; });
    if (!shallow.length) shallow = readerHeads;
    var toggle = shallow.length < readerHeads.length ?
      '<span class="toc-depth-group" role="group" aria-label="目录层级">' +
        '<button type="button" class="toc-depth" data-depth="shallow" aria-pressed="' + (!expandedOutline) + '">章节</button>' +
        '<button type="button" class="toc-depth" data-depth="all" aria-pressed="' + expandedOutline + '">全部</button>' +
      '</span>' : '';
    var visibleHeads = expandedOutline ? readerHeads : shallow;
    toc.innerHTML = '<div class="toc-title"><span>目录</span>' + toggle + '</div>' +
      visibleHeads.map(function (item) {
        var label = esc(item.label || item.heading);
        return '<a href="#' + item.node.id + '" class="toc-level-' + item.level + '" title="' + label + '">' + label + '</a>';
      }).join('');
    var links = toc.querySelectorAll('a');
    tocItems = [];
    for (var i = 0; i < visibleHeads.length && i < links.length; i++) {
      tocItems.push({ a: links[i], heading: visibleHeads[i].node, id: visibleHeads[i].node.id, label: visibleHeads[i].label || visibleHeads[i].heading });
    }
    lastActiveTocId = null;
    toc.hidden = false;
    layout();
    onScroll();
  }

  function notifyTocDrawer() {
    var root = document.documentElement;
    var active = root.classList.contains('toc-drawer') && !toc.hidden && !opts.print;
    var open = active && root.classList.contains('toc-open');
    var key = (active ? '1' : '0') + ':' + (open ? '1' : '0');
    if (key === lastTocDrawerState) return;
    lastTocDrawerState = key;
    post({ type: 'tocDrawer', active: active, open: open });
  }

  /* Anchor the outline closer to the right edge and give the article wider reading room.
     Keep side-by-side layout down to compact desktop panes (~850px); when narrower,
     hand off the outline toggle to the native macOS toolbar so nothing overlaps text. */
  function layout() {
    var root = document.documentElement;
    var scale = parseFloat(getComputedStyle(root).getPropertyValue('--scale')) || 1;
    var width = document.documentElement.clientWidth;
    var minReading = 620 * scale;
    var maxPageWidth = Math.round(1000 * scale);
    var outlineWidth = Math.min(252, Math.max(176, Math.round(width * .175)));
    var minGap = 16, minLeft = 20, minRight = 18;
    var available = width - outlineWidth - minGap - minLeft - minRight;
    var hasOutline = !toc.hidden && !opts.print;
    var alongside = hasOutline && available >= minReading;
    var drawer = hasOutline && !alongside;
    var pageWidth = Math.min(maxPageWidth, available);
    var free = width - pageWidth - outlineWidth;
    var right = Math.min(56, Math.max(minRight, Math.round((free - minGap) * .24)));
    var tocLeft = width - right - outlineWidth;
    var mainFree = tocLeft - pageWidth;
    var gap = Math.min(56, Math.max(minGap, Math.round(mainFree * .28)));
    var left = Math.max(minLeft, mainFree - gap);

    root.classList.toggle('toc-drawer', drawer);
    if (!drawer) root.classList.remove('toc-open');
    // Native macOS toolbar hosts the narrow-window TOC toggle (Scheme 3A); keep in-page pill hidden.
    tocToggle.hidden = true;
    page.style.maxWidth = alongside ? pageWidth + 'px' : '';
    page.style.marginLeft = alongside ? left + 'px' : '';
    toc.style.left = alongside ? tocLeft + 'px' : '';
    toc.style.width = alongside ? outlineWidth + 'px' : '';
    notifyTocDrawer();
  }
  function closeToc() {
    if (!document.documentElement.classList.contains('toc-open')) return;
    document.documentElement.classList.remove('toc-open');
    notifyTocDrawer();
  }
  function toggleToc() {
    if (!document.documentElement.classList.contains('toc-drawer')) return;
    document.documentElement.classList.toggle('toc-open');
    notifyTocDrawer();
  }
  tocToggle.addEventListener('click', function (e) { e.stopPropagation(); toggleToc(); });
  toc.addEventListener('click', function (e) {
    if (e.target.closest('a')) { interruptRestoration(); closeToc(); }
    var depthBtn = e.target.closest('.toc-depth');
    if (depthBtn) {
      var wantExpanded = depthBtn.dataset.depth === 'all';
      if (wantExpanded !== expandedOutline) {
        expandedOutline = wantExpanded;
        drawOutline();
      }
      var nextBtn = toc.querySelector('.toc-depth[data-depth="' + depthBtn.dataset.depth + '"]');
      if (nextBtn) nextBtn.focus({preventScroll: true});
    }
  });
  document.addEventListener('click', function (e) { if (!e.target.closest('#toc')) closeToc(); });
  addEventListener('keydown', function (e) { if (e.key === 'Escape') closeToc(); });
  function scheduleLayout() {
    if (resizeFrame) return;
    resizeFrame = requestAnimationFrame(function () {
      resizeFrame = 0;
      layout();
    });
  }
  addEventListener('resize', scheduleLayout);

  function transcriptFold(text) {
    var paras = String(text || '').replace(/^# 课堂整理转录\s*/, '').split(/\n+/).filter(function (x) { return x.trim(); });
    if (!paras.length) return '';
    var chars = paras.join('').length;
    return '<details class="fold"><summary>课堂整理转录<span class="count">' + chars.toLocaleString() + ' 字</span></summary>' +
      '<div class="fold-body">' + paras.map(function (p) { return '<p>' + esc(p) + '</p>'; }).join('') + '</div></details>';
  }

  function clock(sec) {
    sec = Math.max(0, Math.floor(Number(sec) || 0));
    var h = Math.floor(sec / 3600), m = Math.floor(sec % 3600 / 60), s = sec % 60;
    return (h ? h + ':' + String(m).padStart(2, '0') : m) + ':' + String(s).padStart(2, '0');
  }

  function asrFold(text) {
    if (!text) return '';
    var re = /^## (?:块 (\d+) · ([\d.]+)–([\d.]+) 秒|(\d{2}:\d{2}:\d{2})–(\d{2}:\d{2}:\d{2}))\s*$/gm, blocks = [], m, last = null;
    while ((m = re.exec(text))) {
      if (last) last.text = text.slice(last.end, m.index).trim();
      var start = m[2] || m[4].split(':').reduce(function (seconds, part) { return seconds * 60 + Number(part); }, 0);
      last = { a: start, end: re.lastIndex }; blocks.push(last);
    }
    if (last) last.text = text.slice(last.end).trim();
    if (!blocks.length) return '';
    return '<details class="fold"><summary>本机识别原文（按时间分块）<span class="count">' + blocks.length + ' 块</span></summary><div class="fold-body">' +
      blocks.map(function (b) {
        return '<div class="asr-block"><div class="asr-time">' + clock(b.a) + '</div>' +
          (b.text ? '<p class="asr-text">' + esc(b.text) + '</p>' : '<p class="asr-text asr-empty">无语音</p>') + '</div>';
      }).join('') + '</div></details>';
  }

  function printTranscript(text) {
    var paras = String(text || '').replace(/^# 课堂整理转录\s*/, '').split(/\n+/).filter(function (x) { return x.trim(); });
    if (!paras.length) return '';
    return '<section class="print-transcript"><h2>课堂整理转录</h2>' + paras.map(function (p) { return '<p>' + esc(p) + '</p>'; }).join('') + '</section>';
  }

  function updateNeighbors() {
    var footer = content.querySelector('.note-neighbors');
    if (!footer) return;
    footer.hidden = !neighbors.previous && !neighbors.next;
    footer.querySelectorAll('button').forEach(function (button) {
      var label = neighbors[button.dataset.direction];
      button.disabled = !label;
      button.querySelector('.neighbor-lecture').textContent = label || '';
    });
  }

  function navigate(direction) {
    if (note && !opts.print && neighbors[direction]) post({ type: 'navigate', direction: direction });
  }

  function cancelPageScroll() {
    if (pageScrollFrame) cancelAnimationFrame(pageScrollFrame);
    pageScrollFrame = 0;
  }

  function scrollPage(direction, repeated) {
    if (repeated && pageScrollFrame) return;
    cancelPageScroll();
    pinTop = false;
    var start = scrollY;
    var limit = Math.max(0, document.documentElement.scrollHeight - innerHeight);
    var target = Math.min(limit, Math.max(0, start + direction * innerHeight * 0.5));
    if (target === start) return;
    if (matchMedia('(prefers-reduced-motion: reduce)').matches) {
      scrollTo(0, target);
      return;
    }
    var startedAt = performance.now();
    function step(now) {
      var progress = Math.min(1, (now - startedAt) / 260);
      var eased = progress * progress * (3 - 2 * progress);
      scrollTo(0, start + (target - start) * eased);
      pageScrollFrame = progress < 1 ? requestAnimationFrame(step) : 0;
    }
    pageScrollFrame = requestAnimationFrame(step);
  }

  function handleArrow(key, repeated) {
    if (!note || opts.print || document.querySelector('dialog[open]') || readerSelection()) return false;
    if (key === 'ArrowUp' || key === 'ArrowDown') {
      interruptRestoration();
      scrollPage(key === 'ArrowUp' ? -1 : 1, repeated);
    } else if (key === 'ArrowLeft' || key === 'ArrowRight') {
      if (!repeated) navigate(key === 'ArrowLeft' ? 'previous' : 'next');
    } else return false;
    return true;
  }

  addEventListener('keydown', function (event) {
    if (event.defaultPrevented || event.isComposing || event.shiftKey || event.metaKey || event.ctrlKey || event.altKey) return;
    if (event.target instanceof Element && event.target.closest('input, textarea, select, [contenteditable]')) return;
    if (handleArrow(event.key, event.repeat)) event.preventDefault();
  });
  content.addEventListener('click', function (event) {
    var button = event.target.closest('.note-neighbors button');
    if (button && !button.disabled) navigate(button.dataset.direction);
  });

  function draw() {
    cancelPageScroll();
    if (readerSelection()) getSelection().removeAllRanges();
    markSelectedMath();
    var figs = (note.figures && note.figures.figures) || [];
    var printing = !!opts.print;
    document.documentElement.classList.toggle('print', printing);
    var body = window.ICS.render.renderMarkdown(note.summary || '', figs, printing ? { exportImages: true } : undefined);
    var appendix = printing ? (opts.transcript ? printTranscript(note.transcript) : '')
                            : '<div class="appendix">' + transcriptFold(note.transcript) + asrFold(note.asr_transcript) + '</div>';
    var footer = printing ? '' : '<nav class="note-neighbors" aria-label="切换同课程摘要" hidden>' +
      '<button type="button" data-direction="previous" aria-keyshortcuts="ArrowLeft"><span class="neighbor-direction">← 上一讲摘要</span><span class="neighbor-lecture"></span></button>' +
      '<button type="button" data-direction="next" aria-keyshortcuts="ArrowRight"><span class="neighbor-direction">下一讲摘要 →</span><span class="neighbor-lecture"></span></button></nav>';
    content.innerHTML = header() + '<div class="prose" id="prose">' + body + '</div>' + footer + appendix;
    updateNeighbors();
    var prose = document.getElementById('prose');
    callouts(prose);
    markLeadIns(prose);
    content.hidden = false; empty.hidden = true;
    window.ICS.render.activateKaTeX(prose);
    buildToc(prose);
    if (window.ICSAnnotations) window.ICSAnnotations.onNoteRendered(note, opts);
    var images = Array.from(content.querySelectorAll('img'));
    if (printing) {
      // Print only after every embedded figure has decoded.
      Promise.all(images.map(function (i) { return i.decode().catch(function () {}); })).then(function () {
        post({ type: 'printReady', katexErrors: content.querySelectorAll('.katex-error').length, figures: images.length });
      });
      return;
    }
    openLocation(opts.request || {position: opts.position});
    var mathCount = content.querySelectorAll('.katex').length;
    // Zero parser errors is not proof of success when the model omitted every math delimiter.
    var unformattedMath = mathCount === 0 && /(?:\bO\((?:n|log|lg|h|1)|\bT\([nk]\)\s*[=≤>=]|2\^\{|Σ_)/.test(note.summary || '');
    post({ type: 'rendered', katexErrors: content.querySelectorAll('.katex-error').length,
           unformattedMath: unformattedMath,
           katex: content.querySelectorAll('.katex').length, figures: content.querySelectorAll('.summary-classroom-figure').length,
           homework: !!content.querySelector('.callout:not(.pending)') });
  }

  function onScroll(fromUserScroll) {
    // Phase 1: batch all layout reads before any style/class mutations to avoid layout thrashing.
    var max = document.documentElement.scrollHeight - innerHeight;
    var y = scrollY;
    var pct = max > 0 ? Math.min(100, y / max * 100) : 0;
    var current = null;
    for (var i = 0; i < tocItems.length; i++) {
      if (tocItems[i].heading.getBoundingClientRect().top < 120) current = tocItems[i].id;
    }

    // Phase 2: apply DOM writes.
    bar.style.width = pct.toFixed(2) + '%';
    var showProgress = y > 12 && pct > 0;
    bar.classList.toggle('visible', showProgress);
    if (showProgress && fromUserScroll) {
      bar.classList.add('active');
      clearTimeout(progressFadeTimer);
      progressFadeTimer = setTimeout(function () { bar.classList.remove('active'); }, 1200);
    } else if (!showProgress) {
      clearTimeout(progressFadeTimer);
      bar.classList.remove('active');
    }
    if (current !== lastActiveTocId) {
      lastActiveTocId = current;
      var label = '';
      for (var j = 0; j < tocItems.length; j++) {
        var on = tocItems[j].id === current;
        tocItems[j].a.classList.toggle('active', on);
        if (on) label = tocItems[j].label;
      }
      if (tocCurrentLabel) tocCurrentLabel.textContent = label;
    }
  }
  var restoration = null;
  var searchVisit = false;

  function currentPosition() {
    var index = -1, line = 62;
    readerHeads.forEach(function (item, i) { if (item.node.getBoundingClientRect().top <= line) index = i; });
    var item = readerHeads[index];
    return {
      heading: item ? item.heading.slice(0, 500) : '',
      index: index,
      offset: item ? line - item.node.getBoundingClientRect().top : scrollY,
      fraction: Math.max(0, Math.min(1, scrollY / Math.max(1, document.documentElement.scrollHeight - innerHeight)))
    };
  }

  function savePosition() {
    clearTimeout(positionTimer); positionTimer = 0;
    if (!positionDirty || !opts.readerID || !note) return;
    positionDirty = false;
    post({type: 'position', readerID: opts.readerID, position: currentPosition()});
  }

  function normalized(s) { return String(s || '').normalize('NFKC').toLowerCase().replace(/\s+/g, ' ').trim(); }

  function findBlock(request) {
    var needle = normalized(request.query);
    if (!needle) return null;
    var prose = document.getElementById('prose');
    if (!prose) return null;
    var section = null, matches = [], headings = [];
    var expected = normalized(request.heading);
    var blocks = prose.querySelectorAll('h1, h2, h3, h4, h5, h6, p, li, blockquote, pre, td, th');
    for (var block of blocks) {
      if (block.matches('li, blockquote') && block.querySelector('p')) continue;
      var value = normalized(blockText(block));
      if (/^H[1-6]$/.test(block.tagName)) {
        section = value;
        if (expected && section === expected) headings.push(block);
      }
      if (!value.includes(needle)) continue;
      if (section === expected || !expected) matches.push(block);
    }
    if (matches.length === 1) return { node: matches[0], exact: true };
    if (headings.length === 1) return { node: headings[0], exact: false };
    return null;
  }

  function flashElement(el) {
    if (!el) return;
    el.classList.remove('ics-flash-hit');
    void el.offsetWidth;
    el.classList.add('ics-flash-hit');
  }

  function openLocation(request) {
    if (!note || opts.print) return;
    savePosition();
    cancelPageScroll();
    if (request && request.annotationId && window.ICSAnnotations && window.ICSAnnotations.focusAnnotation(request)) {
      return;
    }
    searchVisit = !!(request && request.query);
    var match = searchVisit ? findBlock(request) : null;
    var hit = match ? match.node : null;
    var position = request && request.position;
    content.querySelector('.search-hit')?.classList.remove('search-hit');
    if (hit) {
      hit.classList.add('search-hit');
      flashElement(hit);
      if (!match.exact && window.ICSAnnotations && window.ICSAnnotations.showToast) {
        window.ICSAnnotations.showToast('未找到精确段落，已定位到对应章节');
      }
    } else if (searchVisit && window.ICSAnnotations && window.ICSAnnotations.showToast) {
      window.ICSAnnotations.showToast('未能在当前正文中定位该段落');
      searchVisit = false;
      if (!position) { restoration = null; return; }
    }
    var apply = function () {
      if (restoration !== apply) return;
      var target = 0;
      if (hit) {
        target = scrollY + hit.getBoundingClientRect().top - 62;
      } else if (position) {
        var item = readerHeads[position.index];
        if (position.heading && (!item || item.heading.slice(0, 500) !== position.heading)) {
          item = readerHeads.find(function (heading) { return heading.heading.slice(0, 500) === position.heading; });
        }
        target = item ? scrollY + item.node.getBoundingClientRect().top + position.offset - 62 :
          !position.heading ? position.offset : (document.documentElement.scrollHeight - innerHeight) * position.fraction;
      }
      scrollTo(0, Math.max(0, target));
      onScroll();
    };
    restoration = apply;
    apply(); requestAnimationFrame(apply); setTimeout(apply, 120); setTimeout(apply, 600);
    if (document.fonts) document.fonts.ready.then(apply);
    content.querySelectorAll('img').forEach(function (img) {
      if (!img.complete) img.addEventListener('load', apply, {once: true});
    });
  }

  function interruptRestoration() { restoration = null; searchVisit = false; }
  addEventListener('scroll', function () {
    scrollPendingFromUser = true;
    if (!scrollFrame) {
      scrollFrame = requestAnimationFrame(function () {
        var fromUser = scrollPendingFromUser;
        scrollPendingFromUser = false;
        scrollFrame = 0;
        onScroll(fromUser);
      });
    }
    if (!opts.readerID || !note || restoration || searchVisit) return;
    positionDirty = true;
    if (!positionTimer) positionTimer = setTimeout(savePosition, 180);
  }, { passive: true });
  addEventListener('keydown', function (event) {
    if (['ArrowUp', 'ArrowDown', 'PageUp', 'PageDown', 'Home', 'End', ' '].includes(event.key)) interruptRestoration();
  }, { passive: true });
  ['wheel', 'mousedown', 'touchstart'].forEach(function (type) {
    addEventListener(type, function () { interruptRestoration(); cancelPageScroll(); }, { passive: true });
  });
  history.scrollRestoration = 'manual';

  // Enhance the production renderer's preview dialog: caption, click-to-zoom.
  new MutationObserver(function (records) {
    records.forEach(function (r) {
      r.addedNodes.forEach(function (node) {
        if (!(node instanceof HTMLDialogElement) || !node.classList.contains('summary-figure-modal')) return;
        var img = node.querySelector('img');
        if (img.alt) { var cap = document.createElement('div'); cap.className = 'modal-caption'; cap.textContent = img.alt; node.appendChild(cap); }
        var hint = document.createElement('div'); hint.className = 'modal-hint'; hint.textContent = '点击图片查看原始尺寸 · Esc 关闭';
        node.appendChild(hint);
        img.addEventListener('click', function (e) { e.stopPropagation(); node.classList.toggle('zoomed'); });
      });
    });
  }).observe(document.body, { childList: true });

  /* Copy formulas as their LaTeX source instead of KaTeX's duplicated MathML/HTML glyphs. */
  function texOf(el) {
    var a = el.querySelector('annotation[encoding="application/x-tex"]');
    return a ? a.textContent.trim() : el.textContent;
  }
  var selectedMath = new Set();
  var hasTextHighlight = false;
  var customSelection = !!(window.CSS && CSS.highlights && window.Highlight);
  document.documentElement.classList.toggle('custom-selection', customSelection);

  function readerSelection() {
    var selection = getSelection();
    if (!selection || !selection.rangeCount || selection.isCollapsed) return null;
    var range = selection.getRangeAt(0).cloneRange();
    if (!range.intersectsNode(content)) return null;
    if (!content.contains(range.startContainer)) range.setStart(content, 0);
    if (!content.contains(range.endContainer)) range.setEnd(content, content.childNodes.length);
    return range.collapsed ? null : range;
  }

  function highlightText(range) {
    if (!customSelection) return;
    if (!range) {
      if (hasTextHighlight) {
        CSS.highlights.delete('reader-selection');
        hasTextHighlight = false;
      }
      return;
    }
    var highlight = new Highlight();
    var root = range.commonAncestorContainer;
    var walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    var text = root.nodeType === Node.TEXT_NODE ? root : walker.nextNode();
    var skipCache = new Map();
    for (; text; text = walker.nextNode()) {
      var parent = text.parentElement;
      if (!parent || !range.intersectsNode(text)) continue;
      var skip = skipCache.get(parent);
      if (skip === undefined) {
        skip = !!parent.closest('.katex, button, .note-neighbors') ||
               getComputedStyle(parent).webkitUserSelect === 'none';
        skipCache.set(parent, skip);
      }
      if (skip) continue;
      var start = text === range.startContainer ? range.startOffset : 0;
      var end = text === range.endContainer ? range.endOffset : text.length;
      if (start >= end) continue;
      var glyphs = document.createRange();
      glyphs.setStart(text, start);
      glyphs.setEnd(text, end);
      highlight.add(glyphs);
    }
    if (highlight.size) {
      CSS.highlights.set('reader-selection', highlight);
      hasTextHighlight = true;
    } else if (hasTextHighlight) {
      CSS.highlights.delete('reader-selection');
      hasTextHighlight = false;
    }
  }

  function markSelectedMath() {
    var range = readerSelection();
    if (!range) {
      if (selectedMath.size) {
        selectedMath.forEach(function (k) { k.classList.remove('selected'); });
        selectedMath = new Set();
      }
      highlightText(null);
      return;
    }
    var scope = range.commonAncestorContainer.nodeType === 1 ? range.commonAncestorContainer : range.commonAncestorContainer.parentElement;
    var katexNodes = scope && content.contains(scope) ? scope.querySelectorAll('.katex') : content.querySelectorAll('.katex');
    var next = new Set();
    if (scope && scope.closest && scope.closest('.katex')) next.add(scope.closest('.katex'));
    for (var i = 0; i < katexNodes.length; i++) {
      if (range.intersectsNode(katexNodes[i])) next.add(katexNodes[i]);
    }
    selectedMath.forEach(function (k) { if (!next.has(k)) k.classList.remove('selected'); });
    next.forEach(function (k) { if (!selectedMath.has(k)) k.classList.add('selected'); });
    selectedMath = next;
    highlightText(range);
  }
  // selectionchange is not always sent when a click collapses the selection; resync after input too.
  document.addEventListener('selectionchange', markSelectedMath);
  ['mouseup', 'keyup'].forEach(function (t) { addEventListener(t, function () { setTimeout(markSelectedMath, 0); }); });
  document.addEventListener('copy', function (e) {
    var original = readerSelection();
    if (!original || !e.clipboardData) return;
    var range = original;
    // A selection that starts or ends inside a formula takes the whole formula.
    var edge = function (node) { var el = node.nodeType === 1 ? node : node.parentElement; return el && (el.closest('.katex-display') || el.closest('.katex')); };
    var a = edge(range.startContainer), b = edge(range.endContainer);
    if (a) range.setStartBefore(a);
    if (b) range.setEndAfter(b);
    var box = document.createElement('div');
    box.style.cssText = 'position:fixed;left:-99999px;top:0;width:700px;white-space:normal';
    box.appendChild(range.cloneContents());
    box.querySelectorAll('.katex.selected').forEach(function (k) { k.classList.remove('selected'); });
    if (!box.querySelector('.katex')) return;  // plain text: let WebKit copy as usual
    box.querySelectorAll('.katex-display').forEach(function (d) {
      var p = document.createElement('p'); p.textContent = '$$' + texOf(d) + '$$'; d.replaceWith(p);
    });
    box.querySelectorAll('.katex').forEach(function (k) { k.replaceWith('$' + texOf(k) + '$'); });
    box.querySelectorAll('.note-neighbors, .summary-figure-button, button, .asr-time, .ics-inline-tag, .ics-margin-note, .ics-orphan-box').forEach(function (n) { n.remove(); });
    document.body.appendChild(box);
    var text = box.innerText.replace(/\n{3,}/g, '\n\n').trim();
    document.body.removeChild(box);
    e.clipboardData.setData('text/plain', text);
    e.preventDefault();
  });

  window.ICSApp = {
    load: function (payload, options) {
      savePosition();
      interruptRestoration();
      note = payload; opts = options || {}; draw();
    },
    openLocation: openLocation,
    currentPosition: currentPosition,
    receiveRelatedResults: function (payload) {
      if (window.ICSAnnotations && window.ICSAnnotations.receiveRelatedResults) {
        window.ICSAnnotations.receiveRelatedResults(payload);
      }
    },
    setNeighbors: function (value) { neighbors = value || {}; updateNeighbors(); },
    handleArrow: handleArrow,
    /* Page cut offsets (CSS px from the top of the document) for slices of at most `pageHeight`,
       placed at block boundaries so lines, formulas and figures are not split. */
    pageBreaks: function (pageHeight) {
      var total = Math.ceil(document.documentElement.scrollHeight);
      var sel = '.prose p, .prose li, .prose pre, .prose table, .prose .katex-display, .prose blockquote, ' +
                '.summary-figure-button, .callout, .note-head, .print-transcript p, .print-transcript h2, .prose hr, ' +
                '.ics-margin-note, .ics-sum-card';
      var cuts = [];
      document.querySelectorAll(sel).forEach(function (el) {
        var r = el.getBoundingClientRect();
        cuts.push(Math.ceil(r.bottom + scrollY) + 2);
      });
      // Headings stay with what follows: never cut directly below one.
      var heads = Array.from(document.querySelectorAll('.prose h2, .prose h3, .prose h4, .callout > h3')).map(function (h) {
        return Math.floor(h.getBoundingClientRect().top + scrollY) - 4;
      });
      cuts = cuts.concat(heads).filter(function (c) { return c > 0 && c < total; }).sort(function (a, b) { return a - b; });
      var out = [0], start = 0;
      while (total - start > pageHeight) {
        var limit = start + pageHeight, best = null;
        for (var i = 0; i < cuts.length; i++) {
          if (cuts[i] > start + pageHeight * 0.45 && cuts[i] <= limit) best = cuts[i];
        }
        start = best || limit;
        out.push(start);
      }
      out.push(total);
      return out;
    },
    clear: function () {
      savePosition();
      interruptRestoration();
      readerHeads = [];
      tocItems = [];
      lastActiveTocId = null;
      cancelPageScroll();
      if (readerSelection()) getSelection().removeAllRanges();
      markSelectedMath();
      if (window.ICSAnnotations) window.ICSAnnotations.clear();
      note = null; content.hidden = true; toc.hidden = true; empty.hidden = false; layout();
    },
    setScale: function (x) { document.documentElement.style.setProperty('--scale', x); layout(); onScroll(); },
    setAccent: function (name) {
      var valid = ['clay', 'things', 'linear', 'perplexity', 'bear', 'graphite'];
      var next = valid.indexOf(name) >= 0 ? name : 'clay';
      if (next === 'clay') delete document.documentElement.dataset.accent;
      else document.documentElement.dataset.accent = next;
    },
    toggleToc: toggleToc,
    setAnnotations: function (items) { if (window.ICSAnnotations) window.ICSAnnotations.setAnnotations(items); },
    openAnnotationsSummary: function (items, options) { if (window.ICSAnnotations) window.ICSAnnotations.openSummary(items, options); },
    toggleAnnotationsSummary: function (items, options) { if (window.ICSAnnotations) window.ICSAnnotations.toggleSummary(items, options); },
    closeAnnotationsSummary: function () { if (window.ICSAnnotations) window.ICSAnnotations.closeSummary(); },
    toggleAnnotationsVisible: function (force) { return window.ICSAnnotations ? window.ICSAnnotations.toggleVisibility(force) : false; },
    loadAnnotationsSummaryForPrint: function (items, title) { if (window.ICSAnnotations) window.ICSAnnotations.loadSummaryForPrint(items, title); },
  };
  post({ type: 'ready' });
})();
