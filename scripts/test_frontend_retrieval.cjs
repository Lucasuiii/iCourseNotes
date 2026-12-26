const assert = require('node:assert/strict');
global.window = global;
require('../frontend/reader/retrieval.js');
require('../frontend/reader/note-identity.js');
const {canonical, published, lectureKeyOf} = ICS.noteIdentity;
const {Index, respond, reset} = ICS.retrieval;
(async () => {
  for (const [raw, ref, key] of [
    ['d7', 'data:7', '7'], ['l7', 'mac-local:7', '7'],
    ['g7', 'external:7', '7'], ['aarchive-7', 'archive:archive-7', 'archive-7'],
    ['local:7', 'local:7', 'local:7'], ['unknown:7', 'unknown:7', 'unknown:7'],
  ]) {
    assert.equal(canonical(raw), ref);
    assert.equal(canonical(ref), ref);
    assert.equal(lectureKeyOf({id:raw}), key);
    assert.equal(lectureKeyOf(null, ref), key);
  }
  assert.equal(lectureKeyOf({id:'local:7',sub_id:' 42 '}), '42');
  assert.equal(published('l7'), '7');
  assert.equal(published('g7'), '');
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
  assert.deepEqual(ICS.retrieval.conceptMatches('Rimaan积分',[{id:'x',summary:'Riemann积分'}]).map(x=>x.id), ['x']);
  assert.deepEqual(ICS.retrieval.conceptMatches('Riemann积分',[{id:'x',summary:'Riemann积分'}]), []);
  assert.equal(ICS.retrieval.resolve('Rimaan积分',['黎曼']), '黎曼积分');
  assert.equal(ICS.retrieval.resolve('黎曼积分',['riemann']), 'riemann积分');
  assert.equal(ICS.retrieval.resolve('黎曼积分',['riemann','黎曼']), '黎曼积分');
  assert.deepEqual(index.search({query:'黎曼积分'}).map(x=>x.noteId), ['data:1']);
  const integral = [
    {...rows[0],summary:'## Lebesgue integral\n取非负简单函数积分的上确界。'},
    {...rows[1],summary:'勒贝格积分与可测函数。'},
    {...rows[3],summary:'欧拉积分。'}
  ];
  await index.update(integral);
  for (const query of ['勒贝格','lebeagues','拉贝格','Lebesgue','对值域分层来算面积']) {
    const results = index.search({query});
    assert.deepEqual(results.map(x=>x.noteId).sort(),['data:1','data:2'],query);
    assert(results.every(x=>integral.some(r=>r.summary.includes(x.anchor))));
    assert.equal(index.search({query,scope:'course',sourceNoteId:'data:4'}).length,0);
  }
  const fullQuestion = '如何证明勒贝格积分在乘积空间中的换序定理';
  assert.deepEqual(ICS.retrieval.variants(fullQuestion,['勒贝格','lebesgue']), [fullQuestion]);
  assert.deepEqual(ICS.retrieval.conceptMatches(fullQuestion,integral), []);
  assert.deepEqual(ICS.retrieval.conceptMatches('拉贝格',integral).map(r=>r.id), ['data:1','data:2']);
  assert.deepEqual(ICS.retrieval.blend('为什么多次扔钱币会一半正面',[],[[3,.62],[5,.41]]), [3]);
  assert.deepEqual(ICS.retrieval.blend('为什么多次扔钱币会一半正面',[],[[3,.62],[5,.59]]), []);
  const replies = [];
  global.ICSAnnotations = {receiveRelatedResults:r=>replies.push(r)};
  const pending = respond(req, rows);
  reset();
  await pending;
  assert.equal(replies.length,0);
  await respond(req, rows);
  assert.equal(replies[0].notes.length,2);
})().catch(e=>{console.error(e);process.exitCode=1;});
