import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApprovalModal, ExportModal } from '../components/Modals';
import { useThemePreferences } from '../hooks/useThemePreferences';
import { AboutFeaturesView } from '../views/AboutFeaturesView';
import { AccountWorkspaceView } from '../views/AccountWorkspaceView';
import { AIServicesView } from '../views/AIServicesView';
import { LocalEnvView } from '../views/LocalEnvView';
import { NotesScreen } from '../views/NotesScreen';
import { SyncView } from '../views/SyncView';
import { executeAnnotationSummaryExport, executeNoteExport, sanitizeFilename, type ExportDeps } from './exportActions';
import type { AnnotationItem, EnvInstallProgress, McpStatusInfo, NotePayload, SettingsSnapshot } from './types';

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

  it('LocalEnvView polls env.progress and renders stage label, percent, MB progress, and detail', async () => {
    let resolveInstall!: () => void;
    const onInstallCuda = vi.fn(
      () =>
        new Promise<void>((resolve) => {
          resolveInstall = resolve;
        })
    );
    const snap: EnvInstallProgress = {
      task: 'cuda',
      active: true,
      stage: 'downloading',
      stage_label: '正在下载 PyTorch CUDA 与 Qwen3-ASR…',
      percent: 42,
      downloaded_bytes: 256 * 1024 * 1024,
      total_bytes: 600 * 1024 * 1024,
      detail: 'torch-2.11.0+cu128.whl',
      elapsed_s: 15,
      started_at: 1,
      updated_at: 16,
      error: null,
    };
    const pollProgress = vi.fn().mockResolvedValue(snap);
    const settings: SettingsSnapshot = {
      configured: [],
      reader_missing: [],
      campus_missing: [],
      recognition_missing: ['cuda'],
      gpu: null,
      missing: ['cuda', 'ffmpeg', 'qwen_weights'],
      model_path: '',
      vad_path: 'silero_vad.onnx',
      course_ids: '',
      cloud_courses: '',
      local_course_mode: 'follow',
      doubao_enabled: false,
      agy_enabled: false,
      agy_available: false,
      agy_model: 'gemini-4-neon-medium',
      repository: 'Lucasuiii/iCourseNotes',
      suggested_project: null,
      ai: { primary: '', tasks: {}, services: [] },
      cuda_env: {
        state: 'not_installed',
        deps_installed: false,
        cuda_build: false,
        gpu_available: false,
        site_dir: 'C:\\Users\\test\\AppData\\Local\\iCourseNotes\\cuda-site',
        message: '未安装',
      },
      ffmpeg_path: '',
    };

    const { container } = mountNode(
      <LocalEnvView
        settings={settings}
        onRefreshDoctor={vi.fn().mockResolvedValue(undefined)}
        onInstallCuda={onInstallCuda}
        onInstallFfmpeg={vi.fn().mockResolvedValue(undefined)}
        onPrepareModel={vi.fn().mockResolvedValue(undefined)}
        onSavePath={vi.fn().mockResolvedValue(undefined)}
        onCopyReport={vi.fn()}
        pollProgress={pollProgress}
      />
    );

    const installBtn = Array.from(container.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('一键安装 CUDA 依赖')
    )!;
    await act(async () => {
      installBtn.click();
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(pollProgress).toHaveBeenCalled();
    expect(container.textContent).toContain('正在下载 PyTorch CUDA 与 Qwen3-ASR…');
    expect(container.textContent).toContain('42%');
    expect(container.textContent).toContain('256.0 MB / 600.0 MB');
    expect(container.textContent).toContain('torch-2.11.0+cu128.whl');

    await act(async () => {
      resolveInstall();
    });
  });

  it('AIServicesView displays detection status for Antigravity, Claude Code, and Codex', () => {
    const onQuickAddLocal = vi.fn();
    const onEditService = vi.fn();
    const { container } = mountNode(
      <AIServicesView
        ai={{
          primary: 'srv-ds',
          tasks: {},
          services: [
            { id: 'srv-ds', name: 'DeepSeek', kind: 'deepseek', model: 'deepseek-chat', has_key: true },
            { id: 'srv-claude', name: 'Claude Code', kind: 'claude', model: 'claude-sonnet-4' },
          ],
        }}
        agyAvailable={false}
        agyEnabled={false}
        agyModel="gemini-4-neon-medium"
        localCliAgents={{
          antigravity: { available: false, path: '', label: 'Antigravity' },
          claude: { available: true, path: 'C:\\bin\\claude.exe', label: 'Claude Code' },
          codex: { available: false, path: '', label: 'Codex' },
        }}
        onToggleAgy={vi.fn().mockResolvedValue(undefined)}
        onChangeAgyModel={vi.fn().mockResolvedValue(undefined)}
        onEditService={onEditService}
        onQuickAddLocal={onQuickAddLocal}
        onDeleteService={vi.fn().mockResolvedValue(undefined)}
        onSetPrimary={vi.fn().mockResolvedValue(undefined)}
        onSetTaskRoute={vi.fn().mockResolvedValue(undefined)}
      />
    );

    expect(container.textContent).toContain('Antigravity');
    expect(container.textContent).toContain('Claude Code');
    expect(container.textContent).toContain('Codex');
    expect(container.textContent).toContain('CLI 已就绪');
    expect(container.textContent).toContain('未检测到');

    const codexRow = Array.from(container.querySelectorAll('.card-subtle')).find((el) =>
      el.textContent?.includes('codex.exe')
    )!;
    const codexAddBtn = Array.from(codexRow.querySelectorAll('button')).find((b) => b.textContent?.includes('添加服务'))!;
    act(() => {
      codexAddBtn.click();
    });
    expect(onQuickAddLocal).toHaveBeenCalledWith('codex', 'Codex');
    // All 3 local CLI rows render uniform 添加服务/配置 buttons with no special Antigravity switch.
    expect(container.querySelectorAll('input.switch').length).toBe(0);
  });

  it('AboutFeaturesView omits legacy migration notes', () => {
    const { container } = mountNode(
      <AboutFeaturesView
        prefs={{
          appearance: 'system',
          surface: 'paper',
          accent: 'clay',
          scale: 1,
          export_annotations: true,
          material: 'mica',
          low_memory_asr: false,
        }}
        repository="Lucasuiii/iCourseNotes"
        onUpdatePrefs={vi.fn()}
      />
    );
    expect(container.textContent).not.toContain('迁移说明');
    expect(container.textContent).not.toContain('未验证项');
  });

  it('AccountWorkspaceView renders macOS-aligned personal and project workspace modes', () => {
    const baseSettings: SettingsSnapshot = {
      configured: [],
      reader_missing: [],
      campus_missing: [],
      recognition_missing: [],
      gpu: null,
      missing: [],
      model_path: '',
      vad_path: 'silero_vad.onnx',
      course_ids: '',
      cloud_courses: '',
      local_course_mode: 'custom',
      workspace_mode: 'personal',
      doubao_enabled: false,
      agy_enabled: false,
      agy_available: false,
      agy_model: 'gemini-4-neon-medium',
      repository: 'Lucasuiii/iCourseNotes',
      suggested_project: null,
      ai: { primary: '', tasks: {}, services: [] },
    };
    const { container } = mountNode(
      <AccountWorkspaceView
        settings={baseSettings}
        accounts={[]}
        onSaveWorkspace={vi.fn()}
        onImportProject={vi.fn()}
        onCreateAccount={vi.fn()}
      />
    );
    expect(container.textContent).toContain('个人工作区');
    expect(container.textContent).toContain('只在本机保存笔记，不访问 GitHub。');
    expect(container.textContent).not.toContain('DB_ENCRYPTION_KEY');
  });

  it('LocalEnvView renders independent concurrent progress strips and preserves errors from lifted props', () => {
    const settings: SettingsSnapshot = {
      configured: [],
      reader_missing: [],
      campus_missing: [],
      recognition_missing: ['cuda'],
      gpu: null,
      missing: ['cuda', 'ffmpeg', 'qwen_weights'],
      model_path: '',
      vad_path: 'silero_vad.onnx',
      course_ids: '',
      cloud_courses: '',
      local_course_mode: 'custom',
      workspace_mode: 'personal',
      doubao_enabled: false,
      agy_enabled: false,
      agy_available: false,
      agy_model: 'gemini-4-neon-medium',
      repository: 'Lucasuiii/iCourseNotes',
      suggested_project: null,
      ai: { primary: '', tasks: {}, services: [] },
      cuda_env: {
        state: 'not_installed',
        deps_installed: false,
        cuda_build: false,
        gpu_available: false,
        site_dir: 'C:\\Users\\test\\AppData\\Local\\iCourseNotes\\cuda-site',
        message: '未安装',
      },
      ffmpeg_path: '',
    };
    const { container } = mountNode(
      <LocalEnvView
        settings={settings}
        activeTasks={{ cuda: true, model: true }}
        progressByTask={{
          cuda: {
            task: 'cuda',
            active: true,
            stage: 'downloading',
            stage_label: 'CUDA 下载中',
            percent: 35,
            downloaded_bytes: 512 * 1024 * 1024,
            total_bytes: null,
            detail: 'torch.whl',
            elapsed_s: 12,
            started_at: 1,
            updated_at: 13,
            error: null,
          },
          model: {
            task: 'model',
            active: true,
            stage: 'downloading',
            stage_label: '模型下载中',
            percent: 80,
            downloaded_bytes: 3.2 * 1024 ** 3,
            total_bytes: 4.0 * 1024 ** 3,
            detail: 'model.safetensors',
            elapsed_s: 40,
            started_at: 1,
            updated_at: 41,
            error: null,
          },
        }}
        taskErrors={{ ffmpeg: 'FFmpeg 网络错误' }}
        onRefreshDoctor={vi.fn().mockResolvedValue(undefined)}
        onInstallCuda={vi.fn().mockResolvedValue(undefined)}
        onInstallFfmpeg={vi.fn().mockResolvedValue(undefined)}
        onPrepareModel={vi.fn().mockResolvedValue(undefined)}
        onSavePath={vi.fn().mockResolvedValue(undefined)}
        onCopyReport={vi.fn()}
      />
    );
    expect(container.textContent).toContain('CUDA 下载中');
    expect(container.textContent).toContain('模型下载中');
    expect(container.textContent).toContain('FFmpeg 网络错误');
    expect(container.textContent).not.toContain('GitHub CLI');
  });

  it('SyncView hides GitHub cards in personal mode and renders McpAccessCard in both modes', () => {
    const mcpStatus: McpStatusInfo = {
      ok: true,
      server_available: true,
      python_available: true,
      configured: false,
      up_to_date: false,
      config_error: null,
      config_path: 'C:\\Users\\test\\.gemini\\config\\mcp_config.json',
      server_path: 'windows_app\\mcp_server.py',
      notes_count: 5,
      connected_count: 0,
      up_to_date_count: 0,
      detected_count: 1,
      snippet_json: '{"mcpServers":{}}',
      snippet_toml: '[mcp_servers.icoursenotes]',
      agents: [
        {
          id: 'codex',
          name: 'Codex',
          format: 'toml',
          detected: true,
          configured: false,
          up_to_date: false,
          config_error: null,
          config_path: 'C:\\Users\\test\\.codex\\config.toml',
          short_path: '~/.codex/config.toml',
        },
      ],
    };
    const onInstallMcp = vi.fn();
    const onUninstallMcp = vi.fn();
    const personal = mountNode(
      <SyncView
        workspaceMode="personal"
        repository="Lucasuiii/iCourseNotes"
        queue={{ sync_state: 'unknown' }}
        notes={[]}
        syncing={false}
        mcpStatus={mcpStatus}
        mcpBusy={false}
        onRefreshMcp={vi.fn()}
        onInstallMcp={onInstallMcp}
        onUninstallMcp={onUninstallMcp}
        onSyncNotes={vi.fn()}
        onOpenBatchReview={vi.fn()}
        onOpenCompare={vi.fn()}
        onBatchPublish={vi.fn()}
        onOpenLocalTitles={vi.fn()}
        onGoToNote={vi.fn()}
      />
    );
    expect(personal.container.textContent).toContain('个人工作区只在本机保存笔记');
    expect(personal.container.textContent).not.toContain('同步笔记与批注');
    expect(personal.container.textContent).toContain('Agent 只读访问（MCP）');
    expect(personal.container.textContent).toContain('Codex');
    const installBtn = Array.from(personal.container.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('一键接入全部')
    );
    expect(installBtn).toBeTruthy();
    act(() => {
      installBtn?.click();
    });
    expect(onInstallMcp).toHaveBeenCalledTimes(1);

    const project = mountNode(
      <SyncView
        workspaceMode="project"
        repository="Lucasuiii/iCourseNotes"
        queue={{ sync_state: 'unknown' }}
        notes={[]}
        syncing={false}
        mcpStatus={{ ...mcpStatus, configured: true, up_to_date: true, connected_count: 1, up_to_date_count: 1, agents: [{ ...mcpStatus.agents[0], configured: true, up_to_date: true }] }}
        mcpBusy={false}
        onRefreshMcp={vi.fn()}
        onInstallMcp={onInstallMcp}
        onUninstallMcp={onUninstallMcp}
        onSyncNotes={vi.fn()}
        onOpenBatchReview={vi.fn()}
        onOpenCompare={vi.fn()}
        onBatchPublish={vi.fn()}
        onOpenLocalTitles={vi.fn()}
        onGoToNote={vi.fn()}
      />
    );
    expect(project.container.textContent).toContain('同步笔记与批注');
    expect(project.container.textContent).toContain('Agent 只读访问（MCP）');
    expect(project.container.textContent).toContain('已接入 1 个本机 Agent');
    const removeBtn = Array.from(project.container.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('移除全部')
    );
    expect(removeBtn).toBeTruthy();
    act(() => {
      removeBtn?.click();
    });
    expect(onUninstallMcp).toHaveBeenCalledTimes(1);
  });
});
