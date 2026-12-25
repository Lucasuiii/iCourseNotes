import { useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Eye,
  FolderOpen,
  RefreshCw,
  RotateCcw,
  Search,
  Sparkles,
  X,
} from 'lucide-react';
import {
  ReaderFrame,
  type AnnotationTargetPayload,
  type ReaderFrameHandle,
  type RelatedTargetPayload,
} from '../components/ReaderFrame';
import {
  canReorderCourses,
  getReviewBannerState,
  getSidebarStatusBadge,
  moveCourseKey,
  reorderCourseKeys,
} from '../lib/notesUtils';
import { courseTint } from '../lib/theme';
import type {
  Accent,
  AnnotationItem,
  GithubProfile,
  NoteMeta,
  NotePayload,
  ReaderLocationRequest,
  RenderReport,
  Surface,
} from '../lib/types';

interface NotesScreenProps {
  notes: NoteMeta[];
  selectedNoteId: string;
  activeNote: NotePayload | null;
  annotations: AnnotationItem[];
  profile: GithubProfile | null;
  isDemoMode?: boolean;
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
  onTermChange?: (term: string) => void;
  onGoToSync: () => void;
  onOpenWorkspace: () => void;
  onOpenMaterials: (courseId: string) => void;
  onAnnotationUpsert: (item: AnnotationItem) => void;
  onAnnotationDelete: (id: string) => void;
  onSummaryViewChanged: (open: boolean) => void;
  onAnnotationsVisibility: (hidden: boolean) => void;
  onTocDrawerChange: (active: boolean, open: boolean) => void;
  onPosition: (noteId: string, pos: unknown) => void;
  onLookupRelated: (payload: Record<string, unknown>) => void;
  onOpenRelatedTarget: (payload: RelatedTargetPayload) => void;
  onOpenAnnotationTarget: (payload: AnnotationTargetPayload) => void;
  onHandoutClick: (index: number, page: number) => void;
  onExportAnnotationSummary: (payload: { format: string; title: string; items: AnnotationItem[] }) => void;
  initialPosition?: unknown;
  pendingRequest?: ReaderLocationRequest | null;
  onConsumePendingRequest?: () => void;
  onReaderReady?: () => void;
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
    profile,
    isDemoMode,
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
    onTermChange,
    onGoToSync,
    onOpenWorkspace,
    onOpenMaterials,
    onAnnotationUpsert,
    onAnnotationDelete,
    onSummaryViewChanged,
    onAnnotationsVisibility,
    onTocDrawerChange,
    onPosition,
    onLookupRelated,
    onOpenRelatedTarget,
    onOpenAnnotationTarget,
    onHandoutClick,
    onExportAnnotationSummary,
    initialPosition,
    pendingRequest,
    onConsumePendingRequest,
    onReaderReady,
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
  const syncedSelectedNoteIdRef = useRef<string>('');

