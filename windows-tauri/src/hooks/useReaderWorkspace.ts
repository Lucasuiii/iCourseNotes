import { useCallback, useEffect, useRef, useState } from 'react';
import type {
  AnnotationTargetPayload,
  ReaderFrameHandle,
  RelatedTargetPayload,
} from '../components/ReaderFrame';
import { createSerialQueue } from '../lib/asyncControl';
import { errorMessage, native, rpc } from '../lib/ipc';
import {
  buildLocationRequestForAnnotation,
  buildLocationRequestForRelated,
  resolveAnnotationTargetNote,
  resolveHandoutClick,
  resolveRelatedTargetNote,
} from '../lib/readerBridge';
import type {
  AnnotationItem,
  MaterialFile,
  NoteMeta,
  NotePayload,
  ReaderLocationRequest,
  ToastMessage,
} from '../lib/types';

interface UseReaderWorkspaceParams {
  notes: NoteMeta[];
  selectedNoteId: string;
  setSelectedNoteId: (id: string) => void;
  activeNote: NotePayload | null;
  annotations: AnnotationItem[];
  setAnnotations: (items: AnnotationItem[]) => void;
  materials: Record<string, MaterialFile[]>;
  readerRef: React.RefObject<ReaderFrameHandle | null>;
  toast: (text: string, kind?: ToastMessage['kind']) => void;
  onOpenMaterials: (courseId: string) => void;
}

