import { useEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type ReactNode } from 'react';
import { Archive, ArchiveRestore, ChevronLeft, FileText, MessageSquareText, Pencil, Search, Star, Trash2, X } from 'lucide-react';
import type { NoteMeta } from '../lib/types';
import type { PanelProps, Source, Thread } from './types';
import './history.css';

type HistoryTab = 'active' | 'archived' | 'favorites';

const TABS: ReadonlyArray<{ id: HistoryTab; label: string }> = [
  { id: 'active', label: '进行中' },
  { id: 'archived', label: '已归档' },
  { id: 'favorites', label: '收藏' },
];
const EMPTY: Record<HistoryTab, { icon: ReactNode; title: string; sub: string }> = {
  active: { icon: <MessageSquareText size={18} aria-hidden="true" />, title: '暂无对话', sub: '随读提问的记录和草稿会自动保存在这里' },
  archived: { icon: <Archive size={18} aria-hidden="true" />, title: '暂无归档对话', sub: '归档后的对话会保留在这里，随时可恢复' },
  favorites: { icon: <Star size={18} aria-hidden="true" />, title: '暂无收藏', sub: '在对话回答下方点亮星标即可收藏' },
};
const DEFAULT_TITLE = '新对话';

const hasContent = (t: Thread): boolean =>
  t.turns.length > 0 || t.sources.length > 0 || t.draft.trim().length > 0 ||
  t.title !== DEFAULT_TITLE || t.extras.length > 0 || (t.contextID ?? t.noteID) !== t.noteID ||
  t.scope !== 'library' || t.transcript || t.annotations || t.figures || t.web;

const displayTitle = (t: Thread): string => (t.turns.length === 0 && t.title === DEFAULT_TITLE ? '未发送' : t.title);

function relativeTime(ms: number): string {
  if (!Number.isFinite(ms) || ms <= 0) return '';
  const sec = Math.floor((Date.now() - ms) / 1000);
  if (sec < 60) return '刚刚';
  const min = Math.floor(sec / 60);
  if (min < 60) return `${min} 分钟前`;
  const hr = Math.floor(min / 60);
  if (hr < 24) return `${hr} 小时前`;
  const day = Math.floor(hr / 24);
  if (day === 1) return '昨天';
  if (day < 7) return `${day} 天前`;
  if (day < 30) return `${Math.floor(day / 7)} 周前`;
  const d = new Date(ms);
  const date = `${d.getMonth() + 1}月${d.getDate()}日`;
  return d.getFullYear() === new Date().getFullYear() ? date : `${d.getFullYear()}年${date}`;
}

function matchesQuery(t: Thread, q: string, titles: Map<string, string>): boolean {
  if (!q) return true;
  const hit = (s?: string) => !!s && s.toLocaleLowerCase().includes(q);
  return (
    hit(t.title) ||
    hit(titles.get(t.noteID)) ||
    hit(t.contextID ? titles.get(t.contextID) : undefined) ||
    hit(t.draft) ||
    t.extras.some((id) => hit(titles.get(id))) ||
    t.sources.some((s) => hit(s.title) || hit(s.quote) || hit(s.heading)) ||
    t.turns.some((turn) => hit(turn.question) || hit(turn.answer))
  );
}

function previewText(t: Thread, q: string, tab: HistoryTab): string {
  const rev = [...t.turns].reverse();
  const hit = q ? rev.find((u) => u.answer.toLocaleLowerCase().includes(q) || u.question.toLocaleLowerCase().includes(q)) : undefined;
  const fav = !q && tab === 'favorites' ? rev.find((u) => u.favorite) : undefined;
  const last = t.turns[t.turns.length - 1];
  const raw = hit
    ? hit.answer.toLocaleLowerCase().includes(q) ? hit.answer : hit.question
    : fav
      ? fav.answer || fav.question
      : last
        ? last.answer || last.question
        : t.draft || t.sources[0]?.quote || '';
  return raw.replace(/\s+/g, ' ').trim() || (t.turns.length === 0 ? '已设置上下文' : '暂无消息');
}

