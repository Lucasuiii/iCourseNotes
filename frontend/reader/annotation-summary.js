/* Cross-course annotation summary view, filtering, and export triggers. */
window.ICS = window.ICS || {};
window.ICS.annotationSummary = (() => {
  const S = window.ICS.annotationState;
  const links = window.ICS.annotationLinks;

  function createSummaryController(store, callbacks) {
    let summaryEl = null;
    let returnTop = 0;

    function ensureEl() {
      if (summaryEl) return summaryEl;
      summaryEl = document.createElement('section');
      summaryEl.id = 'ics-annotation-summary';
      summaryEl.className = 'ics-summary-view';
      summaryEl.hidden = true;
      document.getElementById('page').appendChild(summaryEl);
      return summaryEl;
    }

    function filteredItems(ignoreStatus) {
      const f = store.summaryFilter;
      const q = S.normSpace(f.query).toLowerCase();
      return store.allItems.filter(a => {
        if (!a || a.deleted_at) return false;
        const cTitle = a.course_title || a.course_id || '未命名课程';
        if (f.course !== 'ALL' && cTitle !== f.course && a.course_id !== f.course) return false;
        if (!ignoreStatus && f.status === 'UNRESOLVED' && !S.pending(a)) return false;
        if (!ignoreStatus && f.status === '已掌握' && S.statusOf(a) !== '已掌握') return false;
        if (f.rank && S.priorityOf(a) !== f.rank) return false;
        if (f.label && !(a.labels || []).includes(f.label)) return false;
        if (q) {
          const hay = S.normSpace([a.course_title, a.lecture_title, a.heading, a.quote, a.note, S.describe(a)].join(' ')).toLowerCase();
          if (hay.indexOf(q) < 0) return false;
        }
        return true;
      });
    }

    function render(forPrint) {
      const el = ensureEl();
      const courses = [];
      store.allItems.forEach(a => {
        if (!a || a.deleted_at) return;
        const c = a.course_title || a.course_id || '未命名课程';
        if (courses.indexOf(c) < 0) courses.push(c);
      });
      courses.sort();
      if (store.summaryFilter.course !== 'ALL' && courses.indexOf(store.summaryFilter.course) < 0) {
        store.summaryFilter.course = 'ALL';
      }
      const labels = store.knownLabels();
      if (!labels.includes(store.summaryFilter.label)) store.summaryFilter.label = '';
      const unresolvedTotal = filteredItems(true).filter(S.pending).length;
      const items = filteredItems(false).sort((a, b) => S.priorityOf(b) - S.priorityOf(a));
      const titleText = store.summaryFilter.course === 'ALL' ? '全部课程标记汇总' : (store.summaryFilter.course + ' · 标记汇总');

      const headerHtml =
        '<header class="note-head">' +
          '<div class="note-kicker">跨课复习索引</div>' +
          '<h1 class="note-title">' + S.esc(titleText) + '</h1>' +
          '<div class="note-meta">' +
            '<span>当前筛选 ' + items.length + ' 条</span>' +
            '<span>待复习 ' + unresolvedTotal + ' 条</span>' +
          '</div>' +
        '</header>';

      const controlsHtml = forPrint ? '' :
        '<div class="ics-sum-toolbar">' +
          '<div class="ics-sum-row">' +
            '<select id="ics-sum-course" class="ics-sum-select">' +
              '<option value="ALL">全部课程（' + courses.length + ' 门）</option>' +
              courses.map(c => '<option value="' + S.esc(c) + '"' + (store.summaryFilter.course === c ? ' selected' : '') + '>' + S.esc(c) + '</option>').join('') +
            '</select>' +
            '<select id="ics-sum-rank" class="ics-sum-select" aria-label="重要程度"><option value="0">全部星级</option><option value="1">★ 重点</option><option value="2">★★ 核心</option></select>' +
            (labels.length ? '<select id="ics-sum-label" class="ics-sum-select" aria-label="自定义标签"><option value="">全部标签</option>' +
              labels.map(label => '<option value="' + S.esc(label) + '">#' + S.esc(label) + '</option>').join('') + '</select>' : '') +
            '<input id="ics-sum-search" type="search" class="ics-sum-search" placeholder="搜索摘录、公式或批注…" value="' + S.esc(store.summaryFilter.query) + '">' +
            '<div class="ics-sum-spacer"></div>' +
            (store.currentNote ? '<button type="button" id="ics-sum-back" class="ics-sum-btn">← 返回正文</button>' : '') +
          '</div>' +
          '<div class="ics-sum-row">' +
            '<div class="ics-sum-pills">' +
              [
                { k: 'ALL', label: '全部' },
                { k: 'UNRESOLVED', label: '待复习 (' + unresolvedTotal + ')' },
                { k: '已掌握', label: '✓ 已掌握' }
              ].map(p => '<button type="button" data-sfilter="' + S.esc(p.k) + '" class="ics-sum-pill' + (store.summaryFilter.status === p.k ? ' active' : '') + '">' + S.esc(p.label) + '</button>').join('') +
            '</div>' +
            '<div class="ics-sum-spacer"></div>' +
            '<button type="button" id="ics-sum-export-md" class="ics-sum-btn" ' + (!items.length ? 'disabled' : '') + '>导出清单 Markdown…</button>' +
            '<button type="button" id="ics-sum-export-pdf" class="ics-sum-btn" ' + (!items.length ? 'disabled' : '') + '>导出清单 PDF…</button>' +
          '</div>' +
        '</div>';

      let cardsHtml = '';
      if (!items.length) {
        cardsHtml = '<div class="ics-sum-empty">没有符合当前筛选条件的批注。</div>';
      } else {
        cardsHtml = '<div class="ics-sum-list">' + items.map(a => {
          const lecInfo = [a.course_title || a.course_id, a.date, a.lecture_title].filter(Boolean).join(' · ');
          const secInfo = a.heading ? ' · ' + a.heading : '';
          const quoteBlock = a.kind === 'formula'
            ? '<div class="ics-sum-quote ics-sum-formula">$$' + S.esc(a.formula_tex || a.quote) + '$$</div>'
            : '<div class="ics-sum-quote">「' + S.esc(a.quote) + '」</div>';
          const actions = forPrint || store.currentOpts.readOnly ? '' :
            '<div class="ics-sum-card-actions">' +
              (S.pending(a) ? '<button type="button" data-sresolve="' + S.esc(a.id) + '" class="ics-margin-good">✓ 已掌握</button>' : '') +
              '<button type="button" data-sedit="' + S.esc(a.id) + '">编辑</button>' +
              '<button type="button" data-sdel="' + S.esc(a.id) + '" class="ics-margin-del">删除</button>' +
            '</div>';
          const desc = S.describe(a);
          return '<article class="ics-sum-card" data-sid="' + S.esc(a.id) + '">' +
            '<div class="ics-sum-card-head">' +
              '<span class="ics-sum-course-label">' + S.esc(lecInfo + secInfo) + '</span>' +
              '<div class="ics-sum-head-right">' +
                (desc ? '<span class="ics-sum-tag" data-tag="' + S.esc(S.statusOf(a)) + '">' + S.esc(desc) + '</span>' : '') +
                actions +
              '</div>' +
            '</div>' +
            quoteBlock +
            (a.note ? '<div class="ics-sum-note">' + S.esc(a.note) + '</div>' : '') +
          '</article>';
        }).join('') + '</div>';
      }

      el.innerHTML = headerHtml + controlsHtml + cardsHtml;
      const related = links.graph(store.allItems);
      if (!forPrint) el.querySelectorAll('.ics-sum-card').forEach(card => {
        const item = related.records.get(card.dataset.sid);
        if (item) links.attach(card, item, related.related(item), callbacks.onNavigate, store.currentOpts.relatedLookup ? callbacks.onOpenPassage : null);
      });
      el.querySelectorAll('.ics-sum-quote, .ics-sum-note, .ics-sum-course-label').forEach(node =>
        ICS.render.annotationText(node, node.textContent));

      if (forPrint) {
        S.post({ type: 'printReady', katexErrors: el.querySelectorAll('.katex-error').length, figures: 0 });
        return;
      }

      S.post({ type: 'summaryViewChanged', open: true });

      const cSel = document.getElementById('ics-sum-course');
      if (cSel) cSel.onchange = () => { store.summaryFilter.course = cSel.value; render(false); };
      for (const key of ['rank', 'label']) {
        const select = document.getElementById('ics-sum-' + key);
        if (!select) continue;
        select.value = String(store.summaryFilter[key] || (key === 'rank' ? 0 : ''));
        select.onchange = () => {
          store.summaryFilter[key] = key === 'rank' ? Number(select.value) : select.value;
          render(false);
        };
      }
      const sInp = document.getElementById('ics-sum-search');
      if (sInp) sInp.oninput = () => {
        store.summaryFilter.query = sInp.value;
        const pos = sInp.selectionStart;
        render(false);
        const nextInp = document.getElementById('ics-sum-search');
        if (nextInp) { nextInp.focus(); try { nextInp.setSelectionRange(pos, pos); } catch (e) {} }
      };
      const backBtn = document.getElementById('ics-sum-back');
      if (backBtn) backBtn.onclick = close;

      const expMd = document.getElementById('ics-sum-export-md');
      if (expMd) expMd.onclick = () => {
        S.post({
          type: 'exportAnnotationSummary',
          format: 'markdown',
          title: titleText,
          course: store.summaryFilter.course === 'ALL' ? '' : store.summaryFilter.course,
          status: store.summaryFilter.status,
          items
        });
      };
      const expPdf = document.getElementById('ics-sum-export-pdf');
      if (expPdf) expPdf.onclick = () => {
        S.post({
          type: 'exportAnnotationSummary',
          format: 'pdf',
          title: titleText,
          course: store.summaryFilter.course === 'ALL' ? '' : store.summaryFilter.course,
          status: store.summaryFilter.status,
          items
        });
      };
    }

    function open(items, options) {
      const el = ensureEl();
      callbacks.onBeforeOpen?.();
      if (Array.isArray(items)) store.setAllItems(items);
      if (options && options.course) store.summaryFilter.course = options.course;
      if (options && options.status) {
        store.summaryFilter.status = options.status;
        store.summaryFilter.label = '';
        store.summaryFilter.rank = 0;
      }

      if (!store.summaryOpen && window.__icsNativeScroll) {
        returnTop = S.getViewport().top;
        window.ICSApp.interruptRestoration();
      }
      store.summaryOpen = true;
      const content = document.getElementById('content');
      const empty = document.getElementById('empty');
      const toc = document.getElementById('toc');
      if (content) content.hidden = true;
      if (empty) empty.hidden = true;
      if (toc) toc.hidden = true;
      el.hidden = false;
      render(!!(options && options.print));
      if (!(options && options.print)) {
        if (window.__icsNativeScroll && window.ICSApp && typeof window.ICSApp.layout === 'function') {
          window.ICSApp.layout();
        }
        S.scrollTo(0, false);
      }
    }

    function close() {
      if (!store.summaryOpen) return;
      store.summaryOpen = false;
      if (summaryEl) summaryEl.hidden = true;
      const content = document.getElementById('content');
      const empty = document.getElementById('empty');
      const toc = document.getElementById('toc');
      if (store.currentNote) {
        if (content) content.hidden = false;
        if (window.ICSApp && typeof window.ICSApp.layout === 'function') window.ICSApp.layout();
        else if (toc && document.querySelectorAll('#prose h1, #prose h2, #prose h3, #prose h4').length) toc.hidden = false;
        callbacks.onAfterClose?.();
        if (window.__icsNativeScroll) S.scrollTo(returnTop, false);
      } else if (empty) {
        empty.hidden = false;
      }
      S.post({ type: 'summaryViewChanged', open: false });
    }

    function loadForPrint(items, title) {
      const el = ensureEl();
      store.currentNote = null;
      store.currentOpts = { print: true };
      document.documentElement.classList.add('print');
      store.allItems = Array.isArray(items) ? items : [];
      store.summaryFilter = { course: title || 'ALL', status: 'ALL', query: '', label: '', rank: 0 };
      if (title && !store.allItems.some(a => (a.course_title || a.course_id) === title)) {
        store.summaryFilter.course = 'ALL';
      }
      open(store.allItems, { print: true, course: store.summaryFilter.course, status: 'ALL' });
      const h1 = el.querySelector('.note-title');
      if (h1 && title) h1.textContent = title;
    }

    function handleClick(e) {
      if (!store.summaryOpen || !summaryEl || !summaryEl.contains(e.target)) return false;
      const pill = e.target.closest('[data-sfilter]');
      if (pill) {
        store.summaryFilter.status = pill.dataset.sfilter;
        render(false);
        return true;
      }
      const resBtn = e.target.closest('[data-sresolve]');
      if (resBtn) { e.stopPropagation(); callbacks.onQuickUpdate(resBtn.dataset.sresolve, '已掌握'); return true; }
      const edBtn = e.target.closest('[data-sedit]');
      if (edBtn) { e.stopPropagation(); callbacks.onEdit(edBtn.dataset.sedit); return true; }
      const dlBtn = e.target.closest('[data-sdel]');
      if (dlBtn) { e.stopPropagation(); callbacks.onDelete(dlBtn.dataset.sdel); return true; }
      const card = e.target.closest('.ics-sum-card');
      if (card) {
        const ann = store.allItems.find(x => x.id === card.dataset.sid);
        if (ann) callbacks.onNavigate(ann);
      }
      return true;
    }

    function hideImmediate() {
      store.summaryOpen = false;
      if (summaryEl) summaryEl.hidden = true;
    }

    function clear() {
      if (store.summaryOpen) close();
      if (summaryEl) summaryEl.replaceChildren();
    }

    return {
      ensureEl,
      open,
      close,
      hideImmediate,
      render,
      loadForPrint,
      handleClick,
      clear,
      contains: target => !!(summaryEl && summaryEl.contains(target)),
    };
  }

  return { createSummaryController };
})();
