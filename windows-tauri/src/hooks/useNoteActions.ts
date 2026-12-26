import { useCallback, useEffect, useRef, useState } from 'react';
import { errorMessage, rpc } from '../lib/ipc';
import { createLatestRequestGuard } from '../lib/asyncControl';
import type { NoteMeta, NotePayload, ToastMessage } from '../lib/types';

export type ReprocessStage = 'summary' | 'figures' | 'review';

const REPROCESS_STAGE_LABELS: Record<ReprocessStage, string> = {
  summary: '重新生成摘要',
  figures: '重新配图',
  review: '重新理论核验',
};

export interface UseNoteActionsParams {
  notes: NoteMeta[];
  selectedNoteId: string;
  activeNote: NotePayload | null;
  setActiveNote: (note: NotePayload | null) => void;
  clearPendingLocation: (noteId?: string) => void;
  refreshCore: () => Promise<void>;
  toast: (text: string, kind?: ToastMessage['kind']) => void;
}

export function useNoteActions(params: UseNoteActionsParams) {
  const {
    notes,
    selectedNoteId,
    activeNote,
    setActiveNote,
    clearPendingLocation,
    refreshCore,
    toast,
  } = params;

  const [approvalTarget, setApprovalTarget] = useState<NoteMeta | null>(null);

  const noteLoadGuardRef = useRef(createLatestRequestGuard());
  const selectedNoteIdRef = useRef(selectedNoteId);
  selectedNoteIdRef.current = selectedNoteId;
  const isCurrentNoteRequest = useCallback(
    (noteId: string, token: number) =>
      selectedNoteIdRef.current === noteId && noteLoadGuardRef.current.isCurrent(token),
    []
  );

  useEffect(() => {
    if (!selectedNoteId) {
      noteLoadGuardRef.current.invalidate();
      setActiveNote(null);
      return;
    }
    const token = noteLoadGuardRef.current.next();
    let cancelled = false;
    (async () => {
      try {
        const payload = await rpc.call<NotePayload>('notes.display', { note_id: selectedNoteId });
        if (!cancelled && isCurrentNoteRequest(selectedNoteId, token)) {
          setActiveNote(payload);
          void rpc.call('ui.save_reader_state', { last_note: selectedNoteId });
        }
      } catch (err) {
        if (!cancelled && isCurrentNoteRequest(selectedNoteId, token)) {
          clearPendingLocation(selectedNoteId);
          toast(errorMessage(err), 'error');
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [clearPendingLocation, isCurrentNoteRequest, selectedNoteId, setActiveNote, toast]);

  const refreshActiveNoteIfCurrent = useCallback(
    async (noteIds: string[]) => {
      const currentId = selectedNoteIdRef.current;
      if (!currentId || !noteIds.includes(currentId)) return;
      const token = noteLoadGuardRef.current.next();
      const refreshed = await rpc.call<NotePayload>('notes.display', { note_id: currentId });
      if (isCurrentNoteRequest(currentId, token)) {
        setActiveNote(refreshed);
      }
    },
    [isCurrentNoteRequest, setActiveNote]
  );

  const handleApproveNote = useCallback(
    async (note: NoteMeta) => {
      // Approving while viewing a handout edition first switches back to the original note.
      if (note.handout_edition) {
        const targetId = note.id;
        if (selectedNoteIdRef.current !== targetId) return;
        const token = noteLoadGuardRef.current.next();
        try {
          const original = await rpc.call<NotePayload>('notes.read', { note_id: targetId });
          if (isCurrentNoteRequest(targetId, token)) {
            setActiveNote(original);
            toast('已切换回原始笔记，请核对后再审核通过', 'info');
          }
        } catch (err) {
          if (isCurrentNoteRequest(targetId, token)) {
            toast(errorMessage(err), 'error');
          }
        }
        return;
      }
      setApprovalTarget(note);
    },
    [isCurrentNoteRequest, setActiveNote, toast]
  );

  const closeApproval = useCallback(() => setApprovalTarget(null), []);

  const confirmApproval = useCallback(async () => {
    const target = approvalTarget;
    if (!target) return;
    const approvedId = target.id;
    const approvedVersion = target.version;
    try {
      await rpc.call('notes.approve', { note_id: approvedId, version: approvedVersion });
      setApprovalTarget((current) => current === target ? null : current);
      await refreshCore();
      await refreshActiveNoteIfCurrent([approvedId]);
      toast('已审核通过，可前往工作台推送', 'success');
    } catch (err) {
      toast(errorMessage(err), 'error');
    }
  }, [approvalTarget, refreshActiveNoteIfCurrent, refreshCore, toast]);

  const handleReprocess = useCallback(
    async (noteId: string, stage: ReprocessStage) => {
      const target = activeNote?.id === noteId ? activeNote : notes.find((n) => n.id === noteId);
      try {
        await rpc.call('notes.reprocess', {
          note_id: noteId,
          stage,
          version: target?.version,
        });
        toast(`已提交「${REPROCESS_STAGE_LABELS[stage]}」`, 'success');
      } catch (err) {
        toast(errorMessage(err), 'error');
      }
    },
    [activeNote, notes, toast]
  );

  const handleRestoreOriginal = useCallback(
    async (noteId: string) => {
      const token = selectedNoteIdRef.current === noteId ? noteLoadGuardRef.current.next() : null;
      try {
        await rpc.call('materials.restore', { note_id: noteId });
        if (token !== null && isCurrentNoteRequest(noteId, token)) {
          const refreshed = await rpc.call<NotePayload>('notes.display', { note_id: noteId });
          if (isCurrentNoteRequest(noteId, token)) {
            setActiveNote(refreshed);
          }
        }
        await refreshCore();
        toast('已恢复原始笔记版本', 'success');
      } catch (err) {
        toast(errorMessage(err), 'error');
      }
    },
    [isCurrentNoteRequest, refreshCore, setActiveNote, toast]
  );

  return {
    approvalTarget,
    closeApproval,
    confirmApproval,
    refreshActiveNoteIfCurrent,
    handleApproveNote,
    handleReprocess,
    handleRestoreOriginal,
  };
}