function highlight(text: string, query: string): ReactNode {
  if (!query) return text;
  const hay = text.toLocaleLowerCase();
  const ned = query.toLocaleLowerCase();
  let idx = hay.indexOf(ned);
  if (idx < 0) return text;
  const out: ReactNode[] = [];
  let cursor = 0;
  let k = 0;
  while (idx >= 0) {
    if (idx > cursor) out.push(text.slice(cursor, idx));
    out.push(<mark key={k++} className="sq-hist-mark">{text.slice(idx, idx + ned.length)}</mark>);
    cursor = idx + ned.length;
    idx = hay.indexOf(ned, cursor);
  }
  if (cursor < text.length) out.push(text.slice(cursor));
  return out;
}

function jumpSourceFor(t: Thread, notesById: Map<string, NoteMeta>, tab: HistoryTab): Source | null {
  if (tab === 'favorites') {
    const fav = [...t.turns].reverse().find((u) => u.favorite);
    const favSrc = fav?.sources.find((s) => !s.replyID);
    if (favSrc) return favSrc;
    if (fav?.references[0]) return fav.references[0];
  }
  const noteId = t.noteID || t.contextID || '';
  const match = t.sources.find((s) => !s.replyID && s.noteID === noteId);
  if (match) return match;
  const note = notesById.get(noteId);
  return note ? { id: `hist-${note.id}`, noteID: note.id, title: note.title, quote: '', heading: '' } : t.sources.find((s) => !s.replyID) ?? null;
}

