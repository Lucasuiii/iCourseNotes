const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { JSDOM } = require('jsdom');

const root = path.resolve(__dirname, '..');
const dom = new JSDOM(`<!doctype html><html><body>
  <div id="reader-pane">
    <div id="page">
      <article id="content" hidden>
        <div class="note-meta"></div>
        <div id="prose" class="prose"></div>
        <nav class="note-neighbors"><button type="button" data-direction="previous"></button><button type="button" data-direction="next"></button></nav>
        <div class="appendix"></div>
      </article>
    </div>
    <nav id="toc" hidden></nav>
    <button id="toc-toggle" hidden></button>
    <div id="progress"></div>
  </div>
</body></html>`, { url: 'https://example.github.io/notes/', runScripts: 'outside-only' });

const w = dom.window;
w.scrollTo = () => {};
for (const file of ['frontend/reader/render.js', 'frontend/js/app-state.js', 'frontend/js/app-loader.js', 'frontend/js/app-navigation.js', 'frontend/js/app-features.js', 'frontend/js/app.js']) {
  w.eval(fs.readFileSync(path.join(root, file), 'utf8'));
}

let factory;
w.Alpine = { data: (name, fn) => { assert.equal(name, 'app'); factory = fn; } };
w.document.dispatchEvent(new w.Event('alpine:init'));

const app = factory();
app.$nextTick = fn => fn();

const readerCalls = [];
app._reader = {
  clear() { readerCalls.push(['clear']); },
  load(payload, opts) { readerCalls.push(['load', payload.id, opts]); },
  setNeighbors(n) { readerCalls.push(['neighbors', n]); },
  setOutlineEnabled(on) { readerCalls.push(['outline', on]); },
  setTheme(m) { readerCalls.push(['theme', m]); },
  setAccent(a) { readerCalls.push(['accent', a]); },
  setScale(s) { readerCalls.push(['scale', s]); },
  layout() { readerCalls.push(['layout']); },
  toggleToc() { readerCalls.push(['toggleToc']); },
  currentPosition() { return { heading: 'H1', index: 0, offset: 42, fraction: 0.25 }; },
};

const courses = [
  { course_id: '10', title: '概率论', teacher: '甲师', summary_count: 2 },
  { course_id: '20', title: '代数', teacher: '乙师', summary_count: 1 },
];
const lecturesByCourse = {
  '10': [
    { sub_id: '101', course_id: '10', sub_title: '2026-12-01 第一讲', date: '2026-12-01', state: 'ready', summary: '摘要1', transcript: '转录1' },
    { sub_id: '102', course_id: '10', sub_title: '2026-12-03 第二讲', date: '2026-12-03', state: 'ready', summary: '摘要2', transcript: '转录2' },
  ],
  '20': [
    { sub_id: '201', course_id: '20', sub_title: '2026-12-02 群论', date: '2026-12-02', state: 'ready', summary: '摘要3', transcript: '转录3' },
  ],
};
const catalogCourses = [
  { course_id: '10', title: '概率论' },
  { course_id: '30', title: '分析' },
];
w.ICS.db = {
  getCourses: () => courses,
  getLectures: cid => lecturesByCourse[String(cid)] || [],
  getLecture: sid => Object.values(lecturesByCourse).flat().find(l => l.sub_id === String(sid)) || null,
  getPptPages: sid => (sid === '101' ? [{ page_num: 1, created_sec: 12, text: 'Slide 1' }] : []),
  getAllCoursesTerms: () => ['2026秋'],
  getCoursesByIds: ids => ids.map(id => catalogCourses.find(c => c.course_id === String(id)) || { course_id: String(id) }),
  getAllCoursesDepts: () => ['数学'],
  searchAllCourses: () => catalogCourses,
  countAllCourses: () => catalogCourses.length,
  getMeta: () => '10',
};

// 1. Navigation & history stack
app.courses = courses;
app.view = 'courses';
app.openCourse('10');
assert.equal(app.view, 'lectures');
assert.equal(app.currentCourse.title, '概率论');
assert.equal(app.lectures.length, 2);

app.openLecture('101');
assert.equal(app.view, 'detail');
assert.equal(app.detailView, 'summary');
assert.equal(app.currentPptPages.length, 1);
assert.equal(app.prevLecture(), null);
assert.equal(app.nextLecture().sub_id, '102');
assert.ok(readerCalls.some(c => c[0] === 'load' && c[1] === 'data:101'));

