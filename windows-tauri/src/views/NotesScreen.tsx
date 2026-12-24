import { useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  FolderOpen,
  RefreshCw,
  RotateCcw,
  Search,
  Sparkles,
  X,
} from 'lucide-react';
import { ReaderFrame, type ReaderFrameHandle } from '../components/ReaderFrame';
import { courseTint } from '../lib/theme';
import type { Accent, AnnotationItem, NoteMeta, NotePayload, RenderReport, Surface } from '../lib/types';

interface NotesScreenProps {
  notes: NoteMeta[];
  selectedNoteId: string;
  activeNote: NotePayload | null;
  annotations: AnnotationItem[];
  allAnnotations: AnnotationItem[];
  sidebarOpen: boolean;
  sidebarWidth: number;
  onResizeSidebar: (width: number) => void;
  searchInputRef: React.RefObject<HTMLInputElement | null>;
  searchQuery: string;
  onSearchChange: (q: string) => void;
  searchMatchIds: Set<string> | null;
  courseOrder: Record<string, string[]>;
  onUpdateCourseOrder: (term: string, order: string[]) => void;
  onSelectNote: (id: string) => void;
  onApproveNote: (note: NoteMeta) => void;
  onReprocess: (noteId: string, stage: 'summary' | 'figures' | 'review') => void;
  onRestoreOriginal: (noteId: string) => void;
  onGoToSync: () => void;
  onOpenMaterials: (courseId: string) => void;
  onAnnotationUpsert: (item: AnnotationItem) => void;
  onAnnotationDelete: (id: string) => void;
  onSummaryViewChanged: (open: boolean) => void;
  onAnnotationsVisibility: (hidden: boolean) => void;
  onPosition: (noteId: string, pos: unknown) => void;
  onLookupRelated: (payload: Record<string, unknown>) => void;
  onOpenRelatedTarget: (payload: { noteId: string; heading?: string; anchor?: string; returnPosition?: unknown }) => void;
  onOpenAnnotationTarget: (payload: { noteId: string; heading?: string; anchor?: string; returnPosition?: unknown }) => void;
  onHandoutClick: (index: number, page: number) => void;
  onExportAnnotationSummary: (payload: { format: string; title: string; items: AnnotationItem[] }) => void;
  theme: 'light' | 'dark';
  surface: Surface;
  accent: Accent;
  scale: number;
  readerRef: React.RefObject<ReaderFrameHandle | null>;
}

interface ContextState {
  x: number;
  y: number;
  courseKey: string;
  courseId: string;
  term: string;
}

