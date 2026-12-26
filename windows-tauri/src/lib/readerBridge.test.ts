import { afterEach, describe, expect, it } from 'vitest';
import { demoDispatch } from './demoTransport';
import { canonical, lectureKeyOf, noteIdentity, published } from './noteIdentity';
import {
  canonicalNoteId,
  resolveAnnotationTargetNote,
  resolveRelatedTargetNote,
} from './readerBridge';
import type { AnnotationItem, NoteMeta } from './types';

function makeMeta(patch: Partial<NoteMeta> & { id: string }): NoteMeta {
  return {
    source: 'remote',
    status: 'published',
    course_id: '101',
    course_title: '数据结构',
    term: '2026-2027 秋季学期',
    title: '第 01 讲',
    lecture_date: '2026-12-22',
    ...patch,
  };
}

describe('shared note-identity.js reuse', () => {
  it('loads the shared frontend/reader/note-identity.js runtime on ICS.noteIdentity', () => {
    const win = window as unknown as { ICS?: { noteIdentity?: typeof noteIdentity } };
    expect(win.ICS?.noteIdentity).toBe(noteIdentity);
    expect(canonicalNoteId('d42')).toBe('data:42');
    expect(canonicalNoteId('l42')).toBe('mac-local:42');
    expect(canonicalNoteId('mac-local:42')).toBe('mac-local:42');
    expect(canonicalNoteId('g42')).toBe('external:42');
    expect(canonicalNoteId('aarchive-42')).toBe('archive:archive-42');
    expect(canonicalNoteId('local:42')).toBe('local:42');
  });

  it('preserves mac-local vs data distinction while sharing published lecture mapping', () => {
    expect(canonical('l108')).toBe('mac-local:108');
    expect(canonical('d108')).toBe('data:108');
    expect(published('l108')).toBe('108');
    expect(published('mac-local:108')).toBe('108');
    expect(published('d108')).toBe('108');
    expect(published('data:108')).toBe('108');
    expect(published('local:108')).toBe('');
    expect(published('external:108')).toBe('');
    expect(published('g108')).toBe('');
    expect(published('aarchive-108')).toBe('');
  });

  it('prefers explicit sub_id in lectureKeyOf and keeps Windows local job IDs scoped', () => {
    expect(lectureKeyOf({ id: 'local:42', sub_id: '9001' })).toBe('9001');
    expect(lectureKeyOf({ id: 'data:42', sub_id: '9001' })).toBe('9001');
    expect(lectureKeyOf({ id: 'local:42' })).toBe('local:42');
    expect(lectureKeyOf({ id: 'data:42' })).toBe('42');
    expect(lectureKeyOf({ id: 'mac-local:42' })).toBe('42');
    expect(lectureKeyOf({ id: 'external:42' })).toBe('42');
    expect(lectureKeyOf({ id: 'archive:archive-1' })).toBe('archive-1');
    expect(lectureKeyOf(null, 'd42')).toBe('42');
    expect(lectureKeyOf(null, 'l42')).toBe('42');
    expect(lectureKeyOf(null, 'local:42')).toBe('local:42');
  });
});

