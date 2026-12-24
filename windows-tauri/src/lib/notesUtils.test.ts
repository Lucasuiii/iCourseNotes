import { describe, expect, it } from 'vitest';
import {
  canReorderCourses,
  createLatestRequestGuard,
  getReviewBannerState,
  getSidebarStatusBadge,
  isReviewableNote,
  moveCourseKey,
  reorderCourseKeys,
  summarizeApproveMany,
  summarizePublishMany,
} from './notesUtils';
import type { NotePayload } from './types';

function makeNote(patch: Partial<NotePayload> = {}): NotePayload {
  return {
    id: 'local:1',
    source: 'local',
    status: 'awaiting_review',
    publishable: true,
    can_reprocess: true,
    approved: false,
    version: 'sha256:abc',
    course_id: '101',
    course_title: '数据结构',
    term: '2026-2027 秋季学期',
    title: '第 08 讲',
    lecture_date: '2026-12-22',
    summary: '# test',
    ...patch,
  };
}

describe('course reorder search guard', () => {
  it('blocks drag and move reordering while a search query is active', () => {
    const keys = ['101', '102', '103'];
    expect(canReorderCourses('网络流')).toBe(false);
    expect(reorderCourseKeys(keys, '103', '101', '网络流')).toBeNull();
    expect(moveCourseKey(keys, '102', -1, '  图论  ')).toBeNull();
  });

  it('allows drag and move reordering when search is empty', () => {
    const keys = ['101', '102', '103'];
    expect(canReorderCourses('   ')).toBe(true);
    expect(reorderCourseKeys(keys, '103', '101', '')).toEqual(['103', '101', '102']);
    expect(moveCourseKey(keys, '102', -1, '')).toEqual(['102', '101', '103']);
  });
});

describe('review banner strict capability mapping', () => {
  it('hides banner for published remote notes', () => {
    const note = makeNote({ source: 'remote', status: 'published' });
    expect(getReviewBannerState(note)).toEqual({
      kind: 'none',
      canApprove: false,
      canReprocess: false,
      approveLabel: '审核通过…',
    });
    expect(isReviewableNote(note)).toBe(false);
  });

  it('shows approve and reprocess only when backend allows both', () => {
    const full = makeNote({ status: 'awaiting_review', publishable: true, can_reprocess: true });
    expect(getReviewBannerState(full)).toEqual({
      kind: 'awaiting_review',
      canApprove: true,
      canReprocess: true,
      approveLabel: '审核通过…',
    });

    const noReprocess = makeNote({ status: 'awaiting_review', publishable: true, can_reprocess: false });
    expect(getReviewBannerState(noReprocess).canReprocess).toBe(false);
    expect(getReviewBannerState(noReprocess).canApprove).toBe(true);
  });

  it('labels approve button 审核原文 when viewing a handout edition', () => {
    const note = makeNote({ handout_edition: true });
    expect(getReviewBannerState(note).approveLabel).toBe('审核原文');
  });

  it('never exposes approve for failed, unpublishable, local_only, or versionless notes', () => {
    const failed = makeNote({ status: 'failed', publishable: false });
    expect(getReviewBannerState(failed)).toMatchObject({ kind: 'failed', canApprove: false, canReprocess: false });
    expect(isReviewableNote(failed)).toBe(false);

    const unpublishable = makeNote({ status: 'awaiting_review', publishable: false });
    expect(getReviewBannerState(unpublishable)).toMatchObject({ kind: 'unpublishable', canApprove: false, canReprocess: false });
    expect(isReviewableNote(unpublishable)).toBe(false);

    const localOnly = makeNote({ status: 'local_only', publishable: false });
    expect(getReviewBannerState(localOnly)).toMatchObject({ kind: 'unpublishable', canApprove: false, canReprocess: false });

    const missingVer = makeNote({ status: 'awaiting_review', publishable: true, version: '' });
    expect(getReviewBannerState(missingVer)).toMatchObject({ kind: 'unpublishable', canApprove: false, canReprocess: false });
    expect(isReviewableNote(missingVer)).toBe(false);
  });

  it('shows approved state without any unapprove capability', () => {
    const approved = makeNote({ status: 'approved', approved: true, can_reprocess: false });
    expect(getReviewBannerState(approved)).toMatchObject({ kind: 'approved', canApprove: false, canReprocess: false });
    expect(isReviewableNote(approved)).toBe(false);
  });
});

describe('async search latest-request guard', () => {
  it('invalidates stale responses after rapid input, clear, or term switch', () => {
    const guard = createLatestRequestGuard();
    const t1 = guard.next();
    const t2 = guard.next();
    expect(guard.isCurrent(t1)).toBe(false);
    expect(guard.isCurrent(t2)).toBe(true);

    // Clearing search or switching term invalidates in-flight t2.
    guard.invalidate();
    expect(guard.isCurrent(t2)).toBe(false);

    const t3 = guard.next();
    expect(guard.isCurrent(t3)).toBe(true);
    expect(guard.isCurrent(t2)).toBe(false);
  });
});

describe('unified sidebar status badge and batch summaries', () => {
  it('never labels failed, running, or local_only notes as 待审核', () => {
    expect(getSidebarStatusBadge(makeNote({ status: 'failed', publishable: false }))).toEqual({ label: '失败', tone: 'danger' });
    expect(getSidebarStatusBadge(makeNote({ status: 'running', publishable: false }))).toEqual({ label: '处理中', tone: 'accent' });
    expect(getSidebarStatusBadge(makeNote({ status: 'local_only', publishable: false }))).toEqual({ label: '仅本机', tone: 'muted' });
    expect(getSidebarStatusBadge(makeNote({ status: 'approved', approved: true }))).toEqual({ label: '待推送', tone: 'warn' });
    expect(getSidebarStatusBadge(makeNote({ status: 'awaiting_review', publishable: true, version: 'v1' }))).toEqual({ label: '待审核', tone: 'warn' });
    expect(getSidebarStatusBadge(makeNote({ source: 'remote', status: 'published' }))).toBeNull();
  });

  it('summarizes approve_many all-success, partial failure, and total failure accurately', () => {
    const notes = [makeNote({ id: 'n1', title: '第 1 讲' }), makeNote({ id: 'n2', title: '第 2 讲' })];
    expect(summarizeApproveMany(['n1', 'n2'], [], notes)).toMatchObject({ kind: 'success', succeededIds: ['n1', 'n2'], failedIds: [] });
    expect(summarizeApproveMany(['n1', 'n2'], ['n2'], notes)).toMatchObject({ kind: 'info', succeededIds: ['n1'], failedIds: ['n2'] });
    expect(summarizeApproveMany(['n1', 'n2'], ['n1', 'n2'], notes)).toMatchObject({ kind: 'error', succeededIds: [], failedIds: ['n1', 'n2'] });
  });

  it('summarizes publish_many per-item results accurately', () => {
    const notes = [makeNote({ id: 'n1', title: '第 1 讲' }), makeNote({ id: 'n2', title: '第 2 讲' })];
    const partial = summarizePublishMany(
      [
        { note_id: 'n1', status: 'published' },
        { note_id: 'n2', status: 'failed', message: '远端已变化' },
      ],
      notes
    );
    expect(partial.kind).toBe('info');
    expect(partial.succeededIds).toEqual(['n1']);
    expect(partial.failedIds).toEqual(['n2']);
    expect(partial.message).toContain('远端已变化');
  });
});
