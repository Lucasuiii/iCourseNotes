const assert = require('node:assert/strict');
const fs = require('node:fs');
const {execFileSync} = require('node:child_process');
const {JSDOM} = require('jsdom');
const {webcrypto} = require('node:crypto');
const {marked} = require('marked');
const DOMPurify = require('dompurify');

(async () => {
  const dom = new JSDOM('<!doctype html><div id="reader-page"><article id="content"><div class="note-meta"></div><div id="detail-prose" class="prose"></div></article></div>',
    {runScripts:'outside-only',url:'https://example.github.io/notes/',pretendToBeVisual:true});
  const w = dom.window;
  Object.defineProperty(w,'crypto',{value:webcrypto});
  Object.assign(w,{TextDecoder,TextEncoder,marked,DOMPurify:DOMPurify(w),scrollTo(){}});
  const js = file => w.eval(fs.readFileSync(file,'utf8'));
  for (const file of ['katex.min','auto-render.min']) js('macos-app/web/vendor/katex/'+file+'.js');
  for (const file of ['crypto','github','render','export','annotations','annotation-sync','web-marks']) js('frontend/js/'+file+'.js');
  const {annotationSync:api,webMarks:marks} = w.ICS;
  const key = 'annotation-interop-only-fake-key-0123456789';
  const py = (source,input='') => execFileSync(process.env.PYTHON || 'python3',['-c',
    'import base64,sys,json\nfrom scripts.local_history.annotation_sync import encode,decode\nkey='+JSON.stringify(key)+'\n'+source],{input,encoding:'utf8'}).trim();
  const record = {id:'ann_a',kind:'highlight',quote:'概率论',lecture_key:'77',course_title:'课程',note:'要复习',tag:'没看懂',created_at:1,updated_at:1};
  const formula = {...record,id:'ann_b',kind:'formula',quote:'x^2',formula_tex:'x^2',note:'公式理解'};
  const doc = {schema:1,items:{ann_a:record,ann_b:formula},updated_at:1};
  let blob=py('print(base64.b64encode(encode(json.load(sys.stdin),key)).decode())',JSON.stringify(doc));
  const bytes = Buffer.from(blob,'base64');
  assert.equal((await api.decode(bytes,key)).items.ann_a.quote,'概率论');
  await assert.rejects(api.decode(bytes,key+'x'));
  const deleted={id:'ann_a',lecture_key:'77',updated_at:1,deleted_at:1};
  assert.equal(api.merge(doc,{items:{ann_a:deleted}}).items.ann_a.deleted_at,1);
  let puts=0,conflict=false;
  w.fetch = async (url,options) => {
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
  const app={repoOwner:'fork',repoName:'notes',dataBranch:'data',view:'courses',_toast(){},$nextTick(){}};
  const row={sub_id:'77',course_title:'课程',summary:'概率论与随机变量\n\n$$x^2$$'};
  const prose=w.document.querySelector('#detail-prose');
  prose.innerHTML=w.ICS.render.renderMarkdown(row.summary,[]);
  w.ICS.render.activateKaTeX(prose);
  await marks.connect(app,{dbkey:key});
  assert(!app.marksEditable);
  marks.render(row);
  assert(prose.querySelector('.ics-user-hl'));
  assert(prose.textContent.includes('公式理解'));
  assert(!prose.querySelector('.ics-margin-actions'));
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
  assert.equal(back.items.ann_a.note,'网页改写');
  assert.equal(back.items.ann_c.lecture_key,'78');
  assert(Object.values(back.items).some(x=>x.quote==='随机变量'));
  marks.summary();
  assert(w.document.querySelector('.ics-sum-card'));
  const exported=marks.withNotes(row);
  assert(exported.summary.includes('网页改写'));
  assert(!row.summary.includes('网页改写'));
  assert(w.ICS.exports.buildPrintHtml({title:'课程'},[exported]).includes('公式理解'));
  marks.reset();
  assert.equal(marks.withNotes(row),row);
  dom.window.close();
  console.log('Desktop/Web encrypted round trip, read-only, conflict, anchors and export passed');
})().catch(e=>{console.error(e);process.exitCode=1;});
