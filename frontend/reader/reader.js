/* Shared mountable lecture reader for macOS (WKWebView), Windows (QWebEngineView),
 * and GitHub Pages. Exposes window.ICSReader.mount(options) and window.ICSApp. */
(function () {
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

  var WEEK = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'];
  var VALID_ACCENTS = ['clay', 'things', 'linear', 'perplexity', 'bear', 'graphite'];

  function esc(s) { return window.ICS.render.escapeHtmlText(s == null ? '' : s); }

  function texOf(el) {
    var a = el.querySelector('annotation[encoding="application/x-tex"]');
    return a ? a.textContent.trim() : el.textContent;
  }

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
    return s.replace(/[{}]/g, '').replace(/\uE000/g, '{').replace(/\uE001/g, '}').replace(/\s+/g, ' ').trim();
  }

  function tocHeadingText(node) {
    var copy = node.cloneNode(true);
    copy.querySelectorAll('.ics-inline-tag,.ics-margin-note').forEach(function (el) { el.remove(); });
    copy.querySelectorAll('.katex').forEach(function (formula) {
      formula.replaceWith(document.createTextNode(prettyTex(texOf(formula))));
    });
    return (copy.textContent || '').replace(/\*\*/g, '').replace(/\s+/g, ' ').trim();
  }

  function blockText(node) {
    var copy = node.cloneNode(true);
    copy.querySelectorAll('.ics-inline-tag,.ics-margin-note').forEach(function (el) { el.remove(); });
    copy.querySelectorAll('.katex').forEach(function (formula) {
      formula.replaceWith(document.createTextNode(texOf(formula)));
    });
    return (copy.textContent || '').replace(/\*\*/g, '').replace(/\s+/g, ' ').trim();
  }

  function weekday(iso) { var d = new Date(iso + 'T12:00:00'); return isNaN(d) ? '' : WEEK[d.getDay()]; }
  function chineseDate(iso) { var p = String(iso || '').split('-'); return p.length === 3 ? Number(p[1]) + ' 月 ' + Number(p[2]) + ' 日' : iso; }
  function sessionLabel(title, date) {
    var raw = String(title || '').trim();
    if (!date) return raw;
    return raw.replace(new RegExp('^\\s*' + String(date).replace(/-/g, '-0?') + '\\s*'), '').trim();
  }

  // WebKit skips ::highlight on bare text in anonymous blocks. Display math
  // creates these in paragraphs, and list items can gain a margin note later.
  function wrapMixedBlockText(prose) {
    prose.querySelectorAll('li, p').forEach(function (item) {
      if (item.tagName === 'P' && !item.querySelector('.katex-display')) return;
      Array.from(item.childNodes).forEach(function (node) {
        if (node.nodeType !== Node.TEXT_NODE || !node.data.trim()) return;
        var span = document.createElement('span');
        node.replaceWith(span);
        span.appendChild(node);
      });
    });
  }

  function markLeadIns(root) {
    root.querySelectorAll('p > strong:first-child, li > strong:first-child').forEach(function (s) {
      var before = s.previousSibling;
      if (before && before.nodeType === 3 && before.textContent.trim()) return;
      var after = s.nextSibling, text = s.textContent.trim();
      var colon = /[：:]$/.test(text) || (after && after.nodeType === 3 && /^\s*[：:]/.test(after.textContent));
      if (colon && text.length <= 14) s.classList.add('lead');
    });
  }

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

  function transcriptFold(text) {
    var paras = String(text || '').replace(/^#\s*课堂整理转录\s*/, '').split(/\n+/).filter(function (x) { return x.trim(); });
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

  function pptClock(sec) {
    sec = Math.max(0, Math.floor(Number(sec) || 0));
    var h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
    function pad(n) { return String(n).padStart(2, '0'); }
    return h > 0 ? pad(h) + ':' + pad(m) + ':' + pad(s) : pad(m) + ':' + pad(s);
  }

  function pptFold(pages) {
    if (!Array.isArray(pages) || !pages.length) return '';
    return '<details class="fold"><summary>PPT 识别文本<span class="count">' + pages.length + ' 页</span></summary>' +
      '<div class="fold-body">' +
      pages.map(function (p) {
        return '<div class="ppt-page-card">' +
          '<div class="ppt-page-tag">[页 ' + esc(p.page_num) + ' @ ' + pptClock(p.created_sec) + ']</div>' +
          '<pre class="ppt-page-text">' + esc(p.text || '') + '</pre>' +
          '</div>';
      }).join('') +
      '</div></details>';
  }

  function printTranscript(text) {
    var paras = String(text || '').replace(/^#\s*课堂整理转录\s*/, '').split(/\n+/).filter(function (x) { return x.trim(); });
    if (!paras.length) return '';
    return '<section class="print-transcript"><h2>课堂整理转录</h2>' + paras.map(function (p) { return '<p>' + esc(p) + '</p>'; }).join('') + '</section>';
  }

  var modalObserverInstalled = false;
  function installFigureModalEnhancer() {
    if (modalObserverInstalled || typeof MutationObserver !== 'function' || !document.body) return;
    modalObserverInstalled = true;
    new MutationObserver(function (records) {
      records.forEach(function (r) {
        r.addedNodes.forEach(function (node) {
          if (!(node instanceof HTMLDialogElement) || !node.classList.contains('summary-figure-modal')) return;
          var img = node.querySelector('img');
          if (!img) return;
          if (img.alt && !node.querySelector('.modal-caption')) {
            var cap = document.createElement('div'); cap.className = 'modal-caption'; cap.textContent = img.alt; node.appendChild(cap);
          }
          if (!node.querySelector('.modal-hint')) {
            var hint = document.createElement('div'); hint.className = 'modal-hint'; hint.textContent = '点击图片查看原始尺寸 · Esc 关闭';
            node.appendChild(hint);
          }
          img.addEventListener('click', function (e) { e.stopPropagation(); node.classList.toggle('zoomed'); });
        });
      });
    }).observe(document.body, { childList: true });
  }

  function resolveEl(ref, fallback) {
    if (ref === null) return null;
    if (typeof ref === 'string') return document.querySelector(ref);
    return ref || fallback || null;
  }

  function mount(config) {
    config = config || {};
    var pane = resolveEl(config.pane, document.documentElement);
    var page = resolveEl(config.page, document.getElementById('page'));
    var content = resolveEl(config.content, document.getElementById('content'));
    var empty = config.empty !== undefined ? resolveEl(config.empty, null) : document.getElementById('empty');
    var toc = resolveEl(config.toc, document.getElementById('toc'));
    var tocToggle = resolveEl(config.tocToggle, document.getElementById('toc-toggle'));
    var bar = resolveEl(config.progress, document.getElementById('progress'));
    var hostsTocToggle = config.hostsTocToggle !== false;
    var isActive = typeof config.isActive === 'function' ? config.isActive : function () { return true; };
    var isOutlineEnabled = typeof config.isOutlineEnabled === 'function' ? config.isOutlineEnabled : function () { return true; };
    var onCourseClick = typeof config.onCourseClick === 'function' ? config.onCourseClick : null;

    var note = null, opts = {};
    var neighbors = {};
    var pageScrollFrame = 0;
    var scrollFrame = 0;
    var scrollPendingFromUser = false;
    var resizeFrame = 0;
    var readerHeads = [];
    var tocItems = [];
    var lastActiveTocId = null;
    var tocIndicator = null;
    var tocUserScrollUntil = 0;
    var tocArriveTimer = 0;
    var tocCurrentLabel = tocToggle ? tocToggle.querySelector('.toc-current') : null;
    var expandedOutline = false;
    var positionTimer = 0;
    var positionDirty = false;
    var progressFadeTimer = 0;
    var lastTocDrawerState = '';
    var selectedMath = new Set();
    var selectedBlocks = new Set();
    var selectionFrame = 0;
    var lastSelectionBounds = null;
    var restoration = null;
    var searchVisit = false;
    var outlineOverride = true;
    var questionsOpen = false, attachCopies = false, lastSection = null;
    function reportSection() {
      if (!questionsOpen || !opts.readerID || !note) return;
      var line = getScrollY() + readerTopOffset() + 62;
      var lo = 0, hi = readerHeads.length;
      while (lo < hi) {
        var mid = (lo + hi) >> 1;
        if (docTopOf(readerHeads[mid].node) <= line) lo = mid + 1;
        else hi = mid;
      }
      var id = 'sec-' + Math.max(0, lo - 1);
      if (id !== lastSection) {
        lastSection = id;
        post({ type: 'questionSection', readerID: opts.readerID, id: id });
      }
    }
    function reportOutline() {
      if (!questionsOpen || !opts.readerID) return;
      var items = readerHeads.map(function (h) {
        var next = h.node.nextElementSibling;
        return { id: h.node.id, title: h.heading.slice(0, 500), level: h.level,
          preview: next ? blockText(next).slice(0, 140) : '' };
      });
      post({ type: 'questionOutline', readerID: opts.readerID, items: items });
      lastSection = null;
      reportSection();
    }
    function attachSelection(anchor, copied, text) {
      if (!opts.sideQuestion || !opts.readerID || (copied && !attachCopies)) return;
      var quote = text || (anchor && (anchor.formula_tex ? '$$' + anchor.formula_tex + '$$' : anchor.quote));
      if (!quote || !quote.trim()) return;
      post({ type: 'questionQuote', readerID: opts.readerID, copied: copied, quote: quote,
        heading: anchor ? anchor.heading : currentPosition().heading,
        anchor: anchor && anchor.quote ? JSON.stringify(window.ICSAnnotations.questionAnchor(anchor)) : '' });
    }
    var nativeScroll = false;
    var nativeViewport = { width: window.innerWidth || 800, height: window.innerHeight || 600, top: 0 };
    var nativeLayoutInfo = { showOutline: false, drawer: false, tocFrame: null };
    var nativeMetricsFrame = 0;
    var lastNativeSignature = '';
    var lastOverlaySignature = '';
    var nativeResizeObserver = null;
    var nativeOverlayObserver = null;
    var nativeDialogObservers = new WeakSet();
    var restoreSeq = 0;
    var scaleAnchorPending = null;

    function getScrollY() { return nativeScroll ? nativeViewport.top : window.scrollY; }
    function getViewportHeight() { return nativeScroll ? nativeViewport.height : innerHeight; }
    function getScrollHeight() {
      if (!nativeScroll) return document.documentElement.scrollHeight;
      if (!page) return document.documentElement.scrollHeight;
      var rect = page.getBoundingClientRect();
      return Math.ceil(Math.max(rect.height, page.offsetHeight, page.scrollHeight));
    }
    function docTopOf(el) {
      return el.getBoundingClientRect().top + (nativeScroll ? 0 : scrollY);
    }
    function setScrollY(y, animated, restoreToken) {
      var target = Math.max(0, Number(y) || 0);
      if (nativeScroll) {
        var msg = { type: 'nativeScrollTo', y: target, contentHeight: getScrollHeight(), animated: !!animated };
        if (restoreToken) msg.restoreSeq = restoreToken;
        post(msg);
        return;
      }
      if (animated) scrollTo({ top: target, behavior: 'smooth' });
      else scrollTo(0, target);
    }

    function collectNativeHeadings() {
      if (!note || opts.print || !readerHeads.length) return [];
      var out = [];
      for (var i = 0; i < readerHeads.length; i++) {
        var h = readerHeads[i];
        out.push({
          index: i,
          id: h.node.id,
          heading: h.heading.slice(0, 500),
          label: (h.label || h.heading).slice(0, 200),
          level: h.level,
          top: docTopOf(h.node)
        });
      }
      return out;
    }

    function positionTargetY(position) {
      if (!position) return 0;
      var line = readerTopOffset() + 62;
      var item = readerHeads[position.index];
      if (position.heading && (!item || item.heading.slice(0, 500) !== position.heading)) {
        item = readerHeads.find(function (heading) { return heading.heading.slice(0, 500) === position.heading; });
      }
      if (item) return Math.max(0, docTopOf(item.node) + position.offset - line);
      if (!position.heading) return Math.max(0, position.offset);
      return Math.max(0, (getScrollHeight() - getViewportHeight()) * position.fraction);
    }

    function reportNativeMetrics(force) {
      if (!nativeScroll || opts.print) return;
      var contentHeight = getScrollHeight();
      var vw = Math.round(nativeViewport.width || document.documentElement.clientWidth);
      var readerTop = readerTopOffset();
      var summaryOpen = !!(document.getElementById('ics-annotation-summary') && !document.getElementById('ics-annotation-summary').hidden);
      var headings = summaryOpen ? [] : collectNativeHeadings();
      var metrics = {
        type: 'nativeMetrics',
        contentHeight: contentHeight,
        viewportWidth: vw,
        readerTop: readerTop,
        showOutline: !!nativeLayoutInfo.showOutline,
        drawer: !!nativeLayoutInfo.drawer,
        tocFrame: nativeLayoutInfo.tocFrame,
        headings: headings
      };
      var signature = JSON.stringify(metrics);
      if (!force && signature === lastNativeSignature) return;
      lastNativeSignature = signature;
      post(metrics);
    }

    function scheduleNativeMetrics() {
      if (!nativeScroll || nativeMetricsFrame) return;
      nativeMetricsFrame = requestAnimationFrame(function () {
        nativeMetricsFrame = 0;
        reportNativeMetrics(false);
        if (scaleAnchorPending) {
          var anchor = scaleAnchorPending;
          scaleAnchorPending = null;
          if (!restoration && note && !opts.print) {
            setScrollY(positionTargetY(anchor), false);
          }
        }
      });
    }

    function reportNativeOverlayState() {
      if (!nativeScroll) return;
      var dialogs = document.querySelectorAll('dialog[open]');
      var modalOpen = dialogs.length > 0;
      var rects = [];
      var rel = document.querySelector('.ics-related-popover');
      if (rel && !rel.hidden) {
        var r = rel.getBoundingClientRect();
        if (r.width > 0 && r.height > 0) {
          rects.push({ x: Math.round(r.left), y: Math.round(r.top), width: Math.round(r.width), height: Math.round(r.height) });
        }
      }
      var sig = (modalOpen ? '1' : '0') + '|' + rects.map(function (q) {
        return q.x + ',' + q.y + ',' + q.width + ',' + q.height;
      }).join(';');
      if (sig === lastOverlaySignature) return;
      lastOverlaySignature = sig;
      post({ type: 'nativeOverlayState', modalOpen: modalOpen, scrollableRects: rects });
    }

    function observeDialog(dialog) {
      if (!dialog || !(dialog instanceof HTMLDialogElement) || nativeDialogObservers.has(dialog)) return;
      nativeDialogObservers.add(dialog);
      dialog.addEventListener('close', reportNativeOverlayState);
      if (typeof MutationObserver === 'function') {
        new MutationObserver(reportNativeOverlayState).observe(dialog, { attributes: true, attributeFilter: ['open'] });
      }
    }

    function setNativeViewport(vp) {
      if (!nativeScroll || !vp) return;
      var prevW = nativeViewport.width;
      var nextW = Number.isFinite(vp.width) && vp.width > 0 ? vp.width : nativeViewport.width;
      var nextH = Number.isFinite(vp.height) && vp.height > 0 ? vp.height : nativeViewport.height;
      var nextTop = Number.isFinite(vp.top) && vp.top >= 0 ? vp.top : nativeViewport.top;
      nativeViewport = { width: nextW, height: nextH, top: nextTop };
      reportSection();
      var root = document.documentElement;
      root.style.setProperty('--native-viewport-top', Math.round(nextTop) + 'px');
      root.style.setProperty('--native-viewport-height', Math.round(nextH) + 'px');
      if (Math.abs(nextW - prevW) >= 1) scheduleLayout();
    }

    function enableNativeScroll(enabled) {
      var next = !!enabled;
      if (next === nativeScroll) return;
      nativeScroll = next;
      var root = document.documentElement;
      root.classList.toggle('ics-native-scroll', nativeScroll);
      if (nativeScroll) {
        nativeViewport = {
          width: root.clientWidth || window.innerWidth || 800,
          height: window.innerHeight || 600,
          top: 0
        };
        root.style.setProperty('--native-viewport-top', '0px');
        root.style.setProperty('--native-viewport-height', Math.round(nativeViewport.height) + 'px');
        window.__icsNativeScroll = {
          getViewport: function () {
            return { width: nativeViewport.width, height: nativeViewport.height, top: nativeViewport.top };
          },
          scrollTo: function (y, animated) { setScrollY(y, animated); },
          notifyOverlayState: reportNativeOverlayState
        };
        if (typeof ResizeObserver === 'function' && page) {
          nativeResizeObserver = new ResizeObserver(scheduleNativeMetrics);
          nativeResizeObserver.observe(page);
        }
        if (typeof MutationObserver === 'function' && document.body) {
          document.querySelectorAll('dialog').forEach(observeDialog);
          nativeOverlayObserver = new MutationObserver(function (records) {
            var changed = false;
            records.forEach(function (rec) {
              rec.addedNodes.forEach(function (node) {
                if (node instanceof HTMLDialogElement) {
                  observeDialog(node);
                  changed = true;
                }
              });
              rec.removedNodes.forEach(function (node) {
                if (node instanceof HTMLDialogElement) changed = true;
              });
            });
            if (changed) reportNativeOverlayState();
          });
          nativeOverlayObserver.observe(document.body, { childList: true });
        }
        lastNativeSignature = '';
        lastOverlaySignature = '';
        layout();
        reportNativeMetrics(true);
        reportNativeOverlayState();
      } else {
        if (nativeMetricsFrame) { cancelAnimationFrame(nativeMetricsFrame); nativeMetricsFrame = 0; }
        if (nativeResizeObserver) { nativeResizeObserver.disconnect(); nativeResizeObserver = null; }
        if (nativeOverlayObserver) { nativeOverlayObserver.disconnect(); nativeOverlayObserver = null; }
        delete window.__icsNativeScroll;
        root.style.removeProperty('--native-viewport-top');
        root.style.removeProperty('--native-viewport-height');
        scaleAnchorPending = null;
        lastNativeSignature = '';
        lastOverlaySignature = '';
        layout();
        onScroll();
      }
    }

    function post(message) {
      if (typeof config.onEvent === 'function') {
        config.onEvent(message);
        return;
      }
      try { window.webkit.messageHandlers.ics.postMessage(message); } catch (e) {}
    }

    function readerTopOffset() {
      return parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--reader-top')) || 0;
    }

    function ensureContentSkeleton() {
      var head = content.querySelector(':scope > .note-head');
      if (!head) {
        head = document.createElement('header');
        head.className = 'note-head';
        content.prepend(head);
      }
      var kicker = head.querySelector(':scope > .note-kicker');
      if (!kicker) {
        kicker = document.createElement(onCourseClick ? 'button' : 'div');
        if (onCourseClick) kicker.type = 'button';
        kicker.className = 'note-kicker';
        head.prepend(kicker);
      }
      if (onCourseClick && !kicker.dataset.icsBound) {
        kicker.dataset.icsBound = '1';
        kicker.addEventListener('click', function () {
          if (note) onCourseClick(note);
        });
      }
      var titleEl = head.querySelector(':scope > .note-title');
      if (!titleEl) {
        titleEl = document.createElement('h1');
        titleEl.className = 'note-title';
        kicker.after(titleEl);
      }
      var metaEl = head.querySelector(':scope > .note-meta');
      if (!metaEl) {
        metaEl = document.createElement('div');
        metaEl.className = 'note-meta';
        titleEl.after(metaEl);
      }
      var prose = content.querySelector('#prose');
      if (!prose) {
        prose = document.createElement('div');
        prose.className = 'prose';
        prose.id = 'prose';
        head.after(prose);
      }
      var nav = content.querySelector(':scope > .note-neighbors');
      if (!nav) {
        nav = document.createElement('nav');
        nav.className = 'note-neighbors';
        nav.setAttribute('aria-label', '切换同课程摘要');
        nav.hidden = true;
        nav.innerHTML =
          '<button type="button" data-direction="previous" aria-keyshortcuts="ArrowLeft"><span class="neighbor-direction">← 上一讲摘要</span><span class="neighbor-lecture"></span></button>' +
          '<button type="button" data-direction="next" aria-keyshortcuts="ArrowRight"><span class="neighbor-direction">下一讲摘要 →</span><span class="neighbor-lecture"></span></button>';
        var altSlot = content.querySelector(':scope > [data-reader-slot="alt-views"]');
        (altSlot || prose).after(nav);
      }
      var appendix = content.querySelector(':scope > .appendix');
      if (!appendix) {
        appendix = document.createElement('div');
        appendix.className = 'appendix';
        nav.after(appendix);
      }
      return { head: head, kicker: kicker, title: titleEl, meta: metaEl, prose: prose, nav: nav, appendix: appendix };
    }

    function renderMetaParts() {
      var figs = (note.figures && note.figures.figures) || note.summary_figures || [];
      var imported = note.source === 'archive';
      var meta = [];
      if (imported) {
        if (note.term_label) meta.push(esc(note.term_label));
        if (note.date) meta.push(esc(note.date) + (weekday(note.date) ? ' ' + weekday(note.date) : ''));
      } else if (note.date) {
        meta.push(esc(note.date) + (weekday(note.date) ? ' ' + weekday(note.date) : ''));
      }
      if (note.teacher) meta.push(esc(note.teacher));
      if (figs.length) meta.push(figs.length + ' 张课堂配图');
      if (note.figures && note.figures.status && note.figures.status !== 'complete') {
        meta.push('<span class="warn">配图' + (note.figures.status === 'failed' ? '未生成' : '状态 ' + esc(note.figures.status)) + '</span>');
      }
      if (note.review && note.review.status === 'passed') meta.push('<span class="good">理论审核通过</span>');
      else if (note.review && note.review.status === 'revised') meta.push('<span class="quiet">按审核意见修订一次</span>');
      if (note.coverage && note.coverage.missing_seconds) meta.push('<span class="warn">识别缺口 ' + note.coverage.missing_seconds + ' 秒</span>');
      if (note.source) {
        meta.push(note.source === 'external' ? '外部成稿' : imported ? '本地导入' : note.source === 'local' ? '本机结果' : '已发布');
      }
      if (note.summary_model) meta.push(esc(note.summary_model));
      if (imported && note.order_inferred) meta.push('推定课序');
      return meta;
    }

    function notifyTocDrawer() {
      if (nativeScroll) return;
      var root = document.documentElement;
      var active = root.classList.contains('toc-drawer') && !toc.hidden && !opts.print;
      var open = active && root.classList.contains('toc-open');
      var key = (active ? '1' : '0') + ':' + (open ? '1' : '0');
      if (key === lastTocDrawerState) return;
      lastTocDrawerState = key;
      post({ type: 'tocDrawer', active: active, open: open });
    }

    function layout() {
      if (!toc || !page) return;
      var root = document.documentElement;
      var activeNote = !!note && isActive();
      var summaryOpen = !!(document.getElementById('ics-annotation-summary') && !document.getElementById('ics-annotation-summary').hidden);
      var hasOutline = activeNote && !opts.print && !summaryOpen && outlineOverride && isOutlineEnabled() && readerHeads.length > 0;
      if (!hasOutline) {
        root.classList.remove('toc-drawer', 'toc-open');
        toc.hidden = true;
        toc.style.left = '';
        toc.style.width = '';
        if (tocToggle) tocToggle.hidden = true;
        page.style.maxWidth = '';
        page.style.marginLeft = '';
        page.style.marginRight = '';
        nativeLayoutInfo = { showOutline: false, drawer: false, tocFrame: null };
        notifyTocDrawer();
        scheduleNativeMetrics();
        return;
      }
      var scale = parseFloat(getComputedStyle(root).getPropertyValue('--scale')) || 1;
      var rect = pane === document.documentElement
        ? { left: 0, width: nativeScroll ? Math.round(nativeViewport.width || document.documentElement.clientWidth) : document.documentElement.clientWidth }
        : pane.getBoundingClientRect();
      var width = Math.round(rect.width) || document.documentElement.clientWidth;
      var paneLeft = Math.round(rect.left);
      var minReading = 620 * scale;
      var maxPageWidth = Math.round(1000 * scale);
      var outlineWidth = Math.min(252, Math.max(176, Math.round(width * .175)));
      var minGap = 16, minLeft = 20, minRight = 18;
      var available = width - outlineWidth - minGap - minLeft - minRight;
      var alongside = available >= minReading;
      var drawer = !alongside;

      root.classList.toggle('toc-drawer', drawer);
      if (!drawer) root.classList.remove('toc-open');
      toc.hidden = nativeScroll;
      if (tocToggle) tocToggle.hidden = nativeScroll || hostsTocToggle || !drawer;

      if (alongside) {
        var pageWidth = Math.min(maxPageWidth, available);
        var free = width - pageWidth - outlineWidth;
        var right = Math.min(56, Math.max(minRight, Math.round((free - minGap) * .24)));
        var tocOffset = width - right - outlineWidth;
        var mainFree = tocOffset - pageWidth;
        var gap = Math.min(56, Math.max(minGap, Math.round(mainFree * .28)));
        var left = Math.max(minLeft, mainFree - gap);

        page.style.maxWidth = pageWidth + 'px';
        page.style.marginLeft = left + 'px';
        page.style.marginRight = pane === document.documentElement ? '' : '0';
        toc.style.left = (paneLeft + tocOffset) + 'px';
        toc.style.width = outlineWidth + 'px';
        nativeLayoutInfo = { showOutline: true, drawer: false, tocFrame: { x: paneLeft + tocOffset, width: outlineWidth } };
      } else {
        page.style.maxWidth = '';
        page.style.marginLeft = '';
        page.style.marginRight = '';
        toc.style.left = '';
        toc.style.width = '';
        nativeLayoutInfo = { showOutline: true, drawer: true, tocFrame: null };
      }
      notifyTocDrawer();
      scheduleNativeMetrics();
    }

    function closeToc() {
      if (!document.documentElement.classList.contains('toc-open')) return;
      document.documentElement.classList.remove('toc-open');
      notifyTocDrawer();
    }

    function toggleToc() {
      if (nativeScroll) {
        post({ type: 'nativeTocToggle' });
        return;
      }
      if (!document.documentElement.classList.contains('toc-drawer')) return;
      document.documentElement.classList.toggle('toc-open');
      notifyTocDrawer();
    }

    function drawOutline() {
      if (!toc) return;
      var shallow = readerHeads.filter(function (item) { return item.level <= 3; });
      if (!shallow.length) shallow = readerHeads;
      var toggle = shallow.length < readerHeads.length ?
        '<span class="toc-depth-group" role="group" aria-label="目录层级">' +
          '<button type="button" class="toc-depth" data-depth="shallow" aria-pressed="' + (!expandedOutline) + '">章节</button>' +
          '<button type="button" class="toc-depth" data-depth="all" aria-pressed="' + expandedOutline + '">全部</button>' +
        '</span>' : '';
      var visibleHeads = expandedOutline ? readerHeads : shallow;
      toc.innerHTML = '<div class="toc-title"><span>目录</span>' + toggle + '</div>' +
        '<div class="toc-list"><span class="toc-indicator" aria-hidden="true"></span>' +
        visibleHeads.map(function (item) {
          var label = esc(item.label || item.heading);
          return '<a href="#' + item.node.id + '" class="toc-level-' + item.level + '" title="' + label + '">' + label + '</a>';
        }).join('') +
        '</div>';
      tocIndicator = toc.querySelector('.toc-indicator');
      var links = toc.querySelectorAll('a');
      tocItems = [];
      for (var i = 0; i < visibleHeads.length && i < links.length; i++) {
        tocItems.push({ a: links[i], heading: visibleHeads[i].node, id: visibleHeads[i].node.id, label: visibleHeads[i].label || visibleHeads[i].heading });
      }
      lastActiveTocId = null;
      layout();
      onScroll();
    }

    function buildToc(root) {
      readerHeads = Array.from(root.querySelectorAll('h1, h2, h3, h4, h5, h6')).map(function (node, index) {
        node.id = 'sec-' + index;
        return { node: node, heading: blockText(node), label: tocHeadingText(node), level: Number(node.tagName[1]) };
      });
      reportOutline();
      if (opts.print || !readerHeads.length) {
        if (toc) toc.hidden = true;
        layout();
        return;
      }
      drawOutline();
    }

    function updateTocIndicator(activeLink) {
      if (!tocIndicator) return;
      if (!activeLink) {
        tocIndicator.style.opacity = '0';
        return;
      }
      tocIndicator.style.opacity = '1';
      tocIndicator.style.height = Math.max(14, activeLink.offsetHeight || 22) + 'px';
      tocIndicator.style.transform = 'translateY(' + (activeLink.offsetTop || 0) + 'px)';
    }

    function ensureTocItemVisible(activeLink) {
      if (!toc || !activeLink || toc.hidden) return;
      if (toc.scrollHeight <= toc.clientHeight + 1) return;
      if (performance.now() < tocUserScrollUntil) return;
      var itemTop = activeLink.offsetTop;
      var listEl = activeLink.offsetParent;
      if (listEl && listEl !== toc) itemTop += listEl.offsetTop;
      var itemBottom = itemTop + (activeLink.offsetHeight || 23);
      var pad = 24;
      var viewTop = toc.scrollTop;
      var viewBottom = viewTop + toc.clientHeight;
      var nextTop = null;
      if (itemTop - pad < viewTop) {
        nextTop = Math.max(0, itemTop - pad);
      } else if (itemBottom + pad > viewBottom) {
        nextTop = Math.min(toc.scrollHeight - toc.clientHeight, itemBottom + pad - toc.clientHeight);
      }
      if (nextTop !== null && Math.abs(nextTop - viewTop) > 1) {
        var reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;
        if (typeof toc.scrollTo === 'function') {
          toc.scrollTo({ top: nextTop, behavior: reduced ? 'auto' : 'smooth' });
        } else {
          toc.scrollTop = nextTop;
        }
      }
    }

    function pulseProgressBar() {
      if (!bar) return;
      bar.classList.add('active');
      clearTimeout(progressFadeTimer);
      progressFadeTimer = setTimeout(function () { bar.classList.remove('active'); }, 1200);
    }

    function onScroll(fromUserScroll) {
      reportSection();
      if (nativeScroll || !isActive() || !note) return;
      var max = document.documentElement.scrollHeight - innerHeight;
      var y = scrollY;
      var pct = max > 0 ? Math.min(100, y / max * 100) : 0;
      var threshold = readerTopOffset() + 120;
      var current = null;
      for (var i = 0; i < tocItems.length; i++) {
        if (tocItems[i].heading.getBoundingClientRect().top < threshold) current = tocItems[i].id;
      }

      if (bar) {
        bar.style.transform = 'scaleX(' + Math.max(0, pct / 100) + ')';
        var showProgress = y > 12 && pct > 0;
        bar.classList.toggle('visible', showProgress);
        if (showProgress && fromUserScroll) {
          pulseProgressBar();
        } else if (!showProgress) {
          clearTimeout(progressFadeTimer);
          bar.classList.remove('active');
        }
      }
      if (current !== lastActiveTocId) {
        lastActiveTocId = current;
        var label = '';
        var activeLink = null;
        for (var j = 0; j < tocItems.length; j++) {
          var on = tocItems[j].id === current;
          tocItems[j].a.classList.toggle('active', on);
          if (on) {
            label = tocItems[j].label;
            activeLink = tocItems[j].a;
          }
        }
        updateTocIndicator(activeLink);
        ensureTocItemVisible(activeLink);
        if (tocCurrentLabel) tocCurrentLabel.textContent = label;
      }
    }

    function updateNeighbors() {
      var footer = content.querySelector(':scope > .note-neighbors');
      if (!footer) return;
      footer.hidden = !!opts.print || (!neighbors.previous && !neighbors.next);
      footer.querySelectorAll('button').forEach(function (button) {
        var label = neighbors[button.dataset.direction];
        button.disabled = !label;
        var lecEl = button.querySelector('.neighbor-lecture');
        if (lecEl) lecEl.textContent = label || '';
      });
    }

    function navigate(direction) {
      if (note && !opts.print && neighbors[direction]) post({ type: 'navigate', direction: direction });
    }

    function cancelPageScroll() {
      if (pageScrollFrame) cancelAnimationFrame(pageScrollFrame);
      pageScrollFrame = 0;
    }

    function flashHeading(targetEl) {
      if (!targetEl) return;
      clearTimeout(tocArriveTimer);
      tocArriveTimer = 0;
      if (matchMedia('(prefers-reduced-motion: reduce)').matches) return;
      var prev = content.querySelector('.ics-toc-arrive');
      if (prev) prev.classList.remove('ics-toc-arrive');
      void targetEl.offsetWidth;
      targetEl.classList.add('ics-toc-arrive');
      tocArriveTimer = setTimeout(function () {
        targetEl.classList.remove('ics-toc-arrive');
        tocArriveTimer = 0;
      }, 850);
    }

    function scrollToHeading(targetEl) {
      if (!targetEl) return;
      cancelPageScroll();
      var limit = Math.max(0, document.documentElement.scrollHeight - innerHeight);
      var target = Math.min(limit, Math.max(0, docTopOf(targetEl) - (readerTopOffset() + 24)));
      var current = scrollY;
      var distance = Math.abs(target - current);
      if (distance < 1) {
        flashHeading(targetEl);
        return;
      }
      if (target > 12) pulseProgressBar();
      if (matchMedia('(prefers-reduced-motion: reduce)').matches) {
        scrollTo(0, target);
        return;
      }
      var maxDirectDistance = innerHeight * 3;
      var start = current;
      if (distance > maxDirectDistance) {
        var dir = target > current ? 1 : -1;
        start = Math.min(limit, Math.max(0, target - dir * innerHeight * 0.9));
        scrollTo(0, start);
      }
      var startedAt = performance.now();
      var duration = 220;
      function step(now) {
        var progress = Math.min(1, (now - startedAt) / duration);
        var eased = 1 - Math.pow(1 - progress, 3);
        scrollTo(0, start + (target - start) * eased);
        if (progress < 1) {
          pageScrollFrame = requestAnimationFrame(step);
        } else {
          pageScrollFrame = 0;
          flashHeading(targetEl);
        }
      }
      pageScrollFrame = requestAnimationFrame(step);
    }

    function scrollPage(direction, repeated) {
      if (nativeScroll) {
        var vh = getViewportHeight();
        post({ type: 'nativeScrollBy', deltaY: direction * vh * 0.5, animated: !matchMedia('(prefers-reduced-motion: reduce)').matches });
        return;
      }
      if (repeated && pageScrollFrame) return;
      cancelPageScroll();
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

    function readerSelection() {
      var selection = getSelection();
      if (!selection || !selection.rangeCount || selection.isCollapsed) return null;
      var range = selection.getRangeAt(0).cloneRange();
      if (!range.intersectsNode(content)) return null;
      if (!content.contains(range.startContainer)) range.setStart(content, 0);
      if (!content.contains(range.endContainer)) range.setEnd(content, content.childNodes.length);
      return range.collapsed ? null : range;
    }

    function topChildOf(root, node) {
      var cur = node;
      while (cur && cur.parentNode !== root) cur = cur.parentNode;
      return cur;
    }

    function collectSelectionScope(range) {
      var root = range.commonAncestorContainer;
      if (root.nodeType !== Node.ELEMENT_NODE) return { scopedRoots: [], hasMath: false };
      var first = topChildOf(root, range.startContainer);
      var last = topChildOf(root, range.endContainer);
      var scopedRoots = [];
      var hasMath = false;
      if (first && last && first !== root && last !== root) {
        for (var cur = first; cur; cur = cur.nextSibling) {
          scopedRoots.push(cur);
          if (!hasMath && cur.nodeType === Node.ELEMENT_NODE && (cur.matches('.katex') || cur.querySelector('.katex'))) {
            hasMath = true;
          }
          if (cur === last) break;
        }
        return { scopedRoots: scopedRoots, hasMath: hasMath };
      }
      return { scopedRoots: [root], hasMath: !!root.querySelector('.katex') };
    }

    function selectionHasKatex(range) {
      var startEl = range.startContainer.nodeType === Node.ELEMENT_NODE ? range.startContainer : range.startContainer.parentElement;
      var endEl = range.endContainer.nodeType === Node.ELEMENT_NODE ? range.endContainer : range.endContainer.parentElement;
      if ((startEl && startEl.closest('.katex')) || (endEl && endEl.closest('.katex'))) return true;
      return collectSelectionScope(range).hasMath;
    }

    function paintSelection(force) {
      var range = isActive() ? readerSelection() : null;
      if (!range) {
        if (!force && lastSelectionBounds === null) return;
        lastSelectionBounds = null;
      } else {
        if (!force && lastSelectionBounds &&
            lastSelectionBounds.sc === range.startContainer &&
            lastSelectionBounds.so === range.startOffset &&
            lastSelectionBounds.ec === range.endContainer &&
            lastSelectionBounds.eo === range.endOffset) {
          return;
        }
        lastSelectionBounds = {
          sc: range.startContainer,
          so: range.startOffset,
          ec: range.endContainer,
          eo: range.endOffset
        };
      }
      var next = new Set();
      var nextBlocks = new Set();
      var registry = window.CSS && window.CSS.highlights;
      var split = range && (range.startContainer !== range.endContainer || range.startContainer.nodeType === Node.ELEMENT_NODE) &&
        registry && window.Highlight;
      var runs = null;
      function addBlock(el) {
        var block = el.closest('p, li, td, th, h1, h2, h3, h4, h5, h6, pre, figcaption, blockquote, dt, dd, .katex-display') || el;
        if (block !== content && block.id !== 'prose' && content.contains(block)) nextBlocks.add(block);
      }
      function addText(node) {
        if (!runs || !node.data.trim()) return;
        var run = document.createRange();
        run.setStart(node, node === range.startContainer ? range.startOffset : 0);
        run.setEnd(node, node === range.endContainer ? range.endOffset : node.length);
        if (!run.collapsed) {
          runs.add(run);
          addBlock(node.parentElement);
        }
      }
      if (range) {
        var root = range.commonAncestorContainer;
        var parent = root.nodeType === Node.TEXT_NODE ? root.parentElement : root;
        var formula = parent && parent.closest ? parent.closest('.katex') : null;
        if (formula) next.add(formula);
        else if (root.nodeType !== Node.TEXT_NODE) {
          var scopeInfo = collectSelectionScope(range);
          if (scopeInfo.hasMath) {
            runs = split ? new Highlight() : null;
            for (var ri = 0; ri < scopeInfo.scopedRoots.length; ri++) {
              var scope = scopeInfo.scopedRoots[ri];
              if (scope.nodeType === Node.TEXT_NODE) {
                addText(scope);
                continue;
              }
              if (scope.nodeType !== Node.ELEMENT_NODE) continue;
              if (scope.matches('.katex')) {
                next.add(scope);
                continue;
              }
              if (scope.matches('button, .note-neighbors, .asr-time, .detail-view-tabs, .note-meta')) continue;
              var walker = document.createTreeWalker(scope, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, function (node) {
                if (!range.intersectsNode(node)) return NodeFilter.FILTER_REJECT;
                if (node.nodeType === Node.TEXT_NODE) return runs ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_REJECT;
                if (node.matches('.katex')) {
                  next.add(node);
                }
                return node.matches('.katex, button, .note-neighbors, .asr-time, .detail-view-tabs, .note-meta')
                  ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_SKIP;
              });
              for (var node; (node = walker.nextNode());) addText(node);
            }
          }
        }
      }
      if (runs) next.forEach(addBlock);
      if (runs) registry.set('reader-selection', runs);
      else if (registry) registry.delete('reader-selection');
      selectedBlocks.forEach(function (el) { if (!nextBlocks.has(el)) el.classList.remove('split-selection'); });
      nextBlocks.forEach(function (el) { if (!selectedBlocks.has(el)) el.classList.add('split-selection'); });
      selectedBlocks = nextBlocks;
      selectedMath.forEach(function (k) { if (!next.has(k)) k.classList.remove('selected'); });
      next.forEach(function (k) { if (!selectedMath.has(k)) k.classList.add('selected'); });
      selectedMath = next;
    }

    function scheduleSelection(event) {
      cancelAnimationFrame(selectionFrame);
      var sel = getSelection();
      if (!event || event.type !== 'selectionchange' || (sel && sel.isCollapsed)) paintSelection();
      else selectionFrame = requestAnimationFrame(function () { paintSelection(); });
    }

    function handleArrow(key, repeated) {
      if (!isActive() || !note || opts.print || document.querySelector('dialog[open]') || readerSelection()) return false;
      if (key === 'ArrowUp' || key === 'ArrowDown') {
        interruptRestoration();
        scrollPage(key === 'ArrowUp' ? -1 : 1, repeated);
      } else if (key === 'ArrowLeft' || key === 'ArrowRight') {
        if (!repeated) navigate(key === 'ArrowLeft' ? 'previous' : 'next');
      } else return false;
      return true;
    }

    function currentPosition() {
      var y = getScrollY();
      var index = -1, line = y + readerTopOffset() + 62;
      readerHeads.forEach(function (item, i) { if (docTopOf(item.node) <= line) index = i; });
      var item = readerHeads[index];
      return {
        heading: item ? item.heading.slice(0, 500) : '',
        index: index,
        offset: item ? line - docTopOf(item.node) : y,
        fraction: Math.max(0, Math.min(1, y / Math.max(1, getScrollHeight() - getViewportHeight())))
      };
    }

    function savePosition() {
      clearTimeout(positionTimer); positionTimer = 0;
      if (nativeScroll || !positionDirty || !opts.readerID || !note) return;
      positionDirty = false;
      post({ type: 'position', readerID: opts.readerID, position: currentPosition() });
    }

    function findBlock(request) {
      if (opts.sideQuestion && request.questionAnchor) {
        try {
          var anchor = JSON.parse(request.questionAnchor);
          var hit = window.ICS.annotationAnchors.locateQuestion(anchor);
          if (hit) return { node: hit, exact: true };
        } catch (_) { /* Older or incomplete references still have the search excerpt. */ }
      }
      return window.ICS.retrieval.locate(content.querySelector('#prose'), request);
    }

    function flashElement(el) {
      if (!el) return;
      el.classList.remove('ics-flash-hit');
      void el.offsetWidth;
      el.classList.add('ics-flash-hit');
    }

    function interruptRestoration() { restoration = null; searchVisit = false; }

    function findSection(heading) {
      const normalize = s => s.normalize('NFKC').replace(/[\s*$]/g, '').toLowerCase();
      const title = normalize(heading);
      if (!title) return null;
      const exact = readerHeads.filter(h => normalize(h.heading) === title);
      const hits = exact.length || title.length < 2 ? exact :
        readerHeads.filter(h => normalize(h.heading).includes(title));
      return hits.length === 1 ? { node: hits[0].node, exact: true } : null;
    }

    function openLocation(request) {
      if (!note || opts.print) return;
      savePosition();
      cancelPageScroll();
      if (request && request.annotationId && window.ICSAnnotations && window.ICSAnnotations.focusAnnotation(request)) {
        return;
      }
      var sectionOnly = opts.sideQuestion && request && request.heading && !request.query && !request.position;
      searchVisit = !!(request && request.query) || !!sectionOnly;
      var match = sectionOnly ? findSection(request.heading) : searchVisit ? findBlock(request) : null;
      var hit = match ? match.node : null;
      var position = request && request.position;
      var oldHit = content.querySelector('.search-hit');
      if (oldHit) oldHit.classList.remove('search-hit');
      if (hit) {
        hit.classList.add('search-hit');
        flashElement(hit);
        if (!match.exact && window.ICSAnnotations && window.ICSAnnotations.showToast) {
          window.ICSAnnotations.showToast('未找到精确段落，已定位到对应章节');
        }
      } else if (searchVisit && window.ICSAnnotations && window.ICSAnnotations.showToast) {
        window.ICSAnnotations.showToast(sectionOnly ? '无法唯一定位该小标题' : '未能在当前正文中定位该段落');
        searchVisit = false;
        if (!position) { restoration = null; return; }
      }
      var line = readerTopOffset() + 62;
      var mySeq = ++restoreSeq;
      var apply = function () {
        if (restoration !== apply) return;
        var target = 0;
        if (hit) {
          target = docTopOf(hit) - line;
        } else if (position) {
          target = positionTargetY(position);
        }
        if (nativeScroll) reportNativeMetrics(false);
        setScrollY(Math.max(0, target), false, mySeq);
        onScroll();
      };
      restoration = apply;
      apply(); requestAnimationFrame(apply); setTimeout(apply, 120); setTimeout(apply, 600);
      if (document.fonts) document.fonts.ready.then(apply);
      content.querySelectorAll('img').forEach(function (img) {
        if (!img.complete) img.addEventListener('load', apply, { once: true });
      });
    }

    function draw() {
      cancelPageScroll();
      if (readerSelection()) getSelection().removeAllRanges();
      paintSelection(true);
      var figs = (note.figures && note.figures.figures) || note.summary_figures || [];
      var printing = !!opts.print;
      document.documentElement.classList.toggle('print', printing);
      var slots = ensureContentSkeleton();
      var session = sessionLabel(note.title, note.date);
      slots.kicker.textContent = note.course_title || '课程笔记';
      slots.title.textContent = note.date ? chineseDate(note.date) + (session ? '　' + session : '') : session;
      slots.meta.innerHTML = renderMetaParts().map(function (m) { return '<span>' + m + '</span>'; }).join('');
      var body = window.ICS.render.renderMarkdown(note.summary || '', figs, printing ? { exportImages: true } : undefined);
      slots.prose.innerHTML = body;
      var existingPrintTranscript = content.querySelector(':scope > .print-transcript');
      if (existingPrintTranscript) existingPrintTranscript.remove();
      if (printing) {
        slots.appendix.innerHTML = '';
        slots.appendix.hidden = true;
        if (opts.transcript) {
          var pt = printTranscript(note.transcript);
          if (pt) slots.appendix.insertAdjacentHTML('beforebegin', pt);
        }
      } else {
        slots.appendix.hidden = false;
        slots.appendix.innerHTML = transcriptFold(note.transcript) + asrFold(note.asr_transcript) + pptFold(note.ppt_pages);
      }
      updateNeighbors();
      callouts(slots.prose);
      markLeadIns(slots.prose);
      content.hidden = false;
      if (empty) empty.hidden = true;
      window.ICS.render.activateKaTeX(slots.prose);
      if (!printing) wrapMixedBlockText(slots.prose);
      buildToc(slots.prose);
      if (window.ICSAnnotations) window.ICSAnnotations.onNoteRendered(note, opts);
      var images = Array.from(content.querySelectorAll('img'));
      if (printing) {
        Promise.all(images.map(function (i) { return i.decode().catch(function () {}); })).then(function () {
          post({ type: 'printReady', katexErrors: content.querySelectorAll('.katex-error').length, figures: images.length });
        });
        return;
      }
      if (nativeScroll) reportNativeMetrics(true);
      if (!opts.supplement) openLocation(opts.request || { position: opts.position });
      var mathCount = content.querySelectorAll('.katex').length;
      var unformattedMath = mathCount === 0 && /(?:\bO\((?:n|log|lg|h|1)|\bT\([nk]\)\s*[=≤>=]|2\^\{|Σ_)/.test(note.summary || '');
      post({
        type: 'rendered',
        katexErrors: content.querySelectorAll('.katex-error').length,
        unformattedMath: unformattedMath,
        katex: mathCount,
        figures: content.querySelectorAll('.summary-classroom-figure').length,
        homework: !!content.querySelector('.callout:not(.pending)')
      });
    }

    function scheduleLayout() {
      if (resizeFrame) return;
      resizeFrame = requestAnimationFrame(function () {
        resizeFrame = 0;
        layout();
      });
    }

    // Event bindings
    installFigureModalEnhancer();
    if (tocToggle) {
      tocToggle.addEventListener('click', function (e) { e.stopPropagation(); toggleToc(); });
    }
    if (toc) {
      ['wheel', 'touchstart', 'pointerdown'].forEach(function (type) {
        toc.addEventListener(type, function () { tocUserScrollUntil = performance.now() + 900; }, { passive: true });
      });
      toc.addEventListener('click', function (e) {
        var link = e.target.closest('a');
        if (link) {
          interruptRestoration();
          closeToc();
          // An outline jump is part of the current lecture, not a new history entry.
          e.preventDefault();
          scrollToHeading(document.getElementById(link.hash.slice(1)));
        }
        var depthBtn = e.target.closest('.toc-depth');
        if (depthBtn) {
          var wantExpanded = depthBtn.dataset.depth === 'all';
          if (wantExpanded !== expandedOutline) {
            expandedOutline = wantExpanded;
            drawOutline();
          }
          var nextBtn = toc.querySelector('.toc-depth[data-depth="' + depthBtn.dataset.depth + '"]');
          if (nextBtn) nextBtn.focus({ preventScroll: true });
        }
      });
    }
    document.addEventListener('click', function (e) {
      if (!e.target.closest('#toc') && !e.target.closest('#toc-toggle')) closeToc();
    });
    addEventListener('keydown', function (e) { if (e.key === 'Escape') closeToc(); });
    addEventListener('resize', scheduleLayout);
    if (typeof ResizeObserver === 'function' && pane && pane !== document.documentElement) {
      new ResizeObserver(scheduleLayout).observe(pane);
    }
    addEventListener('keydown', function (event) {
      if (!isActive() || event.defaultPrevented || event.isComposing || event.metaKey || event.ctrlKey || event.altKey) return;
      if (event.target instanceof Element && event.target.closest('input, textarea, select, [contenteditable]')) return;
      if (nativeScroll && note && !opts.print && !document.querySelector('dialog[open]')) {
        var inControl = event.target instanceof Element && event.target.closest('button, summary, a');
        var vh = getViewportHeight();
        var maxY = Math.max(0, getScrollHeight() - vh);
        var reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;
        if (!inControl && event.key === ' ') {
          interruptRestoration();
          post({ type: 'nativeScrollBy', deltaY: (event.shiftKey ? -1 : 1) * vh * 0.85, animated: !reduced });
          event.preventDefault();
          return;
        }
        if (!event.shiftKey) {
          if (event.key === 'PageDown' || event.key === 'PageUp') {
            interruptRestoration();
            post({ type: 'nativeScrollBy', deltaY: (event.key === 'PageUp' ? -1 : 1) * vh * 0.85, animated: !reduced });
            event.preventDefault();
            return;
          }
          if (event.key === 'Home' || event.key === 'End') {
            interruptRestoration();
            setScrollY(event.key === 'Home' ? 0 : maxY, !reduced);
            event.preventDefault();
            return;
          }
        }
      }
      if (event.shiftKey) return;
      if (handleArrow(event.key, event.repeat)) event.preventDefault();
    });
    content.addEventListener('click', function (event) {
      var anchor = nativeScroll ? event.target.closest('a[href^="#"]') : null;
      if (anchor && anchor.hash && anchor.hash.length > 1) {
        var targetEl = document.getElementById(anchor.hash.slice(1));
        if (targetEl) {
          event.preventDefault();
          interruptRestoration();
          setScrollY(docTopOf(targetEl) - (readerTopOffset() + 24), false);
          return;
        }
      }
      var label = event.target.closest('.handout-supplement > p:first-child > strong');
      if (label && window.webkit && opts.readerID) {
        var page = label.textContent.match(/第\s*(\d+)/);
        var index = Array.from(content.querySelectorAll('.handout-supplement')).indexOf(label.closest('.handout-supplement'));
        if (page && index >= 0) post({ type: 'handout', readerID: opts.readerID, index: index, page: Number(page[1]) });
        return;
      }
      var button = event.target.closest('.note-neighbors button');
      if (button && !button.disabled) navigate(button.dataset.direction);
    });
    addEventListener('scroll', function () {
      if (nativeScroll || !isActive()) return;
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
      if (isActive() && ['ArrowUp', 'ArrowDown', 'PageUp', 'PageDown', 'Home', 'End', ' '].includes(event.key)) interruptRestoration();
    }, { passive: true });
    ['wheel', 'mousedown', 'touchstart'].forEach(function (type) {
      addEventListener(type, function () { if (isActive()) { interruptRestoration(); cancelPageScroll(); } }, { passive: true });
    });
    if ('scrollRestoration' in history) history.scrollRestoration = 'manual';

    document.addEventListener('selectionchange', scheduleSelection);
    ['mouseup', 'keyup'].forEach(function (t) { addEventListener(t, scheduleSelection); });
    function selectionText(range) {
      var edge = function (node) { var el = node.nodeType === 1 ? node : node.parentElement; return el && (el.closest('.katex-display') || el.closest('.katex')); };
      var a = edge(range.startContainer), b = edge(range.endContainer);
      if (a) range.setStartBefore(a);
      if (b) range.setEndAfter(b);
      var box = document.createElement('div');
      box.style.cssText = 'position:fixed;left:-99999px;top:0;width:700px;white-space:normal';
      box.appendChild(range.cloneContents());
      box.querySelectorAll('.katex-display').forEach(function (d) {
        var p = document.createElement('p'); p.textContent = '$$' + texOf(d) + '$$'; d.replaceWith(p);
      });
      box.querySelectorAll('.katex').forEach(function (k) { k.replaceWith('$' + texOf(k) + '$'); });
      box.querySelectorAll('.note-neighbors, .summary-figure-button, button, .asr-time, .detail-view-tabs, .ics-inline-tag, .ics-margin-note, .ics-orphan-box').forEach(function (n) { n.remove(); });
      document.body.appendChild(box);
      var text = (box.innerText || box.textContent || '').replace(/\n{3,}/g, '\n\n').trim();
      document.body.removeChild(box);
      return text;
    }

    document.addEventListener('copy', function (e) {
      if (!isActive() || !e.clipboardData) return;
      var range = readerSelection();
      if (!range) return;
      var math = selectionHasKatex(range);
      if (!math && !attachCopies) return;
      var anchor = attachCopies && opts.sideQuestion && window.ICS.annotationAnchors.extractSelectionAnchor(opts, true);
      var text = selectionText(range);
      if (attachCopies) attachSelection(anchor, true, text);
      if (!math || !text) return;
      e.clipboardData.setData('text/plain', text);
      e.preventDefault();
    });

    var api = {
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
      layout: layout,
      draftAnswer: function (readerID, text, anchor) {
        var top = (nativeScroll ? getScrollY() : 0) + readerTopOffset() + 62;
        return window.ICSAnnotations.draftAnswer(readerID, text, anchor, top);
      },
      askSelection: function (anchor) {
        var range = anchor.multiBlock && readerSelection();
        attachSelection(anchor, false, range ? selectionText(range) : null);
      },
      setQuestions: function (open, copy) {
        attachCopies = open && copy;
        if (questionsOpen === open) return;
        questionsOpen = open;
        var position = note && currentPosition();
        api.setOutlineEnabled(!open);
        reportOutline();
        if (position) openLocation({ position: position });
      },
      setOutlineEnabled: function (enabled) {
        if (!enabled) interruptRestoration();
        outlineOverride = !!enabled;
        layout();
        if (outlineOverride) onScroll();
      },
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
        tocIndicator = null;
        clearTimeout(tocArriveTimer);
        tocArriveTimer = 0;
        clearTimeout(progressFadeTimer);
        if (bar) {
          bar.style.transform = '';
          bar.classList.remove('visible', 'active');
        }
        cancelPageScroll();
        if (readerSelection()) getSelection().removeAllRanges();
        paintSelection(true);
        if (window.ICSAnnotations) window.ICSAnnotations.clear();
        note = null;
        opts = {};
        neighbors = {};
        updateNeighbors();
        // Keep Alpine-owned tabs and view templates mounted, but release
        // all reader-owned text, images and detached heading references.
        content.hidden = true;
        content.querySelectorAll('.note-kicker, .note-title, .note-meta, #prose, .appendix')
          .forEach(el => el.replaceChildren());
        content.querySelector(':scope > .print-transcript')?.remove();
        window.ICS.render.clearFigures();
        if (toc) { toc.hidden = true; toc.replaceChildren(); }
        if (tocCurrentLabel) tocCurrentLabel.textContent = '';
        if (empty) empty.hidden = false;
        layout();
        if (nativeScroll) { reportNativeMetrics(true); setScrollY(0, false); }
      },
      setScale: function (x) {
        if (nativeScroll && note && !opts.print && !restoration) {
          scaleAnchorPending = currentPosition();
        }
        document.documentElement.style.setProperty('--scale', x);
        layout();
        onScroll();
        if (nativeScroll) scheduleNativeMetrics();
      },
      enableNativeScroll: enableNativeScroll,
      setViewport: setNativeViewport,
      interruptRestoration: interruptRestoration,
      onNativeScrollStart: function () {
        interruptRestoration();
        cancelPageScroll();
        if (window.ICSAnnotations && window.ICSAnnotations.onScrollStart) {
          window.ICSAnnotations.onScrollStart();
        }
      },
      setAccent: function (name) {
        var next = VALID_ACCENTS.indexOf(name) >= 0 ? name : 'clay';
        if (next === 'clay') delete document.documentElement.dataset.accent;
        else document.documentElement.dataset.accent = next;
      },
      setTheme: function (mode) {
        if (mode === 'light' || mode === 'dark') document.documentElement.dataset.theme = mode;
        else delete document.documentElement.dataset.theme;
      },
      toggleToc: toggleToc,
      flashHeading: function (id) {
        if (!id) return;
        flashHeading(document.getElementById(id));
      },
      setAnnotations: function (items) { if (window.ICSAnnotations) window.ICSAnnotations.setAnnotations(items); },
      openAnnotationsSummary: function (items, options) { if (window.ICSAnnotations) window.ICSAnnotations.openSummary(items, options); },
      toggleAnnotationsSummary: function (items, options) { if (window.ICSAnnotations) window.ICSAnnotations.toggleSummary(items, options); },
      closeAnnotationsSummary: function () { if (window.ICSAnnotations) window.ICSAnnotations.closeSummary(); },
      toggleAnnotationsVisible: function (force) { return window.ICSAnnotations ? window.ICSAnnotations.toggleVisibility(force) : false; },
      loadAnnotationsSummaryForPrint: function (items, title) { if (window.ICSAnnotations) window.ICSAnnotations.loadSummaryForPrint(items, title); }
    };

    post({ type: 'ready' });
    return api;
  }

  window.ICSReader = { mount: mount, prettyTex: prettyTex };

  if (document.body && document.body.dataset.icsReader === 'standalone') {
    document.documentElement.classList.add('ics-reader-standalone');
    window.ICSApp = mount({ hostsTocToggle: true });
  }
})();
