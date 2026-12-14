const assert = require('node:assert/strict');
global.window = global;
require('../frontend/js/retrieval.js');
const {Index, canonical, published, respond, reset} = ICS.retrieval;
(async () => {
  assert.equal(canonical('d7'), 'data:7');
  assert.equal(published('d7'), '7');
  assert.equal(published('local:7'), '');
  assert.equal(published('aarchive-7'), '');
  const index = new Index();
  const base = {course_id:'1', term:'2026', title:'复习', summary:'## 收敛\n中心极限定理的应用'};
  const rows = [
    {...base,id:'data:1',date:'2026-12-01'},
    {...base,id:'data:2',date:'2026-12-02'},
    {...base,id:'data:3',date:'2026-12-01',term:'2025'},
    {...base,id:'data:4',date:'2026-12-01',course_id:'2'},
  ];
  await index.update(rows);
  const req = {query:'中心极限定理',sourceNoteId:'data:2',scope:'course'};
  assert.deepEqual(index.search({...req,beforeOnly:true}).map(x=>x.noteId), ['data:1']);
  assert.deepEqual(index.search({...req,sourceQuote:req.query}).map(x=>x.noteId), ['data:1']);
  assert.equal(index.search({...req,scope:'all'}).length,4);
  await index.update([{...rows[0],summary:'矩阵分解'},rows[1]]);
  assert.deepEqual(index.search(req).map(x=>x.noteId), ['data:2']);
  await index.update([{...rows[0],summary:'期望公式 $\\frac{1}{n}\\sum X_i$'}]);
  const hit = index.search({query:'期望公式'})[0];
  assert(hit.excerpt.includes('$\\frac{1}{n}\\sum X_i$'));
  assert(!hit.anchor.includes('$'));
  await index.update([{...rows[0],summary:'## Riemann integral\n按区间分割求和。'}, {...rows[1],summary:'不定积分与原函数。'}]);
  assert.deepEqual(index.search({query:'Rimaan积分'}).map(x=>x.noteId), ['data:1']);
  assert.equal(ICS.retrieval.resolve('Rimaan积分',['rimann','riemann','rimaan']), 'Rimaan积分');
  assert.equal(ICS.retrieval.resolve('Rimaan^2',['riemann']), 'Rimaan^2');
  assert.equal(ICS.retrieval.resolve('limet',['limit','limey']), 'limet');
  assert.deepEqual(ICS.retrieval.blend('问题',[],[[4,.62]]), []);
  assert.deepEqual(ICS.retrieval.blend('问题',[],[[4,.78],[5,.77]]), []);
  assert.deepEqual(ICS.retrieval.blend('问题',[0,1,2,3],[[5,.85],[2,.84]]), [0,1,2,5,3]);
  assert.deepEqual(ICS.retrieval.spelling('Rimaan积分',[{id:'x',summary:'Riemann积分'}]).map(x=>x.id), ['x']);
  assert.deepEqual(ICS.retrieval.spelling('Riemann积分',[{id:'x',summary:'Riemann积分'}]), []);
  assert.equal(ICS.retrieval.resolve('Rimaan积分',['黎曼']), '黎曼积分');
  assert.equal(ICS.retrieval.resolve('黎曼积分',['riemann']), 'riemann积分');
  assert.equal(ICS.retrieval.resolve('黎曼积分',['riemann','黎曼']), '黎曼积分');
  assert.deepEqual(index.search({query:'黎曼积分'}).map(x=>x.noteId), ['data:1']);
  const replies = [];
  global.ICSAnnotations = {receiveRelatedResults:r=>replies.push(r)};
  const pending = respond(req, rows);
  reset();
  await pending;
  assert.equal(replies.length,0);
  await respond(req, rows);
  assert.equal(replies[0].notes.length,2);
})().catch(e=>{console.error(e);process.exitCode=1;});
