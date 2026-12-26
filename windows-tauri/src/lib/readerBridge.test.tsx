import { act, createRef } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ReaderFrame, type ReaderFrameHandle } from '../components/ReaderFrame';
import {
  buildLocationRequestForAnnotation,
  buildLocationRequestForRelated,
  canonicalNoteId,
  normalizeReaderNotePayload,
  resolveAnnotationTargetNote,
  resolveHandoutClick,
  resolveRelatedTargetNote,
} from './readerBridge';
import type { AnnotationItem, MaterialFile, NoteMeta, NotePayload } from './types';
import { NotesScreen } from '../views/NotesScreen';

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function makeNote(overrides: Partial<NotePayload> = {}): NotePayload {
  return {
    id: 'local:2026122401',
    source: 'local',
    status: 'awaiting_review',
    publishable: true,
    can_reprocess: true,
    approved: false,
    course_id: '101',
    course_title: '数据结构',
    term: '2026-2027 秋季学期',
    title: '第 08 讲 最大流',
    lecture_date: '2026-12-24',
    sub_id: '556677',
    summary: '## 最大流最小割\n\n容量约束与流守恒。',
    transcript: '口述内容',
    figures: [{ id: 'fig-1', caption: '示例图' }],
    ...overrides,
  };
}

function makeAnnotation(overrides: Partial<AnnotationItem> = {}): AnnotationItem {
  return {
    id: 'ann_001',
    lecture_key: '556677',
    note_id: 'data:556677',
    course_id: '101',
    course_title: '数据结构',
    lecture_title: '第 08 讲 最大流',
    date: '2026-12-24',
    term_label: '2026-2027 秋季学期',
    kind: 'highlight',
    heading: '最大流最小割',
    quote: '容量约束与流守恒',
    tag: '考试重点',
    priority: 1,
    labels: [],
    links: [],
    passages: [],
    note: '重点',
    created_at: 1766499600,
    updated_at: 1766499600,
    deleted_at: null,
    ...overrides,
  };
}

