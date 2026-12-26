import { describe, expect, it } from 'vitest';
import {
  canReorderCourses,
  getReviewBannerState,
  getSidebarStatusBadge,
  isReviewableNote,
  moveCourseKey,
  reorderCourseKeys,
  sortByCourseOrder,
  sortCoursesByOrder,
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

describe('shared course order sorting', () => {
  it('reorders interleaved terms within their original term slots without mutating input', () => {
    const courses = [
      { id: 101, term: 'T1', title: '乙' },
      { id: 201, term: 'T2', title: 'A' },
      { id: 102, term: 'T1', title: '甲' },
      { id: 202, term: 'T2', title: 'B' },
      { id: 103, term: 'T1', title: '丙' },
      { id: 104, term: 'T1', title: '丁' },
    ];
    const snapshot = courses.map((c) => c.id);
    const ordered = sortCoursesByOrder(courses, {
      T1: ['103', '101'],
      T2: ['202', '201'],
    });
    expect(ordered.map((c) => c.id)).toEqual([103, 202, 101, 201, 102, 104]);
    expect(courses.map((c) => c.id)).toEqual(snapshot);
  });

  it('keeps unranked new courses in original relative order and restores default when cleared', () => {
    const items = [
      { id: '1', title: 'Z' },
      { id: '2', title: 'M' },
      { id: '3', title: 'A' },
      { id: '4', title: 'B' },
    ];
    expect(sortByCourseOrder(items, ['3', '1'], (c) => c.id).map((c) => c.id)).toEqual(['3', '1', '2', '4']);
    expect(sortByCourseOrder(items, [3, '1', '3'], (c) => c.id).map((c) => c.id)).toEqual(['3', '1', '2', '4']);
    expect(sortByCourseOrder(items, ['1', 3, 1], (c) => c.id).map((c) => c.id)).toEqual(['1', '3', '2', '4']);
    expect(sortByCourseOrder(items, [], (c) => c.id).map((c) => c.id)).toEqual(['1', '2', '3', '4']);
    expect(sortCoursesByOrder(
      [{ id: '1', term: 'T1', title: 'Z' }, { id: '2', term: 'T1', title: 'A' }],
      { T1: [] }
    ).map((c) => c.id)).toEqual(['1', '2']);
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
