import type { MaterialFile, NoteMeta, NotePayload, ReaderLocationRequest } from './types';

export interface ReaderNotePayload extends Omit<NotePayload, 'figures'> {
  date: string;
  term_label: string;
  figures: { figures: Array<{ id: string; data?: string; caption?: string; timestamp?: string }> };
}

export function normalizeReaderNotePayload(note: NotePayload): ReaderNotePayload {
  return {
    ...note,
    date: note.date || note.lecture_date || '',
    term_label: note.term_label || note.term || '',
    figures: { figures: Array.isArray(note.figures) ? note.figures : [] },
  };
}

/**
 * Normalize reader/retrieval note identifiers to match `ICS.retrieval.canonical`
 * and `windows_app/reader_view.py`.
 */
export function canonicalNoteId(rawId: string): string {
  const s = String(rawId || '').trim();
  if (!s) return '';
  if (s.startsWith('mac-local:')) return 'data:' + s.slice('mac-local:'.length);
  if (/^d\d+$/.test(s)) return 'data:' + s.slice(1);
  if (/^l\d+$/.test(s)) return 'data:' + s.slice(1);
  if (/^g\d+$/.test(s)) return 'external:' + s.slice(1);
  if (/^aarchive-/.test(s)) return 'archive:' + s.slice(1);
  return s;
}

export function resolveRelatedTargetNote(noteId: string, notes: NoteMeta[]): NoteMeta | null {
  const raw = String(noteId || '').trim();
  if (!raw) return null;
  const canonical = canonicalNoteId(raw);
  return notes.find((n) => n.id === raw) || notes.find((n) => n.id === canonical) || null;
}

export function resolveAnnotationTargetNote(
  target: { noteId?: string; lectureKey?: string },
  notes: NoteMeta[]
): NoteMeta | null {
  const nid = String(target.noteId || '').trim();
  const lkey = String(target.lectureKey || '').trim();

  if (nid) {
    const direct = notes.find((n) => n.id === nid);
    if (direct) return direct;
    const canonical = canonicalNoteId(nid);
    if (canonical !== nid) {
      const normalized = notes.find((n) => n.id === canonical);
      if (normalized) return normalized;
    }
  }
  if (lkey) {
    const match = notes.find(
      (n) =>
        n.id === `data:${lkey}` ||
        (n.sub_id != null && String(n.sub_id) === lkey) ||
        n.id === `local:${lkey}` ||
        n.id === lkey
    );
    if (match) return match;
  }
  return null;
}

export function buildLocationRequestForRelated(target: {
  heading?: string;
  anchor?: string;
  query?: string;
}): ReaderLocationRequest {
  return {
    query: target.anchor || target.query || '',
    heading: target.heading || '',
  };
}

export function buildLocationRequestForAnnotation(target: {
  annotationId?: string;
  heading?: string;
  quote?: string;
}): ReaderLocationRequest {
  return {
    annotationId: target.annotationId || '',
    heading: target.heading || '',
    query: target.quote || '',
  };
}

export type HandoutClickResolution =
  | { kind: 'ignore' }
  | { kind: 'open_materials'; courseId: string }
  | { kind: 'missing'; isError: boolean; message: string }
  | { kind: 'open'; path: string; page: number; name: string };

export function resolveHandoutClick(
  activeNote: NotePayload | null,
  materials: Record<string, MaterialFile[]>,
  index: number,
  page: number
): HandoutClickResolution {
  if (!activeNote) return { kind: 'ignore' };
  const courseId = String(activeNote.course_id);
  const citations = activeNote.handout_citations;
  if (!Array.isArray(citations) || !Number.isInteger(index) || index < 0 || index >= citations.length) {
    return { kind: 'open_materials', courseId };
  }
  const citation = citations[index];
  if (!citation || (!citation.digest && !citation.id)) {
    return { kind: 'open_materials', courseId };
  }
  const refs = materials[courseId] || [];
  const file =
    (citation.digest ? refs.find((r) => r.digest === citation.digest) : undefined) ||
    (citation.id ? refs.find((r) => r.id === citation.id) : undefined);
  if (!file) {
    return { kind: 'missing', isError: false, message: '引用的原资料已移除或未在本机资料库中' };
  }
  if (file.status === 'missing' || !file.path) {
    return { kind: 'missing', isError: true, message: '引用的原资料文件不存在，请在课程资料中重新添加' };
  }
  return { kind: 'open', path: file.path, page: Number.isFinite(page) && page > 0 ? page : 1, name: file.name };
}
