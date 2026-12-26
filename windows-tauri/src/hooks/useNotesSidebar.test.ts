import { act, createElement, createRef } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ReaderFrameHandle } from '../components/ReaderFrame';
import { deferred } from './hookTestUtils';
import type { NoteMeta } from '../lib/types';

const callMock = vi.fn();

vi.mock('../lib/ipc', () => ({
  rpc: {
    call: (...args: unknown[]) => callMock(...args),
  },
  errorMessage: (err: unknown) => (err instanceof Error ? err.message : String(err)),
}));

vi.mock('../components/ReaderFrame', () => ({
  ReaderFrame: () => null,
}));

import { NotesScreen } from '../views/NotesScreen';
import { useNotesSidebar } from './useNotesSidebar';

function makeNote(patch: Partial<NoteMeta> = {}): NoteMeta {
  return {
    id: 'remote:1',
    source: 'remote',
    status: 'published',
    course_id: '101',
    course_title: '数据结构',
    term: '2026-2027 秋季学期',
    title: '第 01 讲',
    lecture_date: '2026-09-10',
    ...patch,
  };
}

let container: HTMLDivElement;
let root: Root;

beforeEach(() => {
  (globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  vi.useFakeTimers();
  callMock.mockReset();
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
});

afterEach(() => {
  act(() => {
    root.unmount();
  });
  container.remove();
  vi.useRealTimers();
});

function mountSidebarHook() {
  const toast = vi.fn();
  let api!: ReturnType<typeof useNotesSidebar>;
  function Harness() {
    api = useNotesSidebar({ toast });
    return null;
  }
  act(() => {
    root.render(createElement(Harness));
  });
  return {
    get current() {
      return api;
    },
    toast,
  };
}

describe('useNotesSidebar', () => {
  it('debounces search by 180ms and ignores out-of-order stale responses', async () => {
    const first = deferred<{ ids: string[] }>();
    const second = deferred<{ ids: string[] }>();
    callMock.mockImplementationOnce(() => first.promise).mockImplementationOnce(() => second.promise);

    const hook = mountSidebarHook();

    act(() => {
      hook.current.setSearchQuery('甲');
    });
    act(() => {
      vi.advanceTimersByTime(179);
    });
    expect(callMock).not.toHaveBeenCalled();

    act(() => {
      vi.advanceTimersByTime(1);
    });
    expect(callMock).toHaveBeenCalledTimes(1);
    expect(callMock).toHaveBeenLastCalledWith('notes.search', { query: '甲' });

    act(() => {
      hook.current.setSearchQuery('乙');
    });
    act(() => {
      vi.advanceTimersByTime(180);
    });
    expect(callMock).toHaveBeenCalledTimes(2);
    expect(callMock).toHaveBeenLastCalledWith('notes.search', { query: '乙' });

    await act(async () => {
      second.resolve({ ids: ['n2'] });
      await second.promise;
    });
    expect(hook.current.searchMatchIds).toEqual(new Set(['n2']));

    // Late response for the superseded query must be discarded.
    await act(async () => {
      first.resolve({ ids: ['n1'] });
      await first.promise;
    });
    expect(hook.current.searchMatchIds).toEqual(new Set(['n2']));
  });

  it('clears search on term change and invalidates in-flight requests', async () => {
    const pending = deferred<{ ids: string[] }>();
    callMock.mockImplementationOnce(() => pending.promise);

    const hook = mountSidebarHook();

    act(() => {
      hook.current.setSearchQuery('网络流');
    });
    act(() => {
      vi.advanceTimersByTime(180);
    });
    expect(callMock).toHaveBeenCalledTimes(1);

    act(() => {
      hook.current.handleTermChange('2026-2027 春季学期');
    });
    expect(hook.current.searchQuery).toBe('');
    expect(hook.current.searchMatchIds).toBeNull();
    expect(hook.current.isSearching).toBe(false);

    await act(async () => {
      pending.resolve({ ids: ['stale'] });
      await pending.promise;
    });
    expect(hook.current.searchMatchIds).toBeNull();
  });

  it('treats whitespace-only query as non-searching while preserving raw text and clears cleanly', async () => {
    const hook = mountSidebarHook();

    act(() => {
      hook.current.setSearchQuery('   ');
    });
    act(() => {
      vi.advanceTimersByTime(250);
    });

    expect(callMock).not.toHaveBeenCalled();
    expect(hook.current.searchQuery).toBe('   ');
    expect(hook.current.isSearching).toBe(false);
    expect(hook.current.searchMatchIds).toBeNull();

    act(() => {
      hook.current.setSearchQuery('');
    });
    expect(hook.current.searchQuery).toBe('');
    expect(hook.current.searchMatchIds).toBeNull();
  });

  it('persists per-term course order incrementally and blocks reorder during active search', async () => {
    callMock.mockResolvedValue({});
    const hook = mountSidebarHook();

    act(() => {
      hook.current.hydrateCourseOrder({
        '2026-2027 秋季学期': ['101', '102'],
        '2026-2027 春季学期': ['201', '202'],
      });
    });

    await act(async () => {
      await hook.current.handleUpdateCourseOrder('2026-2027 秋季学期', ['102', '101']);
    });

    expect(hook.current.courseOrder).toEqual({
      '2026-2027 秋季学期': ['102', '101'],
      '2026-2027 春季学期': ['201', '202'],
    });
    expect(callMock).toHaveBeenCalledWith('ui.save_reader_state', {
      course_order: { '2026-2027 秋季学期': ['102', '101'] },
    });

    callMock.mockClear();
    act(() => {
      hook.current.setSearchQuery('图论');
    });
    await act(async () => {
      await hook.current.handleUpdateCourseOrder('2026-2027 春季学期', ['202', '201']);
    });
    expect(callMock).not.toHaveBeenCalled();
    expect(hook.current.courseOrder['2026-2027 春季学期']).toEqual(['201', '202']);

    // Whitespace-only query keeps sorting enabled.
    act(() => {
      hook.current.setSearchQuery('   ');
    });
    await act(async () => {
      await hook.current.handleUpdateCourseOrder('2026-2027 春季学期', ['202', '201']);
    });
    expect(callMock).toHaveBeenCalledWith('ui.save_reader_state', {
      course_order: { '2026-2027 春季学期': ['202', '201'] },
    });
    expect(hook.current.courseOrder).toEqual({
      '2026-2027 秋季学期': ['102', '101'],
      '2026-2027 春季学期': ['202', '201'],
    });
  });
});

describe('NotesScreen whitespace search consistency', () => {
  const baseNotes: NoteMeta[] = [
    makeNote({ id: 'remote:1', course_id: '101', course_title: '数据结构', term: '2026-2027 秋季学期' }),
    makeNote({
      id: 'local:2',
      source: 'local',
      status: 'awaiting_review',
      publishable: true,
      version: 'v1',
      course_id: '102',
      course_title: '操作系统',
      term: '2026-2027 秋季学期',
      title: '第 02 讲',
    }),
  ];

  function renderNotesScreen(searchQuery: string) {
    const searchInputRef = createRef<HTMLInputElement | null>();
    const readerRef = createRef<ReaderFrameHandle | null>();
    const noop = () => {};
    act(() => {
      root.render(
        createElement(NotesScreen, {
          notes: baseNotes,
          selectedNoteId: 'remote:1',
          activeNote: null,
          annotations: [],
          profile: null,
          sidebarOpen: true,
          sidebarWidth: 252,
          onResizeSidebar: noop,
          searchInputRef,
          searchQuery,
          onSearchChange: noop,
          searchMatchIds: null,
          courseOrder: {},
          onUpdateCourseOrder: noop,
          onSelectNote: noop,
          onApproveNote: noop,
          onReprocess: noop,
          onRestoreOriginal: noop,
          onGoToSync: noop,
          onOpenWorkspace: noop,
          onOpenMaterials: noop,
          onAnnotationUpsert: noop,
          onAnnotationDelete: noop,
          onSummaryViewChanged: noop,
          onAnnotationsVisibility: noop,
          onTocDrawerChange: noop,
          onPosition: noop,
          onLookupRelated: noop,
          onOpenRelatedTarget: noop,
          onOpenAnnotationTarget: noop,
          onHandoutClick: noop,
          onExportAnnotationSummary: noop,
          theme: 'light',
          surface: 'paper',
          accent: 'clay',
          scale: 1,
          readerRef,
        })
      );
    });
  }

  it('keeps term selector, pending section, raw input, and draggable headers for whitespace-only query', () => {
    renderNotesScreen('   ');

    const termSelect = container.querySelector<HTMLSelectElement>('select[aria-label="选择学期"]');
    expect(termSelect).not.toBeNull();
    expect(container.textContent).toContain('本机新结果');

    const input = container.querySelector<HTMLInputElement>('input.search-input');
    expect(input?.value).toBe('   ');

    const header = container.querySelector<HTMLButtonElement>('button.course-header');
    expect(header?.draggable).toBe(true);
  });

  it('hides term selector and pending section and disables dragging for active search query', () => {
    renderNotesScreen('网络流');

    const termSelect = container.querySelector<HTMLSelectElement>('select[aria-label="选择学期"]');
    expect(termSelect).toBeNull();
    expect(container.textContent).not.toContain('本机新结果');

    const header = container.querySelector<HTMLButtonElement>('button.course-header');
    expect(header?.draggable).toBe(false);
  });
});
