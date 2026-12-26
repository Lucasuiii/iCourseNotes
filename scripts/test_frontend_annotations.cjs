const assert = require('node:assert/strict');
const fs = require('node:fs');
const {execFileSync} = require('node:child_process');
const {JSDOM} = require('jsdom');
const {webcrypto} = require('node:crypto');
const {marked} = require('marked');
const DOMPurify = require('dompurify');

(async () => {
  const dom = new JSDOM('<!doctype html><div id="page"><article id="content"><div class="note-meta"></div><div id="prose" class="prose"></div></article></div>',
    {runScripts:'outside-only',url:'https://example.github.io/notes/',pretendToBeVisual:true});
  const w = dom.window;
  Object.defineProperty(w,'crypto',{value:webcrypto});
  Object.assign(w,{TextDecoder,TextEncoder,marked,DOMPurify:DOMPurify(w),scrollTo(){}});
  const js = file => w.eval(fs.readFileSync(file,'utf8'));
  for (const file of ['katex.min','auto-render.min']) js('frontend/reader/vendor/katex/'+file+'.js');
  for (const file of ['note-identity','retrieval','render','annotation-links','annotation-state','annotation-anchors','annotation-related','annotation-summary','annotation-editor','annotations']) js('frontend/reader/'+file+'.js');
  for (const file of ['crypto','github','db','export','annotation-sync','web-marks']) js('frontend/js/'+file+'.js');
  const {annotationSync:api,webMarks:marks} = w.ICS;
  const key = 'annotation-interop-only-fake-key-0123456789';
  const py = (source,input='') => execFileSync(process.env.PYTHON || 'python3',['-c',
    'import base64,sys,json\nfrom scripts.local_history.annotation_sync import encode,decode\nkey='+JSON.stringify(key)+'\n'+source],{input,encoding:'utf8'}).trim();
  {
    const id = w.ICS.noteIdentity;
    const legacy = 'local:local-latest-101-202-20261226';
    assert.equal(id.matchesAnnotation({lecture_key:legacy},{id:legacy}),true);
    assert.equal(id.matchesAnnotation({lecture_key:legacy},{id:'local:202'}),false);
    const cases = [
      {note:{id:'d42'},expected:'42'},
      {note:{id:'l42'},expected:'42'},
      {note:{id:'g42'},expected:'42'},
      {note:{id:'aarchive-7'},expected:'archive-7'},
      {note:{id:'data:42'},expected:'42'},
      {note:{id:'external:42'},expected:'42'},
      {note:{id:'archive:archive-7'},expected:'archive-7'},
      {note:{id:'mac-local:42'},expected:'42'},
      {note:{id:'mac-local:draft'},expected:'mac-local:draft'},
      {note:{id:'mac-local: 42'},expected:'mac-local: 42'},
      {note:{id:'mac-local:٢'},expected:'mac-local:٢'},
      {note:{id:'local:7'},expected:'local:7'},
      {note:{id:'local:local-latest-101-202-20261226'},expected:'202'},
      {note:{id:'local: local-latest-101-202-20261226'},expected:'202'},
      {note:{id:'local:local-latest-101-202-'},expected:'202'},
      {note:{id:'local:local-latest-101-202'},expected:'local:local-latest-101-202'},
      {note:{id:'local:local-latest-abc-202-123'},expected:'local:local-latest-abc-202-123'},
      {note:{id:'local:local-latest-101-٢-20261226'},expected:'local:local-latest-101-٢-20261226'},
      {note:{id:'mac-local:42',sub_id:'99'},expected:'99'},
      {note:{id:'local:local-latest-101-202-20261226',sub_id:'88'},expected:'88'},
      {note:{id:'g42',sub_id:'77'},expected:'77'},
      {note:{id:'aarchive-7',sub_id:'66'},expected:'66'},
      {note:{id:'local:7',sub_id:'55'},expected:'55'},
    ];
    const pyKeys = JSON.parse(py(
      'from scripts.local_history.annotations import canonical_lecture_key\n' +
      'cases=json.loads(sys.stdin.read())\n' +
      'print(json.dumps([canonical_lecture_key(sub_id=c.get("sub_id"),note_id=c.get("id")) for c in cases]))',
      JSON.stringify(cases.map(c => c.note))));
    assert.deepEqual(cases.map(c => id.lectureKeyOf(c.note)), cases.map(c => c.expected));
    assert.deepEqual(pyKeys, cases.map(c => c.expected));
    assert.equal(id.lectureKeyOf({},'local:local-latest-101-202-20261226'),'202');
    assert.equal(id.canonical('l42'),'mac-local:42');
    assert.equal(id.published('l42'),'42');
    assert.equal(id.published('mac-local:42'),'42');
    assert.equal(id.canonical('local:7'),'local:7');
    assert.equal(id.published('local:7'),'');
    assert.equal(id.canonical('local:local-latest-101-202-20261226'),'local:local-latest-101-202-20261226');
    assert.equal(id.published('local:local-latest-101-202-20261226'),'');
    assert.equal(id.isIsolated('external:42'),true);
    assert.equal(id.isIsolated('g42'),true);
    assert.equal(id.isIsolated('archive:archive-7'),true);
    assert.equal(id.isIsolated('aarchive-7'),true);
    assert.equal(id.isIsolated('mac-local:42'),false);
    assert.equal(id.isIsolated('local:7'),false);
    assert.equal(id.isIsolated('local:local-latest-101-202-20261226'),false);
    assert.equal(id.matchesAnnotation({note_id:'g42',lecture_key:'42'},{id:'d42'}),false);
    assert.equal(id.matchesAnnotation({note_id:'g42',lecture_key:'42'},{id:'g42'}),true);
    assert.equal(id.matchesAnnotation({note_id:'aarchive-7',lecture_key:'archive-7'},{id:'archive:archive-7'}),true);
    assert.equal(id.matchesAnnotation({note_id:'aarchive-7',lecture_key:'archive-7'},{id:'d7'}),false);
    assert.equal(id.matchesAnnotation({note_id:'l42',lecture_key:'42'},{id:'d42'}),true);
    assert.equal(id.matchesAnnotation({note_id:'local:7',lecture_key:'local:7'},{id:'d7'}),false);
    assert.equal(id.matchesAnnotation({note_id:'local:local-latest-101-202-20261226',lecture_key:'202'},{id:'d202'}),true);
    assert.equal(id.matchesAnnotation({note_id:'d202',lecture_key:'202'},{id:'local:local-latest-101-202-20261226'}),true);
  }
  const record = {id:'ann_a',kind:'highlight',quote:'概率论',lecture_key:'77',course_title:'课程',note:'要复习',tag:'没看懂',created_at:1,updated_at:1};
  record.passages = [{note_id:'d22',heading:'定理',anchor:'证明',caption:'课程 · 第2讲',excerpt:'证明概要'}];
  const mathNote = '公式理解 ' + '较长的批注'.repeat(35) + String.raw` $a_n$ 和 \(b^2\) \[\frac{1}{n}\] $$\sum_{i=1}^n i$$ <img src=x>`;
  const formula = {...record,id:'ann_b',kind:'formula',quote:'x^2',formula_tex:'x^2',note:mathNote,passages:[]};
  const doc = {schema:1,items:{ann_a:record,ann_b:formula},updated_at:1};
  let blob=py('print(base64.b64encode(encode(json.load(sys.stdin),key)).decode())',JSON.stringify(doc));
  const bytes = Buffer.from(blob,'base64');
  assert.equal((await api.decode(bytes,key)).items.ann_a.quote,'概率论');
  await assert.rejects(api.decode(bytes,key+'x'));
  const deleted={id:'ann_a',lecture_key:'77',updated_at:1,deleted_at:1};
  assert.equal(api.merge(doc,{items:{ann_a:deleted}}).items.ann_a.deleted_at,1);

  const base = id => ({id, kind:'highlight', quote:'q', lecture_key:'77', created_at:1, updated_at:1});
  const wrap = item => ({schema:1, updated_at:item.updated_at, items:{[item.id]:item}});
  const cases = [
    ['old deletion', {...deleted,updated_at:2,deleted_at:2}, record],
    ['same_del', {id:'ann_del', lecture_key:'77', updated_at:2, deleted_at:2}, {...base('ann_del'), updated_at:2}],
    ['unicode', {...base('ann_uni'), note:'\u{1F600}'}, {...base('ann_uni'), note:'\uFF01'}],
    ['priority', {...base('ann_pri'), priority:2, links:['ann_x']}, {...base('ann_pri'), priority:1, links:['ann_y']}],
    ['links', {...base('ann_lnk'), priority:1, links:['ann_y']}, {...base('ann_lnk'), priority:1, links:['ann_x']}],
    ['nullable creation', {...base('ann_null'),created_at:1}, {...base('ann_null'),created_at:null}],
    ['newer', {...base('ann_new'), updated_at:2, note:'new'}, {...base('ann_new'), updated_at:1, note:'old'}],
  ];
  const pairs = cases.flatMap(([,win,lose]) => [[wrap(win),wrap(lose)], [wrap(lose),wrap(win)]]);
  const desktop = JSON.parse(py(`
from scripts.local_history.annotations import merge_documents
print(json.dumps([merge_documents(a,b) for a,b in json.load(sys.stdin)]))
`, JSON.stringify(pairs)));
  pairs.forEach(([a,b], i) => {
    const [name, winner] = cases[Math.floor(i / 2)];
    const web = api.merge(a,b);
    assert.deepEqual({...web, items:{...web.items}}, desktop[i], name);
    assert.deepEqual(web.items[winner.id], winner, name);
  });

  // Use the same JSON values on both sides. In Python bool is a subclass of int.
  const invalid = [
    {...doc,schema:true}, {...doc,updated_at:false},
    ...[{updated_at:true}, {updated_at:null}, {updated_at:'1'}, {updated_at:0},
        {created_at:false}, {deleted_at:true}].map(change => ({...doc,items:{ann_a:{...record,...change}}})),
  ];
  const rejected = JSON.parse(py(`
def rejected(doc):
    try:
        encode(doc,key)
    except ValueError:
        return True
    return False
print(json.dumps([rejected(d) for d in json.load(sys.stdin)]))
`, JSON.stringify(invalid)));
  for (const [i, bad] of invalid.entries()) {
    assert.equal(rejected[i], true, 'desktop accepted invalid document ' + i);
    await assert.rejects(api.encode(bad,key));
  }

  const titles={77:{title:'第一节',course_id:'1',date:'2026-12-11',topic:'中心极限定理'}};
  const metadata=py("from src.data.crypto_box import encrypt\nprint(base64.b64encode(encrypt(sys.stdin.buffer.read(),key,aad=b'metadata/titles.enc')).decode())",JSON.stringify({schema:1,items:titles}));
  let puts=0,conflict=false;
  w.fetch = async (url,options) => {
    if (url.endsWith('/contents/metadata/titles.enc?ref=data')) {
      return {ok:true,json:async()=>({sha:'a'.repeat(40),type:'file',size:Buffer.from(metadata,'base64').length,content:metadata})};
    }
    assert(url.startsWith('https://api.github.com/repos/fork/notes/contents/annotations/annotations.enc'));
    if (options.method==='PUT') {
      puts++;
      const payload=JSON.parse(options.body);
      assert.equal(payload.branch,'data');
      assert.equal(payload.sha,'a'.repeat(40));
      assert.equal(options.headers.Authorization,'token fixture');
      if (!conflict) {
        conflict=true;
        blob=await api.encode({...doc,items:{...doc.items,ann_c:{...record,id:'ann_c',lecture_key:'78'}}},key);
        return {status:409,ok:false};
      }
      blob=payload.content;
      return {ok:true};
    }
    return {ok:true,json:async()=>({sha:'a'.repeat(40),type:'file',size:Buffer.from(blob,'base64').length,content:blob})};
  };
  assert.deepEqual(JSON.parse(JSON.stringify(await api.repository('fork','notes','',key).titles())),titles);
  await assert.rejects(api.repository('fork','notes','',key+'x').titles());
  const app={repoOwner:'fork',repoName:'notes',dataBranch:'data',view:'courses',_toast(){},$nextTick(){}};
  const row={sub_id:'77',course_title:'课程',summary:'概率论与随机变量\n\n$$x^2$$'};
  const prose=w.document.querySelector('#prose');
  prose.innerHTML=w.ICS.render.renderMarkdown(row.summary,[]);
  w.ICS.render.activateKaTeX(prose);
  await marks.connect(app,{dbkey:key});
  assert(!app.marksEditable);
  marks.render(row);
  assert(prose.querySelector('.ics-user-hl'));
  assert(prose.textContent.includes('公式理解'));
  assert.equal(prose.querySelectorAll('.ics-note-text .katex').length,4);
  assert(!prose.querySelector('.ics-note-text img'));
  assert(!prose.querySelector('.ics-margin-actions'));
  assert(prose.querySelector('.ics-links').open, 'read-only passage links start expanded');
  assert(!prose.querySelector('.ics-formula-note').classList.contains('ics-collapsed'),
    'long unlinked notes must be fully readable without editing');
  app.currentLecture = row;
  const replies = [];
  const receive = w.ICSAnnotations.receiveRelatedResults;
  w.ICSAnnotations.receiveRelatedResults = r => replies.push(r);
  w.ICS.db.relatedCorpus = () => [{id:'data:78',summary:'独立随机变量',course_id:'1'}];
  marks.receive({type:'lookupRelated',sourceNoteId:'data:77',query:'随机变量',scope:'all',requestId:'read'});
  await new Promise(resolve=>setTimeout(resolve,10));
  assert.equal(replies[0].notes[0].noteId,'data:78');
  w.ICSAnnotations.receiveRelatedResults = receive;
  w.ICS.db.getLecture = id => ({sub_id:id,summary:'独立随机变量'});
  let target;
  app.navigate = (view, params) => { target = params.subId; };
  for (const noteId of ['g78', 'archive:archive-78']) {
    marks.receive({type:'openAnnotationTarget',noteId,lectureKey:'78',annotationId:'other'});
    assert.equal(target,undefined,'isolated notes cannot open a same-numbered published lecture');
  }
  marks.receive({type:'openAnnotationTarget',lectureKey:'78',annotationId:'legacy'});
  assert.equal(target,'78');
  target = undefined;
  marks.receive({type:'openRelatedTarget',noteId:'d78',anchor:'独立随机变量'});
  assert.equal(target,'78');
  app.currentLecture = null;
  marks.receive({type:'annotationDelete',id:'ann_a'});
  await marks.sync();
  assert.equal(puts,0);
  await marks.connect(app,{dbkey:key,token:'fixture'});
  marks.render(row);
  assert(app.marksEditable);
  w.Range.prototype.getBoundingClientRect = () => ({top:200,left:100,width:80,height:22,bottom:222});
  const leaf=Array.from(prose.querySelector('p').childNodes).find(x=>x.nodeType===3 && x.data.includes('随机变量'));
  const range=w.document.createRange();
  range.setStart(leaf,leaf.data.indexOf('随机变量'));
  range.setEnd(leaf,leaf.data.indexOf('随机变量')+4);
  w.getSelection().addRange(range);
  prose.dispatchEvent(new w.MouseEvent('mouseup',{bubbles:true}));
  await new Promise(resolve=>setTimeout(resolve,30));
  w.document.querySelector('button[data-act="hl"]').click();
  assert(app.marksDirty);
  marks.receive({type:'annotationUpsert',item:{...record,note:'网页改写'}});
  await marks.sync();
  assert.equal(puts,2);
  assert(!app.marksDirty);
  const back=JSON.parse(py('print(json.dumps(decode(base64.b64decode(sys.stdin.read()),key)))',blob));
  assert.deepEqual(back.items.ann_a.passages,record.passages);
  assert.equal(back.items.ann_a.note,'网页改写');
  assert.equal(back.items.ann_c.lecture_key,'78');
  assert(Object.values(back.items).some(x=>x.quote==='随机变量'));
  marks.summary();
  assert(w.document.querySelector('.ics-sum-card'));
  const $ = selector => w.document.querySelector(selector);
  w.HTMLDialogElement.prototype.showModal = function () {this.open = true;};
  w.HTMLDialogElement.prototype.close = function () {this.open = false;};
  assert.equal(w.ICSAnnotations.describe({tag:'需要重做'}),'待复习');
  assert.equal(w.ICSAnnotations.describe({tag:'考试重点'}),'★ 重点');
  $('[data-sedit="ann_b"]').click();
  assert.equal($('#ics-modal-tags').value,'待复习');
  assert($('#ics-modal-quote .katex'));
  $('dialog [data-rank="2"]').click();
  $('#ics-labels').value='#证明 例题，证明';
  const textarea = $('#ics-modal-input');
  assert.equal(textarea.rows, 5);
  assert.equal(textarea.value,mathNote);
  assert.equal($('#ics-note-preview').querySelectorAll('.katex').length,4);
  textarea.value = '测试 $z^2$';
  textarea.dispatchEvent(new w.Event('input'));
  await new Promise(resolve=>setTimeout(resolve,160));
  assert.equal($('#ics-note-preview').querySelectorAll('.katex').length,1);
  textarea.value = mathNote;
  textarea.value += '[[';
  textarea.dispatchEvent(new w.Event('input'));
  assert(!$('.ics-link-panel').hidden);
  const search = $('.ics-link-panel input');
  search.value = '网页改写';
  search.dispatchEvent(new w.Event('input'));
  $('.ics-link-results button').click();
  assert(!textarea.value.endsWith('[['));
  $('dialog form').requestSubmit();
  assert($('[data-sid="ann_a"] .ics-links').open && $('[data-sid="ann_b"] .ics-links').open,
    'summary expands both incoming and outgoing links after save');
  assert($('[data-sid="ann_a"] .ics-links button').textContent.includes('↙'));
  assert($('[data-sid="ann_b"] .ics-links button').textContent.includes('↗'));
  for (const [sel, value] of [['#ics-sum-rank','2'],['#ics-sum-label','证明']]) {
    $(sel).value=value;
    $(sel).dispatchEvent(new w.Event('change'));
  }
  $('[data-sfilter="UNRESOLVED"]').click();
  assert.equal(w.document.querySelectorAll('.ics-sum-card').length,1);
  $('[data-sresolve="ann_b"]').click();
  assert(!$('.ics-sum-card'));
  $('[data-sfilter="已掌握"]').click();
  assert($('.ics-sum-tag').textContent.includes('★★ 核心 · 已掌握 · #证明 · #例题'));
  await marks.sync();
  const edited=JSON.parse(py('print(json.dumps(decode(base64.b64decode(sys.stdin.read()),key)))',blob)).items.ann_b;
  assert.equal(edited.priority,2);
  assert.equal(edited.note, mathNote);
  assert.equal($('[data-sid="ann_b"] .ics-sum-note').querySelectorAll('.katex').length,4);
  assert.deepEqual(edited.links,['ann_a']);
  const links = w.ICS.annotationLinks;
  assert.equal(links.graph([edited, {...record,deleted_at:10}]).related(edited).length,0);
  assert.equal(links.graph([edited, record]).related(record)[0].id,'ann_b');
  await assert.rejects(api.encode({schema:1,items:{ann_a:{...record,links:['ann_a']}}},key));
  assert.deepEqual(edited.labels,['证明','例题']);
  const foreign = {...record,id:'foreign',lecture_key:'88',course_id:'99',links:['ann_a']};
  const local = {...record,course_id:'1',links:['foreign']};
  const scoped = links.graph([local,foreign]);
  assert.equal(scoped.related(local).length,0);
  assert.equal(scoped.related(foreign).length,0);
  const exported=marks.withNotes(row);
  assert(exported.summary.includes('\\frac{1}{n}'));
  const pdf=w.ICS.exports.buildPrintHtml({title:'课程'},[exported]);
  assert(pdf.includes('katex-html') && !pdf.includes('katex-error'));
  assert(exported.summary.includes('核心') && exported.summary.includes('证明'));
  assert(exported.summary.includes('网页改写'));
  assert(!row.summary.includes('网页改写'));
  assert.equal(w.ICS.exports.buildPrintHtml({title:'课程'},[exported]).includes('公式理解'),true);

  // Over-8000-char validation: keep dialog open & preserve user input without truncation.
  $('[data-sedit="ann_b"]').click();
  const overText = '长'.repeat(8005);
  textarea.value = overText;
  const putsBeforeOver = puts;
  $('dialog form').requestSubmit();
  assert.equal(w.document.querySelector('dialog').open, true);
  assert.equal(textarea.value, overText);
  assert.equal($('#ics-modal-error').hidden, false);
  assert($('#ics-modal-error').textContent.includes('8000'));
  assert.equal(puts, putsBeforeOver);

  // Saving after trimming to <= 8000 chars succeeds.
  const exactText = '长'.repeat(8000);
  textarea.value = exactText;
  textarea.dispatchEvent(new w.Event('input'));
  assert.equal($('#ics-modal-error').hidden, true);
  $('dialog form').requestSubmit();
  assert.equal(w.document.querySelector('dialog').open, false);

  // Protocol & webMarks.receive reject > 8000 chars as well.
  await assert.rejects(api.encode({schema:1,items:{ann_a:{...record,note:overText}}},key));
  const oversizedPyBlob = py("from src.data.crypto_box import encrypt\nprint(base64.b64encode(encrypt(sys.stdin.buffer.read(),key,aad=b'annotations/annotations.enc')).decode())", JSON.stringify({schema:1,updated_at:1,items:{ann_a:{...record,note:overText}}}));
  await assert.rejects(api.decode(Buffer.from(oversizedPyBlob,'base64'),key));

  app.marksDirty = false;
  marks.receive({type:'annotationUpsert',item:{...record,note:overText}});
  assert.equal(app.marksDirty, false);

  // Structured sync status matrix on Web vs Python (no real network).
  const origFetch = w.fetch;
  const syncCases = [];
  for (const notes of [
    {ok:true, status:'skipped', message:'笔记已跳过'},
    {ok:true, status:'synced', message:'笔记已同步'},
    {ok:false, status:'failed', message:'笔记同步失败'},
  ]) {
    for (const [failAnn, failTitles] of [[true,false],[false,true],[true,true],[false,false]]) {
      app.syncStatus = { ...app.syncStatus, notes };
      w.fetch = async (url, options) => {
        if (failAnn && url.includes('/contents/annotations/annotations.enc')) return {ok:false,status:500};
        if (failTitles && url.endsWith('/contents/metadata/titles.enc?ref=data')) return {ok:false,status:500};
        return origFetch(url, options);
      };
      const status = await marks.sync();
      const expectedFailed = [...(!notes.ok ? ['notes'] : []), ...(failAnn ? ['annotations'] : []), ...(failTitles ? ['titles'] : [])];
      const expectedOk = notes.status === 'synced' || !failAnn || !failTitles;
      const expectedPartial = expectedFailed.length > 0 && expectedOk;
      assert.equal(status.ok, expectedOk);
      assert.equal(status.partial_failure, expectedPartial);
      assert.deepEqual(Array.from(status.failed_items), expectedFailed);
      assert.equal(status.annotations.ok, !failAnn);
      assert.equal(status.titles.ok, !failTitles);
      assert.equal(app.marksError, expectedFailed.length > 0);
      if (failAnn) assert(app.marksMessage.includes('批注'));
      if (failTitles) assert(app.marksMessage.includes('共享标题'));
      if (notes.status === 'skipped') assert(!status.message.includes(notes.message));
      syncCases.push({notes, status});
    }
  }
  w.fetch = origFetch;
  const skippedNotes = syncCases[0].notes;
  const pyStatuses = JSON.parse(py(
    'from scripts.local_history.note_cache import summarize_sync\n'
    + 'cases = json.load(sys.stdin)\n'
    + 'print(json.dumps([summarize_sync(c["notes"], c.get("annotations"), c.get("titles")) for c in cases], ensure_ascii=False))',
    JSON.stringify([
      ...syncCases.map(({notes, status}) => ({notes, annotations: status.annotations, titles: status.titles})),
      {notes: skippedNotes},
    ]),
  ));
  syncCases.forEach(({notes, status}, i) => {
    const pyStatus = pyStatuses[i];
    assert.equal(pyStatus.ok, status.ok);
    assert.equal(pyStatus.partial_failure, status.partial_failure);
    assert.deepEqual(pyStatus.failed_items, Array.from(status.failed_items));
    assert.deepEqual(pyStatus.notes, notes);
    assert.equal(pyStatus.annotations.ok, status.annotations.ok);
    assert.equal(pyStatus.titles.ok, status.titles.ok);
    if (notes.status === 'skipped') assert(!pyStatus.message.includes(notes.message));
  });
  const allSkipped = pyStatuses[syncCases.length];
  assert.equal(allSkipped.ok, true);
  assert.equal(allSkipped.partial_failure, false);
  assert.deepEqual(allSkipped.failed_items, []);
  assert.equal(allSkipped.message, '');
  assert.deepEqual(allSkipped.notes, skippedNotes);
  assert.equal(allSkipped.annotations.status, 'skipped');
  assert.equal(allSkipped.titles.status, 'skipped');

  marks.reset();
  assert.equal(marks.withNotes(row),row);
  dom.window.close();
  console.log('Desktop/Web encrypted round trip, read-only, conflict, anchors and export passed');
})().catch(e=>{console.error(e);process.exitCode=1;});