describe('readerBridge note resolution', () => {
  it('prefers exact and canonical matches before published fallback', () => {
    const publishedNote = makeMeta({ id: 'data:42', title: 'Published 42' });
    const macLocalNote = makeMeta({ id: 'mac-local:42', source: 'local', title: 'Mac Local 42' });
    const winLocalNote = makeMeta({ id: 'local:42', source: 'local', status: 'local_only', title: 'Win Job 42' });
    const externalNote = makeMeta({ id: 'external:42', title: 'External 42' });
    const notes = [publishedNote, macLocalNote, winLocalNote, externalNote];

    expect(resolveRelatedTargetNote('mac-local:42', notes)?.id).toBe('mac-local:42');
    expect(resolveRelatedTargetNote('l42', notes)?.id).toBe('mac-local:42');
    expect(resolveRelatedTargetNote('data:42', notes)?.id).toBe('data:42');
    expect(resolveRelatedTargetNote('d42', notes)?.id).toBe('data:42');
    expect(resolveRelatedTargetNote('local:42', notes)?.id).toBe('local:42');
    expect(resolveRelatedTargetNote('g42', notes)?.id).toBe('external:42');
  });

  it('maps mac-local references to published data note on Windows when mac-local is absent', () => {
    const publishedNote = makeMeta({ id: 'data:42', title: 'Published 42' });
    expect(resolveRelatedTargetNote('mac-local:42', [publishedNote])?.id).toBe('data:42');
    expect(resolveRelatedTargetNote('l42', [publishedNote])?.id).toBe('data:42');
    expect(resolveAnnotationTargetNote({ noteId: 'mac-local:42', lectureKey: '42' }, [publishedNote])?.id).toBe(
      'data:42'
    );
    expect(resolveAnnotationTargetNote({ noteId: 'l42', lectureKey: '42' }, [publishedNote])?.id).toBe('data:42');
  });

  it('prevents Windows local:<jobId> from impersonating same-number published lectures', () => {
    const publishedNote = makeMeta({ id: 'data:42', sub_id: '42' });
    const winLocalJob = makeMeta({ id: 'local:42', source: 'local', status: 'local_only' });

    // local:42 target must not jump to data:42 when local:42 is absent.
    expect(resolveRelatedTargetNote('local:42', [publishedNote])).toBeNull();
    expect(resolveAnnotationTargetNote({ noteId: 'local:42', lectureKey: 'local:42' }, [publishedNote])).toBeNull();

    // data:42 / lecture 42 must not jump to local:42 when local:42 has no sub_id.
    expect(resolveRelatedTargetNote('data:42', [winLocalJob])).toBeNull();
    expect(resolveRelatedTargetNote('mac-local:42', [winLocalJob])).toBeNull();
    expect(resolveAnnotationTargetNote({ lectureKey: '42' }, [winLocalJob])).toBeNull();
    expect(resolveAnnotationTargetNote({ noteId: 'data:42', lectureKey: '42' }, [winLocalJob])).toBeNull();
  });

  it('isolates same numeric IDs across different sources (data vs external vs archive)', () => {
    const publishedNote = makeMeta({ id: 'data:42', sub_id: '42' });
    const externalNote = makeMeta({ id: 'external:42' });
    const archiveNote = makeMeta({ id: 'archive:archive-42' });

    expect(resolveRelatedTargetNote('external:42', [publishedNote])).toBeNull();
    expect(resolveRelatedTargetNote('g42', [publishedNote])).toBeNull();
    expect(resolveRelatedTargetNote('aarchive-42', [publishedNote])).toBeNull();

    expect(resolveAnnotationTargetNote({ noteId: 'external:42', lectureKey: '42' }, [publishedNote])).toBeNull();
    expect(resolveAnnotationTargetNote({ noteId: 'g42', lectureKey: '42' }, [publishedNote])).toBeNull();
    expect(resolveAnnotationTargetNote({ noteId: 'aarchive-42', lectureKey: 'archive-42' }, [publishedNote])).toBeNull();

    expect(resolveAnnotationTargetNote({ noteId: 'g42', lectureKey: '42' }, [publishedNote, externalNote])?.id).toBe(
      'external:42'
    );
    expect(
      resolveAnnotationTargetNote({ noteId: 'aarchive-42', lectureKey: 'archive-42' }, [publishedNote, archiveNote])?.id
    ).toBe('archive:archive-42');
  });

  it('keeps legacy annotations readable and honors explicit sub_id priority', () => {
    const overriddenData = makeMeta({ id: 'data:42', sub_id: '999' });
    const localWithSubId = makeMeta({ id: 'local:job-7', source: 'local', status: 'awaiting_review', sub_id: '42' });
    const archiveNote = makeMeta({ id: 'archive:archive-legacy' });
    const externalNote = makeMeta({ id: 'external:88' });

    // Explicit sub_id wins over numeric suffix in data:42.
    expect(resolveAnnotationTargetNote({ lectureKey: '42' }, [overriddenData, localWithSubId])?.id).toBe('local:job-7');
    expect(resolveRelatedTargetNote('data:42', [localWithSubId])?.id).toBe('local:job-7');

    // Annotation created on local job with sub_id=42 still resolves to data:42 after publication.
    const published42 = makeMeta({ id: 'data:42', sub_id: '42' });
    expect(resolveAnnotationTargetNote({ noteId: 'local:job-7', lectureKey: '42' }, [published42])?.id).toBe('data:42');

    // Legacy annotations without noteId remain readable.
    expect(resolveAnnotationTargetNote({ lectureKey: 'archive-legacy' }, [archiveNote])?.id).toBe(
      'archive:archive-legacy'
    );
    expect(resolveAnnotationTargetNote({ lectureKey: '88' }, [externalNote])?.id).toBe('external:88');
  });
});

