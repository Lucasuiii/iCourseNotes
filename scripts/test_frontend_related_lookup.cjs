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
  let scrolledTo = null;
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
    scrollTo(x, y) {
      scrolledTo = { x, y };
      w.scrollY = y;
    },
  });
  w.Element.prototype.scrollIntoView = function () {};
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

  const note1 = {
    id: 'd1',
    sub_id: '1',
    course_id: 'c1',
    course_title: '概率论（合成）',
    date: '2026-12-04',
    title: '第9讲',
    term_label: '2026秋',
    summary: [
      '# 一致可积',
      '',
      '### 定义',
      '',
      '随机变量族一致可积是指尾部积分一致趋于零，参见定理 $\\sup_n E[|X_n|] < \\infty$。',
      '',
      '$$\\sup_n \\mathbb{E}[|X_n| \\mathbf{1}_{\\{|X_n|>M\\}}] \\to 0$$',
      '',
      '### 例题',
      '',
      '第一道例题讨论一致可积。',
      '',
      '### 例题',
      '',
      '第二道例题讨论独立同分布目标锚点。',
    ].join('\n'),
  };

  const annotations = [
    {
      id: 'ann_self',
      lecture_key: '1',
      note_id: 'd1',
      course_id: 'c1',
      course_title: '概率论（合成）',
      date: '2026-12-04',
      kind: 'highlight',
      heading: '定义',
      quote: '随机变量族一致可积',
      note: '自身批注应过滤',
      priority: 1,
    },
    {
      id: 'ann_other',
      lecture_key: '2',
      note_id: 'd2',
      course_id: 'c1',
      course_title: '概率论（合成）',
      date: '2026-11-27',
      kind: 'highlight',
      heading: 'Vitali 条件',
      quote: '一致可积与依概率收敛',
      note: '<script>alert(1)</script>关联笔记',
      priority: 2,
    },
    {
      id: 'ann_deleted',
      lecture_key: '3',
      note_id: 'd3',
      course_id: 'c1',
      course_title: '概率论（合成）',
      date: '2026-11-20',
      kind: 'highlight',
      heading: '已删',
      quote: '一致可积已删除',
      deleted_at: 100,
    },
  ];

  annotations.push(
    { ...annotations[1], id: 'sameCourse', lecture_key:'4', note_id:'d4' },
    { ...annotations[1], id: 'anotherCourse', course_id: 'c99', note: '同名异课' },
    { ...annotations[1], id: 'anotherTerm', term_label: '2025秋', note: '同名异学期' }
  );

  // 1. Without relatedLookup capability (Windows / Pages): button stays hidden.
  w.ICSApp.load(note1, { readerID: 'd1', allAnnotations: annotations });
  const prose = w.document.getElementById('prose');
  const firstP = prose.querySelector('p');
  const textNode = Array.from(firstP.childNodes).find(n => n.nodeType === 3 && n.data.includes('是指尾部积分一致趋于零'));
  const r1 = w.document.createRange();
  r1.setStart(textNode, textNode.data.indexOf('是指尾部积分一致趋于零'));
  r1.setEnd(textNode, textNode.data.indexOf('是指尾部积分一致趋于零') + 11);
  w.getSelection().removeAllRanges();
  w.getSelection().addRange(r1);
  w.document.dispatchEvent(new w.MouseEvent('mouseup', { bubbles: true }));
  await new Promise(res => setTimeout(res, 25));
  const relBtn = w.document.querySelector('[data-act="related"]');
  assert(relBtn, 'selection bar must include related button');
  assert.equal(relBtn.hidden, true, 'Windows/Pages without relatedLookup must hide entry');

  // 2. With Mac relatedLookup: true -> text selection triggers lookupRelated.
  w.ICSApp.load(note1, { readerID: 'd1', allAnnotations: annotations, relatedLookup: true });
  const p2 = w.document.querySelector('#prose p');
  const leaf2 = Array.from(p2.childNodes).find(n => n.nodeType === 3 && n.data.includes('是指尾部积分一致趋于零'));
  const r2 = w.document.createRange();
  r2.setStart(leaf2, leaf2.data.indexOf('是指尾部积分一致趋于零'));
  r2.setEnd(leaf2, leaf2.data.indexOf('是指尾部积分一致趋于零') + 11);
  w.getSelection().removeAllRanges();
  w.getSelection().addRange(r2);
  w.document.dispatchEvent(new w.MouseEvent('mouseup', { bubbles: true }));
  await new Promise(res => setTimeout(res, 25));
  assert.equal(relBtn.hidden, false, 'Mac host must show related lookup button');

  const toolbar = relBtn.parentElement;
  const mouse = (target,type,options={})=>target.dispatchEvent(new w.MouseEvent(type,{bubbles:true,detail:1,...options}));
  const selectText = () => {
    w.getSelection().removeAllRanges();
    w.getSelection().addRange(r2.cloneRange());
    mouse(p2,'mouseup');
  };
  const tick = () => new Promise(resolve=>setTimeout(resolve,30));
  const escape = () => w.dispatchEvent(new w.KeyboardEvent('keydown',{key:'Escape',bubbles:true}));
  assert(!toolbar.hidden);
  escape();
  assert(w.getSelection().isCollapsed && toolbar.hidden,'Escape must clear both selection and toolbar');
  selectText();
  escape();
  await tick();
  assert(toolbar.hidden,'late mouseup must not reopen dismissed toolbar');
  selectText();
  await tick();
  mouse(w.document.body,'mousedown');
  mouse(w.document.body,'mouseup');
  await tick();
  assert(w.getSelection().isCollapsed && toolbar.hidden,'clicking the gutter clears stale selection');
  selectText();
  await tick();
  mouse(p2,'mousedown',{shiftKey:true});
  assert(!w.getSelection().isCollapsed,'shift extension preserves the native range');
  w.getSelection().removeAllRanges();
  w.document.dispatchEvent(new w.Event('selectionchange'));
  assert(toolbar.hidden);

  // A drag across paragraphs paints only text runs and one box per formula.
  w.CSS = {highlights: new Map(), escape: s => s};
  w.Highlight = Set;
  const multi = r2.cloneRange();
  multi.setEndAfter(w.document.querySelector('#prose .katex-display'));
  w.getSelection().addRange(multi);
  mouse(p2,'mouseup');
  const runs = [...w.CSS.highlights.get('reader-selection')];
  assert(runs.length && runs.every(r=>r.startContainer === r.endContainer &&
    !r.startContainer.parentElement.closest('.katex')));
  assert.equal(w.document.querySelectorAll('.katex.selected').length, 2);
  mouse(w.document.querySelector('.katex-display'),'mousemove');
  assert(w.document.querySelector('.ics-formula-ghost').hidden);
  escape();
  await tick();
  assert(!w.CSS.highlights.has('reader-selection'));
  assert(!w.document.querySelector('.katex.selected, .split-selection'));
  selectText();
  await tick();
  posted.length = 0;
  relBtn.click();
  const lookupMsg1 = posted.find(m => m.type === 'lookupRelated');
  assert(lookupMsg1, 'clicking button must post lookupRelated');
  assert.equal(lookupMsg1.sourceNoteId, 'd1');
  assert.equal(lookupMsg1.scope, 'course');
  assert.equal(posted.filter(m => m.type === 'annotationUpsert' || m.type === 'annotationDelete').length, 0);

  // 3. Fast consecutive query: stale requestId_1 response is ignored.
  const disp = w.document.querySelector('#prose .katex-display');
  assert(disp, 'display formula must exist');
  const rMath = w.document.createRange();
  rMath.selectNodeContents(disp);
  w.getSelection().removeAllRanges();
  w.getSelection().addRange(rMath);
  w.document.dispatchEvent(new w.MouseEvent('mouseup', { bubbles: true }));
  await new Promise(res => setTimeout(res, 25));
  assert.equal(w.document.querySelector('[data-act="hl"]').hidden, true, 'formula-only selection hides highlight button');
  assert.equal(relBtn.hidden, false);
  relBtn.click();
  const lookupMsg2 = posted.filter(m => m.type === 'lookupRelated')[1];
  assert(lookupMsg2 && lookupMsg2.requestId !== lookupMsg1.requestId);
  assert(lookupMsg2.query.includes('\\sup_n'));

  // Deliver stale response for request 1 -> ignored!
  w.ICSApp.receiveRelatedResults({
    requestId: lookupMsg1.requestId,
    sourceNoteId: 'd1',
    ok: true,
    notes: [{ noteId: 'd999', courseTitle: 'Stale', date: '2026-01-01', heading: 'Stale', excerpt: 'Stale', anchor: 'Stale', sameLecture: false }],
  });
  const pop = w.document.querySelector('.ics-related-popover');
  assert(!pop.textContent.includes('Stale'), 'stale response must be ignored');

  // Deliver current response for request 2 -> rendered safely!
  w.ICSApp.receiveRelatedResults({
    requestId: lookupMsg2.requestId,
    sourceNoteId: 'd1',
    ok: true,
    notes: [{
      noteId: 'd1',
      courseTitle: '概率论（合成）',
      date: '2026-12-04',
      heading: '例题',
      excerpt: '<img src=x onerror=alert(1)> $x^2$ 第二道例题讨论独立同分布目标锚点',
      anchor: '第二道例题讨论独立同分布目标锚点',
      sameLecture: true,
    }],
  });
  assert.equal(pop.hidden, false);
  assert(!pop.querySelector('script') && !pop.querySelector('img'), 'untrusted HTML must render as plain text');
  assert(pop.querySelector('.ics-related-excerpt .katex'));
  assert(pop.textContent.includes('本讲其他段落'), 'same-lecture hit must be labeled');

  // Click note result -> openRelatedTarget with returnPosition and zero annotation writes.
  posted.length = 0;
  pop.querySelector('.ics-related-item').click();
  const openTarget = posted.find(m => m.type === 'openRelatedTarget');
  assert(openTarget && openTarget.noteId === 'd1');
  assert.equal(openTarget.anchor, '第二道例题讨论独立同分布目标锚点');
  assert(openTarget.returnPosition && typeof openTarget.returnPosition.fraction === 'number');

  // 4. Empty result & self-hit annotation exclusion, plus Esc dismiss.
  const markLeaf = w.document.querySelector('#prose p mark')?.firstChild || leaf2;
  const rSelf = w.document.createRange();
  rSelf.selectNodeContents(markLeaf);
  w.getSelection().removeAllRanges();
  w.getSelection().addRange(rSelf);
  w.document.dispatchEvent(new w.MouseEvent('mouseup', { bubbles: true }));
  await new Promise(res => setTimeout(res, 25));
  posted.length = 0;
  relBtn.click();
  const lookupMsg3 = posted.find(m => m.type === 'lookupRelated');
  w.ICSApp.receiveRelatedResults({ requestId: lookupMsg3.requestId, sourceNoteId: 'd1', ok: true, notes: [] });
  // Self-hit and deleted annotations excluded; cross-lecture annotation rendered safely.
  assert(!pop.textContent.includes('同名异课'));
  assert(!pop.textContent.includes('同名异学期'));
  assert(!pop.textContent.includes('自身批注应过滤'));
  assert(!pop.textContent.includes('一致可积已删除'));
  assert(pop.textContent.includes('<script>alert(1)</script>关联笔记'));

  // Test error state + Esc close
  w.ICSApp.receiveRelatedResults({ requestId: lookupMsg3.requestId, sourceNoteId: 'd1', ok: false, message: '网络断开测试', notes: [] });
  assert(pop.textContent.includes('网络断开测试'));
  w.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
  assert.equal(pop.hidden, true, 'Escape must dismiss popover');

  // 5. Jump highlight + heading fallback toast + return position restoration
  w.ICSApp.openLocation({ noteId: 'd1', query: '第二道例题讨论独立同分布目标锚点', heading: '例题' });
  const hitEl = w.document.querySelector('.search-hit');
  assert(hitEl && hitEl.textContent.includes('第二道例题'));
  assert(hitEl.classList.contains('ics-flash-hit'));

  w.ICSApp.openLocation({ noteId: 'd1', query: '不存在的段落句子XYZ', heading: '例题' });
  const toast = w.document.querySelector('.ics-mini-toast');
  assert(!w.document.querySelector('.search-hit'), 'ambiguous fallback must not pick an arbitrary section');
  assert(toast.textContent.includes('未能'));
  w.ICSApp.openLocation({ noteId: 'd1', query: '第一道例题讨论一致可积', heading: '定义' });
  assert.equal(w.document.querySelector('.search-hit').textContent, '定义');
  assert(toast && !toast.hidden && toast.textContent.includes('已定位到对应章节'));

  w.ICSApp.openLocation({ noteId: 'd1', position: { heading: '定义', index: 1, offset: 120, fraction: 0.4 } });
  assert(scrolledTo && scrolledTo.y > 0);

  // 6. Switching notes closes popover and discards stale responses
  w.getSelection().removeAllRanges();
  w.getSelection().addRange(r2);
  w.document.dispatchEvent(new w.MouseEvent('mouseup', { bubbles: true }));
  await new Promise(res => setTimeout(res, 25));
  posted.length = 0;
  relBtn.click();
  const lookupMsg4 = posted.find(m => m.type === 'lookupRelated');
  w.ICSApp.load({ ...note1, id: 'd2', sub_id: '2', summary: '# 另一堂课\n\n内容' }, { readerID: 'd2', relatedLookup: true });
  assert.equal(pop.hidden, true);
  w.ICSApp.receiveRelatedResults({ requestId: lookupMsg4.requestId, sourceNoteId: 'd1', ok: true, notes: [{ noteId: 'd1', courseTitle: 'Cross', date: '', heading: '', excerpt: 'Cross', anchor: 'Cross', sameLecture: false }] });
  assert.equal(pop.hidden, true, 'cross-note stale response must stay hidden');

  // Editor recommendations, explicit linking, navigation and unlinking.
  w.HTMLDialogElement.prototype.showModal = function(){ this.open = true; };
  w.HTMLDialogElement.prototype.close = function(){ this.open = false; this.dispatchEvent(new w.Event('close')); };
  w.ICSApp.load(note1, {readerID:'d1', allAnnotations:annotations, relatedLookup:true});
  const $ = sel => w.document.querySelector(sel);
  const edit = () => [...w.document.querySelectorAll('.ics-margin-btn')].find(el => el.textContent === '编辑').click();
  posted.length = 0;
  edit();
  $('.ics-add-link').click();
  await new Promise(resolve => setTimeout(resolve, 260));
  const rank = posted.find(m => m.annotationsOnly);
  assert.deepEqual(Array.from(rank.annotationIds).sort(), ['ann_other','sameCourse']);
  assert(!$('.ics-link-results').textContent.includes('同名异课'));
  const reversed = rank.annotationIds.slice().reverse();
  w.ICSApp.receiveRelatedResults({requestId:rank.requestId, sourceNoteId:'d1', ok:true, annotationIds:reversed});
  assert.equal($('.ics-link-results button').dataset.linkId,reversed[0]);
  $('[data-mode="notes"]').click();
  await new Promise(resolve => setTimeout(resolve, 260));
  const lookup = posted.at(-1);
  assert.equal(lookup.scope, 'course');
  w.ICSApp.receiveRelatedResults({requestId:lookup.requestId,sourceNoteId:'d1',ok:true,
    notes:[{noteId:'d8',courseTitle:'别的课程',anchor:'错误关联'}, {noteId:'d2',courseTitle:note1.course_title,date:'2026-10-01',heading:'定义',anchor:'原文锚点',excerpt:'<script>摘录</script> $x^2$'}]});
  assert.equal(w.document.querySelectorAll('.ics-link-results button').length,1);
  assert(!$('.ics-link-results script'));
  assert($('.ics-link-results .katex'));
  $('.ics-link-results button').click();
  assert(!posted.some(m => m.type === 'annotationUpsert'));
  $('dialog form').requestSubmit();
  assert.equal(posted.find(m => m.type === 'annotationUpsert').item.passages[0].anchor,'原文锚点');
  assert($('.ics-links').open, 'saved passage opens immediately');
  $('.ics-links summary').click();
  assert(!$('.ics-links').open, 'manual collapse still works');
  $('.ics-links summary').click();
  assert($('.ics-links').open);
  $('.ics-links button').click();
  assert(posted.some(m => m.type === 'openRelatedTarget' && m.noteId === 'data:2' && m.anchor === '原文锚点'));
  edit();
  $('.ics-chosen button').click();
  $('dialog form').requestSubmit();
  assert.equal(posted.filter(m => m.type === 'annotationUpsert').at(-1).item.passages.length, 0);

  // Mixed paragraph/list item containing both prose and display math without blank lines
  // must remain annotatable while keeping display-formula-only selection formulaOnly.
  const mixedNote = {
    ...note1,
    id: 'd_mixed',
    sub_id: '99',
    summary: [
      '# 母函数',
      '',
      '前文说明 $a_0=1$',
      '$$g_\\xi(t)=\\sum_{k=0}^\\infty p_k t^k.$$',
      '因为 $\\sum_{k=0}^\\infty p_k = 1$，该幂级数至少在单位圆 $|t| \\le 1$ 上绝对收敛，且在 $|t| < 1$ 内无穷次可微。',
      '',
      '1. **数学期望**：对母函数求导得',
      '   $$\\mathbb{E}\\xi = g_\\xi\'(1).$$',
      '   由此直接算出均值。',
    ].join('\n'),
  };
  w.ICSApp.load(mixedNote, { readerID: 'd_mixed', allAnnotations: [], relatedLookup: true });
  function textContaining(block, phrase) {
    const walker = w.document.createTreeWalker(block, w.NodeFilter.SHOW_TEXT);
    for (let node; (node = walker.nextNode());) {
      if (node.data.includes(phrase)) return node;
    }
  }
  const mixedP = w.document.querySelector('#prose p');
  const mixedDisp = mixedP.querySelector('.katex-display');
  assert(mixedDisp, 'mixed paragraph must contain inline display math');
  const mixedTail = textContaining(mixedP, '该幂级数至少在单位圆');
  assert(mixedTail, 'prose tail after display math must share the same paragraph');
  const rMixed = w.document.createRange();
  rMixed.setStart(mixedTail, mixedTail.data.indexOf('该幂级数至少在单位圆'));
  rMixed.setEnd(mixedTail, mixedTail.data.indexOf('该幂级数至少在单位圆') + 10);
  w.getSelection().removeAllRanges();
  w.getSelection().addRange(rMixed);
  mouse(mixedP, 'mouseup');
  await tick();
  assert.equal(toolbar.hidden, false, 'mixed paragraph prose selection must show toolbar');
  assert.equal($('[data-act="hl"]').hidden, false, 'mixed paragraph prose must allow highlight');
  assert.equal($('[data-act="note"]').hidden, false, 'mixed paragraph prose must allow annotation');
  $('[data-act="note"]').click();
  $('#ics-modal-input').value = '单位圆内可逐项求导';
  $('dialog form').requestSubmit();
  assert(w.document.querySelector('#prose mark.ics-user-hl'), 'mixed paragraph must paint highlight');
  assert(w.document.querySelector('#prose .ics-margin-note')?.textContent.includes('单位圆内可逐项求导'), 'mixed paragraph must paint margin note');

  const rMixedDisp = w.document.createRange();
  rMixedDisp.selectNodeContents(mixedDisp);
  w.getSelection().removeAllRanges();
  w.getSelection().addRange(rMixedDisp);
  mouse(mixedDisp, 'mouseup');
  await tick();
  assert.equal(toolbar.hidden, false, 'display formula inside mixed paragraph must show toolbar');
  assert.equal($('[data-act="hl"]').hidden, true, 'display formula inside mixed paragraph remains formula-only');
  assert.equal($('[data-act="related"]').hidden, false, 'display formula inside mixed paragraph supports related lookup');

  const mixedLi = w.document.querySelector('#prose li');
  assert(mixedLi.querySelector('.katex-display'), 'mixed list item must contain display math');
  const liTail = textContaining(mixedLi, '由此直接算出均值');
  const rLi = w.document.createRange();
  rLi.setStart(liTail, liTail.data.indexOf('由此直接算出均值'));
  rLi.setEnd(liTail, liTail.data.indexOf('由此直接算出均值') + 8);
  w.getSelection().removeAllRanges();
  w.getSelection().addRange(rLi);
  mouse(mixedLi, 'mouseup');
  await tick();
  assert.equal($('[data-act="hl"]').hidden, false, 'mixed list item prose must allow highlight');
  $('[data-act="hl"]').click();
  assert(mixedLi.querySelector('mark.ics-user-hl'), 'mixed list item must paint highlight');

  dom.window.close();
  console.log('Stage 3 related lookup, capability gate, anti-race, fallback & return passed');
})().catch(e => {
  console.error(e);
  process.exitCode = 1;
});
