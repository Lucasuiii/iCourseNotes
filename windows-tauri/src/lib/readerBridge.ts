import { canonical, isIsolated, lectureKeyOf, published } from './noteIdentity';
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
 * Normalize reader/retrieval note identifiers using shared `ICS.noteIdentity.canonical`.
 */
export function canonicalNoteId(rawId: string): string {
  return canonical(rawId);
}

function findExactNote(rawId: string, notes: NoteMeta[]): NoteMeta | null {
  const direct = notes.find((n) => n.id === rawId);
  if (direct) return direct;
  const canon = canonical(rawId);
  return notes.find((n) => canonical(n.id) === canon) || null;
}

function findPublishedLectureNote(lectureId: string, notes: NoteMeta[]): NoteMeta | null {
  if (!lectureId) return null;
  return (
    notes.find((n) => canonical(n.id) === `data:${lectureId}` && lectureKeyOf(n) === lectureId) ||
    notes.find((n) => !isIsolated(n.id) && String(n.sub_id ?? '').trim() === lectureId) ||
    null
  );
}

export function resolveRelatedTargetNote(noteId: string, notes: NoteMeta[]): NoteMeta | null {
  const raw = String(noteId || '').trim();
  if (!raw) return null;
  const exact = findExactNote(raw, notes);
  if (exact) return exact;
  const pub = published(raw);
  return pub ? findPublishedLectureNote(pub, notes) : null;
}

export function resolveAnnotationTargetNote(
  target: { noteId?: string; lectureKey?: string },
  notes: NoteMeta[]
): NoteMeta | null {
  const nid = String(target.noteId || '').trim();
  const lkey = String(target.lectureKey || '').trim();

  if (nid) {
    const exact = findExactNote(nid, notes);
    if (exact) return exact;
    const canon = canonical(nid);
    if (isIsolated(canon)) {
      return null;
    }
    const pub = published(canon);
    if (pub) {
      return findPublishedLectureNote(pub, notes);
    }
  }
  if (lkey) {
    const byPublished = findPublishedLectureNote(lkey, notes);
    if (byPublished) return byPublished;
    const byExactId = findExactNote(lkey, notes);
    if (byExactId) return byExactId;
    const byCampus = notes.find((n) => !isIsolated(n.id) && lectureKeyOf(n) === lkey);
    if (byCampus) return byCampus;
    if (!nid) {
      return notes.find((n) => lectureKeyOf(n) === lkey) || null;
    }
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
