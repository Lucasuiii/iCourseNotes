/* Related content lookup popover and modal link-picker lookup controller. */
window.ICS = window.ICS || {};
window.ICS.annotationRelated = (() => {
  const S = window.ICS.annotationState;
  const links = window.ICS.annotationLinks;

  function createRelatedController(store, callbacks) {
    let popoverEl = null;
    let lookupSeq = 0;
    let lookupState = null;
    let lookupTimer = 0;
    let pickerRequest = null;

    function ensureEl() {
      if (popoverEl) return popoverEl;
      popoverEl = document.createElement('section');
      popoverEl.className = 'ics-related-popover';
      popoverEl.setAttribute('role', 'dialog');
      popoverEl.setAttribute('aria-label', '相关内容');
      popoverEl.hidden = true;
      document.body.appendChild(popoverEl);
      return popoverEl;
    }

    function positionPopover(el, rect) {
      el.hidden = false;
      const vp = S.getViewport();
      const minTop = vp.top + S.readerTopOffset() + 10;
      const w = Math.min(390, Math.max(280, vp.width - 24));
      el.style.width = w + 'px';
      const h = el.offsetHeight || 260;
      const left = Math.max(12, Math.min(vp.width - w - 12, rect.left + rect.width / 2 - w / 2));
      let top = rect.bottom + 10;
      if (top + h > vp.top + vp.height - 12) {
        const above = rect.top - h - 10;
        if (above >= minTop) top = above;
        else top = Math.max(minTop, vp.top + vp.height - h - 12);
      }
      el.style.left = Math.round(left) + 'px';
      el.style.top = Math.round(Math.max(minTop, top)) + 'px';
      window.__icsNativeScroll?.notifyOverlayState?.();
    }

    function hide() {
      clearTimeout(lookupTimer);
      lookupTimer = 0;
      lookupState = null;
      if (popoverEl) popoverEl.hidden = true;
      window.__icsNativeScroll?.notifyOverlayState?.();
    }

    function cleanLookupQuery(anchor) {
      const raw = anchor.kind === 'formula' ? (anchor.formula_tex || anchor.quote || '') : (anchor.quote || '');
      return S.normSpace(raw.replace(/\$\$/g, ' ').replace(/\$/g, ' ')).slice(0, 260);
    }

    function rankRelatedAnnotations(query, sourceQuote, sourceHeading, beforeOnly) {
      const note = store.currentNote;
      const lkey = store.currentLectureKey();
      const curCourseId = String((note && note.course_id) || '');
      const source = { ...note, lecture_key: lkey };
      const curDate = String((note && note.date) || '');
      const normSelf = S.normFormula(sourceQuote);
      const normSelfHead = S.normSpace(sourceHeading);

      const candidates = [];
      const seenIds = new Set();
      for (let i = 0; i < store.allItems.length; i++) {
        const a = store.allItems[i];
        if (!a || a.deleted_at || !a.id || seenIds.has(a.id)) continue;
        if (!links.sameCourse(source, a)) continue;
        if (beforeOnly && curDate && (!a.date || a.date >= curDate)) continue;
        if (store.matchesCurrentNote(a)) {
          const aNorm = S.normFormula(a.formula_tex || a.quote || '');
          const aHead = S.normSpace(a.heading || '');
          if (normSelf && aNorm && (aNorm === normSelf || aNorm.indexOf(normSelf) >= 0 || normSelf.indexOf(aNorm) >= 0) &&
              (!normSelfHead || !aHead || normSelfHead === aHead)) {
            continue;
          }
        }
        seenIds.add(a.id);
        candidates.push(a);
      }
      const ranked = links.rank(candidates, { course_id: curCourseId, labels: [] }, query);
      return ranked.filter(r => r.score > 0).slice(0, 6).map(r => ({
        item: r.a,
        sameLecture: store.matchesCurrentNote(r.a),
      }));
    }

    function renderPopover() {
      const el = ensureEl();
      if (!lookupState) return;
      const st = lookupState;
      el.replaceChildren();

      const head = document.createElement('div');
      head.className = 'ics-related-head';
      const titleWrap = document.createElement('div');
      titleWrap.className = 'ics-related-title-wrap';
      const title = document.createElement('strong');
      title.textContent = '相关内容';
      const qChip = document.createElement('span');
      qChip.className = 'ics-related-query';
      ICS.render.mathPreview(qChip, st.anchor.kind === 'formula' ? '$' + (st.anchor.formula_tex || st.query) + '$' : st.displayQuery);
      qChip.title = st.query;
      titleWrap.append(title, qChip);

      const closeBtn = document.createElement('button');
      closeBtn.type = 'button';
      closeBtn.className = 'ics-related-close';
      closeBtn.textContent = '×';
      closeBtn.setAttribute('aria-label', '关闭');
      closeBtn.onclick = hide;
      head.append(titleWrap, closeBtn);

      const controls = document.createElement('div');
      controls.className = 'ics-related-controls';
      const scopeGroup = document.createElement('div');
      scopeGroup.className = 'ics-related-scopes';
      [
        { id: 'course', label: '当前课程' },
        { id: 'all', label: '全部笔记' }
      ].forEach(opt => {
        const b = document.createElement('button');
        b.type = 'button';
        b.textContent = opt.label;
        if (st.scope === opt.id) b.className = 'active';
        b.onclick = () => {
          if (st.scope === opt.id) return;
          openLookup(st.anchor, st.rect, { scope: opt.id, beforeOnly: st.beforeOnly });
        };
        scopeGroup.appendChild(b);
      });
      controls.appendChild(scopeGroup);

      if (store.currentNote && store.currentNote.date) {
        const beforeLabel = document.createElement('label');
        beforeLabel.className = 'ics-related-before';
        const beforeCheck = document.createElement('input');
        beforeCheck.type = 'checkbox';
        beforeCheck.checked = !!st.beforeOnly;
        beforeCheck.onchange = () => {
          openLookup(st.anchor, st.rect, { scope: st.scope, beforeOnly: !!beforeCheck.checked });
        };
        const beforeSpan = document.createElement('span');
        beforeSpan.textContent = '仅看此前课次';
        beforeLabel.append(beforeCheck, beforeSpan);
        controls.appendChild(beforeLabel);
      }

      const body = document.createElement('div');
      body.className = 'ics-related-body';

      if (st.loading) {
        const loadingEl = document.createElement('div');
        loadingEl.className = 'ics-related-status';
        loadingEl.textContent = '正在查找相关内容…';
        body.appendChild(loadingEl);
      } else if (st.error) {
        const errEl = document.createElement('div');
        errEl.className = 'ics-related-status ics-related-error';
        errEl.textContent = st.error;
        body.appendChild(errEl);
      } else if (!st.notes.length && !st.annotations.length) {
        const emptyEl = document.createElement('div');
        emptyEl.className = 'ics-related-status';
        emptyEl.textContent = '未找到匹配的相关笔记或批注';
        body.appendChild(emptyEl);
        if (st.scope === 'course' || st.beforeOnly) {
          const widenBtn = document.createElement('button');
          widenBtn.type = 'button';
          widenBtn.className = 'ics-related-widen';
          widenBtn.textContent = '放宽到全部笔记';
          widenBtn.onclick = () => {
            openLookup(st.anchor, st.rect, { scope: 'all', beforeOnly: false });
          };
          body.appendChild(widenBtn);
        }
      } else {
        if (st.notes.length) {
          const nHead = document.createElement('div');
          nHead.className = 'ics-related-group';
          nHead.textContent = '相关笔记';
          body.appendChild(nHead);

          st.notes.forEach(item => {
            const rowBtn = document.createElement('button');
            rowBtn.type = 'button';
            rowBtn.className = 'ics-related-item';
            const meta = document.createElement('div');
            meta.className = 'ics-related-meta';
            meta.textContent = [
              item.courseTitle || '',
              item.date || '',
              item.sameLecture ? '本讲其他段落' : '',
              item.heading || item.lectureTitle || ''
            ].filter(Boolean).join(' · ');

            const excerpt = document.createElement('div');
            excerpt.className = 'ics-related-excerpt';
            ICS.render.mathPreview(excerpt, item.excerpt, st.query);
            rowBtn.append(meta, excerpt);
            rowBtn.onclick = () => {
              const retPos = window.ICSApp && window.ICSApp.currentPosition ? window.ICSApp.currentPosition() : null;
              const q = st.query;
              hide();
              S.post({
                type: 'openRelatedTarget',
                noteId: String(item.noteId || ''),
                heading: String(item.heading || ''),
                anchor: String(item.anchor || ''),
                query: q,
                returnPosition: retPos
              });
            };
            body.appendChild(rowBtn);
          });
        }

        if (st.annotations.length) {
          const aHead = document.createElement('div');
          aHead.className = 'ics-related-group';
          aHead.textContent = '我的批注';
          body.appendChild(aHead);

          st.annotations.forEach(entry => {
            const a = entry.item;
            const rowBtn = document.createElement('button');
            rowBtn.type = 'button';
            rowBtn.className = 'ics-related-item';
            const meta = document.createElement('div');
            meta.className = 'ics-related-meta';
            meta.textContent = [
              a.course_title || a.course_id || '',
              a.date || '',
              entry.sameLecture ? '本讲其他标记' : '',
              a.heading || '',
              S.describe(a)
            ].filter(Boolean).join(' · ');

            const snippet = document.createElement('div');
            snippet.className = 'ics-related-excerpt';
            const qText = a.formula_tex ? '$' + a.formula_tex + '$' : a.quote || '';
            ICS.render.mathPreview(snippet, a.note ? (qText + ' — ' + a.note) : qText);
            rowBtn.append(meta, snippet);
            rowBtn.onclick = () => {
              const retPos = window.ICSApp && window.ICSApp.currentPosition ? window.ICSApp.currentPosition() : null;
              hide();
              S.post({
                type: 'openAnnotationTarget',
                annotationId: String(a.id || ''),
                lectureKey: String(a.lecture_key || ''),
                noteId: String(a.note_id || ''),
                courseId: String(a.course_id || ''),
                heading: String(a.heading || ''),
                quote: String(a.quote || ''),
                returnPosition: retPos
              });
            };
            body.appendChild(rowBtn);
          });
        }
      }

      el.append(head, controls, body);
      positionPopover(el, st.rect);
    }

    function openLookup(anchor, rect, overrides) {
      if (!store.currentNote || store.currentOpts.relatedLookup !== true || store.currentOpts.print) return;
      ensureEl();
      callbacks.onBeforeOpen?.();
      clearTimeout(lookupTimer);

      const query = cleanLookupQuery(anchor);
      if (!query) {
        S.showToast('请先选择文字或公式');
        return;
      }

      const requestId = 'rel_' + (++lookupSeq) + '_' + Date.now().toString(36);
      const sourceNoteId = String(store.currentOpts.readerID || (store.currentNote && store.currentNote.id) || '');
      const sourceLectureKey = store.currentLectureKey();
      const scope = (overrides && overrides.scope) || (store.currentNote.course_id ? 'course' : 'all');
      const beforeOnly = !!(overrides && overrides.beforeOnly);
      const sourceHeading = anchor.heading || '';
      const sourceQuote = anchor.quote || '';

      const matchedAnns = rankRelatedAnnotations(query, sourceQuote, sourceHeading, beforeOnly);
      lookupState = {
        requestId,
        sourceNoteId,
        sourceLectureKey,
        query,
        displayQuery: query.length > 32 ? query.slice(0, 32) + '…' : query,
        sourceHeading,
        sourceQuote,
        scope,
        beforeOnly,
        rect: rect || (function () {
          const vp = S.getViewport();
          return { left: vp.width / 2 - 40, top: vp.top + 120, width: 80, height: 24, bottom: vp.top + 144 };
        })(),
        loading: true,
        error: null,
        notes: [],
        annotations: matchedAnns,
        anchor
      };
      renderPopover();

      lookupTimer = setTimeout(() => {
        if (lookupState && lookupState.requestId === requestId && lookupState.loading) {
          lookupState.loading = false;
          lookupState.error = '查找相关内容超时，请重试';
          renderPopover();
        }
      }, 15000);

      S.post({
        type: 'lookupRelated',
        requestId,
        query,
        sourceNoteId,
        sourceLectureKey,
        sourceHeading,
        sourceQuote,
        scope,
        beforeOnly,
        annotationIds: matchedAnns.slice(0, 3).map(entry => entry.item.id)
      });
    }

    function lookupLink(query, annotationIds, annotationsOnly, done) {
      clearTimeout(pickerRequest?.timer);
      const requestId = 'link_' + (++lookupSeq);
      const sourceNoteId = store.currentOpts.readerID;
      const source = callbacks.getModalSource() || {};
      const timer = setTimeout(() => {
        if (pickerRequest?.requestId === requestId) {
          pickerRequest = null;
          done({ ok: false });
        }
      }, 15000);
      pickerRequest = { requestId, sourceNoteId, done, timer };
      S.post({
        type: 'lookupRelated',
        requestId,
        sourceNoteId,
        query,
        annotationIds,
        annotationsOnly,
        scope: 'course',
        sourceHeading: source.heading || '',
        sourceQuote: source.quote || ''
      });
    }

    function receiveResults(payload) {
      if (pickerRequest && payload?.requestId === pickerRequest.requestId) {
        const req = pickerRequest;
        pickerRequest = null;
        clearTimeout(req.timer);
        if (callbacks.isModalOpen() && req.sourceNoteId === store.currentOpts.readerID && payload.sourceNoteId === req.sourceNoteId) {
          req.done(payload);
        }
        return;
      }
      if (!payload || !lookupState || !store.currentNote) return;
      if (payload.requestId !== lookupState.requestId) return;
      const activeNoteId = String(store.currentOpts.readerID || (store.currentNote && store.currentNote.id) || '');
      if (payload.sourceNoteId && payload.sourceNoteId !== activeNoteId) return;
      clearTimeout(lookupTimer);
      lookupTimer = 0;
      lookupState.loading = false;
      if (payload.ok === false) {
        lookupState.error = String(payload.message || '查找失败');
        lookupState.notes = [];
      } else {
        lookupState.annotations = links.reorder(lookupState.annotations, payload.annotationIds, entry => entry.item.id);
        lookupState.error = null;
        lookupState.notes = Array.isArray(payload.notes) ? payload.notes : [];
      }
      renderPopover();
    }

    function cancelPickerRequest() {
      clearTimeout(pickerRequest?.timer);
      pickerRequest = null;
    }

    function clear() {
      hide();
      cancelPickerRequest();
      popoverEl?.replaceChildren();
    }

    return {
      ensureEl,
      openLookup,
      lookupLink,
      receiveResults,
      cancelPickerRequest,
      hide,
      clear,
      isOpen: () => !!(popoverEl && !popoverEl.hidden),
      contains: target => !!(popoverEl && popoverEl.contains(target)),
    };
  }

  return { createRelatedController };
})();
