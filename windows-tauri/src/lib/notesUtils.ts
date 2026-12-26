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

export function sortByCourseOrder<T>(
  items: readonly T[],
  savedOrder: readonly (string | number)[] | undefined,
  getId: (item: T) => string | number
): T[] {
  if (!savedOrder || savedOrder.length === 0) return [...items];
  const ranks = new Map<string, number>();
  for (const id of savedOrder) {
    const key = String(id);
    if (!ranks.has(key)) ranks.set(key, ranks.size);
  }
  // Stable sort keeps newly discovered courses in their original order.
  const rank = (item: T) => ranks.get(String(getId(item))) ?? ranks.size;
  return [...items].sort((a, b) => rank(a) - rank(b));
}

export function sortCoursesByOrder<T extends { id: string | number; term?: string }>(
  courses: readonly T[],
  courseOrder: Record<string, readonly (string | number)[] | undefined>
): T[] {
  const result = [...courses];
  const slotsByTerm = new Map<string, number[]>();
  for (let i = 0; i < courses.length; i++) {
    const term = courses[i].term;
    if (!term || !courseOrder[term]?.length) continue;
    const slots = slotsByTerm.get(term);
    if (slots) slots.push(i);
    else slotsByTerm.set(term, [i]);
  }
  for (const [term, slots] of slotsByTerm) {
    if (slots.length < 2) continue;
    const ordered = sortByCourseOrder(
      slots.map((slot) => courses[slot]),
      courseOrder[term],
      (item) => item.id
    );
    for (let i = 0; i < slots.length; i++) {
      result[slots[i]] = ordered[i];
    }
  }
  return result;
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

export interface SidebarStatusBadge {
  label: string;
  tone: 'warn' | 'danger' | 'accent' | 'muted';
}

export function getSidebarStatusBadge(note: Pick<NoteMeta, 'source' | 'status' | 'publishable' | 'version' | 'approved'>): SidebarStatusBadge | null {
  if (note.source !== 'local' || note.status === 'published') return null;
  if (note.status === 'failed') return { label: '失败', tone: 'danger' };
  if (note.status === 'running') return { label: '处理中', tone: 'accent' };
  if (note.status === 'approved' || note.approved === true) return { label: '待推送', tone: 'warn' };
  if (isReviewableNote(note)) return { label: '待审核', tone: 'warn' };
  return { label: '仅本机', tone: 'muted' };
}

export interface BatchSummary {
  kind: 'success' | 'info' | 'error';
  message: string;
  succeededIds: string[];
  failedIds: string[];
}

function labelForNote(notes: NoteMeta[], id: string): string {
  const n = notes.find((x) => x.id === id);
  return n ? `${n.course_title} · ${n.title}` : id;
}

export function summarizeApproveMany(ids: string[], skipped: string[] | undefined, notes: NoteMeta[]): BatchSummary {
  const skippedIds = Array.isArray(skipped) ? skipped : [];
  const skippedSet = new Set(skippedIds);
  const succeededIds = ids.filter((id) => !skippedSet.has(id));
  if (skippedIds.length === 0) {
    return {
      kind: 'success',
      message: `已批量审核通过 ${succeededIds.length} 讲`,
      succeededIds,
      failedIds: [],
    };
  }
  const names = skippedIds.map((id) => labelForNote(notes, id)).join('、');
  if (succeededIds.length === 0) {
    return {
      kind: 'error',
      message: `批量审核未通过：${names}（状态或版本已变化，请刷新后核对）`,
      succeededIds,
      failedIds: skippedIds,
    };
  }
  return {
    kind: 'info',
    message: `已审核通过 ${succeededIds.length} 讲，跳过 ${skippedIds.length} 讲：${names}`,
    succeededIds,
    failedIds: skippedIds,
  };
}

export interface PublishManyItemResult {
  note_id: string;
  status?: string;
  message?: string;
}

export function summarizePublishMany(results: PublishManyItemResult[] | undefined, notes: NoteMeta[]): BatchSummary {
  const rows = Array.isArray(results) ? results : [];
  const succeededIds: string[] = [];
  const failedParts: string[] = [];
  const failedIds: string[] = [];
  for (const row of rows) {
    if (row.status === 'published') {
      succeededIds.push(row.note_id);
    } else {
      failedIds.push(row.note_id);
      const reason = row.message ? `（${row.message}）` : '';
      failedParts.push(`${labelForNote(notes, row.note_id)}${reason}`);
    }
  }
  if (failedIds.length === 0) {
    return {
      kind: 'success',
      message: `已推送 ${succeededIds.length} 讲至 GitHub data 分支`,
      succeededIds,
      failedIds,
    };
  }
  if (succeededIds.length === 0) {
    return {
      kind: 'error',
      message: `批量推送失败：${failedParts.join('；')}`,
      succeededIds,
      failedIds,
    };
  }
  return {
    kind: 'info',
    message: `已推送 ${succeededIds.length} 讲，${failedIds.length} 讲未完成：${failedParts.join('；')}`,
    succeededIds,
    failedIds,
  };
}