  useEffect(() => {
    if (!selectedNoteId) {
      syncedSelectedNoteIdRef.current = '';
      if ((!activeTerm || !terms.includes(activeTerm)) && terms[0]) {
        setActiveTerm(terms[0]);
      }
      return;
    }
    if (selectedNoteId !== syncedSelectedNoteIdRef.current) {
      const target = notes.find((n) => n.id === selectedNoteId);
      if (target) {
        syncedSelectedNoteIdRef.current = selectedNoteId;
        if (target.term && target.term !== activeTerm) {
          setActiveTerm(target.term);
          return;
        }
      }
    }
    if ((!activeTerm || !terms.includes(activeTerm)) && terms[0]) {
      setActiveTerm(terms[0]);
    }
  }, [selectedNoteId, notes, terms, activeTerm]);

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
    const isSearchingNotes = Boolean(searchQuery.trim());
    return notes.filter((n) => {
      if (!isSearchingNotes && activeTerm && n.term !== activeTerm) return false;
      if (searchMatchIds && !searchMatchIds.has(n.id)) return false;
      return true;
    });
  }, [notes, activeTerm, searchMatchIds, searchQuery]);

  const localPendingNotes = useMemo(
    () => termNotes.filter((n) => n.source === 'local' && n.status !== 'published'),
    [termNotes]
  );

  // Match macOS hierarchy: published course groups exclude pending local notes
  // so no lecture ever appears twice in the sidebar.
  const groupedCourses = useMemo(() => {
    const map = new Map<string, { courseKey: string; courseId: string; title: string; items: NoteMeta[] }>();
    const sourceList = searchQuery ? termNotes : termNotes.filter((n) => !(n.source === 'local' && n.status !== 'published'));
    for (const note of sourceList) {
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
  }, [termNotes, searchQuery, courseOrder, activeTerm]);

  const flatVisibleNotes = useMemo(
    () => (searchQuery ? groupedCourses.flatMap((g) => g.items) : [...localPendingNotes, ...groupedCourses.flatMap((g) => g.items)]),
    [searchQuery, localPendingNotes, groupedCourses]
  );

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
      onResizeSidebar(Math.max(200, Math.min(300, startWidth + (e.clientX - startX))));
    };
    const onUp = () => {
      setResizing(false);
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
      window.removeEventListener('blur', onUp);
    };
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
    window.addEventListener('blur', onUp);
  };

  const isSearching = !canReorderCourses(searchQuery);

  const reorderCourses = (source: string, target: string) => {
    const next = reorderCourseKeys(
      groupedCourses.map((g) => g.courseKey),
      source,
      target,
      searchQuery
    );
    if (next) onUpdateCourseOrder(activeTerm, next);
  };

  const moveCourse = (courseKey: string, delta: -1 | 1) => {
    const next = moveCourseKey(
      groupedCourses.map((g) => g.courseKey),
      courseKey,
      delta,
      searchQuery
    );
    if (next) onUpdateCourseOrder(activeTerm, next);
  };

  const reviewState = getReviewBannerState(activeNote);
  const showReviewBanner = reviewState.kind !== 'none';

  return (
    <div className="notes-layout">
      <aside
        className={`sidebar ${sidebarOpen ? '' : 'collapsed'}`}
        style={{ width: sidebarOpen ? sidebarWidth : 0 }}
        aria-label="课程与笔记列表"
      >
        <div className="sidebar-top">
          <div className="sidebar-brand">iCourseNotes</div>

          {!searchQuery && terms.length > 0 && (
            <select
              className="term-select"
              value={activeTerm}
              onChange={(e) => {
                setActiveTerm(e.target.value);
                onTermChange?.(e.target.value);
              }}
              aria-label="选择学期"
            >
              {terms.map((term) => (
                <option key={term} value={term}>
                  {term}
                </option>
              ))}
            </select>
          )}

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
              <div className="sidebar-section-label">本机新结果</div>
              {localPendingNotes.map((note) => {
                const dot = courseTint(note.course_title, theme === 'dark');
                const badge = getSidebarStatusBadge(note);
                return (
                  <button
                    key={`pending-${note.id}`}
                    type="button"
                    className={`note-row local-card ${note.id === selectedNoteId ? 'active' : ''}`}
                    onClick={() => onSelectNote(note.id)}
                  >
                    <div className="row" style={{ gap: 6, width: '100%', minWidth: 0 }}>
                      <span className="course-dot" style={{ background: dot, width: 5.5, height: 5.5 }} />
                      <span style={{ fontSize: 12.5, fontWeight: note.id === selectedNoteId ? 600 : 500, flex: 1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                        {note.course_title}
                      </span>
                      {badge && (
                        <span className={`status-dot-label ${badge.tone}`}>
                          {badge.label}
                        </span>
                      )}
                    </div>
                    <div style={{ fontSize: 11.5, color: note.id === selectedNoteId ? 'var(--accent)' : 'var(--text-muted)', opacity: note.id === selectedNoteId ? 0.82 : 1, paddingLeft: 11.5, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {note.lecture_date.slice(5)} · {note.title}
                    </div>
                  </button>
                );
              })}
            </div>
          )}

          {groupedCourses.map((group) => {
            const collapsed = Boolean(collapsedCourses[group.courseKey]);
            const dot = courseTint(group.title, theme === 'dark');
            return (
              <div key={group.courseKey} className="course-group">
                <button
                  type="button"
                  draggable={!isSearching}
                  className={`course-header ${dragOverKey === group.courseKey ? 'drag-over' : ''}`}
                  onClick={() =>
                    setCollapsedCourses((prev) => ({ ...prev, [group.courseKey]: !prev[group.courseKey] }))
                  }
                  onDragStart={() => {
                    if (!isSearching) setDragKey(group.courseKey);
                  }}
                  onDragOver={(e) => {
                    if (isSearching) return;
                    e.preventDefault();
                    if (dragKey && dragKey !== group.courseKey) setDragOverKey(group.courseKey);
                  }}
                  onDragLeave={() => setDragOverKey((k) => (k === group.courseKey ? null : k))}
                  onDrop={(e) => {
                    e.preventDefault();
                    if (!isSearching && dragKey) reorderCourses(dragKey, group.courseKey);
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
                    {group.items.map((note) => {
                      const badge = getSidebarStatusBadge(note);
                      return (
                        <button
                          key={note.id}
                          type="button"
                          className={`note-row ${note.id === selectedNoteId ? 'active' : ''}`}
                          onClick={() => onSelectNote(note.id)}
                        >
                          <span className="note-row-title">{note.title}</span>
                          {badge ? (
                            <span className={`status-dot-label ${badge.tone}`}>
                              {badge.label}
                            </span>
                          ) : (
                            <span className="note-row-meta">{note.lecture_date.slice(5)}</span>
                          )}
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>
            );
          })}

          {groupedCourses.length === 0 && localPendingNotes.length === 0 && (
            <div style={{ padding: '24px 12px', textAlign: 'center', color: 'var(--text-faint)', fontSize: 12.5 }}>
              没有找到匹配的笔记
            </div>
          )}
        </div>

        <button type="button" className="account-footer" onClick={onOpenWorkspace} title="管理账号与工作区">
          <div className="avatar-circle" style={{ width: 24, height: 24, fontSize: 11 }}>
            {profile?.avatar_data_url ? (
              <img src={profile.avatar_data_url} alt={profile.name} />
            ) : (
              (profile?.name || 'I').slice(0, 1).toUpperCase()
            )}
          </div>
          <div style={{ flex: 1, minWidth: 0 }}>
            <div style={{ fontSize: 12.5, fontWeight: 500, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              {profile?.name || '项目工作区'}
            </div>
            {isDemoMode && (
              <div style={{ fontSize: 10.5, color: 'var(--text-faint)', lineHeight: 1.2 }}>
                合成演示数据
              </div>
            )}
          </div>
        </button>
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

      <section className={`reader-pane ${resizing ? 'resizing' : ''}`}>
        {showReviewBanner && activeNote && (
          <div className="review-banner">
            <div className="row" style={{ gap: 8, minWidth: 0 }}>
              {reviewState.kind === 'approved' ? (
                <>
                  <CheckCircle2 size={14} style={{ color: 'var(--status-ok)', flexShrink: 0 }} />
                  <span style={{ fontWeight: 500, color: 'var(--text)', whiteSpace: 'nowrap' }}>
                    已审核通过，等待推送至云端
                  </span>
                </>
              ) : reviewState.kind === 'failed' ? (
                <>
                  <AlertTriangle size={14} style={{ color: 'var(--status-danger)', flexShrink: 0 }} />
                  <span style={{ fontWeight: 500, color: 'var(--status-danger)', whiteSpace: 'nowrap' }}>
                    处理未完成，请在工作台检查或重试
                  </span>
                </>
              ) : reviewState.kind === 'unpublishable' ? (
                <>
                  <Eye size={14} style={{ color: 'var(--text-muted)', flexShrink: 0 }} />
                  <span style={{ fontWeight: 500, color: 'var(--text-secondary)', whiteSpace: 'nowrap' }}>
                    本机结果 · 仅本机阅读，暂不可审核推送
                  </span>
                </>
              ) : (
                <>
                  <Eye size={14} style={{ color: 'var(--accent)', flexShrink: 0 }} />
                  <span style={{ fontWeight: 500, color: 'var(--text)', whiteSpace: 'nowrap' }}>
                    本机新结果 · 读完后请审核
                  </span>
                </>
              )}
              {activeNote.handout_edition && (
                <span className="row" style={{ gap: 3, fontSize: 11.5, color: 'var(--text-muted)', whiteSpace: 'nowrap' }}>
                  <Sparkles size={11} /> 讲义补充版
                </span>
              )}
              {renderReport && renderReport.katexErrors > 0 && (
                <span className="row" style={{ gap: 3, fontSize: 11.5, color: 'var(--status-warn)', whiteSpace: 'nowrap' }}>
                  <AlertTriangle size={12} /> {renderReport.katexErrors} 处公式异常
                </span>
              )}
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

              {reviewState.kind === 'approved' ? (
                <button type="button" className="btn btn-sm btn-primary" onClick={onGoToSync}>
                  前往同步
                </button>
              ) : reviewState.kind === 'awaiting_review' ? (
                <>
                  {reviewState.canReprocess && (
                    <div className="popover-anchor" ref={reprocessRef}>
                      <button
                        type="button"
                        className="btn btn-sm btn-ghost"
                        onClick={() => setReprocessOpen((v) => !v)}
                      >
                        <RefreshCw size={12} /> 重新处理
                      </button>
                      {reprocessOpen && (
                        <div className="popover-panel" style={{ width: 164, padding: 4 }}>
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
                  )}
                  {reviewState.canApprove && (
                    <button type="button" className="btn btn-sm btn-primary" onClick={() => onApproveNote(activeNote)}>
                      {reviewState.approveLabel}
                    </button>
                  )}
                </>
              ) : null}
            </div>
          </div>
        )}

        <ReaderFrame
          ref={readerRef}
          note={activeNote}
          allAnnotations={annotations}
          theme={theme}
          surface={surface}
          accent={accent}
          scale={scale}
          neighbors={neighbors}
          initialPosition={initialPosition}
          pendingRequest={pendingRequest}
          searchQuery={searchQuery}
          onConsumePendingRequest={onConsumePendingRequest}
          onReaderReady={onReaderReady}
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
          onTocDrawerChange={onTocDrawerChange}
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
            disabled={isSearching}
            title={isSearching ? '搜索期间不可调整学期排序' : undefined}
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
            disabled={isSearching}
            title={isSearching ? '搜索期间不可调整学期排序' : undefined}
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
            disabled={isSearching}
            title={isSearching ? '搜索期间不可重置学期排序' : undefined}
            onClick={() => {
              if (!isSearching) onUpdateCourseOrder(contextMenu.term, []);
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
