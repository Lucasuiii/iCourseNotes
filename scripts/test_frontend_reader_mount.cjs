const assert = require('node:assert/strict');
const fs = require('node:fs');
const { JSDOM } = require('jsdom');
const { marked } = require('marked');
const DOMPurify = require('dompurify');

(async () => {
  const dom = new JSDOM(`<!doctype html><html><body>
    <div id="progress"></div>
    <button id="toc-toggle" type="button" hidden></button>
    <div id="reader-pane">
      <div id="page">
        <article id="content" hidden>
          <div data-reader-slot="head-extra"><div class="detail-view-tabs"><button type="button" class="tab-btn">AI 笔记</button></div></div>
          <div class="note-meta"></div>
          <div id="prose" class="prose"></div>
          <div data-reader-slot="alt-views"><div id="custom-alt-view">转录视图</div></div>
          <nav class="note-neighbors"><button type="button" data-direction="previous">上一讲</button><button type="button" data-direction="next">下一讲</button></nav>
        </article>
      </div>
      <aside id="toc" hidden></aside>
    </div>
  </body></html>`, {
    runScripts: 'outside-only',
    url: 'https://example.github.io/notes/',
    pretendToBeVisual: true,
  });
  const w = dom.window;
  let scrolledTo = null;
  Object.assign(w, {
    marked,
    DOMPurify: DOMPurify(w),
    matchMedia: () => ({ matches: false }),
    scrollTo(x, y) {
      scrolledTo = { x, y };
      w.scrollY = y;
    },
  });
  w.ResizeObserver = class { observe() {} disconnect() {} };
  w.CSS = { highlights: new Map() };
  w.Highlight = class {
    constructor() { this.ranges = []; }
    add(r) { this.ranges.push(r); }
  };
  w.Element.prototype.scrollIntoView = function () {};
  w.Range.prototype.getBoundingClientRect = () => ({ top: 180, left: 100, width: 120, height: 22, bottom: 202, right: 220 });
  w.HTMLElement.prototype.getBoundingClientRect = function () {
    return { top: 240, left: 80, width: 320, height: 26, bottom: 266, right: 400 };
  };

  const evalFile = file => w.eval(fs.readFileSync(file, 'utf8'));
  evalFile('frontend/reader/vendor/katex/katex.min.js');
  evalFile('frontend/reader/vendor/katex/auto-render.min.js');
  evalFile('frontend/reader/render.js');
  evalFile('frontend/reader/note-identity.js');
  evalFile('frontend/reader/retrieval.js');
  evalFile('frontend/reader/annotation-links.js');
  evalFile('frontend/reader/annotation-state.js');
  evalFile('frontend/reader/annotation-anchors.js');
  evalFile('frontend/reader/annotation-related.js');
  evalFile('frontend/reader/annotation-summary.js');
  evalFile('frontend/reader/annotation-editor.js');
  evalFile('frontend/reader/annotations.js');
  evalFile('frontend/reader/reader.js');

  assert.equal(typeof w.ICSReader.mount, 'function');
  assert.equal(w.ICSApp, undefined, 'Non-standalone body must not auto-mount window.ICSApp');

  const events = [];
  const positions = new Map();
  const reader = w.ICSReader.mount({
    pane: '#reader-pane',
    topOffset: () => 56,
    bottomOffset: () => 0,
    onEvent: (msg) => {
      events.push(msg);
      if (msg.type === 'position' && msg.readerID) positions.set(msg.readerID, msg.position);
    },
  });

  assert(events.some(e => e.type === 'ready'));

  const note1 = {
    id: 'd1',
    courseTitle: '随机过程',
    date: '2026-12-04',
    title: '第 1 讲',
    termLabel: '2026秋',
    summary: [
      '# 马尔可夫链',
      '',
      '## 转移概率',
      '',
      '第一段包含行内公式 $P_{ij}^{(n)} = \\sum_k P_{ik} P_{kj}^{(n-1)}$ 以及文字结束。',
      '',
      '## 极限分布',
      '',
      '$$\\pi = \\pi P, \\qquad \\sum_i \\pi_i = 1$$',
      '',
      '第二段收敛结论用于跨段选区测试。',
      '',
      '### 课程事项提醒',
      '- 本周提交作业',
    ].join('\n'),
  };

  w.webkit = {};
  reader.load({ ...note1, summary: '### 定理\n\n<div class="handout-supplement">\n\n**讲义补充 · 第 125–127 页**\n\n正文\n\n</div>' },
              { readerID: 'demo', marks: [], relatedLookup: false });
  w.document.querySelector('.handout-supplement strong').click();
  assert(events.some(e => e.type === 'handout' && e.index === 0 && e.page === 125 && e.readerID === 'demo'));
  delete w.webkit;
  reader.load(note1, { readerID: 'd1', marks: [], relatedLookup: false });

  // 1. Verify Alpine slot preservation + callout normalization
  assert(w.document.querySelector('[data-reader-slot="head-extra"] .tab-btn'));
  assert(w.document.querySelector('[data-reader-slot="alt-views"] #custom-alt-view'));
  assert(w.document.querySelector('.callout h3').textContent.includes('作业与课程事项'));
  assert.equal(w.document.querySelectorAll('#prose .katex').length, 2);

  // 2. Verify cross-paragraph selection paints CSS Highlight + .katex.selected without leaking outside #prose
  const ps = Array.from(w.document.querySelectorAll('#prose > p')).filter(p => p.textContent.trim().length > 0 && !p.querySelector('.katex-display'));
  assert.equal(ps.length, 2);
  const crossRange = w.document.createRange();
  crossRange.setStart(ps[0].firstChild, 0);
  crossRange.setEnd(ps[1].firstChild, 4);
  const sel = w.getSelection();
  sel.removeAllRanges();
  sel.addRange(crossRange);
  w.document.dispatchEvent(new w.Event('selectionchange'));
  await new Promise(res => setTimeout(res, 25));
  const hasSplit = el => el.classList.contains('split-selection');
  assert(ps.every(hasSplit));
  assert(!w.document.querySelector('html.split-selection, body.split-selection, #content.split-selection, #prose.split-selection'));
  assert(w.CSS.highlights.has('reader-selection'), 'CSS.highlights must receive reader-selection');
  assert(ps[0].querySelector('.katex').classList.contains('selected'), 'inline KaTeX inside cross range must get .selected');

  // 3. Copy event serializes LaTeX source ($...$ / $$...$$)
  let copiedText = '';
  const copyEvent = new w.Event('copy', { bubbles: true, cancelable: true });
  copyEvent.clipboardData = { setData(type, val) { if (type === 'text/plain') copiedText = val; } };
  w.document.dispatchEvent(copyEvent);
  assert(copyEvent.defaultPrevented);
  assert(copiedText.includes('$P_{ij}^{(n)}'), 'copied text must include raw LaTeX source');
  assert(!copiedText.includes('AI 笔记'), 'copied text must strip head-extra tab UI');

  // 4. Formula hover ghost hides when drag/select starts and Escape clears selection
  const katexEl = ps[0].querySelector('.katex');
  katexEl.dispatchEvent(new w.MouseEvent('mouseenter', { bubbles: true }));
  await new Promise(res => setTimeout(res, 25));
  w.document.dispatchEvent(new w.MouseEvent('mousedown', { bubbles: true }));
  const ghost = w.document.querySelector('.ics-formula-ghost');
  if (ghost) assert.equal(ghost.hidden, true, 'formula ghost must hide during mouse drag');

  // Clicking blank #page clears selection / Esc closes UI
  sel.removeAllRanges();
  w.document.dispatchEvent(new w.Event('selectionchange'));
  await new Promise(res => setTimeout(res, 25));
  assert(!w.document.querySelector('.split-selection'));
  assert(!ps[0].querySelector('.katex').classList.contains('selected'));

  // 5. Appearance controls + reading position save/restore + neighbor navigation
  reader.setScale(1.15);
  assert.equal(w.document.documentElement.style.getPropertyValue('--scale'), '1.15');
  reader.setAccent('linear');
  assert.equal(w.document.documentElement.dataset.accent, 'linear');
  reader.setAccent('clay');
  assert.equal(w.document.documentElement.dataset.accent, undefined);
  reader.setTheme('dark');
  assert.equal(w.document.documentElement.dataset.theme, 'dark');

  reader.setNeighbors({ previous: { id: 'd0', title: '第 0 讲' }, next: { id: 'd2', title: '第 2 讲' } });
  const nextBtn = w.document.querySelector('.note-neighbors button[data-direction="next"]');
  assert.equal(nextBtn.disabled, false);
  nextBtn.click();
  assert(events.some(e => e.type === 'navigate' && e.direction === 'next'));

  reader.openLocation({ noteId: 'd1', position: { heading: '极限分布', index: 2, offset: 40, fraction: 0.5 } });
  assert(scrolledTo && scrolledTo.y > 0, 'openLocation with position must scroll');

  // Switching note saves position / preserves slots
  w.dispatchEvent(new w.Event('wheel'));
  Object.defineProperty(w.document.documentElement, 'scrollHeight', { configurable: true, value: w.innerHeight + 1000 });
  w.scrollY = 250;
  w.dispatchEvent(new w.Event('scroll'));
  await new Promise(res => setTimeout(res, 220));
  const progress = w.document.getElementById('progress');
  assert.equal(progress.style.transform, 'scaleX(0.25)');
  delete w.document.documentElement.scrollHeight;
  assert(positions.has('d1'), 'scroll in reader must emit position event');

  // Regression 1: reader.clear() / reader.load() while a cross-node math selection is active must clear stale highlights.
  const activeSelRange = w.document.createRange();
  activeSelRange.setStart(ps[0].firstChild, 0);
  activeSelRange.setEnd(ps[1].firstChild, 4);
  sel.removeAllRanges();
  sel.addRange(activeSelRange);
  w.dispatchEvent(new w.MouseEvent('mouseup'));
  assert(ps.every(hasSplit));
  assert(w.CSS.highlights.has('reader-selection'));
  reader.clear();
  assert(!ps.some(hasSplit), 'clear() must clear split-selection');
  assert(!w.CSS.highlights.has('reader-selection'), 'clear() must delete reader-selection highlight');

  reader.load(note1, { readerID: 'd1' });
  const psReload = Array.from(w.document.querySelectorAll('#prose > p')).filter(p => p.textContent.trim().length > 0 && !p.querySelector('.katex-display'));
  const reloadRange = w.document.createRange();
  reloadRange.setStart(psReload[0].firstChild, 0);
  reloadRange.setEnd(psReload[1].firstChild, 4);
  sel.removeAllRanges();
  sel.addRange(reloadRange);
  w.dispatchEvent(new w.MouseEvent('mouseup'));
  assert(psReload.every(hasSplit));
  reader.load(note1, { readerID: 'd1' });
  assert(!psReload.some(hasSplit), 'load() must clear stale split-selection');
  assert(!w.CSS.highlights.has('reader-selection'), 'load() must delete stale reader-selection highlight');

  // Regression 2: cross-node formula selection must still mark .katex.selected without CSS Highlight API.
  const savedCSS = w.CSS;
  const savedHighlight = w.Highlight;
  w.CSS = {};
  w.Highlight = undefined;
  const psFallback = Array.from(w.document.querySelectorAll('#prose > p')).filter(p => p.textContent.trim().length > 0 && !p.querySelector('.katex-display'));
  const fallbackRange = w.document.createRange();
  fallbackRange.setStart(psFallback[0].firstChild, 0);
  fallbackRange.setEnd(psFallback[1].firstChild, 4);
  sel.removeAllRanges();
  sel.addRange(fallbackRange);
  w.dispatchEvent(new w.MouseEvent('mouseup'));
  assert(!w.document.querySelector('.split-selection'));
  assert(psFallback[0].querySelector('.katex').classList.contains('selected'), 'inline KaTeX must still get .selected without CSS Highlight API');
  sel.removeAllRanges();
  w.dispatchEvent(new w.MouseEvent('mouseup'));
  assert(!psFallback[0].querySelector('.katex').classList.contains('selected'));
  w.CSS = savedCSS;
  w.Highlight = savedHighlight;

  // Regression 3: repeated selectionchange via requestAnimationFrame with unchanged bounds must hit the cache.
  const psCache = Array.from(w.document.querySelectorAll('#prose > p')).filter(p => p.textContent.trim().length > 0 && !p.querySelector('.katex-display'));
  const cacheRange = w.document.createRange();
  cacheRange.setStart(psCache[0].firstChild, 0);
  cacheRange.setEnd(psCache[1].firstChild, 4);
  sel.removeAllRanges();
  sel.addRange(cacheRange);
  w.document.dispatchEvent(new w.Event('selectionchange'));
  await new Promise(res => setTimeout(res, 25));
  const firstHighlight = w.CSS.highlights.get('reader-selection');
  assert(firstHighlight, 'first selectionchange must paint reader-selection');
  w.document.dispatchEvent(new w.Event('selectionchange'));
  await new Promise(res => setTimeout(res, 25));
  assert.strictEqual(w.CSS.highlights.get('reader-selection'), firstHighlight, 'unchanged selectionchange must reuse cached highlight');

  // Both ends move back into the first paragraph, then into plain text.
  const [first, second] = psCache;
  sel.setBaseAndExtent(first.lastChild, first.lastChild.length, first.firstChild, 0);
  w.dispatchEvent(new w.MouseEvent('mouseup'));
  assert(hasSplit(first) && !hasSplit(second));
  assert(first.querySelector('.katex.selected'));
  sel.setBaseAndExtent(first.firstChild, 2, first.firstChild, 0);
  w.dispatchEvent(new w.MouseEvent('mouseup'));
  assert(!w.document.querySelector('.split-selection, .katex.selected'));
  assert(!w.CSS.highlights.has('reader-selection'));

  // Session cleanup must remove decrypted content without destroying host slots.
  reader.load({...note1, transcript: 'PRIVATE_TRANSCRIPT', ppt_pages: [{page_num: 1, text: 'PRIVATE_SLIDE'}]}, { readerID: 'd1' });
  const article = w.document.getElementById('content');
  assert(article.textContent.includes('PRIVATE_SLIDE'));
  const draft = w.document.getElementById('ics-modal-input');
  draft.value = 'PRIVATE_DRAFT';
  w.document.getElementById('ics-modal-quote').textContent = 'PRIVATE_QUOTE';
  reader.clear();
  assert.equal(progress.style.transform, '');
  assert.equal(draft.value, '');
  assert.doesNotMatch(w.document.body.textContent, /PRIVATE_|马尔可夫链|极限分布|第 1 讲/);
  assert(w.document.querySelector('[data-reader-slot="head-extra"] .tab-btn'));
  reader.load(note1, { readerID: 'd1' });
  assert(article.querySelector('#prose .katex'));
  assert(!article.hidden);
  // A block-level annotation creates anonymous blocks around bare list text in WebKit.
  reader.load({ ...note1, summary: '4. 取 $n$ 次方\n5. 极限 $x$ 正好是 **连续性定理** 的结论。' }, { readerID: 'd1' });
  const [step, result] = article.querySelectorAll('#prose ol > li');
  const margin = w.document.createElement('div');
  margin.className = 'ics-margin-note';
  margin.textContent = '关联 1';
  result.append(margin);
  const listRange = w.document.createRange();
  listRange.setStart(step, 0);
  listRange.setEndBefore(margin);
  sel.removeAllRanges();
  sel.addRange(listRange);
  w.dispatchEvent(new w.MouseEvent('mouseup'));
  assert(hasSplit(step) && hasSplit(result));
  assert(!hasSplit(step.parentElement));
  const runs = w.CSS.highlights.get('reader-selection').ranges;
  assert(runs.every(run => run.startContainer.parentElement.tagName !== 'LI'));
  assert.equal(runs.join(''), '取  次方极限  正好是 连续性定理 的结论。');
  assert.equal(article.querySelectorAll('li .katex.selected').length, 2);
  copiedText = '';
  w.document.dispatchEvent(copyEvent);
  assert(copiedText.includes('极限 $x$ 正好是 连续性定理 的结论。'));
  assert(!copiedText.includes('关联 1'));
  // The native host moves the entire document. WebKit scrollY stays at zero.
  w.scrollY = 0;
  const page = w.document.getElementById('page');
  Object.defineProperty(page, 'scrollHeight', { configurable: true, value: 3200 });
  reader.enableNativeScroll(true);
  reader.setViewport({ width: 900, height: 700, top: 0 });
  reader.load(note1, { readerID: 'd1' });
  const metrics = events.findLast(e => e.type === 'nativeMetrics');
  assert.equal(metrics.contentHeight, 3200);
  assert(metrics.headings.some(h => h.heading.includes('转移概率')));
  reader.setViewport({ width: 900, height: 700, top: 1250 });
  const position = reader.currentPosition();
  assert.equal(position.fraction, 0.5);
  reader.openLocation({ position });
  assert.equal(events.findLast(e => e.type === 'nativeScrollTo').y, 1250);
  reader.handleArrow('ArrowDown', false);
  assert.equal(events.findLast(e => e.type === 'nativeScrollBy').deltaY, 350);
  reader.enableNativeScroll(false);
  assert.equal(w.__icsNativeScroll, undefined);
  reader.openLocation({ position });
  assert.equal(scrolledTo.y, 1250);
  dom.window.close();
  console.log('Mounted reader shell, selection highlight, LaTeX copy, appearance, and position restore passed');
})().catch(e => {
  console.error(e);
  process.exitCode = 1;
});
