import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApprovalModal, ExportModal } from '../components/Modals';
import { useThemePreferences } from '../hooks/useThemePreferences';
import { NotesScreen } from '../views/NotesScreen';
import { executeAnnotationSummaryExport, executeNoteExport, sanitizeFilename, type ExportDeps } from './exportActions';
import type { AnnotationItem, NotePayload } from './types';

const mockTauriInvoke = vi.fn();
vi.mock('@tauri-apps/api/core', () => ({
  invoke: (...args: unknown[]) => mockTauriInvoke(...args),
}));

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function makeNote(id: string, courseId = '101'): NotePayload {
  return {
    id,
    source: 'local',
    status: 'awaiting_review',
    publishable: true,
    course_id: courseId,
    course_title: '数据结构',
    term: '2026-2027 秋季学期',
    title: `讲次 ${id}`,
    lecture_date: '2026-12-24',
    summary: '## 标题',
  };
}

describe('Stage 4 architecture, modals, export actions, and theme listener', () => {
  const roots: Array<{ root: Root; container: HTMLDivElement }> = [];

  afterEach(() => {
    while (roots.length > 0) {
      const entry = roots.pop()!;
      act(() => {
        entry.root.unmount();
      });
      entry.container.remove();
    }
    vi.restoreAllMocks();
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

  it('ExportModal resets merged-pdf to pdf when switching back to current scope and blocks double-clicks', async () => {
    let resolveExport!: () => void;
    const onExport = vi.fn(
      () =>
        new Promise<void>((resolve) => {
          resolveExport = resolve;
        })
    );
    const notes = [makeNote('n1'), makeNote('n2')];
    const { container } = mountNode(
      <ExportModal
        currentNote={notes[0]}
        notes={notes}
        defaultIncludeAnnotations
        onClose={vi.fn()}
        onExport={onExport}
      />
    );

    const buttons = () => Array.from(container.querySelectorAll('button'));
    const findBtn = (label: string) => buttons().find((b) => b.textContent?.includes(label))!;

    act(() => {
      findBtn('全部笔记').click();
    });
    act(() => {
      findBtn('合并 PDF').click();
    });
    expect(findBtn('合并 PDF').classList.contains('active')).toBe(true);

    // Switching back to current scope must auto-switch merged-pdf -> pdf.
    act(() => {
      findBtn('当前笔记').click();
    });
    expect(findBtn('独立 PDF').classList.contains('active')).toBe(true);
    expect(findBtn('合并 PDF').disabled).toBe(true);

    // Trigger export and verify button disables while async export is in-flight.
    await act(async () => {
      findBtn('导出 (1 讲)').click();
    });
    expect(onExport).toHaveBeenCalledTimes(1);
    expect(onExport).toHaveBeenCalledWith(expect.objectContaining({ scope: 'current', format: 'pdf' }));
    const busyBtn = findBtn('导出中…');
    expect(busyBtn.disabled).toBe(true);
    act(() => {
      busyBtn.click();
    });
    expect(onExport).toHaveBeenCalledTimes(1);

    await act(async () => {
      resolveExport();
    });
  });

  it('ApprovalModal disables confirm button while approval is pending', async () => {
    let resolveApprove!: () => void;
    const onConfirm = vi.fn(
      () =>
        new Promise<void>((resolve) => {
          resolveApprove = resolve;
        })
    );
    const { container } = mountNode(
      <ApprovalModal note={makeNote('n1')} onClose={vi.fn()} onConfirm={onConfirm} />
    );

    const confirmBtn = () =>
      Array.from(container.querySelectorAll('button')).find((b) => b.textContent?.includes('审核通过') || b.textContent?.includes('处理中…'))!;

    await act(async () => {
      confirmBtn().click();
    });
    expect(onConfirm).toHaveBeenCalledTimes(1);
    expect(confirmBtn().disabled).toBe(true);
    act(() => {
      confirmBtn().click();
    });
    expect(onConfirm).toHaveBeenCalledTimes(1);

    await act(async () => {
      resolveApprove();
    });
  });

  it('executeNoteExport and executeAnnotationSummaryExport handle markdown, pdf, merged-pdf, and cancellation', async () => {
    const note = makeNote('n1', '101');
    const note2 = makeNote('n2', '102');
    const deps: ExportDeps = {
      callRpc: vi.fn(async (method: string) => {
        if (method === 'notes.export_markdown_batch') return { count: 2 };
        if (method === 'notes.export_payload') return { note: { id: 'n1' }, annotations: [], stem: 'n1' };
        if (method === 'notes.plan_export_paths') return { paths: ['/tmp/1.pdf', '/tmp/2.pdf'] };
        return { ok: true };
      }) as ExportDeps['callRpc'],
      saveFile: vi.fn().mockResolvedValue('/tmp/out.pdf'),
      pickDirectory: vi.fn().mockResolvedValue('/tmp/dir'),
      exportNotePdf: vi.fn().mockResolvedValue('/tmp/out.pdf'),
      exportBatchPdf: vi.fn().mockResolvedValue(['/tmp/1.pdf', '/tmp/2.pdf']),
      exportMergedPdf: vi.fn().mockResolvedValue('/tmp/merged.pdf'),
      exportAnnotationSummaryPdf: vi.fn().mockResolvedValue('/tmp/summary.pdf'),
    };

    const mdBatch = await executeNoteExport(
      { scope: 'all', format: 'markdown', includeAnnotations: true, includeHandout: true, includeFigures: true, includeTranscript: false },
      [note, note2],
      note,
      deps
    );
    expect(mdBatch?.text).toContain('2 讲 Markdown');

    const merged = await executeNoteExport(
      { scope: 'all', format: 'merged-pdf', includeAnnotations: true, includeHandout: true, includeFigures: true, includeTranscript: false },
      [note, note2],
      note,
      deps
    );
    expect(merged?.text).toContain('2 讲 PDF');
    expect(deps.exportMergedPdf).toHaveBeenCalledTimes(1);

    const ann: AnnotationItem = {
      id: 'ann_1',
      lecture_key: '101',
      note_id: 'n1',
      course_id: '101',
      course_title: '数据结构',
      lecture_title: '讲次 n1',
      date: '2026-12-24',
      kind: 'highlight',
      heading: '标题',
      quote: '摘录',
      tag: '考试重点',
      created_at: 1,
      updated_at: 1,
    };
    const sumPdf = await executeAnnotationSummaryExport({ format: 'pdf', title: '清单', items: [ann] }, deps);
    expect(sumPdf?.kind).toBe('success');
    expect(deps.exportAnnotationSummaryPdf).toHaveBeenCalledWith([ann], '清单', '/tmp/out.pdf');

    const cancelled = await executeAnnotationSummaryExport(
      { format: 'markdown', title: '清单', items: [ann] },
      { ...deps, saveFile: vi.fn().mockResolvedValue(null) }
    );
    expect(cancelled).toBeNull();
  });

  it('useThemePreferences reacts to OS color-scheme changes in system appearance mode', () => {
    let matches = false;
    let listener: ((ev: MediaQueryListEvent) => void) | null = null;
    const mockMatchMedia = vi.fn(() => ({
      get matches() {
        return matches;
      },
      addEventListener: vi.fn((_evt: string, fn: (ev: MediaQueryListEvent) => void) => {
        listener = fn;
      }),
      removeEventListener: vi.fn(),
    }));
    vi.stubGlobal('matchMedia', mockMatchMedia);

    let themeValue = '';
    function Probe() {
      const { resolvedTheme } = useThemePreferences(vi.fn());
      themeValue = resolvedTheme;
      return null;
    }

    mountNode(<Probe />);
    expect(themeValue).toBe('light');
    expect(document.documentElement.dataset.theme).toBe('light');

    matches = true;
    act(() => {
      listener?.({ matches: true } as MediaQueryListEvent);
    });
    expect(themeValue).toBe('dark');
    expect(document.documentElement.dataset.theme).toBe('dark');
    vi.unstubAllGlobals();
  });

  it('executeNoteExport refuses empty currentNote scope instead of exporting all notes and sanitizes filenames', async () => {
    const note = makeNote('n1', '101');
    const deps: ExportDeps = {
      callRpc: vi.fn().mockResolvedValue({ count: 1 }) as ExportDeps['callRpc'],
      saveFile: vi.fn().mockResolvedValue('/tmp/out.md'),
      pickDirectory: vi.fn().mockResolvedValue('/tmp/dir'),
      exportNotePdf: vi.fn().mockResolvedValue('/tmp/out.pdf'),
      exportBatchPdf: vi.fn().mockResolvedValue(['/tmp/1.pdf']),
      exportMergedPdf: vi.fn().mockResolvedValue('/tmp/merged.pdf'),
      exportAnnotationSummaryPdf: vi.fn().mockResolvedValue('/tmp/summary.pdf'),
    };

    const res = await executeNoteExport(
      { scope: 'current', format: 'markdown', includeAnnotations: true, includeHandout: true, includeFigures: true, includeTranscript: false },
      [note],
      null,
      deps
    );
    expect(res?.kind).toBe('info');
    expect(deps.callRpc).not.toHaveBeenCalled();
    expect(deps.exportBatchPdf).not.toHaveBeenCalled();
    expect(sanitizeFilename('a\\b/c:d*e?f"g<h>i|j')).toBe('a_b_c_d_e_f_g_h_i_j');
  });

  it('useThemePreferences falls back to none material when Tauri apply_material rejects', async () => {
    (window as { __TAURI_INTERNALS__?: { invoke: unknown } }).__TAURI_INTERNALS__ = { invoke: mockTauriInvoke };
    mockTauriInvoke.mockRejectedValueOnce(new Error('Mica unsupported'));
    try {
      function Probe() {
        useThemePreferences(vi.fn());
        return null;
      }
      mountNode(<Probe />);
      await act(async () => {
        await Promise.resolve();
        await Promise.resolve();
      });
      expect(mockTauriInvoke).toHaveBeenCalledWith('apply_window_material', expect.any(Object));
      expect(document.documentElement.dataset.material).toBe('none');
    } finally {
      mockTauriInvoke.mockReset();
      delete (window as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__;
    }
  });

  it('NotesScreen matches notes across all terms when searching', () => {
    const autumnNote = { ...makeNote('a1', '201'), course_title: '操作系统', term: '2026-2027 秋季学期', title: '进程调度', source: 'remote' as const };
    const springNote = { ...makeNote('s1', '101'), course_title: '数据结构', term: '2025-2026 春季学期', title: '最大流算法', source: 'remote' as const };
    const { container } = mountNode(
      <NotesScreen
        notes={[autumnNote, springNote]}
        selectedNoteId="a1"
        activeNote={autumnNote}
        annotations={[]}
        profile={null}
        sidebarOpen
        sidebarWidth={280}
        onResizeSidebar={vi.fn()}
        searchInputRef={{ current: null }}
        searchQuery="最大流"
        onSearchChange={vi.fn()}
        searchMatchIds={new Set(['s1'])}
        courseOrder={{}}
        onUpdateCourseOrder={vi.fn()}
        onSelectNote={vi.fn()}
        onApproveNote={vi.fn()}
        onReprocess={vi.fn()}
        onRestoreOriginal={vi.fn()}
        onGoToSync={vi.fn()}
        onOpenWorkspace={vi.fn()}
        onOpenMaterials={vi.fn()}
        onAnnotationUpsert={vi.fn()}
        onAnnotationDelete={vi.fn()}
        onSummaryViewChanged={vi.fn()}
        onAnnotationsVisibility={vi.fn()}
        onTocDrawerChange={vi.fn()}
        onPosition={vi.fn()}
        onLookupRelated={vi.fn()}
        onOpenRelatedTarget={vi.fn()}
        onOpenAnnotationTarget={vi.fn()}
        onHandoutClick={vi.fn()}
        onExportAnnotationSummary={vi.fn()}
        theme="light"
        surface="paper"
        accent="clay"
        scale={1}
        readerRef={{ current: null }}
      />
    );
    expect(container.textContent).toContain('最大流算法');
    expect(container.textContent).toContain('数据结构');
  });
});
