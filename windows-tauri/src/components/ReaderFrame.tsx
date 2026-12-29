import { forwardRef, useEffect, useImperativeHandle, useRef, useState } from 'react';
import { normalizeReaderNotePayload } from '../lib/readerBridge';
import type { Accent, AnnotationItem, NotePayload, ReaderLocationRequest, RenderReport, Surface } from '../lib/types';

export interface ReaderFrameHandle {
  toggleToc: () => void;
  toggleAnnotationsSummary: (items: AnnotationItem[], title?: string) => void;
  closeAnnotationsSummary: () => void;
  toggleAnnotationsVisible: () => boolean;
  openLocation: (req: ReaderLocationRequest) => void;
  receiveRelatedResults: (payload: unknown) => void;
  respondRelatedLookup: (request: Record<string, unknown>, rows: unknown[] | null | false) => void;
  resetRetrievalIndex: () => void;
  currentPosition: () => unknown;
  draftAnswer: (noteID: string, answer: string, anchor?: string) => boolean;
}

export interface ReaderMessage {
  type: string;
  [key: string]: unknown;
}

export interface RelatedTargetPayload {
  noteId: string;
  heading?: string;
  anchor?: string;
  query?: string;
  returnPosition?: unknown;
}

export interface AnnotationTargetPayload {
  annotationId: string;
  lectureKey: string;
  noteId: string;
  courseId?: string;
  heading?: string;
  quote?: string;
  returnPosition?: unknown;
}

export interface QuestionBridge {
  open: boolean;
  copy: boolean;
  receive(message: ReaderMessage): void;
}

interface ReaderFrameProps {
  questions?: QuestionBridge;
  note: NotePayload | null;
  allAnnotations: AnnotationItem[];
  theme: 'light' | 'dark';
  surface: Surface;
  accent: Accent;
  scale: number;
  neighbors: { previous?: { id: string; title: string } | null; next?: { id: string; title: string } | null };
  initialPosition?: unknown;
  pendingRequest?: ReaderLocationRequest | null;
  searchQuery?: string;
  onConsumePendingRequest?: () => void;
  onReaderReady?: () => void;
  onRendered?: (report: RenderReport) => void;
  onNavigate?: (direction: 'previous' | 'next') => void;
  onPosition?: (noteId: string, position: unknown) => void;
  onAnnotationUpsert?: (item: AnnotationItem) => void;
  onAnnotationDelete?: (id: string) => void;
  onSummaryViewChanged?: (open: boolean) => void;
  onAnnotationsVisibility?: (hidden: boolean) => void;
  onHandoutClick?: (index: number, page: number) => void;
  onExportAnnotationSummary?: (payload: { format: string; title: string; items: AnnotationItem[] }) => void;
  onLookupRelated?: (payload: Record<string, unknown>) => void;
  onOpenRelatedTarget?: (payload: RelatedTargetPayload) => void;
  onOpenAnnotationTarget?: (payload: AnnotationTargetPayload) => void;
  onTocDrawerChange?: (active: boolean, open: boolean) => void;
}

interface ReaderWindow extends Window {
  webkit?: {
    messageHandlers?: {
      ics?: {
        postMessage: (message: ReaderMessage) => void;
      };
    };
  };
  ICS?: {
    retrieval?: {
      respond: (request: unknown, rows: unknown) => Promise<void> | void;
      reset?: () => void;
    };
  };
  ICSApp?: {
    load: (payload: unknown, options?: Record<string, unknown>) => void;
    clear: () => void;
    setTheme: (mode: 'light' | 'dark') => void;
    setAccent: (accent: string) => void;
    setScale: (scale: number) => void;
    setNeighbors: (neighbors: unknown) => void;
    setAnnotations: (items: AnnotationItem[]) => void;
    toggleToc: () => void;
    toggleAnnotationsSummary: (items: AnnotationItem[], opts?: Record<string, unknown>) => void;
    closeAnnotationsSummary: () => void;
    toggleAnnotationsVisible: () => boolean;
    openLocation: (req: unknown) => void;
    receiveRelatedResults: (payload: unknown) => void;
    draftAnswer: (noteID: string, answer: string, anchor: unknown) => boolean;
    setQuestions?: (open: boolean, copy: boolean) => void;
    currentPosition?: () => unknown;
  };
}

