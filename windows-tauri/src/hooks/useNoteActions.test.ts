import { act } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { rpc } from '../lib/ipc';
import type { NoteMeta, NotePayload, ToastMessage } from '../lib/types';
import { deferred, mountHook } from './hookTestUtils';
import { useNoteActions, type UseNoteActionsParams } from './useNoteActions';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function makeMeta(patch: Partial<NoteMeta> & { id: string }): NoteMeta {
  return {
    source: 'local',
    status: 'awaiting_review',
    publishable: true,
    approved: false,
    version: 'v1',
    course_id: '101',
    course_title: '数据结构',
    term: '2026-2027 秋季学期',
    title: '第 01 讲',
    lecture_date: '2026-12-22',
    ...patch,
  };
}

function makePayload(patch: Partial<NotePayload> & { id: string }): NotePayload {
  return { ...makeMeta(patch), summary: '正文' };
}

function makeProps(overrides: Partial<UseNoteActionsParams> = {}): UseNoteActionsParams {
  return {
    notes: [],
    selectedNoteId: '',
    activeNote: null,
    setActiveNote: vi.fn(),
    clearPendingLocation: vi.fn(),
    refreshCore: vi.fn(async () => {}),
    toast: vi.fn((_text: string, _kind?: ToastMessage['kind']) => {}),
    ...overrides,
  };
}

