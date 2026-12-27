/* Selection toolbar, highlight popover, modal editor (tags/labels/links), and orphan rebind mode. */
window.ICS = window.ICS || {};
window.ICS.annotationEditor = (() => {
  const S = window.ICS.annotationState;
  const A = window.ICS.annotationAnchors;
  const links = window.ICS.annotationLinks;

  function createEditorController(store, callbacks) {
    const dom = {};
    let pendingAnchor = null;
    let modalState = null;
    let hoveredFormula = null;
    let selectionTimer = 0;
    let previewTimer = 0;

    function ensureChrome() {
      if (dom.ready) return;
      dom.ready = true;

      dom.selectionBar = document.createElement('div');
      dom.selectionBar.className = 'ics-float-pill';
      dom.selectionBar.hidden = true;
      dom.selectionBar.innerHTML =
        '<button type="button" data-act="hl" class="ics-pill-accent">高亮</button>' +
        '<span class="ics-pill-sep ics-ann-sep">|</span>' +
        '<button type="button" data-act="tag" data-rank="1" title="重点">★ 重点</button>' +
        '<button type="button" data-act="tag" data-rank="2" title="核心">★★ 核心</button>' +
        '<button type="button" data-act="tag" data-tag="待复习" class="ics-pill-warn">待复习</button>' +
        '<button type="button" data-act="note" class="ics-pill-primary">+ 批注</button>' +
        '<span class="ics-pill-sep ics-related-sep" hidden>|</span>' +
        '<button type="button" data-act="ask" hidden>提问</button>' +
        '<button type="button" data-act="related" class="ics-pill-related" hidden>查找相关内容</button>';
      document.body.appendChild(dom.selectionBar);

      dom.popover = document.createElement('div');
      dom.popover.className = 'ics-float-pill';
      dom.popover.hidden = true;
      dom.popover.innerHTML =
        '<button type="button" data-rank="1" title="重点，再点取消">★ 重点</button>' +
        '<button type="button" data-rank="2" title="核心，再点取消">★★ 核心</button>' +
        '<button type="button" data-ptag="待复习">待复习</button>' +
        '<button type="button" data-ptag="已掌握">✓ 已掌握</button>' +
        '<span class="ics-pill-sep">|</span>' +
        '<button type="button" data-pop="edit">✎ 批注</button>' +
        '<button type="button" data-pop="del" class="ics-pill-danger" title="Backspace / Delete">删除</button>';
      document.body.appendChild(dom.popover);

      dom.formulaGhost = document.createElement('button');
      dom.formulaGhost.type = 'button';
      dom.formulaGhost.className = 'ics-formula-ghost';
      dom.formulaGhost.hidden = true;
      document.body.appendChild(dom.formulaGhost);

      dom.formulaLookup = document.createElement('button');
      dom.formulaLookup.type = 'button';
      dom.formulaLookup.className = 'ics-formula-ghost ics-formula-lookup';
      dom.formulaLookup.textContent = '查找相关内容';
      dom.formulaLookup.hidden = true;
      document.body.appendChild(dom.formulaLookup);

      dom.rebindBanner = document.createElement('div');
      dom.rebindBanner.className = 'ics-rebind-toast';
      dom.rebindBanner.hidden = true;
      document.body.appendChild(dom.rebindBanner);

      dom.dialog = document.createElement('dialog');
      dom.dialog.className = 'ics-ann-dialog';
      dom.dialog.setAttribute('aria-labelledby', 'ics-modal-title');
      dom.dialog.innerHTML =
        '<form method="dialog" class="ics-ann-form">' +
          '<div class="ics-ann-head">' +
            '<h3 id="ics-modal-title">个人批注</h3>' +
            '<div class="ics-rank" role="group" aria-label="重要程度">' +
              '<button type="button" data-rank="1" title="重点，再点取消" aria-label="重点">☆</button>' +
              '<button type="button" data-rank="2" title="核心，再点取消" aria-label="核心">☆</button>' +
            '</div>' +
            '<select id="ics-modal-tags" aria-label="复习状态"><option value="">无状态</option><option>待复习</option><option>已掌握</option></select>' +
          '</div>' +
          '<div id="ics-modal-quote" class="ics-ann-quote"></div>' +
          '<textarea id="ics-modal-input" rows="5" autofocus aria-label="我的批注" placeholder="写下你的理解，公式可用 $…$ 或 $$…$$"></textarea>' +
          '<div id="ics-note-preview" class="ics-note-text" aria-label="公式预览" hidden></div>' +
          '<div id="ics-modal-error" class="ics-ann-error" role="alert" hidden></div>' +
          '<div class="ics-label-field"><input id="ics-labels" aria-label="自定义标签" placeholder="＋ 标签，用空格分隔" autocomplete="off" maxlength="180">' +
            '<div id="ics-label-suggestions"></div></div>' +
          '<div class="ics-link-picker"></div>' +
          '<div class="ics-ann-foot">' +
            '<button type="button" id="ics-modal-del" class="ics-btn-danger" hidden>删除标记</button>' +
            '<div class="ics-ann-foot-right">' +
              '<button type="button" data-close="1" class="ics-btn-ghost">取消</button>' +
              '<button type="submit" class="ics-btn-solid">保存</button>' +
            '</div>' +
          '</div>' +
        '</form>';
      document.body.appendChild(dom.dialog);

      bindControls();
    }

    function setModalError(msg) {
      const err = document.getElementById('ics-modal-error');
      const input = document.getElementById('ics-modal-input');
      if (err) {
        err.textContent = msg || '';
        err.hidden = !msg;
      }
      if (input && typeof input.setCustomValidity === 'function') {
        input.setCustomValidity(msg || '');
      }
    }

    function hideSelectionBar() {
      clearTimeout(selectionTimer);
      if (dom.selectionBar) dom.selectionBar.hidden = true;
      pendingAnchor = null;
    }

    function hideFormulaActions() {
      if (dom.formulaGhost) dom.formulaGhost.hidden = true;
      if (dom.formulaLookup) dom.formulaLookup.hidden = true;
    }

    function configureSelectionBarForAnchor(anchor) {
      const opts = store.currentOpts;
      dom.selectionBar.querySelector('[data-act="ask"]').hidden = !opts.sideQuestion;
      const showRelated = opts.relatedLookup === true && !anchor.multiBlock;
      const formulaOnly = opts.readOnly || !!(anchor && anchor.formulaOnly);
      dom.selectionBar.querySelectorAll('[data-act="hl"], [data-act="tag"], [data-act="note"], .ics-ann-sep').forEach(el => {
        el.hidden = formulaOnly || (anchor.multiBlock && (el.dataset.act !== 'note' || !anchor.quote));
        if (el.dataset.act === 'note') el.textContent = anchor.multiBlock ? '+ 批注首段' : '+ 批注';
      });
      const relBtn = dom.selectionBar.querySelector('[data-act="related"]');
      const relSep = dom.selectionBar.querySelector('.ics-related-sep');
      if (relBtn) relBtn.hidden = !showRelated;
      if (relSep) relSep.hidden = !showRelated || formulaOnly;
    }

    function openPopover(id, anchorEl) {
      if (store.currentOpts.readOnly) return;
      ensureChrome();
      hideSelectionBar();
      const item = store.lectureItems.find(x => x.id === id);
      if (!item) return;
      store.activePopoverId = id;
      callbacks.onPaint?.();

      dom.popover.querySelectorAll('[data-ptag]').forEach(btn => {
        btn.classList.toggle('active', S.statusOf(item) === btn.dataset.ptag);
      });
      dom.popover.querySelectorAll('[data-rank]').forEach(btn => {
        btn.classList.toggle('active', S.priorityOf(item) === Number(btn.dataset.rank));
      });
      const live = document.querySelector('[data-ann-id="' + CSS.escape(id) + '"]') || anchorEl;
      if (live) S.positionFloating(dom.popover, live.getBoundingClientRect());
    }

    function hidePopover() {
      if (!dom.popover) return;
      const had = store.activePopoverId !== null;
      store.activePopoverId = null;
      dom.popover.hidden = true;
      if (had && !store.summaryOpen) callbacks.onPaint?.();
    }

    function renderRank() {
      dom.dialog.querySelectorAll('[data-rank]').forEach(btn => {
        const level = Number(btn.dataset.rank);
        btn.textContent = modalState.priority >= level ? '★' : '☆';
        btn.setAttribute('aria-pressed', String(modalState.priority === level));
      });
    }

    function labelValues(input) {
      return [...new Set(input.value.split(/[\s,，、#]+/u).filter(Boolean))];
    }

    function suggestLabels() {
      const field = document.getElementById('ics-labels');
      const list = document.getElementById('ics-label-suggestions');
      list.replaceChildren();
      const chosen = labelValues(field);
      if (chosen.length >= 5) return;
      store.knownLabels().filter(t => !chosen.includes(t)).slice(0, 5).forEach(t => {
        const button = document.createElement('button');
        button.type = 'button';
        button.textContent = '#' + t;
        button.onclick = () => {
          field.value = [...chosen, t].map(label => '#' + label).join(' ') + ' ';
          field.setCustomValidity('');
          field.focus();
          suggestLabels();
        };
        list.appendChild(button);
      });
    }

    function previewNote() {
      const preview = document.getElementById('ics-note-preview');
      const value = document.getElementById('ics-modal-input').value;
      preview.replaceChildren();
      if (value && /[$]|\\[([]/.test(value)) ICS.render.annotationText(preview, value);
      preview.hidden = !preview.querySelector('.katex');
    }

    function fitNoteInput() {
      const input = document.getElementById('ics-modal-input');
      const top = input.scrollTop;
      const atEnd = input.selectionEnd === input.value.length;
      input.style.height = 'auto';
      input.style.height = input.scrollHeight + 'px';
      input.scrollTop = atEnd && input === document.activeElement ? input.scrollHeight : top;
    }

    function resetEditor() {
      callbacks.onCancelPicker?.();
      clearTimeout(previewTimer);
      modalState = null;
      if (!dom.dialog) return;
      dom.dialog.querySelector('.ics-link-picker').replaceChildren();
      const note = document.getElementById('ics-modal-input');
      note.oninput = null;
      note.value = '';
      setModalError('');
      document.getElementById('ics-labels').value = '';
      document.getElementById('ics-modal-tags').value = '';
      for (const id of ['ics-modal-quote', 'ics-label-suggestions', 'ics-note-preview']) {
        document.getElementById(id).replaceChildren();
      }
    }

    function presentDialog() {
      const item = modalState.mode === 'edit' ? modalState.item : modalState;
      const isFormula = item.kind === 'formula';
      document.getElementById('ics-modal-title').textContent = isFormula ? '公式理解' : '个人批注';
      const quote = document.getElementById('ics-modal-quote');
      quote.classList.toggle('ics-ann-math', isFormula);
      // Keep the original anchor intact. Only the preview gets math delimiters.
      ICS.render.annotationText(quote, isFormula ? '$$' + (item.formula_tex || item.quote) + '$$' : item.quote);
      const input = document.getElementById('ics-modal-input');
      input.value = modalState.note || '';
      setModalError('');
      document.getElementById('ics-modal-del').hidden = modalState.mode !== 'edit';
      modalState.tag = S.statusOf(item);
      modalState.priority = S.priorityOf(item);
      document.getElementById('ics-modal-tags').value = modalState.tag;
      const labels = document.getElementById('ics-labels');
      labels.value = (item.labels || []).map(label => '#' + label).join(' ');
      labels.setCustomValidity('');
      const current = store.makePayload({});
      const source = modalState.mode === 'edit' ? { ...item } : { ...current, ...item };
      if (source.lecture_key === current.lecture_key && links.sameCourse(current, source)) {
        source.course_id ||= current.course_id;
        source.course_title ||= current.course_title;
        source.term_label ||= current.term_label;
      }
      const lookup = store.currentOpts.relatedLookup && links.sameCourse(current, source) ? callbacks.onLookupLink : null;
      modalState.selectedLinks = links.picker(dom.dialog.querySelector('.ics-link-picker'), source, store.allItems, input, lookup);
      renderRank();
      suggestLabels();
      dom.dialog.showModal();
      quote.scrollTop = quote.scrollLeft = 0;
      fitNoteInput();
      previewNote();
    }

    function openCreateDialog(anchor, initialTag, initialNote = '') {
      if (store.currentOpts.readOnly) return;
      ensureChrome();
      hideSelectionBar();
      hidePopover();
      modalState = {
        mode: 'create',
        kind: anchor.kind,
        heading: anchor.heading,
        quote: anchor.quote,
        prefix: anchor.prefix || '',
        suffix: anchor.suffix || '',
        formula_tex: anchor.formula_tex || '',
        tag: initialTag || '',
        note: initialNote
      };
      presentDialog();
    }

    function openEditDialog(id) {
      if (store.currentOpts.readOnly) return;
      ensureChrome();
      hideSelectionBar();
      hidePopover();
      const item = store.findItem(id);
      if (!item) return;
      modalState = { mode: 'edit', item, tag: item.tag || '', note: item.note || '' };
      presentDialog();
    }

    function startRebind(id) {
      const item = store.lectureItems.find(x => x.id === id);
      if (!item) return;
      store.rebindItem = item;
      dom.rebindBanner.innerHTML =
        '<span>正在重新挂接：「<span class="ics-rebind-quote"></span>」— 请划选新文字或点击目标段落/公式</span>' +
        '<button type="button" id="ics-cancel-rebind">取消 (Esc)</button>';
      ICS.render.mathPreview(dom.rebindBanner.querySelector('.ics-rebind-quote'), item.formula_tex ? '$' + item.formula_tex + '$' : item.quote);
      dom.rebindBanner.hidden = false;
      document.getElementById('ics-cancel-rebind').onclick = cancelRebind;
    }

    function cancelRebind() {
      store.rebindItem = null;
      if (dom.rebindBanner) dom.rebindBanner.hidden = true;
    }

    function handleRebindClick(target) {
      if (!store.rebindItem) return false;
      const disp = target.closest('#prose .katex-display');
      if (disp) {
        const tex = S.texOf(disp);
        const updatedF = Object.assign({}, store.rebindItem, {
          kind: 'formula',
          heading: A.enclosingHeading(disp),
          quote: tex,
          formula_tex: tex,
          prefix: '',
          suffix: '',
          updated_at: Date.now() / 1000
        });
        cancelRebind();
        callbacks.onUpsert(updatedF);
        S.showToast('已重新挂接到该公式');
        return true;
      }
      const blk = target.closest('#prose p, #prose li');
      if (blk && A.isAnnotatableBlock(blk)) {
        const selAnchor = A.extractSelectionAnchor(store.currentOpts);
        const map = A.buildCanonicalMap(blk);
        const nextQuote = selAnchor ? selAnchor.quote : map.fullText.slice(0, Math.min(48, map.fullText.length));
        const updatedP = Object.assign({}, store.rebindItem, {
          kind: 'highlight',
          heading: A.enclosingHeading(blk),
          quote: nextQuote,
          prefix: selAnchor ? selAnchor.prefix : '',
          suffix: selAnchor ? selAnchor.suffix : '',
          updated_at: Date.now() / 1000
        });
        window.getSelection().removeAllRanges();
        cancelRebind();
        callbacks.onUpsert(updatedP);
        S.showToast('已重新挂接到该段落');
        return true;
      }
      return false;
    }

    function isSelectionUI(target) {
      return [dom.selectionBar, dom.popover, dom.dialog].some(el => el?.contains(target))
        || !!callbacks.isRelatedTarget?.(target);
    }

    function bindControls() {
      dom.selectionBar.addEventListener('mousedown', e => { e.preventDefault(); });
      dom.selectionBar.addEventListener('click', e => {
        const btn = e.target.closest('button');
        if (!btn || !pendingAnchor) return;
        const act = btn.dataset.act;
        if (act === 'ask' && store.currentOpts.sideQuestion) {
          window.ICSApp.askSelection(pendingAnchor);
          hideSelectionBar();
          return;
        }
        if (act === 'hl' || act === 'tag') {
          const item = store.makePayload({
            kind: 'highlight',
            heading: pendingAnchor.heading,
            quote: pendingAnchor.quote,
            prefix: pendingAnchor.prefix,
            suffix: pendingAnchor.suffix,
            tag: btn.dataset.tag || '',
            priority: Number(btn.dataset.rank || 0),
            note: ''
          });
          window.getSelection().removeAllRanges();
          hideSelectionBar();
          callbacks.onUpsert(item);
        } else if (act === 'note') {
          const anchorCopy = Object.assign({}, pendingAnchor);
          window.getSelection().removeAllRanges();
          openCreateDialog(anchorCopy, '');
        } else if (act === 'related') {
          const relAnchor = Object.assign({}, pendingAnchor);
          const relRect = relAnchor.rect;
          window.getSelection().removeAllRanges();
          callbacks.onOpenRelated(relAnchor, relRect);
        }
      });

      dom.popover.addEventListener('mousedown', e => { e.preventDefault(); });
      dom.popover.addEventListener('click', e => {
        const tagBtn = e.target.closest('[data-ptag], [data-rank]');
        if (tagBtn && store.activePopoverId) {
          const id = store.activePopoverId;
          hidePopover();
          const tag = tagBtn.dataset.ptag;
          callbacks.onQuickUpdate(id, tagBtn.classList.contains('active') && tag ? '' : tag,
            tagBtn.dataset.rank ? Number(tagBtn.dataset.rank) : undefined);
          return;
        }
        const popBtn = e.target.closest('[data-pop]');
        if (!popBtn || !store.activePopoverId) return;
        const targetId = store.activePopoverId;
        if (popBtn.dataset.pop === 'del') {
          callbacks.onDelete(targetId);
        } else if (popBtn.dataset.pop === 'edit') {
          openEditDialog(targetId);
        }
      });

      dom.dialog.addEventListener('close', () => {
        if (!dom.dialog.open) resetEditor();
      });
      const field = document.getElementById('ics-labels');
      field.oninput = () => { field.setCustomValidity(''); suggestLabels(); };
      dom.dialog.querySelectorAll('[data-rank]').forEach(btn => {
        btn.onclick = () => {
          const rank = Number(btn.dataset.rank);
          modalState.priority = modalState.priority === rank ? 0 : rank;
          renderRank();
        };
      });
      document.getElementById('ics-modal-input').addEventListener('input', function () {
        fitNoteInput();
        const noteLen = S.charLength(this.value.trim());
        if (noteLen > S.MAX_NOTE_LENGTH) {
          setModalError('批注正文不能超过 ' + S.MAX_NOTE_LENGTH + ' 字（当前 ' + noteLen + ' 字），请精简后再保存。');
        } else {
          setModalError('');
        }
        clearTimeout(previewTimer);
        previewTimer = setTimeout(previewNote, 120);
      });
      document.getElementById('ics-modal-tags').addEventListener('change', function () {
        modalState.tag = this.value;
      });
      dom.dialog.addEventListener('click', e => {
        if (e.target === dom.dialog || e.target.closest('[data-close]')) dom.dialog.close();
      });
      document.getElementById('ics-modal-del').addEventListener('click', () => {
        if (modalState && modalState.mode === 'edit') {
          const id = modalState.item.id;
          dom.dialog.close();
          callbacks.onDelete(id);
        }
      });
      dom.dialog.addEventListener('keydown', e => {
        if (!e.isComposing && e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
          e.preventDefault();
          dom.dialog.querySelector('form').requestSubmit();
        }
      });
      dom.dialog.querySelector('form').addEventListener('submit', e => {
        e.preventDefault();
        if (!modalState) return;
        const input = document.getElementById('ics-modal-input');
        const noteVal = input.value.trim();
        const noteLen = S.charLength(noteVal);
        if (noteLen > S.MAX_NOTE_LENGTH) {
          const msg = '批注正文不能超过 ' + S.MAX_NOTE_LENGTH + ' 字（当前 ' + noteLen + ' 字），请精简后再保存。';
          setModalError(msg);
          if (typeof input.reportValidity === 'function') input.reportValidity();
          S.showToast(msg);
          input.focus();
          return;
        }
        const labels = labelValues(field);
        if (labels.length > 5 || labels.some(t => !/^[\p{L}\p{N}_·-]{1,16}$/u.test(t))) {
          field.setCustomValidity('最多 5 个标签，每个限 16 个字，可用中英文、数字、下划线、间隔号或短横线。');
          field.reportValidity();
          return;
        }
        let saved;
        if (modalState.mode === 'edit') {
          saved = Object.assign({}, modalState.item, {
            tag: modalState.tag,
            priority: modalState.priority,
            labels,
            note: noteVal,
            updated_at: Date.now() / 1000
          });
        } else {
          saved = store.makePayload({
            kind: modalState.kind,
            heading: modalState.heading,
            quote: modalState.quote,
            prefix: modalState.prefix,
            suffix: modalState.suffix,
            formula_tex: modalState.formula_tex,
            tag: modalState.tag,
            priority: modalState.priority,
            labels,
            note: noteVal
          });
        }
        saved.links = modalState.selectedLinks.links();
        saved.passages = modalState.selectedLinks.passages();
        dom.dialog.close();
        callbacks.onUpsert(saved);
      });

      function finishSelection(e, delay = 10) {
        if (isSelectionUI(e.target) || e.button > 0) return;
        clearTimeout(selectionTimer);
        selectionTimer = setTimeout(() => {
          if (!store.currentNote || (store.currentOpts.readOnly && !store.currentOpts.relatedLookup && !store.currentOpts.sideQuestion) ||
              store.currentOpts.print || store.summaryOpen || store.hiddenMode || store.rebindItem || dom.dialog.open) {
            return;
          }
          const anchor = A.extractSelectionAnchor(store.currentOpts, true);
          if (!anchor) return hideSelectionBar();
          hidePopover();
          pendingAnchor = anchor;
          configureSelectionBarForAnchor(anchor);
          S.positionFloating(dom.selectionBar, anchor.rect);
        }, delay);
      }

      document.addEventListener('selectionchange', e => {
        if (window.getSelection()?.isCollapsed) hideSelectionBar();
        else {
          hideFormulaActions();
          // Touch selection handles can move without a mouseup event.
          if (store.currentOpts.touchSelection) finishSelection(e, 200);
        }
      });
      document.addEventListener('mouseup', finishSelection);
      document.addEventListener('keyup', e => {
        if (e.shiftKey && e.key.startsWith('Arrow')) finishSelection(e);
      });
      document.addEventListener('mousedown', e => {
        if (!(e.target instanceof Element)) return;
        if (!isSelectionUI(e.target)) {
          hideSelectionBar();
          if (e.button === 0 && !e.shiftKey && !e.ctrlKey && e.detail <= 1 &&
              !e.target.closest('input,textarea,select,[contenteditable],button,a')) {
            if (A.clearReaderSelection()) hideSelectionBar();
          }
        }
        if (dom.popover && !dom.popover.hidden && !dom.popover.contains(e.target) &&
            !e.target.closest('.ics-user-hl, .ics-user-hl-math, .ics-inline-tag')) {
          hidePopover();
        }
        if (callbacks.shouldHideRelatedOnMouseDown?.(e.target, dom.selectionBar, dom.formulaLookup)) {
          callbacks.onHideRelated?.();
        }
      });

      document.addEventListener('mousemove', e => {
        const opts = store.currentOpts;
        if (!store.currentNote || (opts.readOnly && !opts.relatedLookup) || !dom.formulaGhost ||
            opts.print || store.summaryOpen || store.hiddenMode || (dom.dialog && dom.dialog.open)) return;
        if (e.buttons || !window.getSelection()?.isCollapsed) return hideFormulaActions();
        if (e.target === dom.formulaGhost || dom.formulaGhost.contains(e.target) ||
            (dom.formulaLookup && (e.target === dom.formulaLookup || dom.formulaLookup.contains(e.target)))) return;
        const disp = e.target.closest && e.target.closest('#prose .katex-display');
        if (!disp) {
          hoveredFormula = null;
          hideFormulaActions();
          return;
        }
        hoveredFormula = disp;
        const prose = document.getElementById('prose');
        const pr = prose.getBoundingClientRect();
        const dr = disp.getBoundingClientRect();
        const existingId = disp.dataset.annId;
        dom.formulaGhost.textContent = existingId ? '✎ 编辑理解' : '✎ 批注';
        dom.formulaGhost.hidden = !!opts.readOnly;
        const vp = S.getViewport();
        const gw = opts.readOnly ? 0 : dom.formulaGhost.offsetWidth || 64;
        const ghostLeft = Math.min(vp.width - gw - 10, Math.round(pr.right - gw));
        const ghostTop = Math.max(vp.top + S.readerTopOffset() + 8, Math.round(dr.top + dr.height / 2 - 13));
        dom.formulaGhost.style.left = ghostLeft + 'px';
        dom.formulaGhost.style.top = ghostTop + 'px';
        if (dom.formulaLookup) {
          if (opts.relatedLookup === true) {
            dom.formulaLookup.hidden = false;
            const lw = dom.formulaLookup.offsetWidth || 88;
            dom.formulaLookup.style.left = Math.max(10, ghostLeft - lw - 6) + 'px';
            dom.formulaLookup.style.top = ghostTop + 'px';
          } else {
            dom.formulaLookup.hidden = true;
          }
        }
      }, { passive: true });

      dom.formulaLookup.addEventListener('click', e => {
        e.stopPropagation();
        if (!hoveredFormula) return;
        const tex = S.texOf(hoveredFormula);
        if (!tex) return;
        const rect = hoveredFormula.getBoundingClientRect();
        callbacks.onOpenRelated({
          kind: 'formula',
          formulaOnly: true,
          heading: A.enclosingHeading(hoveredFormula),
          quote: tex,
          formula_tex: tex
        }, rect);
      });

      dom.formulaGhost.addEventListener('click', e => {
        e.stopPropagation();
        if (!hoveredFormula) return;
        const existingId = hoveredFormula.dataset.annId;
        if (existingId && store.lectureItems.some(x => x.id === existingId)) {
          openEditDialog(existingId);
        } else {
          const tex = S.texOf(hoveredFormula);
          openCreateDialog({
            kind: 'formula',
            heading: A.enclosingHeading(hoveredFormula),
            quote: tex,
            formula_tex: tex
          }, '');
        }
      });

      document.addEventListener('dblclick', e => {
        if (!store.currentNote || store.currentOpts.readOnly || store.currentOpts.print || store.summaryOpen || store.hiddenMode) return;
        const disp = e.target.closest && e.target.closest('#prose .katex-display');
        if (!disp) return;
        window.getSelection().removeAllRanges();
        const existingId = disp.dataset.annId;
        if (existingId && store.lectureItems.some(x => x.id === existingId)) {
          openEditDialog(existingId);
        } else {
          const tex = S.texOf(disp);
          openCreateDialog({
            kind: 'formula',
            heading: A.enclosingHeading(disp),
            quote: tex,
            formula_tex: tex
          }, '');
        }
      });

      window.addEventListener('scroll', () => {
        if (window.__icsNativeScroll) return;
        hideFormulaActions();
        hideSelectionBar();
        if (dom.popover && !dom.popover.hidden && store.activePopoverId) {
          const live = document.querySelector('[data-ann-id="' + CSS.escape(store.activePopoverId) + '"]');
          if (live) S.positionFloating(dom.popover, live.getBoundingClientRect());
          else hidePopover();
        }
      }, { passive: true });
    }

    function clear() {
      if (dom.dialog && dom.dialog.open) dom.dialog.close();
      cancelRebind();
      hideSelectionBar();
      hidePopover();
      hideFormulaActions();
      hoveredFormula = null;
      resetEditor();
    }

    return {
      ensureChrome,
      openPopover,
      hidePopover,
      hideSelectionBar,
      hideFormulaActions,
      openCreateDialog,
      openEditDialog,
      startRebind,
      cancelRebind,
      handleRebindClick,
      resetEditor,
      clear,
      closeDialogIfOpen: () => { if (dom.dialog && dom.dialog.open) dom.dialog.close(); },
      isDialogOpen: () => !!(dom.dialog && dom.dialog.open),
      getModalSource: () => (modalState ? (modalState.item || modalState) : null),
    };
  }

  return { createEditorController };
})();
