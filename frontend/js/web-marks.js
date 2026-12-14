/* Plaintext and unsent edits live only in this tab. A session stays bound to
   the repository and key used to unlock the notes, even while settings change. */
(function () {
  const protocol = ICS.annotationSync;
  let session = null;
  function active() {
    return Object.values(session?.doc.items || {}).filter(a => !a.deleted_at)
      .sort((a,b) => b.updated_at - a.updated_at);
  }
  function text(s) {
    return String(s || '').replace(/([\\`*_{}[\]()<>#!|])/g, '\\$1').replace(/\n/g, '\n> ');
  }
  function annotation(s) { return ICS.render.annotationMarkdown(s, text); }
  function appendix(items, headings) {
    return items.map(a => {
      const heading = headings ? [a.course_title,a.date,a.lecture_title,a.heading].filter(Boolean).join(' · ') : a.heading;
      const quote = a.kind === 'formula' ? '\n$$\n' + (a.formula_tex || a.quote).replace(/\$\$/g,'').replace(/[<>]/g, x=>x==='<'?'\\lt ':'\\gt ') + '\n$$\n' : '> ' + annotation(a.quote);
      return ['#### '+text([window.ICSAnnotations.describe(a), heading].filter(Boolean).join(' · ') || '个人标记'), quote,
        a.note ? '> 理解　' + annotation(a.note) : ''].join('\n\n');
    }).join('\n\n');
  }
  function withNotes(row) {
    const items = active().filter(a => a.lecture_key === String(row.sub_id));
    return items.length ? {...row, summary:row.summary+'\n\n### 个人批注\n\n'+appendix(items,false)} : row;
  }
  function reset() {
    if (session) session.app.marksBusy = false;
    session = null;
    ICS.retrieval.reset();
    ICS.db.setTitles({});
    window.ICSAnnotations.clear();
    document.querySelector('#ics-annotation-summary')?.replaceChildren();
  }
  async function connect(app, creds) {
    reset();
    const token = (creds.token || '').trim();
    const s = session = {app, doc:protocol.empty(), writable:!!token, generation:0};
    app.marksDirty = false;
    app.marksEditable = false;
    app.marksMessage = '';
    if (app.dataBranch !== 'data') {
      app.marksMessage = '仅 data 分支支持批注同步';
      return;
    }
    try {
      s.remote = protocol.repository(app.repoOwner,app.repoName,token,ICS.crypto.buildStoragePassword(creds));
      s.remote.titles().then(items => {
        if (session !== s) return;
        ICS.db.setTitles(items);
        const sidebar = {};
        for (const cid of Object.keys(app.sidebarLecturesMap || {})) sidebar[cid] = ICS.db.getLectures(cid);
        app.sidebarLecturesMap = sidebar;
        if (app.currentCourse) app.lectures = ICS.db.getLectures(app.currentCourse.course_id);
        if (app.currentLecture) {
          const updated = ICS.db.getLecture(app.currentLecture.sub_id);
          if (updated) app.currentLecture.sub_title = updated.sub_title;
        }
        s.indexed = false;
      }).catch(() => { /* Optional titles never block note access. */ });
      await sync();
    } catch { app.marksMessage = '批注不可用，请检查仓库和密钥'; }
  }
  async function sync() {
    const s = session;
    if (!s?.remote || s.app.marksBusy) return;
    const app = s.app, version = s.generation;
    app.marksBusy = true;
    try {
      const doc = app.marksDirty ? await s.remote.sync(s.doc) : (await s.remote.read()).doc;
      if (s !== session) return;
      app.marksDirty = version !== s.generation;
      s.doc = app.marksDirty ? protocol.merge(doc,s.doc) : doc;
      const becameEditable = !app.marksEditable && s.writable;
      app.marksEditable = s.writable;
      app.marksMessage = s.writable ? '批注已同步' : '只读 · 添加有写入权限的 PAT 可编辑';
      if (app.view === 'detail') {
        if (!s.rendered || becameEditable) {
          if (typeof app._loadIntoReader === 'function') app._loadIntoReader();
          else render(app.currentLecture);
        } else {
          window.ICSAnnotations.setAnnotations(active());
        }
      }
    } catch {
      if (s === session) app.marksMessage = '批注同步失败，请检查网络、密钥或仓库权限后重试';
    } finally { if (s === session) app.marksBusy = false; }
  }
  function readerOptions(row) {
    if (!session || !row) {
      return { readerID: row ? 'data:' + row.sub_id : '', relatedLookup: true, readOnly: true, allAnnotations: [] };
    }
    const opts = {
      readerID: 'data:' + row.sub_id,
      relatedLookup: true,
      readOnly: !session.app.marksEditable,
      allAnnotations: active(),
      request: session.focus || null,
    };
    session.rendered = true;
    session.focus = null;
    return opts;
  }
  function render(row) {
    if (!session || !row) return;
    window.ICSAnnotations.onNoteRendered({...row, title:row.sub_title, id:'data:'+row.sub_id},
      readerOptions(row));
  }
  function receive(msg) {
    if (!session) return;
    const s = session, app = s.app;
    if (msg.type === 'exportAnnotationSummary') {
      const course = {title:msg.title || '课程标记汇总'};
      const rows = [{sub_id:'marks',sub_title:course.title,summary:appendix(msg.items,true)}];
      if (!msg.items.length) return app._toast('当前筛选下没有标记','error');
      if (msg.format === 'markdown') return ICS.exports.downloadMarkdown(course,rows);
      return ICS.pdfDownloads.download(course,rows).catch(() => app._toast('PDF 导出失败','error'));
    }
    if (msg.type === 'lookupRelated') {
      if (msg.sourceNoteId !== 'data:'+app.currentLecture?.sub_id) return;
      const load = !msg.annotationsOnly && !s.indexed;
      ICS.retrieval.respond(msg,load ? ICS.db.relatedCorpus() : null);
      if (load) s.indexed = true;
      return;
    }
    if (msg.type === 'openRelatedTarget') {
      const sid = ICS.retrieval.published(msg.noteId);
      if (!sid || !ICS.db.getLecture(sid)?.summary) return app._toast('该课次尚未发布到当前仓库','error');
      window.ICSAnnotations.closeSummary();
      const req = { query: msg.anchor, heading: msg.heading };
      if (sid === String(app.currentLecture?.sub_id) && window.ICSApp?.openLocation) {
        if (app.detailView !== 'summary' && typeof app.setDetailView === 'function') app.setDetailView('summary');
        return window.ICSApp.openLocation(req);
      }
      s.focus = req;
      app.navigate('detail',{subId:sid});
      return;
    }
    if (msg.type === 'openAnnotationTarget') {
      if (!ICS.db.getLecture(msg.lectureKey)) return app._toast('该笔记尚未同步到网页','error');
      const req = { annotationId: msg.annotationId };
      window.ICSAnnotations.closeSummary();
      if (String(msg.lectureKey) === String(app.currentLecture?.sub_id) && window.ICSApp?.openLocation) {
        if (app.detailView !== 'summary' && typeof app.setDetailView === 'function') app.setDetailView('summary');
        return window.ICSApp.openLocation(req);
      }
      s.focus = req;
      app.navigate('detail',{subId:msg.lectureKey});
      return;
    }
    if (msg.type === 'summaryViewChanged') {
      if (!msg.open && app.view === 'detail') app.$nextTick(() => window.ICSApp?.layout?.());
      return;
    }
    if (!app.marksEditable || !['annotationUpsert','annotationDelete'].includes(msg.type)) return;
    const id = msg.item?.id || msg.id;
    if (!/^[A-Za-z0-9_-]{4,64}$/.test(id)) return;
    const old = s.doc.items[id];
    if (!old && !msg.item) return;
    const ts = Math.max(Date.now()/1000, (old?.updated_at || 0) + 0.000001);
    const item = msg.item ? {...msg.item,deleted_at:null} : {id,lecture_key:old.lecture_key,deleted_at:ts};
    item.updated_at = ts;
    item.created_at = old?.created_at || ts;
    s.doc.items[id] = item;
    s.doc.updated_at = Math.max(ts,s.doc.updated_at);
    s.generation++;
    app.marksDirty = true;
    app.marksMessage = '本页有未同步批注';
  }
  window.addEventListener('beforeunload', event => {
    if (session?.app.marksDirty) { event.preventDefault(); event.returnValue=''; }
  });
  window.ICS.webMarks = {connect, reset, sync, render, readerOptions, receive, withNotes,
    summary() { window.ICSAnnotations.openSummary(active(), {status:'ALL', course:'ALL'}); }};
})();