// 2. Secondary lecture material is selected explicitly from the reader menu.
for (const mode of ['transcript', 'ppt', 'summary']) {
  app.setDetailView(mode);
  assert.equal(app.detailView, mode);
}
app.setDetailView('unknown');
assert.equal(app.detailView, 'summary');

// 3. Neighbor lecture navigation & back history
app.gotoNextLecture();
assert.equal(app.currentLecture.sub_id, '102');
app.navigate('lectures', { courseId: '10' });
assert.ok(app._readerPositions.get('data:102'), 'leaving detail via navigate saves reader position');
app.goBack();
assert.equal(app.view, 'detail');
app.goBack();
assert.equal(app.view, 'lectures');
app.goBack();
assert.equal(app.view, 'courses');

// 4. Sidebar course expansion and lecture selection
app.toggleSidebarCourse('20');
assert.equal(app.isSidebarCourseExpanded('20'), true);
assert.equal(app.sidebarLecturesFor('20')[0].sub_id, '201');
app.selectSidebarLecture(lecturesByCourse['20'][0]);
assert.equal(app.view, 'detail');
assert.equal(app.currentCourse.course_id, '20');

// 5. Subscription management opens from settings and returns there.
app.openSettings();
app.openSubscriptions();
assert.equal(app.view, 'subscriptions');
assert.deepEqual(Array.from(app.subscribedIds), ['10']);
app.toggleSelMiddle('30', true);
app.moveToSubscribed();
assert.deepEqual(Array.from(app.subscribedIds), ['10', '30']);
app.toggleSelLeft('10', true);
app.moveFromSubscribed();
assert.deepEqual(Array.from(app.subscribedIds), ['30']);
app.toggleSelMiddle('10', true);
app.moveToSingleRun();
assert.deepEqual(Array.from(app.singleRunIds), ['10']);
app.toggleSelRight('10', true);
app.moveFromSingleRun();
assert.deepEqual(Array.from(app.singleRunIds), []);

app.goBack();
assert.equal(app.view, 'settings');

// 6. Theme, accent, and font scale preferences
app.setThemeMode('dark');
assert.equal(w.document.documentElement.dataset.theme, 'dark');
app.setAccentMode('linear');
assert.equal(w.document.documentElement.dataset.accent, 'linear');
app.setReaderScale(1.22);
assert.equal(w.document.documentElement.style.getPropertyValue('--scale'), '1.22');
const savedPrefs = JSON.parse(w.localStorage.getItem('ics_ui'));
assert.equal(savedPrefs.theme, 'dark');
assert.equal(savedPrefs.accent, 'linear');
assert.equal(savedPrefs.scale, 1.22);

// The semester filter survives reloading the course list and returning from a lecture.
courses[0].last_date = '2026-01-06';
courses[1].last_date = '2026-09-01';
app.loadCourses(true);
assert.equal(app.term, '');
assert.deepEqual(Array.from(app.visibleGroups, g => g.label), ['2026–2027 秋季', '2025–2026 秋季']);
const order = Array.from(app.courses, c => c.course_id);
app.moveCourse('10','20');
assert.deepEqual(Array.from(app.courses, c => c.course_id), order);
app.term = '2025-20261';
app._go('courses');
assert.equal(app.visibleGroups.length, 1);
assert.deepEqual(Array.from(app.visibleGroups[0].courses, c => c.course_id), ['10']);
app.cacheEnabled = true;
app.readingScope = 'demo';
app.openCourse('10');
app.openLecture('101');
app.openSearch();
app.navigate('detail', {subId:'201',search:{query:'群论',field:'summary'}});
assert.equal(readerCalls.at(-1)[2].request.query,'群论');
app.returnToReading();
assert.equal(app.currentLecture.sub_id,'101');
assert.equal(readerCalls.at(-1)[2].position.offset,42);
assert(!w.localStorage.getItem(app.readingKey).includes('H1'));
app._readerPositions.clear();
app.restoreReading();
assert.equal(app.lastLecture.sub_id,'101');
assert.equal(app._readerPositions.get('data:101').offset,42);
app.clearReading();
assert.equal(w.localStorage.getItem(app.readingKey),null);

dom.window.close();
console.log('App navigation, sidebar, detail views, subscriptions and appearance preferences passed.');