describe('useNoteActions', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('ignores late load and refresh responses after switching notes and clears pending location on active error', async () => {
    const loadA = deferred<NotePayload>();
    const loadB = deferred<NotePayload>();
    const failC = deferred<NotePayload>();
    const callSpy = vi.spyOn(rpc, 'call').mockImplementation(((method: string, params?: Record<string, unknown>) => {
      if (method === 'notes.display') {
        if (params?.note_id === 'local:a') return loadA.promise;
        if (params?.note_id === 'local:b') return loadB.promise;
        if (params?.note_id === 'local:c') return failC.promise;
        if (params?.note_id === 'local:d') return Promise.reject(new Error('加载失败'));
      }
      return Promise.resolve({});
    }) as typeof rpc.call);

    const props = makeProps({ selectedNoteId: 'local:a' });
    const hook = mountHook(useNoteActions, props);

    // Switch to local:b before local:a resolves.
    hook.rerender({ ...props, selectedNoteId: 'local:b' });

    await act(async () => {
      loadA.resolve(makePayload({ id: 'local:a', title: '旧 A' }));
      await loadA.promise;
    });
    expect(props.setActiveNote).not.toHaveBeenCalled();

    const payloadB = makePayload({ id: 'local:b', title: '新 B' });
    await act(async () => {
      loadB.resolve(payloadB);
      await loadB.promise;
    });
    expect(props.setActiveNote).toHaveBeenCalledWith(payloadB);
    expect(callSpy).toHaveBeenCalledWith('ui.save_reader_state', { last_note: 'local:b' });

    // Stale refresh on local:a must not touch local:b.
    await act(async () => {
      await hook.current.refreshActiveNoteIfCurrent(['local:a']);
    });
    expect(props.setActiveNote).toHaveBeenCalledTimes(1);

    // Clearing selection nulls activeNote and ignores errors from switched-away note.
    hook.rerender({ ...props, selectedNoteId: 'local:c' });
    hook.rerender({ ...props, selectedNoteId: '' });
    await act(async () => {
      failC.reject(new Error('旧错误'));
      await failC.promise.catch(() => {});
    });
    expect(props.clearPendingLocation).not.toHaveBeenCalled();
    expect(props.setActiveNote).toHaveBeenLastCalledWith(null);

    // Error on active selection clears pending location and toasts.
    await act(async () => {
      hook.rerender({ ...props, selectedNoteId: 'local:d' });
      await Promise.resolve();
    });
    expect(props.clearPendingLocation).toHaveBeenCalledWith('local:d');
    expect(props.toast).toHaveBeenCalledWith('加载失败', 'error');

    hook.unmount();
  });

  it('switches handout edition back to original without opening approval modal', async () => {
    const original = makePayload({ id: 'local:a', handout_edition: false, version: 'v-orig' });
    const callSpy = vi.spyOn(rpc, 'call').mockImplementation((async (method: string) => {
      if (method === 'notes.display') return makePayload({ id: 'local:a', handout_edition: true });
      if (method === 'notes.read') return original;
      return {};
    }) as typeof rpc.call);

    const props = makeProps({ selectedNoteId: 'local:a' });
    const hook = mountHook(useNoteActions, props);

    await act(async () => {
      await hook.current.handleApproveNote(makeMeta({ id: 'local:a', handout_edition: true }));
    });

    expect(callSpy).toHaveBeenCalledWith('notes.read', { note_id: 'local:a' });
    expect(props.setActiveNote).toHaveBeenCalledWith(original);
    expect(hook.current.approvalTarget).toBeNull();
    expect(callSpy.mock.calls.some(([m]) => m === 'notes.approve')).toBe(false);
    expect(props.toast).toHaveBeenCalledWith('已切换回原始笔记，请核对后再审核通过', 'info');

    hook.unmount();
  });

  it('passes active or catalog version for approve and reprocess, and avoids cancelling new load on stale restore', async () => {
    const noteA = makeMeta({ id: 'local:a', version: 'v-meta-a' });
    const activeA = makePayload({ id: 'local:a', version: 'v-active-a' });
    const noteB = makeMeta({ id: 'local:b', version: 'v-meta-b' });
    const loadB = deferred<NotePayload>();

    const callSpy = vi.spyOn(rpc, 'call').mockImplementation(((method: string, params?: Record<string, unknown>) => {
      if (method === 'notes.display' && params?.note_id === 'local:b') return loadB.promise;
      if (method === 'notes.display' && params?.note_id === 'local:a') return Promise.resolve(activeA);
      return Promise.resolve({});
    }) as typeof rpc.call);

    const props = makeProps({
      notes: [noteA, noteB],
      selectedNoteId: 'local:a',
      activeNote: activeA,
    });
    const hook = mountHook(useNoteActions, props);

    // Reprocess uses activeNote.version for active note, notes.find().version for non-active note.
    await act(async () => {
      await hook.current.handleReprocess('local:a', 'summary');
      await hook.current.handleReprocess('local:b', 'figures');
    });
    expect(callSpy).toHaveBeenCalledWith('notes.reprocess', {
      note_id: 'local:a',
      stage: 'summary',
      version: 'v-active-a',
    });
    expect(callSpy).toHaveBeenCalledWith('notes.reprocess', {
      note_id: 'local:b',
      stage: 'figures',
      version: 'v-meta-b',
    });

    // Approval modal confirms with target.version and refreshes current note.
    await act(async () => {
      await hook.current.handleApproveNote(noteA);
    });
    expect(hook.current.approvalTarget).toEqual(noteA);
    await act(async () => {
      await hook.current.confirmApproval();
    });
    expect(callSpy).toHaveBeenCalledWith('notes.approve', { note_id: 'local:a', version: 'v-meta-a' });
    expect(hook.current.approvalTarget).toBeNull();
    expect(props.refreshCore).toHaveBeenCalledTimes(1);

    // Switching to local:b then restoring stale local:a must not cancel loadB or overwrite activeNote with local:a.
    (props.setActiveNote as ReturnType<typeof vi.fn>).mockClear();
    hook.rerender({ ...props, selectedNoteId: 'local:b', activeNote: null });
    await act(async () => {
      await hook.current.handleRestoreOriginal('local:a');
    });
    expect(callSpy).toHaveBeenCalledWith('materials.restore', { note_id: 'local:a' });
    expect(props.setActiveNote).not.toHaveBeenCalled();

    const payloadB = makePayload({ id: 'local:b', title: '新 B' });
    await act(async () => {
      loadB.resolve(payloadB);
      await loadB.promise;
    });
    expect(props.setActiveNote).toHaveBeenCalledWith(payloadB);

    hook.unmount();
  });
});