const SURFACE_BG: Record<Surface, { light: string; dark: string; cardLight: string; cardDark: string }> = {
  paper: { light: '#fbf9f4', dark: '#201f1d', cardLight: '#f3efe5', cardDark: '#26241f' },
  clean: { light: '#fcfcfd', dark: '#16181c', cardLight: '#f2f4f7', cardDark: '#202329' },
  sage: { light: '#f6f8f4', dark: '#181c18', cardLight: '#ecf0e8', cardDark: '#222722' },
};

export const ReaderFrame = forwardRef<ReaderFrameHandle, ReaderFrameProps>(function ReaderFrame(props, ref) {
  const {
    note,
    allAnnotations,
    theme,
    surface,
    accent,
    scale,
    neighbors,
    initialPosition,
    pendingRequest,
    searchQuery,
    onConsumePendingRequest,
    onReaderReady,
  } = props;

  const iframeRef = useRef<HTMLIFrameElement>(null);
  const [readySeq, setReadySeq] = useState(0);
  const handlersRef = useRef(props);
  handlersRef.current = props;
  const lastSyncedAnnotationsRef = useRef<AnnotationItem[] | null>(null);
  const loadedNoteIdRef = useRef<string | null>(null);
  const consumedPendingRef = useRef<ReaderLocationRequest | null>(null);
  const boundPostMessageRef = useRef<((msg: ReaderMessage) => void) | null>(null);

  if (!boundPostMessageRef.current) {
    boundPostMessageRef.current = (msg: ReaderMessage) => {
      const h = handlersRef.current;
      switch (msg.type) {
        case 'questionQuote':
        case 'questionOutline':
        case 'questionSection':
          if (h.note && msg.readerID === h.note.id) h.questions?.receive(msg);
          break;
        case 'rendered':
          h.onRendered?.({
            katex: Number(msg.katex || 0),
            katexErrors: Number(msg.katexErrors || 0),
            figures: Number(msg.figures || 0),
            unformattedMath: Number(msg.unformattedMath || 0),
          });
          break;
        case 'navigate':
          if (msg.direction === 'previous' || msg.direction === 'next') {
            h.onNavigate?.(msg.direction);
          }
          break;
        case 'position':
          if (typeof msg.readerID === 'string') {
            h.onPosition?.(msg.readerID, msg.position);
          }
          break;
        case 'annotationUpsert':
          if (msg.item) h.onAnnotationUpsert?.(msg.item as AnnotationItem);
          break;
        case 'annotationDelete':
          if (typeof msg.id === 'string') h.onAnnotationDelete?.(msg.id);
          break;
        case 'summaryViewChanged':
          h.onSummaryViewChanged?.(Boolean(msg.open));
          break;
        case 'tocDrawer':
          h.onTocDrawerChange?.(Boolean(msg.active), Boolean(msg.open));
          break;
        case 'annotationsVisibility':
          h.onAnnotationsVisibility?.(Boolean(msg.hidden));
          break;
        case 'handout': {
          const readerID = typeof msg.readerID === 'string' ? msg.readerID : '';
          if (readerID && readerID !== h.note?.id) break;
          h.onHandoutClick?.(Number(msg.index ?? -1), Number(msg.page || 1));
          break;
        }
        case 'exportAnnotationSummary':
          h.onExportAnnotationSummary?.({
            format: String(msg.format || 'markdown'),
            title: String(msg.title || '标记汇总'),
            items: Array.isArray(msg.items) ? (msg.items as AnnotationItem[]) : [],
          });
          break;
        case 'lookupRelated':
          h.onLookupRelated?.(msg);
          break;
        case 'openRelatedTarget':
          if (typeof msg.noteId === 'string' && msg.noteId.trim()) {
            h.onOpenRelatedTarget?.({
              noteId: msg.noteId,
              heading: typeof msg.heading === 'string' ? msg.heading : undefined,
              anchor: typeof msg.anchor === 'string' ? msg.anchor : undefined,
              query: typeof msg.query === 'string' ? msg.query : undefined,
              returnPosition: msg.returnPosition,
            });
          }
          break;
        case 'openAnnotationTarget': {
          const annotationId = typeof msg.annotationId === 'string' ? msg.annotationId : '';
          const lectureKey = typeof msg.lectureKey === 'string' ? msg.lectureKey : '';
          const noteId = typeof msg.noteId === 'string' ? msg.noteId : '';
          if (annotationId || lectureKey || noteId) {
            h.onOpenAnnotationTarget?.({
              annotationId,
              lectureKey,
              noteId,
              courseId: typeof msg.courseId === 'string' ? msg.courseId : undefined,
              heading: typeof msg.heading === 'string' ? msg.heading : undefined,
              quote: typeof msg.quote === 'string' ? msg.quote : undefined,
              returnPosition: msg.returnPosition,
            });
          }
          break;
        }
        default:
          break;
      }
    };
  }

  const getWin = (): ReaderWindow | null => {
    try {
      return iframeRef.current?.contentWindow as ReaderWindow | null;
    } catch {
      return null;
    }
  };

  const applyReaderTheme = (win: ReaderWindow) => {
    try {
      win.ICSApp?.setTheme(theme);
      win.ICSApp?.setAccent(accent);
      win.ICSApp?.setScale(scale);
      const docEl = win.document.documentElement;
      const palette = SURFACE_BG[surface];
      docEl.style.setProperty('--bg', theme === 'dark' ? palette.dark : palette.light);
      docEl.style.setProperty('--card', theme === 'dark' ? palette.cardDark : palette.cardLight);
    } catch {
      // Iframe may still be initializing.
    }
  };

  const attachBridge = (win: ReaderWindow) => {
    const postMessage = boundPostMessageRef.current!;
    if (win.webkit?.messageHandlers?.ics?.postMessage === postMessage) {
      return;
    }
    win.webkit = {
      messageHandlers: {
        ics: { postMessage },
      },
    };
    loadedNoteIdRef.current = null;
    consumedPendingRef.current = null;
    lastSyncedAnnotationsRef.current = null;
    setReadySeq((seq) => seq + 1);
    applyReaderTheme(win);
    handlersRef.current.onReaderReady?.();
  };

  const handleLoad = () => {
    const win = getWin();
    if (!win) return;
    attachBridge(win);
  };

  // Handle cases where the iframe finished loading before React attached onLoad.
  useEffect(() => {
    const win = getWin();
    if (win?.ICSApp) {
      attachBridge(win);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (readySeq === 0) return;
    const win = getWin();
    if (!win?.ICSApp) return;
    applyReaderTheme(win);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [readySeq, theme, surface, accent, scale]);

  useEffect(() => {
    if (readySeq === 0) return;
    const win = getWin();
    if (!win?.ICSApp) return;
    if (!note) {
      loadedNoteIdRef.current = null;
      consumedPendingRef.current = null;
      lastSyncedAnnotationsRef.current = null;
      win.ICSApp.clear();
      return;
    }
    const isSameNoteRefresh = loadedNoteIdRef.current === note.id;
    const trimmedQuery = searchQuery?.trim() || '';
    const freshPending = pendingRequest && consumedPendingRef.current !== pendingRequest ? pendingRequest : null;
    const request = freshPending ?? (isSameNoteRefresh ? null : trimmedQuery ? { query: trimmedQuery } : null);
    if (freshPending) {
      consumedPendingRef.current = freshPending;
      onConsumePendingRequest?.();
    }
    const position = isSameNoteRefresh
      ? win.ICSApp.currentPosition?.() ?? initialPosition ?? null
      : initialPosition ?? null;
    win.ICSApp.load(normalizeReaderNotePayload(note), {
      readerID: note.id,
      relatedLookup: true,
      sideQuestion: !!props.questions,
      includeAnnotations: true,
      allAnnotations,
      position,
      request,
      transcript: note.transcript || '',
    });
    loadedNoteIdRef.current = note.id;
    lastSyncedAnnotationsRef.current = allAnnotations;
    applyReaderTheme(win);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [readySeq, note]);

  useEffect(() => {
    if (readySeq && note) getWin()?.ICSApp?.setQuestions?.(!!props.questions?.open, !!props.questions?.copy);
  }, [readySeq, note, props.questions?.open, props.questions?.copy]);

  useEffect(() => {
    if (!pendingRequest) {
      consumedPendingRef.current = null;
      return;
    }
    if (readySeq === 0 || !note) return;
    if (loadedNoteIdRef.current !== note.id) return;
    if (consumedPendingRef.current === pendingRequest) return;
    const win = getWin();
    if (!win?.ICSApp) return;
    consumedPendingRef.current = pendingRequest;
    onConsumePendingRequest?.();
    win.ICSApp.closeAnnotationsSummary?.();
    win.ICSApp.openLocation(pendingRequest);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [readySeq, note?.id, pendingRequest]);

  useEffect(() => {
    if (readySeq === 0 || !note) return;
    const win = getWin();
    if (!win?.ICSApp) return;
    win.ICSApp.setNeighbors({
      previous: neighbors.previous ? neighbors.previous.title : null,
      next: neighbors.next ? neighbors.next.title : null,
    });
  }, [readySeq, note, neighbors.previous, neighbors.next]);

  useEffect(() => {
    if (readySeq === 0 || !note || loadedNoteIdRef.current !== note.id) return;
    if (lastSyncedAnnotationsRef.current === allAnnotations) return;
    const win = getWin();
    if (!win?.ICSApp) return;
    win.ICSApp.setAnnotations(allAnnotations);
    lastSyncedAnnotationsRef.current = allAnnotations;
  }, [readySeq, note, allAnnotations]);

  useImperativeHandle(ref, () => ({
    toggleToc: () => getWin()?.ICSApp?.toggleToc(),
    toggleAnnotationsSummary: (items, title) =>
      getWin()?.ICSApp?.toggleAnnotationsSummary(items, { title: title || '全部标记汇总' }),
    closeAnnotationsSummary: () => getWin()?.ICSApp?.closeAnnotationsSummary?.(),
    toggleAnnotationsVisible: () => getWin()?.ICSApp?.toggleAnnotationsVisible() ?? false,
    openLocation: (req) => getWin()?.ICSApp?.openLocation(req),
    receiveRelatedResults: (payload) => getWin()?.ICSApp?.receiveRelatedResults(payload),
    respondRelatedLookup: (request, rows) => {
      const win = getWin();
      if (win?.ICS?.retrieval?.respond) {
        void win.ICS.retrieval.respond(request, rows);
      } else {
        win?.ICSApp?.receiveRelatedResults({
          requestId: request.requestId,
          sourceNoteId: request.sourceNoteId,
          ok: false,
          notes: [],
          message: '暂时无法检索笔记',
        });
      }
    },
    resetRetrievalIndex: () => getWin()?.ICS?.retrieval?.reset?.(),
    draftAnswer: (id, answer, anchor) => {
      try {
        return getWin()?.ICSApp?.draftAnswer(id, answer, anchor ? JSON.parse(anchor) : null) ?? false;
      } catch { return false; }
    },
    currentPosition: () => getWin()?.ICSApp?.currentPosition?.() ?? null,
  }));

  void onReaderReady;

  return (
    <iframe
      ref={iframeRef}
      className="reader-iframe"
      title="iCourseNotes 笔记阅读器"
      src="/reader/reader.html"
      onLoad={handleLoad}
    />
  );
});