export function NotesScreen(props: NotesScreenProps) {
  const {
    notes,
    selectedNoteId,
    activeNote,
    annotations,
    sidebarOpen,
    sidebarWidth,
    onResizeSidebar,
    searchInputRef,
    searchQuery,
    onSearchChange,
    searchMatchIds,
    courseOrder,
    onUpdateCourseOrder,
    onSelectNote,
    onApproveNote,
    onReprocess,
    onRestoreOriginal,
    onGoToSync,
    onOpenMaterials,
    onAnnotationUpsert,
    onAnnotationDelete,
    onSummaryViewChanged,
    onAnnotationsVisibility,
    onPosition,
    onLookupRelated,
    onOpenRelatedTarget,
    onOpenAnnotationTarget,
    onHandoutClick,
    onExportAnnotationSummary,
    theme,
    surface,
    accent,
    scale,
    readerRef,
  } = props;

  const terms = useMemo(() => Array.from(new Set(notes.map((n) => n.term))).sort().reverse(), [notes]);
  const [activeTerm, setActiveTerm] = useState<string>(terms[0] || '');
  const [collapsedCourses, setCollapsedCourses] = useState<Record<string, boolean>>({});
  const [dragKey, setDragKey] = useState<string | null>(null);
  const [dragOverKey, setDragOverKey] = useState<string | null>(null);
  const [contextMenu, setContextMenu] = useState<ContextState | null>(null);
  const [reprocessOpen, setReprocessOpen] = useState(false);
  const [renderReport, setRenderReport] = useState<RenderReport | null>(null);
  const [resizing, setResizing] = useState(false);
  const reprocessRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!activeTerm && terms[0]) setActiveTerm(terms[0]);
  }, [terms, activeTerm]);

  useEffect(() => {
    if (!contextMenu) return;
    const close = () => setContextMenu(null);
    window.addEventListener('mousedown', close);
    return () => window.removeEventListener('mousedown', close);
  }, [contextMenu]);

  useEffect(() => {
    if (!reprocessOpen) return;
    const close = (e: MouseEvent) => {
      if (reprocessRef.current && !reprocessRef.current.contains(e.target as Node)) setReprocessOpen(false);
    };
    window.addEventListener('mousedown', close);
    return () => window.removeEventListener('mousedown', close);
  }, [reprocessOpen]);

  const termNotes = useMemo(() => {
    return notes.filter((n) => {
      if (activeTerm && n.term !== activeTerm) return false;
      if (searchMatchIds && !searchMatchIds.has(n.id)) return false;
      return true;
    });
  }, [notes, activeTerm, searchMatchIds]);

  const localPendingNotes = useMemo(
    () => termNotes.filter((n) => n.source === 'local' && n.status !== 'published'),
    [termNotes]
  );

  const groupedCourses = useMemo(() => {
    const map = new Map<string, { courseKey: string; courseId: string; title: string; items: NoteMeta[] }>();
    for (const note of termNotes) {
      const key = String(note.course_id);
      if (!map.has(key)) {
        map.set(key, { courseKey: key, courseId: key, title: note.course_title, items: [] });
      }
      map.get(key)!.items.push(note);
    }
    const list = Array.from(map.values());
    list.forEach((g) => g.items.sort((a, b) => b.lecture_date.localeCompare(a.lecture_date)));
    const saved = courseOrder[activeTerm] || [];
    if (saved.length > 0) {
      list.sort((a, b) => {
        const ia = saved.indexOf(a.courseKey);
        const ib = saved.indexOf(b.courseKey);
        if (ia === -1 && ib === -1) return a.title.localeCompare(b.title);
        if (ia === -1) return 1;
        if (ib === -1) return -1;
        return ia - ib;
      });
    }
    return list;
  }, [termNotes, courseOrder, activeTerm]);

  const flatVisibleNotes = useMemo(() => groupedCourses.flatMap((g) => g.items), [groupedCourses]);

  const neighbors = useMemo(() => {
    const idx = flatVisibleNotes.findIndex((n) => n.id === selectedNoteId);
    if (idx < 0) return { previous: null, next: null };
    return {
      previous: idx > 0 ? { id: flatVisibleNotes[idx - 1].id, title: flatVisibleNotes[idx - 1].title } : null,
      next:
        idx + 1 < flatVisibleNotes.length
          ? { id: flatVisibleNotes[idx + 1].id, title: flatVisibleNotes[idx + 1].title }
          : null,
    };
  }, [flatVisibleNotes, selectedNoteId]);

  const startResize = (event: React.MouseEvent) => {
    event.preventDefault();
    setResizing(true);
    const startX = event.clientX;
    const startWidth = sidebarWidth;
    const onMove = (e: MouseEvent) => {
      onResizeSidebar(Math.max(200, Math.min(320, startWidth + (e.clientX - startX))));
    };
    const onUp = () => {
      setResizing(false);
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
    };
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
  };

  const reorderCourses = (source: string, target: string) => {
    if (!source || !target || source === target) return;
    const keys = groupedCourses.map((g) => g.courseKey);
    const from = keys.indexOf(source);
    const to = keys.indexOf(target);
    if (from < 0 || to < 0) return;
    keys.splice(from, 1);
    keys.splice(to, 0, source);
    onUpdateCourseOrder(activeTerm, keys);
  };

  const moveCourse = (courseKey: string, delta: -1 | 1) => {
    const keys = groupedCourses.map((g) => g.courseKey);
    const idx = keys.indexOf(courseKey);
    const next = idx + delta;
    if (idx < 0 || next < 0 || next >= keys.length) return;
    [keys[idx], keys[next]] = [keys[next], keys[idx]];
    onUpdateCourseOrder(activeTerm, keys);
  };

  const showReviewBanner = activeNote && activeNote.source === 'local' && activeNote.status !== 'published';

  return (
    <div className="notes-layout">
      <aside
        className={`sidebar ${sidebarOpen ? '' : 'collapsed'}`}
        style={{ width: sidebarOpen ? sidebarWidth : 0 }}
        aria-label="课程与笔记列表"
      >
        <div className="sidebar-top">
          <select
            className="term-select"
            value={activeTerm}
            onChange={(e) => setActiveTerm(e.target.value)}
            aria-label="选择学期"
          >
            {terms.map((term) => (
              <option key={term} value={term}>
                {term}
              </option>
            ))}
          </select>

          <div className="search-box">
            <Search size={13} />
            <input
              ref={searchInputRef}
              type="text"
              className="search-input"
              placeholder="搜索笔记、课程或日期"
              value={searchQuery}
              onChange={(e) => onSearchChange(e.target.value)}
            />
            {searchQuery && (
              <button
                type="button"
                className="search-clear"
                onClick={() => onSearchChange('')}
                aria-label="清除搜索"
              >
                <X size={13} />
              </button>
            )}
          </div>
          {searchMatchIds && (
            <div style={{ fontSize: 11, color: 'var(--text-faint)', paddingLeft: 2 }}>
              找到 {termNotes.length} 篇匹配笔记
            </div>
          )}
        </div>

        <div className="sidebar-scroll">
          {localPendingNotes.length > 0 && !searchQuery && (
            <div style={{ marginBottom: 12 }}>
              <div className="eyebrow" style={{ padding: '4px 8px 6px' }}>
                本机新结果
              </div>
              {localPendingNotes.map((note) => (
                <button
                  key={`pending-${note.id}`}
                  type="button"
                  className={`note-row ${note.id === selectedNoteId ? 'active' : ''}`}
                  onClick={() => onSelectNote(note.id)}
                >
                  <span className="note-row-title">{note.title}</span>
                  <span className={`pill ${note.status === 'approved' ? 'pill-accent' : 'pill-warn'}`} style={{ fontSize: 10, padding: '1px 6px' }}>
                    {note.status === 'approved' ? '待推送' : '待审核'}
                  </span>
                </button>
              ))}
            </div>
          )}

          {groupedCourses.map((group) => {
            const collapsed = Boolean(collapsedCourses[group.courseKey]);
            const dot = courseTint(group.title, theme === 'dark');
            return (
              <div key={group.courseKey} className="course-group">
                <button
                  type="button"
                  draggable
                  className={`course-header ${dragOverKey === group.courseKey ? 'drag-over' : ''}`}
                  onClick={() =>
                    setCollapsedCourses((prev) => ({ ...prev, [group.courseKey]: !prev[group.courseKey] }))
                  }
                  onDragStart={() => setDragKey(group.courseKey)}
                  onDragOver={(e) => {
                    e.preventDefault();
                    if (dragKey && dragKey !== group.courseKey) setDragOverKey(group.courseKey);
                  }}
                  onDragLeave={() => setDragOverKey((k) => (k === group.courseKey ? null : k))}
                  onDrop={(e) => {
                    e.preventDefault();
                    if (dragKey) reorderCourses(dragKey, group.courseKey);
                    setDragKey(null);
                    setDragOverKey(null);
                  }}
                  onDragEnd={() => {
                    setDragKey(null);
                    setDragOverKey(null);
                  }}
                  onContextMenu={(e) => {
                    e.preventDefault();
                    setContextMenu({
                      x: e.clientX,
                      y: e.clientY,
                      courseKey: group.courseKey,
                      courseId: group.courseId,
                      term: activeTerm,
                    });
                  }}
                >
                  {collapsed ? <ChevronRight size={13} /> : <ChevronDown size={13} />}
                  <span className="course-dot" style={{ background: dot }} />
                  <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {group.title}
                  </span>
                  <span className="course-count">{group.items.length}</span>
                </button>

                {!collapsed && (
                  <div className="course-children">
                    {group.items.map((note) => (
                      <button
                        key={note.id}
                        type="button"
                        className={`note-row ${note.id === selectedNoteId ? 'active' : ''}`}
                        onClick={() => onSelectNote(note.id)}
                      >
                        <span className="note-row-title">{note.title}</span>
                        {note.source === 'local' && note.status === 'awaiting_review' ? (
                          <span className="pill pill-warn" style={{ fontSize: 9.5, padding: '0 5px' }}>
                            待审
                          </span>
                        ) : (
                          <span className="note-row-meta">{note.lecture_date.slice(5)}</span>
                        )}
                      </button>
                    ))}
                  </div>
                )}
              </div>
            );
          })}

          {groupedCourses.length === 0 && (
            <div style={{ padding: '24px 12px', textAlign: 'center', color: 'var(--text-faint)', fontSize: 12.5 }}>
              没有找到匹配的笔记
            </div>
          )}
        </div>
      </aside>

      {sidebarOpen && (
        <div
          className={`resize-handle ${resizing ? 'dragging' : ''}`}
          onMouseDown={startResize}
          role="separator"
          aria-orientation="vertical"
          aria-label="调整侧栏宽度"
        />
      )}

      <section className="reader-pane">
        {showReviewBanner && activeNote && (
          <div className="review-banner">
            <div className="row" style={{ gap: 10, minWidth: 0 }}>
              {activeNote.status === 'approved' ? (
                <span className="pill pill-accent">
                  <CheckCircle2 size={12} /> 已审核 · 待推送
                </span>
              ) : (
                <span className="pill pill-warn">
                  <AlertTriangle size={12} /> 本机结果 · 待审核
                </span>
              )}
              {activeNote.handout_edition && (
                <span className="pill pill-muted">
                  <Sparkles size={11} /> 讲义补充版
                </span>
              )}
              {renderReport && renderReport.katexErrors > 0 && (
                <span className="pill pill-danger">KaTeX 错误 {renderReport.katexErrors} 处</span>
              )}
              <span style={{ color: 'var(--text-muted)', fontSize: 12, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                {activeNote.summary_model || '请核对正文公式与作业提醒'}
              </span>
            </div>

            <div className="row" style={{ gap: 6, flexShrink: 0 }}>
              {activeNote.handout_edition && (
                <button
                  type="button"
                  className="btn btn-sm btn-ghost"
                  onClick={() => onRestoreOriginal(activeNote.id)}
                >
                  <RotateCcw size={12} /> 恢复原文
                </button>
              )}

              <div className="popover-anchor" ref={reprocessRef}>
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={() => setReprocessOpen((v) => !v)}
                >
                  <RefreshCw size={12} /> 重新处理
                </button>
                {reprocessOpen && (
                  <div className="popover-panel" style={{ width: 170, padding: 4 }}>
                    <button
                      type="button"
                      className="context-menu-item"
                      onClick={() => {
                        setReprocessOpen(false);
                        onReprocess(activeNote.id, 'summary');
                      }}
                    >
                      重新生成摘要
                    </button>
                    <button
                      type="button"
                      className="context-menu-item"
                      onClick={() => {
                        setReprocessOpen(false);
                        onReprocess(activeNote.id, 'figures');
                      }}
                    >
                      重新配图
                    </button>
                    <button
                      type="button"
                      className="context-menu-item"
                      onClick={() => {
                        setReprocessOpen(false);
                        onReprocess(activeNote.id, 'review');
                      }}
                    >
                      重新理论核验
                    </button>
                  </div>
                )}
              </div>

              {activeNote.status === 'approved' ? (
                <button type="button" className="btn btn-sm btn-primary" onClick={onGoToSync}>
                  前往工作台同步
                </button>
              ) : (
                <button type="button" className="btn btn-sm btn-primary" onClick={() => onApproveNote(activeNote)}>
                  审核通过…
                </button>
              )}
            </div>
          </div>
        )}

        <ReaderFrame
          ref={readerRef}
          note={activeNote}
          annotations={annotations}
          theme={theme}
          surface={surface}
          accent={accent}
          scale={scale}
          neighbors={neighbors}
          onRendered={setRenderReport}
          onNavigate={(dir) => {
            const target = dir === 'previous' ? neighbors.previous : neighbors.next;
            if (target) onSelectNote(target.id);
          }}
          onPosition={onPosition}
          onAnnotationUpsert={onAnnotationUpsert}
          onAnnotationDelete={onAnnotationDelete}
          onSummaryViewChanged={onSummaryViewChanged}
          onAnnotationsVisibility={onAnnotationsVisibility}
          onLookupRelated={onLookupRelated}
          onOpenRelatedTarget={onOpenRelatedTarget}
          onOpenAnnotationTarget={onOpenAnnotationTarget}
          onHandoutClick={onHandoutClick}
          onExportAnnotationSummary={onExportAnnotationSummary}
        />
      </section>

      {contextMenu && (
        <div
          className="context-menu"
          style={{ left: contextMenu.x, top: contextMenu.y }}
          onMouseDown={(e) => e.stopPropagation()}
        >
          <button
            type="button"
            className="context-menu-item"
            onClick={() => {
              const cid = contextMenu.courseId;
              setContextMenu(null);
              onOpenMaterials(cid);
            }}
          >
            <FolderOpen size={13} /> 课程资料…
          </button>
          <div className="context-menu-sep" />
          <button
            type="button"
            className="context-menu-item"
            onClick={() => {
              moveCourse(contextMenu.courseKey, -1);
              setContextMenu(null);
            }}
          >
            <ArrowUp size={13} /> 上移
          </button>
          <button
            type="button"
            className="context-menu-item"
            onClick={() => {
              moveCourse(contextMenu.courseKey, 1);
              setContextMenu(null);
            }}
          >
            <ArrowDown size={13} /> 下移
          </button>
          <button
            type="button"
            className="context-menu-item"
            onClick={() => {
              onUpdateCourseOrder(contextMenu.term, []);
              setContextMenu(null);
            }}
          >
            <RotateCcw size={13} /> 恢复默认顺序
          </button>
        </div>
      )}
    </div>
  );
}
