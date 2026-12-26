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
    const readerID = row && row.sub_id != null && row.sub_id !== '' ? 'data:' + row.sub_id : '';
    const items = active().filter(a => ICS.noteIdentity.matchesAnnotation(a, row, readerID));
    return items.length ? {...row, summary:row.summary+'\n\n### 个人批注\n\n'+appendix(items,false)} : row;
  }
  function reset() {
    if (session) session.app.marksBusy = session.app.summaryOpen = false;
    session = null;
    ICS.retrieval.reset();
    ICS.db.setTitles({});
    window.ICSAnnotations.clear();
    document.querySelector('#ics-annotation-summary')?.replaceChildren();
  }
  function applyTitles(s, items) {
    const app = s.app;
    ICS.db.setTitles(items);
    const sidebar = {};
    for (const cid of Object.keys(app.sidebarLecturesMap || {})) sidebar[cid] = ICS.db.getLectures(cid);
    app.sidebarLecturesMap = sidebar;
    if (app.lastLecture) app.setLastLecture(ICS.db.getLecture(app.lastLecture.sub_id));
    if (app.currentCourse) app.lectures = ICS.db.getLectures(app.currentCourse.course_id);
    if (app.currentLecture) {
      const updated = ICS.db.getLecture(app.currentLecture.sub_id);
      if (updated) app.currentLecture.sub_title = updated.sub_title;
    }
    s.indexed = false;
  }
  function setSyncState(app, notes, annotations, titles) {
    const requested = [['notes', '笔记', notes], ['annotations', '批注', annotations], ['titles', '共享标题', titles]]
      .filter(([, , st]) => st && st.status !== 'skipped');
    const failedItems = requested.filter(([, , st]) => !st.ok).map(([k]) => k);
    const failedLabels = requested.filter(([, , st]) => !st.ok).map(([, label]) => label);
    const allFailed = requested.length > 0 && failedItems.length === requested.length;
    const partialFailure = failedItems.length > 0 && failedItems.length < requested.length;
    const statusParts = [annotations, titles].filter(st => st && st.status !== 'skipped' && st.message).map(st => st.message);
    let summary;
    if (partialFailure) {
      summary = '部分同步失败（失败项：' + failedLabels.join('、') + '） · ' + statusParts.join(' · ');
    } else if (allFailed) {
      summary = '同步失败（' + failedLabels.join('、') + '）：请检查网络、密钥或仓库权限后重试';
    } else {
      summary = statusParts.join(' · ');
    }
    app.syncStatus = { notes, annotations, titles };
    app.marksError = failedItems.length > 0;
    app.marksMessage = summary;
    return {
      ok: !allFailed,
      partial_failure: partialFailure,
      failed_items: failedItems,
      notes,
      annotations,
      titles,
      message: summary,
    };
  }
  async function connect(app, creds, local = false) {
    reset();
    const token = (creds.token || '').trim();
    const s = session = {app, doc:protocol.empty(), writable:!!token, generation:0};
    app.marksDirty = false;
    app.marksEditable = false;
    app.marksError = false;
    app.marksMessage = '';
    if (app.offline || local) {
      if (app.offline) app.marksMessage = '离线只读 · 无批注缓存';
      try {
        const cache = ICS.cipherCache.scope(app.repoOwner, app.repoName, app.dataBranch);
        const saved = await cache.unseal('annotations', ICS.crypto.buildStoragePassword(creds));
        if (s !== session) return;
        if (saved) {
          s.doc = saved.doc;
          applyTitles(s, saved.titles);
          app.marksMessage = '批注只读 · ' + new Date(saved.savedAt).toLocaleString();
          if (app.view === 'detail') window.ICSAnnotations.setAnnotations(active());
        }
      } catch { if (s === session) app.marksMessage = '批注缓存不可用'; }
      if (app.offline || s !== session) return;
    }
    if (app.dataBranch !== 'data') {
      app.marksMessage = '仅 data 分支支持批注同步';
      app.syncStatus = {
        notes: app.syncStatus?.notes || null,
        annotations: { ok: true, status: 'skipped', message: '仅 data 分支支持批注同步' },
        titles: { ok: true, status: 'skipped', message: '仅 data 分支支持共享标题' },
      };
      return;
    }
    try {
      if (app.snapshotTime && app.cacheEnabled && ICS.cipherCache) {
        const cache = ICS.cipherCache.scope(app.repoOwner,app.repoName,app.dataBranch);
        s.saveOffline = (doc, titles) => cache.seal('annotations', ICS.crypto.buildStoragePassword(creds),
          {savedAt:Date.now(), doc, titles});
      }
      s.remote = protocol.repository(app.repoOwner,app.repoName,token,ICS.crypto.buildStoragePassword(creds));
      return await sync();
    } catch {
      app.marksError = true;
      app.marksMessage = '批注不可用，请检查仓库和密钥';
      app.syncStatus = {
        notes: app.syncStatus?.notes || null,
        annotations: { ok: false, status: 'failed', message: app.marksMessage },
        titles: { ok: false, status: 'failed', message: '共享标题同步未完成' },
      };
    }
  }
  async function sync() {
    const s = session;
    if (!s?.remote || s.app.marksBusy) return null;
    const app = s.app, version = s.generation;
    app.marksBusy = true;
    try {
      const [annRes, titleRes] = await Promise.allSettled([
        app.marksDirty ? s.remote.sync(s.doc) : s.remote.read().then(r => r.doc),
        s.remote.titles(),
      ]);
      if (s !== session) return null;
      let annStatus;
      if (annRes.status === 'fulfilled') {
        const doc = annRes.value;
        app.marksDirty = version !== s.generation;
        s.doc = app.marksDirty ? protocol.merge(doc, s.doc) : doc;
        const becameEditable = !app.marksEditable && s.writable;
        app.marksEditable = s.writable;
        annStatus = {
          ok: true,
          status: s.writable ? 'synced' : 'readonly',
          message: s.writable ? '批注已同步' : '只读 · 添加有写入权限的 PAT 可编辑',
        };
        if (app.view === 'detail') {
          if (!s.rendered || becameEditable) {
            if (typeof app._loadIntoReader === 'function') app._loadIntoReader();
            else render(app.currentLecture);
          } else {
            window.ICSAnnotations.setAnnotations(active());
          }
        }
      } else {
        annStatus = { ok: false, status: 'failed', message: '批注同步失败' };
      }
      let titlesStatus;
      if (titleRes.status === 'fulfilled') {
        const items = titleRes.value || {};
        applyTitles(s, items);
        const count = Object.keys(items).length;
        titlesStatus = { ok: true, status: 'synced', count, message: '共享标题 ' + count + ' 条' };
      } else {
        titlesStatus = { ok: false, status: 'failed', count: 0, message: '共享标题同步失败' };
      }
      if (annStatus.ok && titlesStatus.ok && s.saveOffline) {
        const stored = await s.saveOffline(annRes.value, titleRes.value || {});
        if (s !== session) return null;
        if (!stored && app.cacheEnabled) annStatus.message += ' · 批注副本未更新';
      }
      const notesStatus = app.syncStatus?.notes || { ok: true, status: 'skipped', message: '' };
      return setSyncState(app, notesStatus, annStatus, titlesStatus);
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
    if (msg.type === 'openRelatedTarget' || msg.type === 'openAnnotationTarget') {
      const passage = msg.type === 'openRelatedTarget';
      if (!passage && ICS.noteIdentity.isIsolated(msg.noteId)) {
        return app._toast('请在原笔记所在的客户端打开这条批注','error');
      }
      const id = passage ? ICS.noteIdentity.published(msg.noteId) : msg.lectureKey;
      const target = id && ICS.db.getLecture(id);
      if (!target || (passage && !target.summary)) return app._toast('该课次尚未发布到当前仓库','error');
      const req = passage ? { query:msg.anchor, heading:msg.heading } : { annotationId:msg.annotationId };
      app.markReturnPoint?.();
      window.ICSAnnotations.closeSummary();
      if (String(id) === String(app.currentLecture?.sub_id) && window.ICSApp?.openLocation) {
        if (app.detailView !== 'summary' && typeof app.setDetailView === 'function') {
          app.setDetailView('summary');
          return app.$nextTick(() => window.ICSApp.openLocation(req));
        }
        return window.ICSApp.openLocation(req);
      }
      s.focus = req;
      app.navigate('detail',{subId:id});
      return;
    }
    if (msg.type === 'annotationsVisibility') { app.annotationsHidden = msg.hidden; return; }
    if (msg.type === 'summaryViewChanged') {
      app.summaryOpen = msg.open;
      if (!msg.open && app.view === 'detail') app.$nextTick(() => window.ICSApp?.layout?.());
      return;
    }
    if (!app.marksEditable || !['annotationUpsert','annotationDelete'].includes(msg.type)) return;
    if (msg.type === 'annotationUpsert') {
      const noteLen = Array.from(String(msg.item?.note || '')).length;
      if (noteLen > 8000) {
        app._toast('批注正文不能超过 8000 字（当前 ' + noteLen + ' 字）', 'error');
        return;
      }
    }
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
