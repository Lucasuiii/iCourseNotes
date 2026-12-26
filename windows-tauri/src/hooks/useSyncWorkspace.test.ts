import { act } from 'react';
import { deferred, mountHook } from './hookTestUtils';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { rpc } from '../lib/ipc';
import type { LocalTitleItem, McpStatusInfo, NoteMeta, RemoteComparison, ToastMessage } from '../lib/types';
import { useShortcuts } from './useShortcuts';
import { useSyncWorkspace, type UseSyncWorkspaceParams } from './useSyncWorkspace';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function makeNote(patch: Partial<NoteMeta> & { id: string }): NoteMeta {
  return {
    source: 'local',
    status: 'approved',
    publishable: true,
    approved: true,
    version: 'sha256:v1',
    course_id: '101',
    course_title: '数据结构',
    term: '2026-2027 秋季学期',
    title: '第 01 讲',
    lecture_date: '2026-12-22',
    ...patch,
  };
}

function makeMcpStatus(connectedCount = 1): McpStatusInfo {
  return {
    ok: true,
    server_available: true,
    python_available: true,
    configured: connectedCount > 0,
    up_to_date: true,
    config_error: null,
    config_path: '',
    server_path: '',
    notes_count: 3,
    connected_count: connectedCount,
    up_to_date_count: connectedCount,
    detected_count: 1,
    snippet_json: '{}',
    snippet_toml: '',
    agents: [],
  };
}