export function useReaderWorkspace(params: UseReaderWorkspaceParams) {
  const {
    notes,
    selectedNoteId,
    setSelectedNoteId,
    activeNote,
    annotations,
    setAnnotations,
    materials,
    readerRef,
    toast,
    onOpenMaterials,
  } = params;

  const [returnTarget, setReturnTarget] = useState<{ noteId: string; position: unknown } | null>(null);
  const [pendingLocation, setPendingLocation] = useState<{ noteId: string; request: ReaderLocationRequest } | null>(
    null
  );

  const notesRef = useRef(notes);
  notesRef.current = notes;
  const annotationsRef = useRef(annotations);
  annotationsRef.current = annotations;
  const annotationQueueRef = useRef(createSerialQueue());
  const selectedNoteIdRef = useRef(selectedNoteId);
  selectedNoteIdRef.current = selectedNoteId;
  const activeNoteIdRef = useRef('');
  activeNoteIdRef.current = activeNote?.id || '';
  const pendingLocationRef = useRef(pendingLocation);
  pendingLocationRef.current = pendingLocation;
  const readerPositionsRef = useRef<Record<string, unknown>>({});
  const catalogGenerationRef = useRef(0);
  const indexedGenerationRef = useRef(-1);

  useEffect(() => {
    catalogGenerationRef.current += 1;
  }, [notes]);

  const hydratePositions = useCallback((positions: Record<string, unknown> | undefined) => {
    readerPositionsRef.current = { ...(positions || {}) };
  }, []);

  const clearPendingLocation = useCallback((noteId?: string) => {
    setPendingLocation((prev) => {
      if (!prev) return null;
      if (noteId && prev.noteId !== noteId) return prev;
      return null;
    });
  }, []);

  const navigateToReaderLocation = useCallback(
    (targetNoteId: string, request: ReaderLocationRequest) => {
      if (activeNoteIdRef.current === targetNoteId && selectedNoteIdRef.current === targetNoteId) {
        readerRef.current?.closeAnnotationsSummary();
        readerRef.current?.openLocation(request);
      } else {
        setPendingLocation({ noteId: targetNoteId, request });
        setSelectedNoteId(targetNoteId);
      }
    },
    [readerRef, setSelectedNoteId]
  );

  const handleSelectNote = useCallback(
    (id: string) => {
      if (pendingLocationRef.current && pendingLocationRef.current.noteId !== id) {
        setPendingLocation(null);
      }
      if (id !== selectedNoteIdRef.current) {
        setReturnTarget(null);
      }
      setSelectedNoteId(id);
    },
    [setSelectedNoteId]
  );

  const handleReaderReady = useCallback(() => {
    indexedGenerationRef.current = -1;
  }, []);

  const handlePosition = useCallback((noteId: string, position: unknown) => {
    readerPositionsRef.current[noteId] = position;
    void rpc.call('ui.save_reader_state', { positions: { [noteId]: position } });
  }, []);

  const handleLookupRelated = useCallback(
    async (payload: Record<string, unknown>) => {
      const source = selectedNoteIdRef.current;
      if (!source || payload.sourceNoteId !== source) return;
      const generation = catalogGenerationRef.current;
      if (payload.annotationsOnly || indexedGenerationRef.current === generation) {
        readerRef.current?.respondRelatedLookup(payload, null);
        return;
      }
      try {
        const corpus = await rpc.call<unknown[]>('notes.related_corpus', { catalog: notesRef.current });
        if (selectedNoteIdRef.current !== source) return;
        // Only cache indexed generation when the catalog didn't change mid-flight;
        // still answer the current popover so it never hangs until the 15s timeout.
        if (catalogGenerationRef.current === generation) {
          indexedGenerationRef.current = generation;
        }
        readerRef.current?.respondRelatedLookup(payload, Array.isArray(corpus) ? corpus : []);
      } catch {
        if (selectedNoteIdRef.current !== source) return;
        readerRef.current?.respondRelatedLookup(payload, false);
      }
    },
    [readerRef]
  );

  const handleOpenRelatedTarget = useCallback(
    (payload: RelatedTargetPayload) => {
      const target = resolveRelatedTargetNote(payload.noteId, notesRef.current);
      if (!target) {
        toast('该段落的原笔记不在本机，仍可查看引用摘录', 'info');
        return;
      }
      if (!returnTarget && selectedNoteIdRef.current) {
        setReturnTarget({
          noteId: selectedNoteIdRef.current,
          position: payload.returnPosition ?? readerRef.current?.currentPosition(),
        });
      }
      navigateToReaderLocation(target.id, buildLocationRequestForRelated(payload));
    },
    [navigateToReaderLocation, readerRef, returnTarget, toast]
  );

  const handleOpenAnnotationTarget = useCallback(
    (payload: AnnotationTargetPayload) => {
      const target = resolveAnnotationTargetNote(payload, notesRef.current);
      if (!target) {
        toast('未在本机笔记库中找到对应课次', 'info');
        return;
      }
      if (payload.returnPosition && !returnTarget && selectedNoteIdRef.current && target.id !== selectedNoteIdRef.current) {
        setReturnTarget({
          noteId: selectedNoteIdRef.current,
          position: payload.returnPosition,
        });
      }
      navigateToReaderLocation(target.id, buildLocationRequestForAnnotation(payload));
    },
    [navigateToReaderLocation, returnTarget, toast]
  );

  const handleReturnPosition = useCallback(() => {
    if (!returnTarget) return;
    const prev = returnTarget;
    setReturnTarget(null);
    if (!notesRef.current.some((n) => n.id === prev.noteId)) {
      toast('原笔记已不在本机笔记库中', 'info');
      return;
    }
    navigateToReaderLocation(prev.noteId, { position: prev.position });
  }, [navigateToReaderLocation, returnTarget, toast]);

  const handleHandoutClick = useCallback(
    (index: number, page: number) => {
      const resolution = resolveHandoutClick(activeNote, materials, index, page);
      if (resolution.kind === 'ignore') return;
      if (resolution.kind === 'open_materials') {
        onOpenMaterials(resolution.courseId);
        return;
      }
      if (resolution.kind === 'missing') {
        toast(resolution.message, resolution.isError ? 'error' : 'info');
        return;
      }
      void native.openPath(resolution.path).catch((err) => toast(errorMessage(err), 'error'));
      if (resolution.page > 0) {
        toast(`引用页 · 第 ${resolution.page} 页`, 'info');
      }
    },
    [activeNote, materials, onOpenMaterials, toast]
  );

  const refreshAnnotationsOrRollback = useCallback(
    async (previous: AnnotationItem[]) => {
      try {
        const fresh = await rpc.call<AnnotationItem[]>('annotations.list');
        annotationsRef.current = fresh;
        setAnnotations(fresh);
      } catch {
        const copy = [...previous];
        annotationsRef.current = copy;
        setAnnotations(copy);
      }
    },
    [setAnnotations]
  );

  const handleAnnotationUpsert = useCallback(
    async (item: AnnotationItem) => {
      return annotationQueueRef.current.enqueue(async () => {
        const previous = annotationsRef.current;
        try {
          await rpc.call('annotations.upsert', {
            payload: { ...item, note_id: item.note_id || selectedNoteIdRef.current },
          });
          const next = await rpc.call<AnnotationItem[]>('annotations.list');
          annotationsRef.current = next;
          setAnnotations(next);
        } catch (err) {
          toast(errorMessage(err), 'error');
          await refreshAnnotationsOrRollback(previous);
        }
      });
    },
    [refreshAnnotationsOrRollback, setAnnotations, toast]
  );

  const handleAnnotationDelete = useCallback(
    async (id: string) => {
      return annotationQueueRef.current.enqueue(async () => {
        const previous = annotationsRef.current;
        try {
          await rpc.call('annotations.delete', { id });
          const next = await rpc.call<AnnotationItem[]>('annotations.list');
          annotationsRef.current = next;
          setAnnotations(next);
        } catch (err) {
          toast(errorMessage(err), 'error');
          await refreshAnnotationsOrRollback(previous);
        }
      });
    },
    [refreshAnnotationsOrRollback, setAnnotations, toast]
  );

  const consumePendingRequest = useCallback(() => setPendingLocation(null), []);
  const pendingRequest =
    pendingLocation && activeNote && pendingLocation.noteId === activeNote.id ? pendingLocation.request : null;
  const initialPosition = selectedNoteId ? readerPositionsRef.current[selectedNoteId] : undefined;

  return {
    canReturnPosition: Boolean(returnTarget),
    initialPosition,
    pendingRequest,
    consumePendingRequest,
    clearPendingLocation,
    hydratePositions,
    handleReaderReady,
    handleSelectNote,
    handlePosition,
    handleLookupRelated,
    jumpToSource(noteId: string, request: ReaderLocationRequest) {
      if (!notesRef.current.some(note => note.id === noteId)) {
        toast('原笔记已不在当前工作区', 'info');
        return;
      }
      if (!returnTarget && selectedNoteIdRef.current) {
        setReturnTarget({ noteId: selectedNoteIdRef.current, position: readerRef.current?.currentPosition() });
      }
      navigateToReaderLocation(noteId, request);
    },
    handleOpenRelatedTarget,
    handleOpenAnnotationTarget,
    handleReturnPosition,
    handleHandoutClick,
    handleAnnotationUpsert,
    handleAnnotationDelete,
  };
}
