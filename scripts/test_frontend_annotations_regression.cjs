const assert = require('node:assert/strict');
const fs = require('node:fs');
const { JSDOM } = require('jsdom');
const { marked } = require('marked');
const DOMPurify = require('dompurify');

(async () => {
  const html = fs.readFileSync('frontend/reader/reader.html', 'utf8');
  const dom = new JSDOM(html, {
    runScripts: 'outside-only',
    url: 'file:///tmp/reader.html',
    pretendToBeVisual: true,
  });
  const w = dom.window;
  const posted = [];
  w.webkit = {
    messageHandlers: {
      ics: {
        postMessage(msg) {
          posted.push(msg);
        },
      },
    },
  };
  Object.assign(w, {
    marked,
    DOMPurify: DOMPurify(w),
    scrollTo(x, y) { w.scrollY = y; },
  });
  w.Element.prototype.scrollIntoView = function () {};
  w.CSS = { escape: s => String(s) };
  w.HTMLDialogElement.prototype.showModal = function () { this.open = true; this.setAttribute('open', ''); };
  w.HTMLDialogElement.prototype.close = function () {
    this.open = false;
    this.removeAttribute('open');
    this.dispatchEvent(new w.Event('close'));
  };
  w.Range.prototype.getBoundingClientRect = () => ({
    top: 180, left: 100, width: 120, height: 22, bottom: 202, right: 220,
  });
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

  const note = {
    id: 'd101',
    sub_id: '101',
    course_id: 'c1',
    course_title: '高等概率论',
    date: '2026-12-10',
    title: '第 10 讲',
    term_label: '2026秋',
    summary: [
      '# 鞅论基础',
      '',
      '### 停时定理',
      '',
      '设 $X_n$ 是一致可积鞅，则满足 $\\mathbb{E}[X_\\tau] = \\mathbb{E}[X_0]$ 对有界停时成立。',
      '',
      '$$M_n = X_n - X_0$$',
      '',
      '后续段落保持简洁清晰。',
    ].join('\n'),
  };

  const initialAnnotations = [
    {
      id: 'ann_fuzzy',
      lecture_key: '101',
      note_id: 'd101',
      course_id: 'c1',
      course_title: '高等概率论',
      lecture_title: '第 10 讲',
      date: '2026-12-10',
      kind: 'highlight',
      heading: '停时定理',
      quote: '一致可积 鞅，则满足',
      tag: '待复习',
      priority: 2,
      labels: ['核心', '考试'],
      note: '需要补充控制收敛说明',
      updated_at: 200,
    },
    {
      id: 'ann_orphan',
      lecture_key: '101',
      note_id: 'd101',
      course_id: 'c1',
      course_title: '高等概率论',
      lecture_title: '第 10 讲',
      date: '2026-12-10',
      kind: 'highlight',
      heading: '旧标题',
      quote: '已被重写删改的原句内容无法直接命中',
      tag: '已掌握',
      priority: 1,
      labels: ['证明'],
      note: '待重新挂接',
      updated_at: 100,
    },
    {
      id: 'ann_other_course',
      lecture_key: '202',
      note_id: 'd202',
      course_id: 'c2',
      course_title: '数值分析',
      lecture_title: '第 2 讲',
      date: '2026-12-08',
      kind: 'formula',
      heading: 'QR 分解',
      quote: 'A=QR',
      formula_tex: 'A=QR',
      tag: '待复习',
      priority: 1,
      labels: ['矩阵'],
      note: 'Householder 变换',
      updated_at: 150,
    },
  ];

  w.ICSApp.load(note, {
    readerID: 'd101',
    allAnnotations: initialAnnotations,
    relatedLookup: true,
  });

  const prose = w.document.getElementById('prose');
  // 1. Fuzzy whitespace-normalized match paints highlight and orphan box renders unmatched item
  assert.ok(prose.querySelector('[data-ann-id="ann_fuzzy"]'), 'fuzzy canonical match should paint');
  assert.ok(prose.querySelector('.ics-orphan-box [data-rebind="ann_orphan"]'), 'unmatched item appears in orphan box');
  assert.ok(w.document.querySelector('.ics-meta-ann-btn').textContent.includes('2 条个人标记'));

  // 2. Selection spanning prose + inline KaTeX extracts canonical quote & shows toolbar
  const p = Array.from(prose.querySelectorAll('p')).find(el => el.textContent.includes('对有界停时成立'));
  const firstText = Array.from(p.childNodes).find(n => n.nodeType === 3 && n.data.includes('设'));
  const lastText = Array.from(p.childNodes).find(n => n.nodeType === 3 && n.data.includes('对有界停时成立'));
  const range = w.document.createRange();
  range.setStart(firstText, 0);
  range.setEnd(lastText, 5);
  w.getSelection().removeAllRanges();
  w.getSelection().addRange(range);
  p.dispatchEvent(new w.MouseEvent('mouseup', { bubbles: true }));
  await new Promise(r => setTimeout(r, 30));

  const selBar = w.document.querySelector('.ics-float-pill');
  assert.equal(selBar.hidden, false, 'selection bar opens for mixed text+inline KaTeX');
  selBar.querySelector('[data-act="note"]').click();

  // 3. Modal validation (>8000 chars keeps dialog open & preserves text; >5 labels blocked)
  const dialog = w.document.querySelector('dialog.ics-ann-dialog');
  assert.equal(dialog.open, true);
  const modalInput = w.document.getElementById('ics-modal-input');
  const form = dialog.querySelector('form');
  modalInput.value = '超'.repeat(8001);
  modalInput.dispatchEvent(new w.Event('input', { bubbles: true }));
  form.dispatchEvent(new w.Event('submit', { bubbles: true, cancelable: true }));
  assert.equal(dialog.open, true, 'over-length note keeps dialog open');
  assert.equal(modalInput.value.length, 8001, 'over-length input is preserved');
  assert.equal(w.document.getElementById('ics-modal-error').hidden, false);

  modalInput.value = '混合 $X_n$ 的理解';
  modalInput.dispatchEvent(new w.Event('input', { bubbles: true }));
  const labelsInput = w.document.getElementById('ics-labels');
  labelsInput.value = '#a #b #c #d #e #f';
  form.dispatchEvent(new w.Event('submit', { bubbles: true, cancelable: true }));
  assert.equal(dialog.open, true, 'too many labels keeps dialog open');

  labelsInput.value = '#鞅 #停时';
  dialog.querySelector('[data-rank="2"]').click();
  w.document.getElementById('ics-modal-tags').value = '待复习';
  w.document.getElementById('ics-modal-tags').dispatchEvent(new w.Event('change'));
  form.dispatchEvent(new w.Event('submit', { bubbles: true, cancelable: true }));
  assert.equal(dialog.open, false);

  const upserts = posted.filter(m => m.type === 'annotationUpsert');
  assert.equal(upserts.length, 1);
  assert.ok(upserts[0].item.quote.includes('$X_n$'), 'canonical quote preserves inline TeX');
  assert.deepEqual(Array.from(upserts[0].item.labels), ['鞅', '停时']);
  assert.equal(upserts[0].item.priority, 2);

  // 4. Orphan rebind to display formula
  prose.querySelector('[data-rebind="ann_orphan"]').click();
  assert.equal(w.document.querySelector('.ics-rebind-toast').hidden, false);
  const disp = prose.querySelector('.katex-display');
  disp.click();
  assert.equal(w.document.querySelector('.ics-rebind-toast').hidden, true);
  const rebound = posted.filter(m => m.type === 'annotationUpsert').at(-1).item;
  assert.equal(rebound.id, 'ann_orphan');
  assert.equal(rebound.kind, 'formula');
  assert.ok(rebound.formula_tex.includes('M_n'));
  assert.equal(prose.querySelector('.ics-orphan-box'), null, 'rebound item leaves orphan box');

  // 5. Clicking highlight opens popover -> quick rank toggle & delete
  const hlMark = prose.querySelector('[data-ann-id="ann_fuzzy"]');
  hlMark.click();
  const popovers = Array.from(w.document.querySelectorAll('.ics-float-pill'));
  const popover = popovers.find(el => el !== selBar);
  assert.equal(popover.hidden, false);
  popover.querySelector('[data-ptag="已掌握"]').click();
  assert.equal(posted.filter(m => m.type === 'annotationUpsert').at(-1).item.tag, '已掌握');

  // 6. M key toggles immersive visibility
  w.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'm', bubbles: true }));
  assert.equal(w.document.documentElement.classList.contains('hide-annotations'), true);
  assert.deepEqual(JSON.parse(JSON.stringify(posted.at(-1))), { type: 'annotationsVisibility', hidden: true });
  w.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'm', bubbles: true }));
  assert.equal(w.document.documentElement.classList.contains('hide-annotations'), false);

  // 7. Summary view filtering by course, label, rank, query and print readiness
  w.ICSAnnotations.openSummary(null, { course: 'ALL' });
  const summary = w.document.getElementById('ics-annotation-summary');
  assert.equal(summary.hidden, false);
  assert.equal(summary.querySelectorAll('.ics-sum-card').length, 4);

  const courseSel = w.document.getElementById('ics-sum-course');
  courseSel.value = '数值分析';
  courseSel.dispatchEvent(new w.Event('change'));
  assert.equal(summary.querySelectorAll('.ics-sum-card').length, 1);
  assert.equal(summary.querySelector('.ics-sum-card').dataset.sid, 'ann_other_course');

  courseSel.value = 'ALL';
  courseSel.dispatchEvent(new w.Event('change'));
  const labelSel = w.document.getElementById('ics-sum-label');
  labelSel.value = '鞅';
  labelSel.dispatchEvent(new w.Event('change'));
  assert.equal(summary.querySelectorAll('.ics-sum-card').length, 1);

  w.ICSAnnotations.closeSummary();
  assert.equal(summary.hidden, true);
  assert.equal(w.document.getElementById('content').hidden, false);

  posted.length = 0;
  w.ICSAnnotations.loadSummaryForPrint(initialAnnotations, '数值分析');
  assert.ok(posted.some(m => m.type === 'printReady'), 'print summary notifies host printReady');

  // 8. Source isolation: data:42 vs g42 / l42 / archive / legacy (both directions) & global store retention
  // Keep anchors disjoint so highlight overlap cannot mask a source mismatch.
  const shared = [
    ['ann_d42', 'data:42', '一致可积鞅'],
    ['ann_l42', 'l42', '有界停时成立'],
    ['ann_g42', 'g42', '后续段落'],
    ['ann_arch', 'aarchive-42', '保持'],
    ['ann_legacy', '', '简洁清晰'],
  ].map(([id, note_id, quote], i) => ({
    id, note_id, quote, lecture_key: '42', course_id: 'c1', course_title: '高等概率论',
    heading: '停时定理', tag: '', priority: 0, labels: [], note: '', updated_at: i + 1,
  }));
  const note42 = { ...note, id: 'data:42', sub_id: '42' };

  assert.equal(w.ICS.noteIdentity.matchesAnnotation(shared[0], note42, 'data:42'), true);
  assert.equal(w.ICS.noteIdentity.matchesAnnotation(shared[1], note42, 'data:42'), true);
  assert.equal(w.ICS.noteIdentity.matchesAnnotation(shared[2], note42, 'data:42'), false);
  assert.equal(w.ICS.noteIdentity.matchesAnnotation(shared[3], note42, 'data:42'), false);
  assert.equal(w.ICS.noteIdentity.matchesAnnotation(shared[4], note42, 'data:42'), true);

  assert.equal(w.ICS.noteIdentity.matchesAnnotation(shared[0], { id: 'g42', sub_id: '42' }, 'g42'), false);
  assert.equal(w.ICS.noteIdentity.matchesAnnotation(shared[1], { id: 'g42', sub_id: '42' }, 'g42'), false);
  assert.equal(w.ICS.noteIdentity.matchesAnnotation(shared[2], { id: 'g42', sub_id: '42' }, 'g42'), true);
  assert.equal(w.ICS.noteIdentity.matchesAnnotation(shared[4], { id: 'g42', sub_id: '42' }, 'g42'), true);

  // Explicit annotations option in onNoteRendered / setNoteContext filters out g42 & archive while keeping allItems
  w.ICSApp.load(note42, { readerID: 'data:42', allAnnotations: shared, annotations: shared, relatedLookup: true });
  assert.ok(prose.querySelector('[data-ann-id="ann_d42"]'), 'data:42 reader shows data:42 annotation');
  assert.ok(prose.querySelector('[data-ann-id="ann_l42"]'), 'data:42 reader shows l42 annotation');
  assert.ok(prose.querySelector('[data-ann-id="ann_legacy"]'), 'data:42 reader preserves legacy annotation without note_id');
  assert.equal(prose.querySelector('[data-ann-id="ann_g42"]'), null, 'data:42 reader hides g42 annotation');
  assert.equal(prose.querySelector('[data-ann-id="ann_arch"]'), null, 'data:42 reader hides archive annotation');
  assert.ok(w.document.querySelector('.ics-meta-ann-btn').textContent.includes('3 条个人标记'));

  // Clicking g42 in summary while reading data:42 posts openAnnotationTarget
  posted.length = 0;
  w.ICSAnnotations.openSummary(null, { course: 'ALL' });
  assert.equal(summary.querySelectorAll('.ics-sum-card').length, 5, 'global summary retains all 5 records');
  summary.querySelector('[data-sid="ann_g42"]').click();
  assert.ok(posted.some(m => m.type === 'openAnnotationTarget' && m.annotationId === 'ann_g42'));
  w.ICSAnnotations.closeSummary();

  // Reverse direction: g42 reader shows only g42 + legacy, retains all 5 in global summary
  w.ICSApp.load({ ...note42, id: 'g42' }, { readerID: 'g42', allAnnotations: shared, relatedLookup: true });
  assert.equal(prose.querySelector('[data-ann-id="ann_d42"]'), null, 'g42 reader hides data:42 annotation');
  assert.equal(prose.querySelector('[data-ann-id="ann_l42"]'), null, 'g42 reader hides l42 annotation');
  assert.ok(prose.querySelector('[data-ann-id="ann_g42"]'), 'g42 reader shows g42 annotation');
  assert.ok(prose.querySelector('[data-ann-id="ann_legacy"]'), 'g42 reader preserves legacy annotation');
  assert.ok(w.document.querySelector('.ics-meta-ann-btn').textContent.includes('2 条个人标记'));
  w.ICSAnnotations.openSummary(null, { course: 'ALL' });
  assert.equal(summary.querySelectorAll('.ics-sum-card').length, 5, 'g42 reader summary still retains all 5 records');
  w.ICSAnnotations.closeSummary();

  dom.window.close();
  console.log('Annotations selection, reanchor, rebind, validation, visibility and summary filters passed.');
})().catch(err => { console.error(err); process.exitCode = 1; });