describe('useSyncWorkspace', () => {
  function createRefreshCoreSpy() {
    return vi.fn(async () => {});
  }
  function createRefreshActiveSpy() {
    return vi.fn(async (_noteIds: string[]) => {});
  }
  function createToastSpy() {
    return vi.fn((_text: string, _kind?: ToastMessage['kind']) => {});
  }

  let refreshCore: ReturnType<typeof createRefreshCoreSpy>;
  let refreshActiveNoteIfCurrent: ReturnType<typeof createRefreshActiveSpy>;
  let toast: ReturnType<typeof createToastSpy>;

  beforeEach(() => {
    refreshCore = createRefreshCoreSpy();
    refreshActiveNoteIfCurrent = createRefreshActiveSpy();
    toast = createToastSpy();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('guards concurrent syncNotes calls, surfaces partial_failure as error, and recovers after RPC errors', async () => {
    const firstSync = deferred<{ message?: string; partial_failure?: boolean }>();
    const callSpy = vi
      .spyOn(rpc, 'call')
      .mockImplementationOnce((() => firstSync.promise) as typeof rpc.call)
      .mockRejectedValueOnce(new Error('网络连接中断'));

    const props: UseSyncWorkspaceParams = {
      active: false,
      notes: [],
      refreshCore,
      refreshActiveNoteIfCurrent,
      toast,
    };
    const hook = mountHook(useSyncWorkspace, props);

    let p1!: Promise<void>;
    await act(async () => {
      p1 = hook.current.syncNotes({ shareTitles: true });
      // Overlapping trigger (e.g. repeated Ctrl+Shift+S) must be ignored.
      await hook.current.syncNotes({ shareTitles: true, updateSharedTitles: true });
    });

    expect(hook.current.syncing).toBe(true);
    expect(callSpy).toHaveBeenCalledTimes(1);
    expect(callSpy).toHaveBeenCalledWith('sync.notes', {
      share_titles: true,
      update_shared_titles: false,
    });

    await act(async () => {
      firstSync.resolve({ message: '批注同步失败，正文已更新', partial_failure: true });
      await p1;
    });

    expect(hook.current.syncing).toBe(false);
    expect(refreshCore).toHaveBeenCalledTimes(1);
    expect(toast).toHaveBeenCalledWith('批注同步失败，正文已更新', 'error');

    await act(async () => {
      await hook.current.syncNotes();
    });
    expect(hook.current.syncing).toBe(false);
    expect(toast).toHaveBeenCalledWith('网络连接中断', 'error');

    hook.unmount();
  });

  it('refreshes MCP only when sync tab becomes active and preserves state across tab switches', async () => {
    const installGate = deferred<McpStatusInfo>();
    const callSpy = vi.spyOn(rpc, 'call').mockImplementation((async (method: string) => {
      if (method === 'mcp.status') return makeMcpStatus(1);
      if (method === 'mcp.install') return installGate.promise;
      return {};
    }) as typeof rpc.call);

    const baseProps: UseSyncWorkspaceParams = {
      active: false,
      notes: [],
      refreshCore,
      refreshActiveNoteIfCurrent,
      toast,
    };
    const hook = mountHook(useSyncWorkspace, baseProps);
    expect(callSpy).not.toHaveBeenCalled();

    // Activate sync tab -> probes mcp.status
    await act(async () => {
      hook.rerender({ ...baseProps, active: true });
      await Promise.resolve();
    });
    expect(callSpy).toHaveBeenCalledWith('mcp.status');
    expect(hook.current.mcpStatus?.connected_count).toBe(1);

    // Concurrent MCP install while busy is ignored; switching tab away preserves busy & status.
    let installPromise!: Promise<void>;
    await act(async () => {
      installPromise = hook.current.installMcp('claude_code', 'Claude Code');
      await hook.current.installMcp('codex', 'Codex');
    });
    expect(hook.current.mcpBusy).toBe(true);
    expect(callSpy.mock.calls.filter(([m]) => m === 'mcp.install')).toHaveLength(1);

    hook.rerender({ ...baseProps, active: false });
    expect(hook.current.mcpBusy).toBe(true);
    expect(hook.current.mcpStatus?.connected_count).toBe(1);

    await act(async () => {
      installGate.resolve(makeMcpStatus(2));
      await installPromise;
    });
    expect(hook.current.mcpBusy).toBe(false);
    expect(hook.current.mcpStatus?.connected_count).toBe(2);
    expect(toast).toHaveBeenCalledWith('已为 Claude Code 接入只读笔记 MCP', 'success');

    hook.unmount();
  });

  it('halts batchPublish on remote conflict and refreshes active note on clean publish/approve', async () => {
    const notes = [
      makeNote({ id: 'local:1', title: '第 1 讲', version: 'v1' }),
      makeNote({ id: 'local:2', title: '第 2 讲', version: 'v2' }),
    ];
    const conflictCmp: RemoteComparison = {
      note_id: 'local:2',
      title: '数据结构 · 第 2 讲',
      conflict: true,
      remote_sha: 'r-sha',
      local_sha: 'l-sha-2',
      remote_chars: 100,
      local_chars: 120,
      remote_figures: 1,
      local_figures: 2,
      remote_model: 'm1',
      local_model: 'm2',
      remote_excerpt: 'a',
      local_excerpt: 'b',
    };
    const cleanCmp1: RemoteComparison = { ...conflictCmp, note_id: 'local:1', title: '第 1 讲', conflict: false, local_sha: 'l-sha-1' };
    const cleanCmp2: RemoteComparison = { ...conflictCmp, note_id: 'local:2', conflict: false };

    const callSpy = vi.spyOn(rpc, 'call').mockImplementation((async (method: string, params?: Record<string, unknown>) => {
      if (method === 'sync.compare_remote') {
        return params?.note_id === 'local:1' ? cleanCmp1 : conflictCmp;
      }
      return {};
    }) as typeof rpc.call);

    const hook = mountHook(useSyncWorkspace, {
      active: false,
      notes,
      refreshCore,
      refreshActiveNoteIfCurrent,
      toast,
    });

    await act(async () => {
      await hook.current.batchPublish(['local:1', 'local:2']);
    });
    expect(hook.current.publishCompare?.note_id).toBe('local:2');
    expect(callSpy.mock.calls.some(([m]) => m === 'sync.publish_many')).toBe(false);
    expect(toast).toHaveBeenCalledWith('「数据结构 · 第 2 讲」存在远端冲突，请先逐条检查对比', 'error');

    // Dry-run and confirm publish on the conflicted comparison preserve exact RPC shape.
    callSpy.mockResolvedValue({ message: '推送前检查通过' });
    await act(async () => {
      await hook.current.dryRunPublish({ overwrite: true });
    });
    expect(callSpy).toHaveBeenCalledWith('sync.publish', {
      note_id: 'local:2',
      overwrite_sha256: 'r-sha',
      expected_sha256: 'l-sha-2',
      dry_run: true,
    });

    // Clean batchPublish + approveMany refresh active note only for succeeded IDs.
    callSpy.mockImplementation((async (method: string, params?: Record<string, unknown>) => {
      if (method === 'sync.compare_remote') {
        return params?.note_id === 'local:1' ? cleanCmp1 : cleanCmp2;
      }
      if (method === 'sync.publish_many') {
        return {
          results: [
            { note_id: 'local:1', status: 'published' },
            { note_id: 'local:2', status: 'failed', message: '远端已变化' },
          ],
        };
      }
      if (method === 'notes.approve_many') {
        return ['local:2'];
      }
      if (method === 'sync.save_local_title') {
        throw new Error('标题过短');
      }
      if (method === 'sync.local_titles') {
        return [] as LocalTitleItem[];
      }
      return {};
    }) as typeof rpc.call);

    await act(async () => {
      await hook.current.batchPublish(['local:1', 'local:2']);
    });
    expect(callSpy).toHaveBeenCalledWith('sync.publish_many', {
      requests: [
        { note_id: 'local:1', expected_sha256: 'l-sha-1' },
        { note_id: 'local:2', expected_sha256: 'l-sha-2' },
      ],
    });
    expect(refreshActiveNoteIfCurrent).toHaveBeenCalledWith(['local:1']);

    await act(async () => {
      hook.current.openBatchReview();
    });
    expect(hook.current.batchReviewOpen).toBe(true);
    await act(async () => {
      await hook.current.approveMany(['local:1', 'local:2']);
    });
    expect(hook.current.batchReviewOpen).toBe(false);
    expect(callSpy).toHaveBeenCalledWith('notes.approve_many', {
      versions: { 'local:1': 'v1', 'local:2': 'v2' },
    });
    expect(refreshActiveNoteIfCurrent).toHaveBeenLastCalledWith(['local:1']);

    // saveLocalTitle propagates validation error so LocalTitlesModal can render inline rowError.
    await expect(hook.current.saveLocalTitle('sub-1', 'x')).rejects.toThrow('标题过短');

    hook.unmount();
  });

  it('wires keyboard shortcuts for scan, sync, and section switching', () => {
    const handlers = {
      onSectionNotes: vi.fn(),
      onSectionWorkbench: vi.fn(),
      onFocusSearch: vi.fn(),
      onToggleSidebar: vi.fn(),
      onOpenSettings: vi.fn(),
      onScan: vi.fn(),
      onSync: vi.fn(),
      onBatchExport: vi.fn(),
    };
    const hook = mountHook(useShortcuts, handlers);

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'R', ctrlKey: true, shiftKey: true }));
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'S', ctrlKey: true, shiftKey: true }));
    window.dispatchEvent(new KeyboardEvent('keydown', { key: '1', ctrlKey: true }));
    window.dispatchEvent(new KeyboardEvent('keydown', { key: '2', ctrlKey: true }));

    expect(handlers.onScan).toHaveBeenCalledTimes(1);
    expect(handlers.onSync).toHaveBeenCalledTimes(1);
    expect(handlers.onSectionNotes).toHaveBeenCalledTimes(1);
    expect(handlers.onSectionWorkbench).toHaveBeenCalledTimes(1);

    hook.unmount();
  });
});