export function History({ session, notes, onClose, onJump }: Pick<PanelProps, 'session' | 'notes' | 'onClose' | 'onJump'>) {
  const rootRef = useRef<HTMLDivElement>(null);
  const renameRef = useRef<HTMLInputElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const returnFocusRef = useRef<HTMLElement | null>(null);
  const [tab, setTab] = useState<HistoryTab>('active');
  const [query, setQuery] = useState('');
  const [dialog, setDialog] = useState<{ kind: 'rename' | 'delete'; thread: Thread } | null>(null);
  const [draftTitle, setDraftTitle] = useState('');
  const [menu, setMenu] = useState<{ thread: Thread; x: number; y: number } | null>(null);

  const { notesById, titles } = useMemo(() => {
    const byId = new Map<string, NoteMeta>();
    const map = new Map<string, string>();
    for (const n of notes) {
      if (!byId.has(n.id)) {
        byId.set(n.id, n);
        map.set(n.id, n.course_title ? `${n.course_title} · ${n.title}` : n.title);
      }
    }
    return { notesById: byId, titles: map };
  }, [notes]);

  const records = useMemo(() => {
    const seen = new Map<string, Thread>();
    for (const t of [session.current, ...session.threads]) {
      if (hasContent(t) && !seen.has(t.id)) seen.set(t.id, t);
    }
    return Array.from(seen.values());
  }, [session.current, session.threads]);

  const counts = useMemo(() => ({
    active: records.filter((t) => !t.archived).length,
    archived: records.filter((t) => t.archived).length,
    favorites: records.filter((t) => t.turns.some((u) => u.favorite)).length,
  }), [records]);

  const q = query.trim();
  const needle = q.toLocaleLowerCase();
  const { pinned, rest, unsent } = useMemo(() => {
    const hit = records.filter((t) => matchesQuery(t, needle, titles)).sort((a, b) => b.updated - a.updated);
    const sent = hit.filter((t) => t.turns.length > 0 && (
      tab === 'active' ? !t.archived : tab === 'archived' ? t.archived : t.turns.some((u) => u.favorite)
    ));
    const drafts = tab === 'favorites' ? [] : hit.filter((t) => t.turns.length === 0 && t.archived === (tab === 'archived'));
    return {
      pinned: sent.find((t) => t.id === session.current.id) ?? null,
      rest: sent.filter((t) => t.id !== session.current.id),
      unsent: drafts,
    };
  }, [records, needle, titles, tab, session.current.id]);

  const restoreFocus = () => {
    const el = returnFocusRef.current;
    returnFocusRef.current = null;
    if (el?.isConnected) el.focus();
  };
  const dismissMenu = (restore = false) => {
    setMenu(null);
    if (restore) restoreFocus();
    else returnFocusRef.current = null;
  };
  const closeDialog = () => {
    setDialog(null);
    restoreFocus();
  };

  useEffect(() => {
    if (dialog?.kind === 'rename') {
      renameRef.current?.focus();
      renameRef.current?.select();
    }
  }, [dialog]);

  useEffect(() => {
    if (!menu) return;
    menuRef.current?.querySelector<HTMLButtonElement>('[role="menuitem"]:not(:disabled)')?.focus();
    const close = () => dismissMenu(false);
    window.addEventListener('pointerdown', close);
    window.addEventListener('resize', close);
    return () => {
      window.removeEventListener('pointerdown', close);
      window.removeEventListener('resize', close);
    };
  }, [menu]);

  const openMenuAt = (t: Thread, clientX: number, clientY: number) => {
    returnFocusRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const rect = rootRef.current?.getBoundingClientRect();
    const x = Math.max(8, Math.min(rect ? clientX - rect.left : clientX, (rect?.width ?? 360) - 162));
    const y = Math.max(8, Math.min(rect ? clientY - rect.top : clientY, (rect?.height ?? 500) - 132));
    setMenu({ thread: t, x, y });
  };

  const openDialog = (kind: 'rename' | 'delete', t: Thread, fromMenu = false) => {
    if (!fromMenu) {
      returnFocusRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    }
    setMenu(null);
    if (kind === 'rename') setDraftTitle(t.title);
    setDialog({ kind, thread: t });
  };

  const toggleArchive = (t: Thread) => {
    dismissMenu(false);
    if (!session.busy) session.archive(t.id, !t.archived);
  };

  const onRootKeyDown = (e: ReactKeyboardEvent<HTMLDivElement>) => {
    if (e.key !== 'Escape') return;
    e.stopPropagation();
    if (dialog) closeDialog();
    else if (menu) dismissMenu(true);
    else onClose();
  };

  const onTabKeyDown = (e: ReactKeyboardEvent<HTMLButtonElement>, i: number) => {
    const next = e.key === 'ArrowRight' ? (i + 1) % TABS.length
      : e.key === 'ArrowLeft' ? (i + TABS.length - 1) % TABS.length
      : e.key === 'Home' ? 0
      : e.key === 'End' ? TABS.length - 1 : -1;
    if (next < 0) return;
    e.preventDefault();
    dismissMenu(false);
    setTab(TABS[next].id);
    e.currentTarget.parentElement?.querySelectorAll<HTMLButtonElement>('[role="tab"]')[next]?.focus();
  };

  const onMenuKeyDown = (e: ReactKeyboardEvent<HTMLDivElement>) => {
    const items = Array.from(e.currentTarget.querySelectorAll<HTMLButtonElement>('[role="menuitem"]:not(:disabled)'));
    if (items.length === 0) return;
    const idx = items.indexOf(document.activeElement as HTMLButtonElement);
    const next = e.key === 'ArrowDown' ? (idx + 1) % items.length
      : e.key === 'ArrowUp' ? (idx - 1 + items.length) % items.length
      : e.key === 'Home' ? 0
      : e.key === 'End' ? items.length - 1 : -1;
    if (next >= 0 && items[next]) { e.preventDefault(); items[next].focus(); }
  };

  const renderRow = (t: Thread, isCurrent: boolean) => {
    const favCount = t.turns.filter((u) => u.favorite).length;
    const noteLabel = titles.get(t.noteID) ?? (t.contextID ? titles.get(t.contextID) : undefined) ?? (t.noteID ? '未关联笔记' : '全部笔记');
    const source = jumpSourceFor(t, notesById, tab);
    const title = displayTitle(t);
    const rel = relativeTime(t.updated);
    const abs = t.updated > 0 ? new Date(t.updated).toLocaleString('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) : '';

    return (
      <div
        key={t.id}
        className={`sq-hist-row${isCurrent ? ' is-current' : ''}${t.archived ? ' is-archived' : ''}`}
        onContextMenu={(e) => { e.preventDefault(); e.stopPropagation(); openMenuAt(t, e.clientX, e.clientY); }}
        onKeyDown={(e) => {
          if (e.key === 'ContextMenu' || (e.shiftKey && e.key === 'F10')) {
            e.preventDefault();
            const r = e.currentTarget.getBoundingClientRect();
            openMenuAt(t, r.right - 20, r.top + 28);
          }
        }}
      >
        <button
          type="button"
          className="sq-hist-row-main"
          disabled={t.archived || (session.busy && !isCurrent)}
          aria-current={isCurrent ? 'true' : undefined}
          title={t.archived ? '恢复后可继续对话' : session.busy && !isCurrent ? '正在生成回答，请先停止' : undefined}
          onClick={() => { if (!t.archived && (t.id === session.current.id || !session.busy)) { if (t.id !== session.current.id) session.select(t.id); onClose(); } }}
        >
          <div className="sq-hist-row-top">
            <span className="sq-hist-row-title">{highlight(title, q)}</span>
            {isCurrent && <span className="pill pill-accent sq-hist-pill">当前</span>}
            {t.archived && <span className="pill pill-muted sq-hist-pill">已归档</span>}
            <span className="sq-hist-stats tabular">
              {favCount > 0 && <span className="sq-hist-fav-count" title={`含 ${favCount} 条收藏回答`}><Star size={11} fill="currentColor" aria-hidden="true" />{favCount}</span>}
              {rel && <span title={abs || undefined}>{rel}</span>}
            </span>
          </div>
          <p className="sq-hist-row-preview">{highlight(previewText(t, needle, tab), q)}</p>
        </button>
        <div className="sq-hist-row-foot">
          <div className="sq-hist-meta">
            {source ? (
              <button type="button" className="sq-hist-note is-link" title={`跳转到「${source.title || noteLabel}」`} aria-label={`跳转到笔记 ${noteLabel}`} onClick={() => onJump(source)}>
                <FileText size={11} aria-hidden="true" /><span>{highlight(noteLabel, q)}</span>
              </button>
            ) : (
              <span className="sq-hist-note"><FileText size={11} aria-hidden="true" /><span>{highlight(noteLabel, q)}</span></span>
            )}
            {t.turns.length > 0 && <span className="tabular sq-hist-turns">{t.turns.length} 轮</span>}
          </div>
          <div className="sq-hist-actions">
            <button type="button" className="icon-btn sq-hist-act" title="重命名" aria-label={`重命名「${title}」`} onClick={() => openDialog('rename', t)}><Pencil size={13} aria-hidden="true" /></button>
            <button type="button" className="icon-btn sq-hist-act" title={t.archived ? '恢复' : '归档'} aria-label={`${t.archived ? '恢复' : '归档'}「${title}」`} disabled={session.busy} onClick={() => toggleArchive(t)}>
              {t.archived ? <ArchiveRestore size={13} aria-hidden="true" /> : <Archive size={13} aria-hidden="true" />}
            </button>
            <button type="button" className="icon-btn sq-hist-act danger" title="删除" aria-label={`删除「${title}」`} disabled={session.busy} onClick={() => openDialog('delete', t)}><Trash2 size={13} aria-hidden="true" /></button>
          </div>
        </div>
      </div>
    );
  };

  const tabLabel = TABS.find((t) => t.id === tab)!.label;
  const sections: Array<{ label: string; items: Thread[]; showCount?: boolean }> = [
    ...(pinned ? [{ label: '当前对话', items: [pinned] }] : []),
    ...(rest.length > 0 ? [{ label: q ? `搜索结果（${rest.length}）` : pinned ? '其他对话' : tabLabel, items: rest }] : []),
    ...(unsent.length > 0 ? [{ label: '草稿', items: unsent, showCount: true }] : []),
  ];
  const total = (pinned ? 1 : 0) + rest.length + unsent.length;

  return (
    <div ref={rootRef} className="sq-hist" role="region" aria-label="对话历史" onKeyDown={onRootKeyDown}>
      <header className="sq-hist-header">
        <button type="button" className="btn btn-ghost btn-sm sq-hist-back" onClick={onClose} aria-label="返回对话">
          <ChevronLeft size={15} aria-hidden="true" /><span>返回对话</span>
        </button>
        <h2 className="sq-hist-title">对话历史</h2>
        <span className="sq-hist-total tabular">{total > 0 ? `${total} 项` : ''}</span>
      </header>

      <div className="sq-hist-controls">
        <div className="sq-hist-search">
          <Search size={14} aria-hidden="true" />
          <input type="text" className="sq-hist-search-input" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="搜索笔记标题或对话内容" aria-label="搜索笔记标题或对话内容" />
          {query && <button type="button" className="icon-btn sq-hist-clear" title="清空搜索" aria-label="清空搜索" onClick={() => setQuery('')}><X size={13} aria-hidden="true" /></button>}
        </div>
        <div className="segmented-control sq-hist-tabs" role="tablist" aria-label="对话筛选">
          {TABS.map((item, i) => (
            <button key={item.id} type="button" role="tab" aria-selected={tab === item.id} tabIndex={tab === item.id ? 0 : -1} className={`segmented-item${tab === item.id ? ' active' : ''}`} onClick={() => { dismissMenu(false); setTab(item.id); }} onKeyDown={(e) => onTabKeyDown(e, i)}>
              <span>{item.label}</span>
              {counts[item.id] > 0 && <span className="sq-hist-count">{counts[item.id]}</span>}
            </button>
          ))}
        </div>
      </div>

      <div className="sq-hist-body" onScroll={() => menu && dismissMenu(false)}>
        {total === 0 ? (
          <div className="sq-hist-empty">
            <div className="sq-hist-empty-icon">{q ? <Search size={18} aria-hidden="true" /> : EMPTY[tab].icon}</div>
            <p className="sq-hist-empty-title">{q ? '没有找到匹配结果' : EMPTY[tab].title}</p>
            <p className="sq-hist-empty-sub">{q ? `未找到包含「${q}」的笔记标题或对话内容` : EMPTY[tab].sub}</p>
            {q && <button type="button" className="btn btn-sm" onClick={() => setQuery('')}>清空搜索</button>}
          </div>
        ) : (
          sections.map((sec) => (
            <section key={sec.label} className="sq-hist-section" aria-label={sec.label}>
              <div className="sq-hist-sec-label">
                <span>{sec.label}</span>
                {sec.showCount && sec.items.length > 1 && <span className="tabular">{sec.items.length}</span>}
              </div>
              {sec.items.map((t) => renderRow(t, t.id === session.current.id))}
            </section>
          ))
        )}
      </div>

      {session.notice && <div className="sq-hist-notice" role="status">{session.notice}</div>}

      {menu && (
        <div ref={menuRef} className="context-menu sq-hist-menu" role="menu" style={{ left: menu.x, top: menu.y }} onPointerDown={(e) => e.stopPropagation()} onKeyDown={onMenuKeyDown}>
          <button type="button" role="menuitem" className="context-menu-item" onClick={() => openDialog('rename', menu.thread, true)}><Pencil size={13} aria-hidden="true" />重命名</button>
          <button type="button" role="menuitem" className="context-menu-item" disabled={session.busy} onClick={() => toggleArchive(menu.thread)}>
            {menu.thread.archived ? <ArchiveRestore size={13} aria-hidden="true" /> : <Archive size={13} aria-hidden="true" />}{menu.thread.archived ? '恢复' : '归档'}
          </button>
          <div className="context-menu-sep" role="separator" />
          <button type="button" role="menuitem" className="context-menu-item sq-hist-danger-item" disabled={session.busy} onClick={() => openDialog('delete', menu.thread, true)}><Trash2 size={13} aria-hidden="true" />删除</button>
        </div>
      )}

      {dialog && (
        <div className="sq-hist-backdrop" onClick={closeDialog}>
          <form
            className="sq-hist-dialog"
            role={dialog.kind === 'rename' ? 'dialog' : 'alertdialog'}
            aria-modal="true"
            aria-label={dialog.kind === 'rename' ? '重命名对话' : '删除此对话？'}
            onClick={(e) => e.stopPropagation()}
            onSubmit={(e) => {
              e.preventDefault();
              if (dialog.kind === 'rename') {
                const name = draftTitle.trim();
                if (!name) return;
                session.rename(dialog.thread.id, name);
              } else if (!session.busy) {
                session.remove(dialog.thread.id);
              }
              closeDialog();
            }}
          >
            <div className="modal-body">
              <h3 className="modal-title">{dialog.kind === 'rename' ? '重命名对话' : '删除此对话？'}</h3>
              <p className="field-hint sq-hist-dialog-desc">
                {dialog.kind === 'rename' ? '请输入新的对话标题。' : `将永久删除「${displayTitle(dialog.thread)}」，此操作无法撤销。`}
              </p>
              {dialog.kind === 'rename' && (
                <input ref={renameRef} type="text" className="input" value={draftTitle} onChange={(e) => setDraftTitle(e.target.value)} placeholder="对话标题" aria-label="对话标题" maxLength={120} />
              )}
            </div>
            <div className="modal-footer">
              <button type="button" className="btn btn-sm" autoFocus={dialog.kind === 'delete'} onClick={closeDialog}>取消</button>
              <button
                type="submit"
                className={`btn btn-sm ${dialog.kind === 'rename' ? 'btn-primary' : 'btn-danger'}`}
                disabled={dialog.kind === 'rename' ? !draftTitle.trim() : session.busy}
              >
                {dialog.kind === 'rename' ? '保存' : '删除'}
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