describe('readerBridge pure helpers', () => {
  it('normalizes canonical note IDs and reader payloads', () => {
    expect(canonicalNoteId('mac-local:556677')).toBe('mac-local:556677');
    expect(canonicalNoteId('d1234')).toBe('data:1234');
    expect(canonicalNoteId('l1234')).toBe('mac-local:1234');
    expect(canonicalNoteId('g99')).toBe('external:99');
    expect(canonicalNoteId('aarchive-42')).toBe('archive:archive-42');
    expect(canonicalNoteId('local:2026122401')).toBe('local:2026122401');

    const payload = normalizeReaderNotePayload(makeNote());
    expect(payload.date).toBe('2026-12-24');
    expect(payload.term_label).toBe('2026-2027 秋季学期');
    expect(payload.figures).toEqual({ figures: [{ id: 'fig-1', caption: '示例图' }] });
  });

  it('resolves related and annotation targets across local/data/mac-local IDs', () => {
    const notes: NoteMeta[] = [
      makeNote({ id: 'local:2026122401', sub_id: '556677' }),
      makeNote({ id: 'data:889900', sub_id: '889900', course_id: '102', course_title: '操作系统', term: '2025-2026 春季学期' }),
    ];

    expect(resolveRelatedTargetNote('mac-local:889900', notes)?.id).toBe('data:889900');
    expect(resolveRelatedTargetNote('l889900', notes)?.id).toBe('data:889900');
    expect(resolveRelatedTargetNote('d889900', notes)?.id).toBe('data:889900');
    expect(resolveRelatedTargetNote('missing:1', notes)).toBeNull();

    const withMacLocal: NoteMeta[] = [
      ...notes,
      makeNote({ id: 'mac-local:889900', sub_id: '889900' }),
    ];
    expect(resolveRelatedTargetNote('mac-local:889900', withMacLocal)?.id).toBe('mac-local:889900');

    // Annotation originally created on data:556677 resolves to local:2026122401 via lecture_key === sub_id.
    expect(resolveAnnotationTargetNote({ noteId: 'data:556677', lectureKey: '556677' }, notes)?.id).toBe('local:2026122401');
    expect(resolveAnnotationTargetNote({ noteId: '', lectureKey: '889900' }, notes)?.id).toBe('data:889900');
    expect(resolveAnnotationTargetNote({ noteId: '', lectureKey: 'unknown' }, notes)).toBeNull();

    expect(buildLocationRequestForRelated({ heading: 'H', anchor: 'A', query: 'Q' })).toEqual({ query: 'A', heading: 'H' });
    expect(buildLocationRequestForAnnotation({ annotationId: 'ann_1', heading: 'H', quote: 'Q' })).toEqual({
      annotationId: 'ann_1',
      heading: 'H',
      query: 'Q',
    });
  });

  it('isolates external and archive IDs from same-number data/local notes in both directions', () => {
    const isolatedNotes: NoteMeta[] = [
      makeNote({ id: 'external:42', sub_id: '42' }),
      makeNote({ id: 'archive:archive-42', sub_id: '42' }),
    ];
    expect(resolveRelatedTargetNote('data:42', isolatedNotes)).toBeNull();
    expect(resolveAnnotationTargetNote({ noteId: 'data:42', lectureKey: '42' }, isolatedNotes)).toBeNull();
    expect(resolveAnnotationTargetNote({ noteId: '', lectureKey: '42' }, isolatedNotes)?.id).toBe('external:42');
    expect(
      resolveAnnotationTargetNote(
        { noteId: '', lectureKey: '42' },
        [...isolatedNotes, makeNote({ id: 'data:42', sub_id: '42' })]
      )?.id
    ).toBe('data:42');

    const publishedNotes: NoteMeta[] = [
      makeNote({ id: 'data:42', sub_id: '42' }),
      makeNote({ id: 'local:job-42', sub_id: '42' }),
    ];
    expect(resolveRelatedTargetNote('external:42', publishedNotes)).toBeNull();
    expect(resolveRelatedTargetNote('archive:archive-42', publishedNotes)).toBeNull();
    expect(resolveAnnotationTargetNote({ noteId: 'external:42', lectureKey: '42' }, publishedNotes)).toBeNull();
    expect(resolveAnnotationTargetNote({ noteId: 'archive:archive-42', lectureKey: '42' }, publishedNotes)).toBeNull();
  });

  it('resolves handout clicks strictly by citation digest and handles missing references', () => {
    const note = makeNote({
      handout_citations: [{ id: 'ref-1', digest: 'sha-ok', pages: [3, 4] }],
    });
    const materials: Record<string, MaterialFile[]> = {
      '101': [
        { id: 'ref-other', name: 'other.pdf', path: 'C:\\other.pdf', digest: 'sha-other', status: 'ok' },
        { id: 'ref-1', name: 'slides.pdf', path: 'C:\\slides.pdf', digest: 'sha-ok', status: 'ok' },
      ],
    };

    expect(resolveHandoutClick(note, materials, 0, 3)).toEqual({
      kind: 'open',
      path: 'C:\\slides.pdf',
      page: 3,
      name: 'slides.pdf',
    });
    expect(resolveHandoutClick(note, materials, 5, 1)).toEqual({ kind: 'open_materials', courseId: '101' });
    expect(resolveHandoutClick(note, { '101': [] }, 0, 3)).toEqual({
      kind: 'missing',
      isError: false,
      message: '引用的原资料已移除或未在本机资料库中',
    });
    expect(
      resolveHandoutClick(
        note,
        { '101': [{ id: 'ref-1', name: 'slides.pdf', path: 'C:\\slides.pdf', digest: 'sha-ok', status: 'missing' }] },
        0,
        3
      )
    ).toEqual({
      kind: 'missing',
      isError: true,
      message: '引用的原资料文件不存在，请在课程资料中重新添加',
    });
  });
});

