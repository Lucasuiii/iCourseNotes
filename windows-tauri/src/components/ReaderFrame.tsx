import { forwardRef, useEffect, useImperativeHandle, useRef, useState } from 'react';
import type { Accent, AnnotationItem, NotePayload, RenderReport, Surface } from '../lib/types';

export interface ReaderFrameHandle {
  toggleToc: () => void;
  toggleAnnotationsSummary: (items: AnnotationItem[], title?: string) => void;
  toggleAnnotationsVisible: () => boolean;
  openLocation: (req: unknown) => void;
  receiveRelatedResults: (payload: unknown) => void;
  currentPosition: () => unknown;
  renderPrintHtml: (note: NotePayload, opts: { includeAnnotations: boolean; annotations: AnnotationItem[]; transcript: string }) => string;
}

interface ReaderMessage {
  type: string;
  [key: string]: unknown;
}

interface ReaderFrameProps {
  note: NotePayload | null;
  annotations: AnnotationItem[];
  theme: 'light' | 'dark';
  surface: Surface;
  accent: Accent;
  scale: number;
  neighbors: { previous?: { id: string; title: string } | null; next?: { id: string; title: string } | null };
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
  onOpenRelatedTarget?: (payload: { noteId: string; heading?: string; anchor?: string; returnPosition?: unknown }) => void;
  onOpenAnnotationTarget?: (payload: { noteId: string; heading?: string; anchor?: string; returnPosition?: unknown }) => void;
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
    toggleAnnotationsVisible: () => boolean;
    openLocation: (req: unknown) => void;
    receiveRelatedResults: (payload: unknown) => void;
    currentPosition?: () => unknown;
  };
}

const SURFACE_BG: Record<Surface, { light: string; dark: string; cardLight: string; cardDark: string }> = {
  paper: { light: '#fbf9f4', dark: '#1b1a18', cardLight: '#f3efe5', cardDark: '#26241f' },
  clean: { light: '#fcfcfd', dark: '#16181c', cardLight: '#f2f4f7', cardDark: '#202329' },
  sage: { light: '#f6f8f4', dark: '#181c18', cardLight: '#ecf0e8', cardDark: '#222722' },
};

export const ReaderFrame = forwardRef<ReaderFrameHandle, ReaderFrameProps>(function ReaderFrame(props, ref) {
  const {
    note,
    annotations,
    theme,
    surface,
    accent,
    scale,
    neighbors,
    onRendered,
    onNavigate,
    onPosition,
    onAnnotationUpsert,
    onAnnotationDelete,
    onSummaryViewChanged,
    onAnnotationsVisibility,
    onHandoutClick,
    onExportAnnotationSummary,
  } = props;

  const iframeRef = useRef<HTMLIFrameElement>(null);
  const [ready, setReady] = useState(false);
  const handlersRef = useRef(props);
  handlersRef.current = props;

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

  const handleLoad = () => {
    const win = getWin();
    if (!win) return;
    win.webkit = {
      messageHandlers: {
        ics: {
          postMessage: (msg: ReaderMessage) => {
            const h = handlersRef.current;
            switch (msg.type) {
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
              case 'handout':
                h.onHandoutClick?.(Number(msg.index || 0), Number(msg.page || 1));
                break;
              case 'exportAnnotationSummary':
                h.onExportAnnotationSummary?.({
                  format: String(msg.format || 'markdown'),
                  title: String(msg.title || '标记汇总'),
                  items: (msg.items as AnnotationItem[]) || [],
                });
                break;
              case 'lookupRelated':
                h.onLookupRelated?.(msg);
                break;
              case 'openRelatedTarget':
                if (typeof msg.noteId === 'string') {
                  h.onOpenRelatedTarget?.({
                    noteId: msg.noteId,
                    heading: typeof msg.heading === 'string' ? msg.heading : undefined,
                    anchor: typeof msg.anchor === 'string' ? msg.anchor : undefined,
                    returnPosition: msg.returnPosition,
                  });
                }
                break;
              case 'openAnnotationTarget':
                if (typeof msg.noteId === 'string') {
                  h.onOpenAnnotationTarget?.({
                    noteId: msg.noteId,
                    heading: typeof msg.heading === 'string' ? msg.heading : undefined,
                    anchor: typeof msg.anchor === 'string' ? msg.anchor : undefined,
                    returnPosition: msg.returnPosition,
                  });
                }
                break;
              default:
                break;
            }
          },
        },
      },
    };
    setReady(true);
    applyReaderTheme(win);
  };

  useEffect(() => {
    if (!ready) return;
    const win = getWin();
    if (!win?.ICSApp) return;
    applyReaderTheme(win);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ready, theme, surface, accent, scale]);

  useEffect(() => {
    if (!ready) return;
    const win = getWin();
    if (!win?.ICSApp) return;
    if (!note) {
      win.ICSApp.clear();
      return;
    }
    const matchingAnns = annotations.filter((a) => a.note_id === note.id);
    const payload = {
      ...note,
      figures: { figures: Array.isArray(note.figures) ? note.figures : [] },
    };
    win.ICSApp.load(payload, {
      readerID: note.id,
      includeAnnotations: true,
      annotations: matchingAnns,
      transcript: note.transcript || '',
    });
    applyReaderTheme(win);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ready, note?.id, note?.handout_edition, note?.summary, note?.status]);

  useEffect(() => {
    if (!ready || !note) return;
    const win = getWin();
    if (!win?.ICSApp) return;
    win.ICSApp.setNeighbors({
      previous: neighbors.previous ? neighbors.previous.title : null,
      next: neighbors.next ? neighbors.next.title : null,
    });
  }, [ready, note, neighbors.previous, neighbors.next]);

  useEffect(() => {
    if (!ready || !note) return;
    const win = getWin();
    if (!win?.ICSApp) return;
    win.ICSApp.setAnnotations(annotations.filter((a) => a.note_id === note.id));
  }, [ready, note, annotations]);

  useImperativeHandle(ref, () => ({
    toggleToc: () => getWin()?.ICSApp?.toggleToc(),
    toggleAnnotationsSummary: (items, title) =>
      getWin()?.ICSApp?.toggleAnnotationsSummary(items, { title: title || '全部标记汇总' }),
    toggleAnnotationsVisible: () => getWin()?.ICSApp?.toggleAnnotationsVisible() ?? false,
    openLocation: (req) => getWin()?.ICSApp?.openLocation(req),
    receiveRelatedResults: (payload) => getWin()?.ICSApp?.receiveRelatedResults(payload),
    currentPosition: () => getWin()?.ICSApp?.currentPosition?.() ?? null,
    renderPrintHtml: (_n, _opts) => {
      const doc = getWin()?.document;
      if (!doc) return '';
      return `<!doctype html><html lang="zh-CN">${doc.head.outerHTML}<body data-theme="light">${doc.body.innerHTML}</body></html>`;
    },
  }));

  // Avoid leaking callbacks unused inside ESLint
  void onRendered;
  void onNavigate;
  void onPosition;
  void onAnnotationUpsert;
  void onAnnotationDelete;
  void onSummaryViewChanged;
  void onAnnotationsVisibility;
  void onHandoutClick;
  void onExportAnnotationSummary;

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
