import { useCallback, useEffect, useRef, useState } from 'react';
import { errorMessage, rpc } from '../lib/ipc';
import {
  summarizeApproveMany,
  summarizePublishMany,
  type PublishManyItemResult,
} from '../lib/notesUtils';
import type {
  LocalTitleItem,
  McpStatusInfo,
  NoteMeta,
  RemoteComparison,
  ToastMessage,
} from '../lib/types';

export interface UseSyncWorkspaceParams {
  active: boolean;
  notes: NoteMeta[];
  refreshCore: () => Promise<void>;
  refreshActiveNoteIfCurrent: (noteIds: string[]) => Promise<void>;
  toast: (text: string, kind?: ToastMessage['kind']) => void;
}

export function useSyncWorkspace({
  active,
  notes,
  refreshCore,
  refreshActiveNoteIfCurrent,
  toast,
}: UseSyncWorkspaceParams) {
  const [syncing, setSyncing] = useState(false);
  const [mcpStatus, setMcpStatus] = useState<McpStatusInfo | null>(null);
  const [mcpBusy, setMcpBusy] = useState(false);
  const [publishCompare, setPublishCompare] = useState<RemoteComparison | null>(null);
  const [batchReviewOpen, setBatchReviewOpen] = useState(false);
  const [localTitles, setLocalTitles] = useState<LocalTitleItem[] | null>(null);

  const notesRef = useRef(notes);
  notesRef.current = notes;
  const publishCompareRef = useRef(publishCompare);
  publishCompareRef.current = publishCompare;
  const syncInFlightRef = useRef(false);
  const mcpBusyRef = useRef(false);

  const refreshMcp = useCallback(async () => {
    try {
      const info = await rpc.call<McpStatusInfo>('mcp.status');
      setMcpStatus(info);
    } catch {
      // Keep previous status if probe fails transiently.
    }
  }, []);

  useEffect(() => {
    if (active) {
      void refreshMcp();
    }
  }, [active, refreshMcp]);

  const installMcp = useCallback(
    async (agentId?: string, label?: string) => {
      if (mcpBusyRef.current) return;
      mcpBusyRef.current = true;
      setMcpBusy(true);
      try {
        const info = await rpc.call<McpStatusInfo>('mcp.install', agentId ? { agent: agentId } : {});
        setMcpStatus(info);
        toast(
          label ? `已为 ${label} 接入只读笔记 MCP` : `已接入 ${info.connected_count} 个本机 Agent（只读笔记 MCP）`,
          'success'
        );
      } catch (err) {
        toast(errorMessage(err), 'error');
      } finally {
        mcpBusyRef.current = false;
        setMcpBusy(false);
      }
    },
    [toast]
  );

  const uninstallMcp = useCallback(
    async (agentId?: string, label?: string) => {
      if (mcpBusyRef.current) return;
      mcpBusyRef.current = true;
      setMcpBusy(true);
      try {
        const info = await rpc.call<McpStatusInfo>('mcp.uninstall', agentId ? { agent: agentId } : {});
        setMcpStatus(info);
        toast(label ? `已从 ${label} 移除 iCourseNotes MCP` : '已从本机 Agent 移除 iCourseNotes MCP', 'info');
      } catch (err) {
        toast(errorMessage(err), 'error');
      } finally {
        mcpBusyRef.current = false;
        setMcpBusy(false);
      }
    },
    [toast]
  );

  const syncNotes = useCallback(
    async (opts?: { shareTitles?: boolean; updateSharedTitles?: boolean }) => {
      if (syncInFlightRef.current) return;
      syncInFlightRef.current = true;
      setSyncing(true);
      try {
        const res = await rpc.call<{ message?: string; partial_failure?: boolean } | null>('sync.notes', {
          share_titles: Boolean(opts?.shareTitles),
          update_shared_titles: Boolean(opts?.updateSharedTitles),
        });
        await refreshCore();
        if (res?.message) {
          toast(res.message, res.partial_failure ? 'error' : 'success');
        } else {
          toast('已同步最新笔记与批注', 'success');
        }
      } catch (err) {
        toast(errorMessage(err), 'error');
      } finally {
        syncInFlightRef.current = false;
        setSyncing(false);
      }
    },
    [refreshCore, toast]
  );

  const openCompare = useCallback(
    async (noteId: string) => {
      try {
        const cmp = await rpc.call<RemoteComparison>('sync.compare_remote', { note_id: noteId });
        setPublishCompare(cmp);
      } catch (err) {
        toast(errorMessage(err), 'error');
      }
    },
    [toast]
  );

  const closeCompare = useCallback(() => {
    setPublishCompare(null);
  }, []);

  const keepRemote = useCallback(async () => {
    const current = publishCompareRef.current;
    if (!current) return;
    try {
      await rpc.call('sync.keep_remote', {
        note_id: current.note_id,
        remote_sha256: current.remote_sha,
      });
      setPublishCompare(null);
      await refreshCore();
      toast('已保留云端版本', 'info');
    } catch (err) {
      toast(errorMessage(err), 'error');
    }
  }, [refreshCore, toast]);

  const dryRunPublish = useCallback(
    async ({ overwrite }: { overwrite: boolean }) => {
      const current = publishCompareRef.current;
      if (!current) return;
      try {
        const res = await rpc.call<{ message?: string }>('sync.publish', {
          note_id: current.note_id,
          overwrite_sha256: overwrite ? current.remote_sha : undefined,
          expected_sha256: current.local_sha,
          dry_run: true,
        });
        toast(res?.message || '推送前检查通过', 'success');
      } catch (err) {
        toast(errorMessage(err), 'error');
      }
    },
    [toast]
  );

  const confirmPublish = useCallback(
    async ({ overwrite }: { overwrite: boolean }) => {
      const current = publishCompareRef.current;
      if (!current) return;
      try {
        await rpc.call('sync.publish', {
          note_id: current.note_id,
          overwrite_sha256: overwrite ? current.remote_sha : undefined,
          expected_sha256: current.local_sha,
        });
        setPublishCompare(null);
        await refreshCore();
        toast('已推送到 GitHub data 分支', 'success');
      } catch (err) {
        toast(errorMessage(err), 'error');
      }
    },
    [refreshCore, toast]
  );

  const batchPublish = useCallback(
    async (noteIds: string[]) => {
      try {
        const comparisons = await Promise.all(
          noteIds.map((nid) => rpc.call<RemoteComparison>('sync.compare_remote', { note_id: nid }))
        );
        const conflicted = comparisons.find((c) => c.conflict || c.remote_deleted);
        if (conflicted) {
          toast(`「${conflicted.title}」存在远端冲突，请先逐条检查对比`, 'error');
          setPublishCompare(conflicted);
          return;
        }
        const requests = comparisons.map((c) => ({
          note_id: c.note_id,
          expected_sha256: c.local_sha,
        }));
        const res = await rpc.call<{ results?: PublishManyItemResult[] }>('sync.publish_many', { requests });
        const summary = summarizePublishMany(res?.results, notesRef.current);
        await refreshCore();
        await refreshActiveNoteIfCurrent(summary.succeededIds);
        toast(summary.message, summary.kind);
      } catch (err) {
        toast(errorMessage(err), 'error');
      }
    },
    [refreshActiveNoteIfCurrent, refreshCore, toast]
  );

  const openBatchReview = useCallback(() => {
    setBatchReviewOpen(true);
  }, []);

  const closeBatchReview = useCallback(() => {
    setBatchReviewOpen(false);
  }, []);

  const approveMany = useCallback(
    async (ids: string[]) => {
      const currentNotes = notesRef.current;
      const versions = Object.fromEntries(ids.map((id) => [id, currentNotes.find((n) => n.id === id)?.version || '']));
      try {
        const skipped = await rpc.call<string[]>('notes.approve_many', { versions });
        const summary = summarizeApproveMany(ids, skipped, currentNotes);
        setBatchReviewOpen(false);
        await refreshCore();
        await refreshActiveNoteIfCurrent(summary.succeededIds);
        toast(summary.message, summary.kind);
      } catch (err) {
        toast(errorMessage(err), 'error');
      }
    },
    [refreshActiveNoteIfCurrent, refreshCore, toast]
  );

  const openLocalTitles = useCallback(async () => {
    try {
      const rows = await rpc.call<LocalTitleItem[]>('sync.local_titles');
      setLocalTitles(rows || []);
    } catch (err) {
      toast(errorMessage(err), 'error');
    }
  }, [toast]);

  const closeLocalTitles = useCallback(() => {
    setLocalTitles(null);
  }, []);

  const saveLocalTitle = useCallback(
    async (subId: string, topic: string) => {
      await rpc.call('sync.save_local_title', { sub_id: subId, topic });
      const [rows] = await Promise.all([
        rpc.call<LocalTitleItem[]>('sync.local_titles'),
        refreshCore(),
      ]);
      setLocalTitles(rows || []);
      toast('已更新本机课次标题', 'success');
    },
    [refreshCore, toast]
  );

  return {
    syncing,
    mcpStatus,
    mcpBusy,
    publishCompare,
    batchReviewOpen,
    localTitles,
    refreshMcp,
    installMcp,
    uninstallMcp,
    syncNotes,
    openCompare,
    closeCompare,
    keepRemote,
    dryRunPublish,
    confirmPublish,
    batchPublish,
    openBatchReview,
    closeBatchReview,
    approveMany,
    openLocalTitles,
    closeLocalTitles,
    saveLocalTitle,
  };
}

export type SyncWorkspace = ReturnType<typeof useSyncWorkspace>;
