/* Coordinator and public API for personal highlights, annotations, related lookup,
 * and course summary across macOS, Windows, and GitHub Pages. */
(function () {
  const S = window.ICS.annotationState;
  const A = window.ICS.annotationAnchors;
  const store = S.createStore();

  let editor = null;
  let related = null;
  let summary = null;
  let listenersBound = false;

  function paint() {
    A.paintLectureAnnotations(store, {
      onQuickUpdate: quickUpdateTag,
      onEdit: id => editor.openEditDialog(id),
      onDelete: deleteById,
      onOpenSummary: (items, opts) => summary.open(items, opts),
      onNavigate: navigateToMark,
      onOpenPassage: openPassage,
    });
  }

  function upsertLocalAndPost(item) {
    if (store.currentOpts.readOnly) return;
    store.upsertItem(item);
    S.post({ type: 'annotationUpsert', item });
    paint();
    if (store.summaryOpen) summary.render(false);
  }

  function deleteById(id) {
    if (store.currentOpts.readOnly) return;
    store.removeItem(id);
    if (store.activePopoverId === id) editor.hidePopover();
    S.post({ type: 'annotationDelete', id });
    paint();
    if (store.summaryOpen) summary.render(false);
  }

  function quickUpdateTag(id, nextTag, rank) {
    const target = store.findItem(id);
    if (!target) return;
    const updated = Object.assign({}, target, {
      tag: nextTag ?? S.statusOf(target),
      priority: rank === S.priorityOf(target) ? 0 : (rank ?? S.priorityOf(target)),
      updated_at: Date.now() / 1000
    });
    upsertLocalAndPost(updated);
  }

  function navigateToMark(ann) {
    if (store.matchesCurrentNote(ann)) {
      if (store.summaryOpen) summary.close();
      if (!A.focusAnnotationInCurrentNote({ annotationId: ann.id })) {
        S.showToast('原文位置已变化，请重新挂接批注');
      }
      return;
    }
    S.post({
      type: 'openAnnotationTarget',
      annotationId: ann.id,
      lectureKey: ann.lecture_key,
      noteId: ann.note_id || '',
      courseId: ann.course_id || '',
      heading: ann.heading || '',
      quote: ann.quote || ''
    });
  }

  function openPassage(ref) {
    if (store.summaryOpen) summary.close();
    S.post({
      type: 'openRelatedTarget',
      noteId: ICS.noteIdentity.canonical(ref.note_id),
      heading: ref.heading,
      anchor: ref.anchor,
      returnPosition: window.ICSApp?.currentPosition?.()
    });
  }

  function toggleVisibility(force) {
    store.hiddenMode = typeof force === 'boolean' ? force : !store.hiddenMode;
    document.documentElement.classList.toggle('hide-annotations', store.hiddenMode);
    editor?.hideSelectionBar();
    editor?.hidePopover();
    related?.hide();
    editor?.hideFormulaActions();
    S.post({ type: 'annotationsVisibility', hidden: store.hiddenMode });
    S.showToast(store.hiddenMode ? '已暂时隐藏个人批注（按 M 恢复）' : '已显示个人批注');
    return store.hiddenMode;
  }

  related = window.ICS.annotationRelated.createRelatedController(store, {
    onBeforeOpen: () => {
      editor?.hideSelectionBar();
      editor?.hidePopover();
      editor?.hideFormulaActions();
    },
    getModalSource: () => editor?.getModalSource(),
    isModalOpen: () => !!(editor && editor.isDialogOpen()),
  });

  summary = window.ICS.annotationSummary.createSummaryController(store, {
    onBeforeOpen: () => {
      editor?.ensureChrome();
      editor?.hideSelectionBar();
      editor?.hidePopover();
      editor?.hideFormulaActions();
    },
    onAfterClose: () => paint(),
    onQuickUpdate: quickUpdateTag,
    onEdit: id => editor.openEditDialog(id),
    onDelete: deleteById,
    onNavigate: navigateToMark,
    onOpenPassage: openPassage,
  });

  editor = window.ICS.annotationEditor.createEditorController(store, {
    onPaint: paint,
    onUpsert: upsertLocalAndPost,
    onDelete: deleteById,
    onQuickUpdate: quickUpdateTag,
    onOpenRelated: (anchor, rect) => related.openLookup(anchor, rect),
    onLookupLink: (query, ids, annotationsOnly, done) => related.lookupLink(query, ids, annotationsOnly, done),
    onCancelPicker: () => related.cancelPickerRequest(),
    isRelatedTarget: target => related.contains(target),
    shouldHideRelatedOnMouseDown: (target, selectionBar, formulaLookup) => (
      related.isOpen() && !related.contains(target) &&
      !(selectionBar && selectionBar.contains(target)) &&
      !(formulaLookup && formulaLookup.contains(target))
    ),
    onHideRelated: () => related.hide(),
  });

  function ensureReady() {
    summary.ensureEl();
    editor.ensureChrome();
    related.ensureEl();
    S.ensureToast();
    if (listenersBound) return;
    listenersBound = true;

    document.addEventListener('click', e => {
      if ((!store.currentNote && !store.summaryOpen) || store.currentOpts.print) return;
      if (summary.handleClick(e)) return;

      const rebindBtn = e.target.closest('[data-rebind]');
      if (rebindBtn) { editor.startRebind(rebindBtn.dataset.rebind); return; }
      const odelBtn = e.target.closest('[data-odel]');
      if (odelBtn) { deleteById(odelBtn.dataset.odel); return; }

      if (editor.handleRebindClick(e.target)) return;

      const hl = e.target.closest('.ics-user-hl, .ics-user-hl-math, .ics-inline-tag');
      if (hl && hl.dataset.annId && !store.hiddenMode) {
        const sel = window.getSelection();
        if (sel && !sel.isCollapsed) return;
        editor.openPopover(hl.dataset.annId, hl);
      }
    });

    window.addEventListener('keydown', e => {
      if (e.isComposing || editor.isDialogOpen()) return;
      const inField = e.target instanceof Element && e.target.closest('input, textarea, select, [contenteditable]');
      if (e.key === 'Escape') {
        if (!inField && A.clearReaderSelection()) {
          editor.hideSelectionBar();
          e.preventDefault();
          return;
        }
        if (related.isOpen()) { related.hide(); e.preventDefault(); return; }
        if (store.rebindItem) { editor.cancelRebind(); e.preventDefault(); return; }
        if (store.activePopoverId) { editor.hidePopover(); e.preventDefault(); return; }
        if (store.summaryOpen && store.currentNote) { summary.close(); e.preventDefault(); return; }
      }
      if (inField) return;
      if (store.activePopoverId && (e.key === 'Backspace' || e.key === 'Delete')) {
        e.preventDefault();
        deleteById(store.activePopoverId);
        return;
      }
      if (!e.metaKey && !e.ctrlKey && !e.altKey && !e.shiftKey && (e.key === 'm' || e.key === 'M')) {
        if (!store.currentNote || store.summaryOpen || store.currentOpts.print) return;
        const sel = window.getSelection();
        if (sel && !sel.isCollapsed) return;
        e.preventDefault();
        toggleVisibility();
      }
    });
  }

  window.ICSAnnotations = {
    describe: S.describe,
    questionAnchor: anchor => store.makePayload(anchor),
    draftAnswer: function (readerID, text, anchor, top) {
      if (!store.currentOpts.sideQuestion || readerID !== store.currentOpts.readerID || store.summaryOpen) return false;
      if (!anchor) {
        const blocks = Array.from(document.querySelectorAll('#prose p, #prose li')).filter(A.isAnnotatableBlock);
        const block = blocks.find(el => el.getBoundingClientRect().bottom > top) || blocks.at(-1);
        if (!block) return false;
        const quote = A.buildCanonicalMap(block).fullText.trim().slice(0, 160);
        if (!quote) return false;
        anchor = { kind: 'highlight', heading: A.enclosingHeading(block), quote };
      }
      editor.openCreateDialog(anchor, '', text);
      return true;
    },
    showToast: S.showToast,
    receiveRelatedResults: payload => related.receiveResults(payload),

    onNoteRendered: function (noteObj, opts) {
      ensureReady();
      editor.closeDialogIfOpen();
      editor.cancelRebind();
      editor.hideSelectionBar();
      editor.hidePopover();
      related.hide();
      editor.hideFormulaActions();
      if (store.summaryOpen) {
        summary.hideImmediate();
        S.post({ type: 'summaryViewChanged', open: false });
      }
      store.setNoteContext(noteObj, opts);
      paint();
      if (store.currentOpts.request && store.currentOpts.request.annotationId) {
        setTimeout(() => { A.focusAnnotationInCurrentNote(store.currentOpts.request); }, 60);
      }
    },

    setAnnotations: function (items) {
      ensureReady();
      store.setAllItems(items);
      if (store.currentNote && !store.summaryOpen) paint();
      if (store.summaryOpen) summary.render(false);
    },

    openSummary: function (items, options) {
      ensureReady();
      summary.open(items, options || {});
    },

    closeSummary: () => summary.close(),

    toggleSummary: function (items, options) {
      ensureReady();
      if (store.summaryOpen) summary.close();
      else summary.open(items, options || {});
    },

    loadSummaryForPrint: function (items, title) {
      ensureReady();
      summary.loadForPrint(items, title);
    },

    focusAnnotation: A.focusAnnotationInCurrentNote,
    toggleVisibility,
    onScrollStart: function () {
      editor?.hideFormulaActions();
      editor?.hideSelectionBar();
      editor?.hidePopover();
    },

    clear: function () {
      editor.clear();
      related.clear();
      summary.clear();
      store.reset();
      S.clearToast();
    }
  };
})();