describe('demoTransport shared note identity alignment', () => {
  const createdIds: string[] = [];

  afterEach(() => {
    while (createdIds.length > 0) {
      const id = createdIds.pop()!;
      demoDispatch('annotations.delete', { id });
    }
  });

  it('derives lecture_key via shared note-identity and prevents same-number source bleed', () => {
    const pubAnn = demoDispatch('annotations.upsert', {
      payload: { id: 'ann_id_pub42', note_id: 'd42', quote: 'published 42' },
    }) as AnnotationItem;
    createdIds.push(pubAnn.id);
    expect(pubAnn.lecture_key).toBe('42');

    const localAnn = demoDispatch('annotations.upsert', {
      payload: { id: 'ann_id_loc42', note_id: 'local:42', quote: 'local job 42' },
    }) as AnnotationItem;
    createdIds.push(localAnn.id);
    expect(localAnn.lecture_key).toBe('local:42');

    const extAnn = demoDispatch('annotations.upsert', {
      payload: { id: 'ann_id_ext42', note_id: 'g42', quote: 'external 42' },
    }) as AnnotationItem;
    createdIds.push(extAnn.id);
    expect(extAnn.lecture_key).toBe('42');

    const macLocalAnn = demoDispatch('annotations.upsert', {
      payload: { id: 'ann_id_mac42', note_id: 'l42', quote: 'mac local 42' },
    }) as AnnotationItem;
    createdIds.push(macLocalAnn.id);
    expect(macLocalAnn.lecture_key).toBe('42');

    const forData42 = demoDispatch('annotations.for_note', {
      note_id: 'data:42',
      note: { id: 'data:42' },
    }) as AnnotationItem[];
    expect(forData42.map((a) => a.id)).toContain('ann_id_pub42');
    expect(forData42.map((a) => a.id)).toContain('ann_id_mac42');
    expect(forData42.map((a) => a.id)).not.toContain('ann_id_loc42');
    expect(forData42.map((a) => a.id)).not.toContain('ann_id_ext42');

    const forLocal42 = demoDispatch('annotations.for_note', {
      note_id: 'local:42',
      note: { id: 'local:42' },
    }) as AnnotationItem[];
    expect(forLocal42.map((a) => a.id)).toEqual(['ann_id_loc42']);

    const forExternal42 = demoDispatch('annotations.for_note', {
      note_id: 'external:42',
      note: { id: 'external:42' },
    }) as AnnotationItem[];
    expect(forExternal42.map((a) => a.id)).toEqual(['ann_id_ext42']);

    // Explicit sub_id on a Windows local note links it to lecture 42.
    const forLocalSub42 = demoDispatch('annotations.for_note', {
      note_id: 'local:job-9',
      note: { id: 'local:job-9', sub_id: '42' },
    }) as AnnotationItem[];
    expect(forLocalSub42.map((a) => a.id)).toContain('ann_id_pub42');
    expect(forLocalSub42.map((a) => a.id)).toContain('ann_id_mac42');
    expect(forLocalSub42.map((a) => a.id)).not.toContain('ann_id_loc42');
  });
});
