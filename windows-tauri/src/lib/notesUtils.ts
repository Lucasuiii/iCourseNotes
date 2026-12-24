import type { NoteMeta, NotePayload } from './types';

export function canReorderCourses(searchQuery: string): boolean {
  return searchQuery.trim().length === 0;
}

export function reorderCourseKeys(
  keys: string[],
  source: string,
  target: string,
  searchQuery: string
): string[] | null {
  if (!canReorderCourses(searchQuery)) return null;
  if (!source || !target || source === target) return null;
  const from = keys.indexOf(source);
  const to = keys.indexOf(target);
  if (from < 0 || to < 0) return null;
  const next = [...keys];
  next.splice(from, 1);
  next.splice(to, 0, source);
  return next;
}

export function moveCourseKey(
  keys: string[],
  courseKey: string,
  delta: -1 | 1,
  searchQuery: string
): string[] | null {
  if (!canReorderCourses(searchQuery)) return null;
  const idx = keys.indexOf(courseKey);
  const targetIdx = idx + delta;
  if (idx < 0 || targetIdx < 0 || targetIdx >= keys.length) return null;
  const next = [...keys];
  [next[idx], next[targetIdx]] = [next[targetIdx], next[idx]];
  return next;
}

export function isReviewableNote(note: Pick<NoteMeta, 'source' | 'status' | 'publishable' | 'version' | 'approved'>): boolean {
  return (
    note.source === 'local' &&
    note.status === 'awaiting_review' &&
    note.publishable === true &&
    Boolean(note.version) &&
    !note.approved
  );
}

export interface ReviewBannerState {
  kind: 'none' | 'awaiting_review' | 'approved' | 'failed' | 'unpublishable';
  canApprove: boolean;
  canReprocess: boolean;
  approveLabel: string;
}

export function getReviewBannerState(note: NotePayload | null): ReviewBannerState {
  if (!note || note.source !== 'local' || note.status === 'published') {
    return { kind: 'none', canApprove: false, canReprocess: false, approveLabel: '审核通过…' };
  }
  if (note.status === 'failed') {
    return { kind: 'failed', canApprove: false, canReprocess: false, approveLabel: '审核通过…' };
  }
  if (note.status === 'approved' || note.approved === true) {
    return { kind: 'approved', canApprove: false, canReprocess: false, approveLabel: '审核通过…' };
  }
  if (note.status === 'awaiting_review' && note.publishable === true && Boolean(note.version)) {
    return {
      kind: 'awaiting_review',
      canApprove: true,
      canReprocess: Boolean(note.can_reprocess),
      approveLabel: note.handout_edition ? '审核原文' : '审核通过…',
    };
  }
  return { kind: 'unpublishable', canApprove: false, canReprocess: false, approveLabel: '审核通过…' };
}

/** Monotonic token guard so stale async search/load responses cannot overwrite newer state. */
export function createLatestRequestGuard() {
  let seq = 0;
  return {
    next(): number {
      seq += 1;
      return seq;
    },
    invalidate(): void {
      seq += 1;
    },
    isCurrent(token: number): boolean {
      return token === seq;
    },
  };
}