describe('ReaderFrame and NotesScreen real React bridge behavior', () => {
  const roots: Array<{ root: Root; container: HTMLDivElement }> = [];

  afterEach(() => {
    while (roots.length > 0) {
      const entry = roots.pop()!;
      act(() => {
        entry.root.unmount();
      });
      entry.container.remove();
    }
  });

  function mountNode(el: React.ReactElement) {
    const container = document.createElement('div');
    document.body.appendChild(container);
    const root = createRoot(container);
    roots.push({ root, container });
    act(() => {
      root.render(el);
    });
    return { container, root };
  }

  function attachMockReaderWindow(iframe: HTMLIFrameElement) {
    const mockICSApp = {
      load: vi.fn(),
      clear: vi.fn(),
      setTheme: vi.fn(),
      setAccent: vi.fn(),
      setScale: vi.fn(),
      setNeighbors: vi.fn(),
      setAnnotations: vi.fn(),
      toggleToc: vi.fn(),
      toggleAnnotationsSummary: vi.fn(),
      closeAnnotationsSummary: vi.fn(),
      toggleAnnotationsVisible: vi.fn(() => false),
      openLocation: vi.fn(),
      receiveRelatedResults: vi.fn(),
      currentPosition: vi.fn(() => ({ ratio: 0.4 })),
    };
    const respond = vi.fn();
    const reset = vi.fn();
    const mockWin = {
      document: { documentElement: { style: { setProperty: vi.fn() } } },
      ICSApp: mockICSApp,
      ICS: { retrieval: { respond, reset } },
    };
    Object.defineProperty(iframe, 'contentWindow', {
      configurable: true,
      value: mockWin,
    });
    return { mockWin, mockICSApp, respond, reset };
  }

  it('loads full allAnnotations with relatedLookup, consumes pendingRequest once, and avoids redundant setAnnotations', () => {
    const ref = createRef<ReaderFrameHandle>();
    const note = makeNote();
    const ann1 = makeAnnotation({ id: 'ann_1', note_id: 'data:556677', lecture_key: '556677' });
    const ann2 = makeAnnotation({ id: 'ann_2', note_id: 'data:999999', lecture_key: '999999', course_id: '102' });
    const initialAnns = [ann1, ann2];
    const onConsume = vi.fn();
    const onReaderReady = vi.fn();
    const onOpenAnn = vi.fn();
    const onHandout = vi.fn();

    const { container, root } = mountNode(
      <ReaderFrame
        ref={ref}
        note={note}
        allAnnotations={initialAnns}
        theme="light"
        surface="paper"
        accent="clay"
        scale={1}
        neighbors={{ previous: null, next: null }}
        initialPosition={{ ratio: 0.25 }}
        pendingRequest={{ annotationId: 'ann_1', heading: '最大流最小割', query: '容量约束' }}
        onConsumePendingRequest={onConsume}
        onReaderReady={onReaderReady}
        onOpenAnnotationTarget={onOpenAnn}
        onHandoutClick={onHandout}
      />
    );

    const iframe = container.querySelector('iframe')!;
    const { mockWin, mockICSApp, respond } = attachMockReaderWindow(iframe);

    act(() => {
      iframe.dispatchEvent(new Event('load'));
    });

    expect(onReaderReady).toHaveBeenCalledTimes(1);
    expect(onConsume).toHaveBeenCalledTimes(1);
    expect(mockICSApp.load).toHaveBeenCalledTimes(1);
    expect(mockICSApp.load).toHaveBeenCalledWith(
      expect.objectContaining({
        id: 'local:2026122401',
        date: '2026-12-24',
        term_label: '2026-2027 秋季学期',
        figures: { figures: [{ id: 'fig-1', caption: '示例图' }] },
      }),
      expect.objectContaining({
        readerID: 'local:2026122401',
        relatedLookup: true,
        includeAnnotations: true,
        allAnnotations: initialAnns,
        position: { ratio: 0.25 },
        request: { annotationId: 'ann_1', heading: '最大流最小割', query: '容量约束' },
      })
    );
    // Must not double-invoke setAnnotations immediately after ICSApp.load.
    expect(mockICSApp.setAnnotations).not.toHaveBeenCalled();

    // Updating allAnnotations pushes the full list to the reader.
    const nextAnns = [...initialAnns, makeAnnotation({ id: 'ann_3', lecture_key: '888888', note_id: 'data:888888' })];
    act(() => {
      root.render(
        <ReaderFrame
          ref={ref}
          note={note}
          allAnnotations={nextAnns}
          theme="light"
          surface="paper"
          accent="clay"
          scale={1}
          neighbors={{ previous: null, next: null }}
          initialPosition={{ ratio: 0.25 }}
          pendingRequest={null}
          onConsumePendingRequest={onConsume}
          onReaderReady={onReaderReady}
          onOpenAnnotationTarget={onOpenAnn}
          onHandoutClick={onHandout}
        />
      );
    });
    expect(mockICSApp.setAnnotations).toHaveBeenCalledTimes(1);
    expect(mockICSApp.setAnnotations).toHaveBeenCalledWith(nextAnns);

    // Bridge forwards complete openAnnotationTarget fields even when noteId is empty.
    const post = (mockWin as unknown as { webkit: { messageHandlers: { ics: { postMessage: (m: unknown) => void } } } })
      .webkit.messageHandlers.ics.postMessage;
    post({
      type: 'openAnnotationTarget',
      annotationId: 'ann_2',
      lectureKey: '999999',
      noteId: '',
      heading: '分页',
      quote: '二级页表',
      returnPosition: { ratio: 0.5 },
    });
    expect(onOpenAnn).toHaveBeenCalledWith({
      annotationId: 'ann_2',
      lectureKey: '999999',
      noteId: '',
      courseId: undefined,
      heading: '分页',
      quote: '二级页表',
      returnPosition: { ratio: 0.5 },
    });

    // Stale handout event for another note is ignored; current note is forwarded.
    post({ type: 'handout', readerID: 'other-note', index: 0, page: 2 });
    expect(onHandout).not.toHaveBeenCalled();
    post({ type: 'handout', readerID: 'local:2026122401', index: 1, page: 4 });
    expect(onHandout).toHaveBeenCalledWith(1, 4);

    // Related lookup delegates to ICS.retrieval.respond instead of passing raw corpus directly.
    const req = { requestId: 'rel_1', sourceNoteId: 'local:2026122401', query: '最大流' };
    const corpus = [{ id: 'local:2026122401', summary: '最大流' }];
    ref.current?.respondRelatedLookup(req, corpus);
    expect(respond).toHaveBeenCalledWith(req, corpus);
    expect(mockICSApp.receiveRelatedResults).not.toHaveBeenCalled();
  });

  it('syncs activeTerm across cross-term note jumps and disables iframe pointer events while resizing', () => {
    const notes: NotePayload[] = [
      makeNote({ id: 'n-fall-1', source: 'remote', status: 'published', course_id: '101', course_title: '数据结构', term: '2026-2027 秋季学期', title: '秋1', lecture_date: '2026-12-24' }),
      makeNote({ id: 'n-spring-1', source: 'remote', status: 'published', course_id: '201', course_title: '概率论', term: '2025-2026 春季学期', title: '春1', lecture_date: '2026-04-10' }),
      makeNote({ id: 'n-spring-2', source: 'remote', status: 'published', course_id: '201', course_title: '概率论', term: '2025-2026 春季学期', title: '春2', lecture_date: '2026-04-17' }),
    ];
    const searchRef = createRef<HTMLInputElement>();
    const readerRef = createRef<ReaderFrameHandle>();

    const makeProps = (selectedNoteId: string, activeNote: NotePayload) => ({
      notes,
      selectedNoteId,
      activeNote,
      annotations: [],
      profile: null,
      sidebarOpen: true,
      sidebarWidth: 240,
      onResizeSidebar: vi.fn(),
      searchInputRef: searchRef,
      searchQuery: '',
      onSearchChange: vi.fn(),
      searchMatchIds: null,
      courseOrder: {},
      onUpdateCourseOrder: vi.fn(),
      onSelectNote: vi.fn(),
      onApproveNote: vi.fn(),
      onReprocess: vi.fn(),
      onRestoreOriginal: vi.fn(),
      onGoToSync: vi.fn(),
      onOpenWorkspace: vi.fn(),
      onOpenMaterials: vi.fn(),
      onAnnotationUpsert: vi.fn(),
      onAnnotationDelete: vi.fn(),
      onSummaryViewChanged: vi.fn(),
      onAnnotationsVisibility: vi.fn(),
      onTocDrawerChange: vi.fn(),
      onPosition: vi.fn(),
      onLookupRelated: vi.fn(),
      onOpenRelatedTarget: vi.fn(),
      onOpenAnnotationTarget: vi.fn(),
      onHandoutClick: vi.fn(),
      onExportAnnotationSummary: vi.fn(),
      theme: 'light' as const,
      surface: 'paper' as const,
      accent: 'clay' as const,
      scale: 1,
      readerRef,
    });

    const { container, root } = mountNode(<NotesScreen {...makeProps('n-fall-1', notes[0])} />);
    const iframe = container.querySelector('iframe')!;
    const { mockICSApp } = attachMockReaderWindow(iframe);
    act(() => {
      iframe.dispatchEvent(new Event('load'));
    });

    // Cross-term jump updates activeTerm so neighbors reflect the spring term!
    act(() => {
      root.render(<NotesScreen {...makeProps('n-spring-1', notes[1])} />);
    });
    expect(mockICSApp.setNeighbors).toHaveBeenLastCalledWith({
      previous: '春2',
      next: null,
    });

    // Dragging sidebar resize handle toggles .reader-pane.resizing and cleans up on blur.
    const handle = container.querySelector('.resize-handle')!;
    const readerPane = container.querySelector('.reader-pane')!;
    expect(readerPane.classList.contains('resizing')).toBe(false);
    act(() => {
      handle.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, clientX: 240 }));
    });
    expect(readerPane.classList.contains('resizing')).toBe(true);
    act(() => {
      window.dispatchEvent(new Event('blur'));
    });
    expect(readerPane.classList.contains('resizing')).toBe(false);
  });
});
