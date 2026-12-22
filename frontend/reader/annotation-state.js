/* Shared annotation state, schema normalization, toast & host messaging. */
window.ICS = window.ICS || {};
window.ICS.annotationState = (() => {
  const MAX_NOTE_LENGTH = 8000;
  const charLength = s => Array.from(String(s || '')).length;
  const esc = s => window.ICS.render.escapeHtmlText(s == null ? '' : s);

  // Read the original single-tag format without rewriting old records on load.
  function statusOf(a) {
    if (['没看懂', '需要重做', '待复习'].includes(a.tag)) return '待复习';
    return a.tag === '已掌握' ? '已掌握' : '';
  }

  function priorityOf(a) {
    return a.priority ?? (a.tag === '考试重点' ? 1 : 0);
  }

  function pending(a) {
    return statusOf(a) === '待复习';
  }

  function describe(a, compact) {
    const rank = priorityOf(a);
    const level = compact ? '★'.repeat(rank) : ['', '★ 重点', '★★ 核心'][rank];
    const labels = (a.labels || []).map(label => '#' + label);
    if (compact && labels.length > 1) labels.splice(1, labels.length - 1, '+' + (labels.length - 1));
    return [level, statusOf(a), ...labels].filter(Boolean).join(compact ? ' ' : ' · ');
  }

  function texOf(el) {
    if (!el) return '';
    const a = el.querySelector('annotation[encoding="application/x-tex"]');
    return a ? a.textContent.trim() : (el.textContent || '').trim();
  }

  function normSpace(s) {
    return String(s || '').normalize('NFKC').replace(/\s+/g, ' ').trim();
  }

  function normFormula(s) {
    return String(s || '').normalize('NFKC').replace(/\s+/g, '');
  }

  function lectureKeyOf(noteObj, readerID) {
    if (noteObj && noteObj.sub_id) return String(noteObj.sub_id).trim();
    const nid = String((noteObj && noteObj.id) || readerID || '').trim();
    if (!nid) return '';
    const prefixes = ['data:', 'archive:', 'external:'];
    for (let i = 0; i < prefixes.length; i++) {
      if (nid.indexOf(prefixes[i]) === 0) return nid.slice(prefixes[i].length);
    }
    if (nid.length > 1 && 'dgl'.indexOf(nid[0]) >= 0 && /^\d+$/.test(nid.slice(1))) return nid.slice(1);
    if (nid.indexOf('aarchive-') === 0) return nid.slice(1);
    return nid;
  }

  function post(msg) {
    if (window.ICS.webMarks) return window.ICS.webMarks.receive(msg);
    try { window.webkit.messageHandlers.ics.postMessage(msg); } catch (e) {}
  }

  function readerTopOffset() {
    return parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--reader-top')) || 0;
  }

  function getViewport() {
    const api = window.__icsNativeScroll;
    if (api && typeof api.getViewport === 'function') return api.getViewport();
    return { top: 0, width: window.innerWidth, height: window.innerHeight };
  }

  function scrollTo(y, animated) {
    const target = Math.max(0, Number(y) || 0);
    const api = window.__icsNativeScroll;
    if (api && typeof api.scrollTo === 'function') {
      api.scrollTo(target, !!animated);
      return;
    }
    if (animated) window.scrollTo({ top: target, behavior: 'smooth' });
    else window.scrollTo(0, target);
  }

  function positionFloating(el, rect) {
    el.hidden = false;
    const vp = getViewport();
    const minTop = vp.top + readerTopOffset() + 8;
    const w = el.offsetWidth || 310;
    const h = el.offsetHeight || 36;
    const left = Math.max(12, Math.min(vp.width - w - 12, rect.left + rect.width / 2 - w / 2));
    let top = rect.top - h - 10;
    if (top < minTop) top = Math.min(vp.top + vp.height - h - 10, rect.bottom + 10);
    el.style.left = Math.round(left) + 'px';
    el.style.top = Math.round(Math.max(minTop, top)) + 'px';
  }

  let toastEl = null;
  let toastTimer = 0;

  function ensureToast() {
    if (toastEl) return toastEl;
    toastEl = document.createElement('div');
    toastEl.className = 'ics-mini-toast';
    toastEl.hidden = true;
    document.body.appendChild(toastEl);
    return toastEl;
  }

  function showToast(text) {
    const el = ensureToast();
    clearTimeout(toastTimer);
    el.textContent = text;
    el.hidden = false;
    toastTimer = setTimeout(() => { el.hidden = true; }, 1600);
  }

  function clearToast() {
    clearTimeout(toastTimer);
    toastTimer = 0;
    if (toastEl) {
      toastEl.hidden = true;
      toastEl.replaceChildren();
    }
  }

  function createStore() {
    const links = window.ICS.annotationLinks;
    const store = {
      currentNote: null,
      currentOpts: {},
      lectureItems: [],
      allItems: [],
      hiddenMode: false,
      summaryOpen: false,
      summaryFilter: { course: 'ALL', status: 'ALL', query: '', label: '', rank: 0 },
      activePopoverId: null,
      rebindItem: null,
      graph: links.graph([]),

      knownLabels() {
        return [...new Set(store.allItems.filter(a => !a.deleted_at).flatMap(a => a.labels || []))];
      },

      currentLectureKey() {
        return lectureKeyOf(store.currentNote, store.currentOpts.readerID);
      },

      rebuildGraph() {
        store.graph = links.graph(store.allItems);
        return store.graph;
      },

      makePayload(fields) {
        const lkey = store.currentLectureKey();
        return {
          id: fields.id || ('ann_' + Date.now().toString(36) + '_' + Math.random().toString(36).slice(2, 8)),
          lecture_key: fields.lecture_key || lkey,
          note_id: fields.note_id || String(store.currentOpts.readerID || (store.currentNote && store.currentNote.id) || ''),
          course_id: fields.course_id || String((store.currentNote && store.currentNote.course_id) || ''),
          course_title: fields.course_title || String((store.currentNote && store.currentNote.course_title) || ''),
          lecture_title: fields.lecture_title || String((store.currentNote && store.currentNote.title) || ''),
          date: fields.date || String((store.currentNote && store.currentNote.date) || ''),
          term_label: fields.term_label || String((store.currentNote && store.currentNote.term_label) || ''),
          kind: fields.kind || 'highlight',
          heading: fields.heading || '',
          quote: fields.quote || '',
          prefix: fields.prefix || '',
          suffix: fields.suffix || '',
          formula_tex: fields.formula_tex || '',
          tag: fields.tag || '',
          priority: fields.priority || 0,
          labels: fields.labels || [],
          note: fields.note || ''
        };
      },

      setNoteContext(noteObj, opts) {
        store.currentNote = noteObj;
        store.currentOpts = opts || {};
        const lkey = store.currentLectureKey();
        if (Array.isArray(store.currentOpts.allAnnotations)) {
          store.allItems = store.currentOpts.allAnnotations.filter(x => x && !x.deleted_at);
        }
        if (Array.isArray(store.currentOpts.annotations)) {
          store.lectureItems = store.currentOpts.annotations.filter(x => x && !x.deleted_at);
        } else {
          store.lectureItems = store.allItems.filter(x => x.lecture_key === lkey);
        }
        store.rebuildGraph();
      },

      setAllItems(items) {
        store.allItems = Array.isArray(items) ? items.filter(x => x && !x.deleted_at) : [];
        if (store.currentNote) {
          const lkey = store.currentLectureKey();
          store.lectureItems = store.allItems.filter(x => x.lecture_key === lkey);
        }
        store.rebuildGraph();
      },

      upsertItem(item) {
        const lkey = store.currentLectureKey();
        const idx = store.lectureItems.findIndex(x => x.id === item.id);
        if (item.lecture_key === lkey) {
          if (idx >= 0) store.lectureItems[idx] = item;
          else store.lectureItems.push(item);
        }
        const gIdx = store.allItems.findIndex(x => x.id === item.id);
        if (gIdx >= 0) store.allItems[gIdx] = item;
        else store.allItems.push(item);
        store.rebuildGraph();
      },

      removeItem(id) {
        store.lectureItems = store.lectureItems.filter(x => x.id !== id);
        store.allItems = store.allItems.filter(x => x.id !== id);
        store.rebuildGraph();
      },

      findItem(id) {
        return store.allItems.find(x => x.id === id) || store.lectureItems.find(x => x.id === id);
      },

      reset() {
        store.currentNote = null;
        store.currentOpts = {};
        store.lectureItems = [];
        store.allItems = [];
        store.activePopoverId = null;
        store.rebindItem = null;
        store.summaryFilter = { course: 'ALL', status: 'ALL', query: '', label: '', rank: 0 };
        store.graph = links.graph([]);
      }
    };
    return store;
  }

  return {
    MAX_NOTE_LENGTH,
    charLength,
    esc,
    statusOf,
    priorityOf,
    pending,
    describe,
    texOf,
    normSpace,
    normFormula,
    lectureKeyOf,
    post,
    readerTopOffset,
    getViewport,
    scrollTo,
    positionFloating,
    ensureToast,
    showToast,
    clearToast,
    createStore,
  };
})();
