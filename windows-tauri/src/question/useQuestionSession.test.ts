import { act } from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { deferred, mountHook } from '../hooks/hookTestUtils';
import { rpc } from '../lib/ipc';
import type { NoteMeta } from '../lib/types';
import type { Model, Session, Source, Thread, Turn } from './types';
import { useQuestionSession } from './useQuestionSession';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const notes: NoteMeta[] = [
  {
    id: 'n1',
    source: 'local',
    course_id: '101',
    course_title: '概率论',
    term: '2026',
    title: '第一讲',
    lecture_date: '2026-09-01',
  },
  {
    id: 'n2',
    source: 'local',
    course_id: '101',
    course_title: '概率论',
    term: '2026',
    title: '第二讲',
    lecture_date: '2026-09-08',
  },
];

const modelA: Model = {
  id: 'm1',
  label: 'Model A',
  kind: 'codex',
  model: 'default',
  efforts: ['low', 'high'],
};

const modelB: Model = {
  id: 'm2',
  label: 'Model B',
  kind: 'claude',
  model: 'default',
  efforts: [],
};

function makeTurn(overrides: Partial<Turn> = {}): Turn {
  return {
    id: 't1',
    question: '什么是条件概率？',
    sources: [],
    model: 'Model A',
    answer: '给定事件 B 发生条件下事件 A 的概率。',
    tools: [],
    references: [],
    favorite: false,
    ...overrides,
  };
}

function makeThread(overrides: Partial<Thread> = {}): Thread {
  return {
    id: 'th-1',
    noteID: 'n1',
    title: '新对话',
    updated: 1000,
    archived: false,
    draft: '',
    sources: [],
    turns: [],
    scope: 'library',
    extras: [],
    transcript: false,
    annotations: false,
    figures: false,
    web: false,
    ...overrides,
  };
}

function makeSource(overrides: Partial<Source> = {}): Source {
  return {
    id: 's1',
    noteID: 'n1',
    title: '第一讲',
    quote: '$P(A|B)$',
    heading: '定义',
    ...overrides,
  };
}

async function flushMicrotasks(rounds = 6) {
  for (let i = 0; i < rounds; i++) {
    await Promise.resolve();
  }
}

async function tick(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
    await flushMicrotasks();
  });
}

function mountSession(initial: { noteID?: string; notes?: NoteMeta[]; enabled?: boolean } = {}) {
  return mountHook(
    (p: { noteID: string; notes: NoteMeta[]; enabled: boolean }): Session =>
      useQuestionSession(p.noteID, p.notes, p.enabled),
    {
      noteID: initial.noteID ?? 'n1',
      notes: initial.notes ?? notes,
      enabled: initial.enabled ?? true,
    }
  );
}

type RpcCall = [string, Record<string, unknown> | undefined];

function callsOf(spy: { mock: { calls: unknown[][] } }, method: string): Array<Record<string, unknown>> {
  return (spy.mock.calls as RpcCall[])
    .filter(([m]) => m === method)
    .map(([, params]) => params ?? {});
}

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

it('loads only after enabled first becomes true, latches until unmount, and isolates workspaces per mount', async () => {
  const spy = vi.spyOn(rpc, 'call').mockImplementation(async (method) => {
    if (method === 'question.load') return { workspace: 'ws-1', threads: [makeThread({ id: 'old', draft: 'saved' })] };
    if (method === 'question.models') return { models: [modelA] };
    return {};
  });

  const hook = mountSession({ enabled: false });
  await act(async () => {
    await flushMicrotasks();
  });
  expect(spy).not.toHaveBeenCalled();
  expect(hook.current.ready).toBe(false);

  hook.rerender({ noteID: 'n1', notes, enabled: true });
  await act(async () => {
    await flushMicrotasks();
  });
  expect(hook.current.ready).toBe(true);
  expect(hook.current.current.id).toBe('old');
  expect(hook.current.models).toEqual([modelA]);
  expect(callsOf(spy, 'question.models')).toEqual([{ workspace: 'ws-1' }]);

  // Turning enabled back off keeps state and workspace loaded until unmount
  hook.rerender({ noteID: 'n1', notes, enabled: false });
  await act(async () => {
    await flushMicrotasks();
  });
  expect(hook.current.ready).toBe(true);
  expect(hook.current.current.id).toBe('old');
  expect(callsOf(spy, 'question.load')).toHaveLength(1);
  hook.unmount();

  // Second mount gets a fresh isolated workspace token
  spy.mockImplementation(async (method) => {
    if (method === 'question.load') return { workspace: 'ws-2', threads: [] };
    if (method === 'question.models') return { models: [modelB] };
    return {};
  });
  const hook2 = mountSession({ enabled: true });
  await act(async () => {
    await flushMicrotasks();
  });
  expect(hook2.current.models).toEqual([modelB]);
  expect(callsOf(spy, 'question.models')).toEqual([{ workspace: 'ws-1' }, { workspace: 'ws-2' }]);
  act(() => hook2.current.create('n1'));
  await act(async () => {
    await flushMicrotasks();
  });
  expect(callsOf(spy, 'question.save')[0]).toMatchObject({ workspace: 'ws-2', threads: [] });
  hook2.unmount();
});

it('handles load failure cleanly without issuing subsequent RPC calls', async () => {
  const spy = vi.spyOn(rpc, 'call').mockRejectedValueOnce(new Error('vault locked'));
  const hook = mountSession({ enabled: true });
  await act(async () => {
    await flushMicrotasks();
  });
  expect(hook.current.ready).toBe(false);
  expect(hook.current.notice).toContain('无法加载对话');
  expect(spy).toHaveBeenCalledTimes(1);
  hook.unmount();
});

it('filters empty loaded threads, queues sources until ready, and dedupes by quote/heading/anchor', async () => {
  const load = deferred<{ workspace: string; threads: Thread[] }>();
  const spy = vi.spyOn(rpc, 'call').mockImplementation(async (method) => {
    if (method === 'question.load') return load.promise;
    if (method === 'question.models') return { models: [] };
    return {};
  });

  const hook = mountSession({ enabled: true });
  act(() => {
    hook.current.attach(makeSource({ id: 'a1', quote: 'q1' }));
    hook.current.attach(makeSource({ id: 'a2', quote: 'q1' }));
    hook.current.attach(makeSource({ id: 'a3', quote: 'q1', anchor: '{"block":2}' }));
  });

  const sent = makeThread({ id: 'sent', turns: [makeTurn()] });
  const empty = makeThread({ id: 'empty', draft: '   ' });
  await act(async () => {
    load.resolve({ workspace: 'ws-a', threads: [empty, sent] });
    await flushMicrotasks();
  });

  expect(hook.current.current.id).toBe('sent');
  expect(hook.current.current.sources.map((s) => s.id)).toEqual(['a1', 'a3']);
  expect(hook.current.threads.map((t) => t.id)).toEqual(['sent']);
  expect(callsOf(spy, 'question.save')).toHaveLength(1);
  hook.unmount();
});

it('manages drafts and conversations lifecycle in threads (create, select, rename, archive, remove)', async () => {
  const spy = vi.spyOn(rpc, 'call').mockImplementation(async (method) => {
    if (method === 'question.load') return { workspace: 'ws-l', threads: [] };
    if (method === 'question.models') return { models: [] };
    return {};
  });
  const hook = mountSession({ enabled: true });
  await act(async () => {
    await flushMicrotasks();
  });

  act(() => {
    hook.current.patch({ draft: 'unsent' });
  });
  const draftId = hook.current.current.id;
  expect(hook.current.threads.map((t) => t.id)).toEqual([draftId]);

  act(() => {
    hook.current.create('n1');
  });
  expect(hook.current.current.id).not.toBe(draftId);
  expect(hook.current.threads.map((t) => t.id)).toEqual([draftId]);

  act(() => {
    hook.current.rename(draftId, '  草稿标题  ');
    hook.current.select(draftId);
  });
  expect(hook.current.current.id).toBe(draftId);
  expect(hook.current.current.title).toBe('草稿标题');

  act(() => {
    hook.current.archive(draftId, true);
  });
  expect(hook.current.current.id).not.toBe(draftId);
  act(() => {
    hook.current.select(draftId);
  });
  expect(hook.current.current.id).not.toBe(draftId);

  act(() => {
    hook.current.archive(draftId, false);
    hook.current.select(draftId);
  });
  expect(hook.current.current.id).toBe(draftId);

  act(() => {
    hook.current.remove(draftId);
  });
  await act(async () => {
    await flushMicrotasks();
  });
  expect(hook.current.threads).toEqual([]);
  const saves = callsOf(spy, 'question.save');
  expect(saves[saves.length - 1]).toMatchObject({ workspace: 'ws-l', threads: [] });
  expect(callsOf(spy, 'question.release')).toEqual([
    { workspace: 'ws-l', threadId: draftId },
    { workspace: 'ws-l', threadId: draftId },
  ]);
  hook.unmount();
});

it('serializes saves in order, cleans up emptied drafts, and recovers after save error', async () => {
  const firstSave = deferred<Record<string, never>>();
  let saveCalls = 0;
  const savedSnapshots: Thread[][] = [];
  const spy = vi.spyOn(rpc, 'call').mockImplementation(async (method, params) => {
    if (method === 'question.load') return { workspace: 'ws-s', threads: [] };
    if (method === 'question.models') return { models: [] };
    if (method === 'question.save') {
      saveCalls++;
      savedSnapshots.push(params!.threads as Thread[]);
      if (saveCalls === 1) return firstSave.promise;
      if (saveCalls === 2) throw new Error('disk full');
      return {};
    }
    return {};
  });

  const hook = mountSession({ enabled: true });
  await act(async () => {
    await flushMicrotasks();
  });

  // Debounced draft edits coalesce
  act(() => {
    hook.current.patch({ draft: 'a' });
    hook.current.patch({ draft: 'ab' });
  });
  expect(saveCalls).toBe(0);

  await tick(250);
  expect(saveCalls).toBe(1);
  expect(savedSnapshots[0][0].draft).toBe('ab');

  // While save #1 is in flight, save #2 (intermediate) and save #3 (empty cleanup) happen.
  // Only the latest snapshot ([]) is queued behind save #1, strictly ordered after #1 settles.
  act(() => {
    hook.current.patch({ scope: 'selection' });
    hook.current.patch({ scope: 'library', draft: '' });
  });
  expect(saveCalls).toBe(1);

  await act(async () => {
    firstSave.resolve({});
    await flushMicrotasks();
  });
  expect(saveCalls).toBe(2);
  expect(savedSnapshots[1]).toEqual([]);
  expect(hook.current.notice).toBe('disk full');

  // Subsequent save still runs cleanly
  act(() => {
    hook.current.patch({ scope: 'note' });
  });
  await act(async () => {
    await flushMicrotasks();
  });
  expect(saveCalls).toBe(3);
  expect(savedSnapshots[2][0].scope).toBe('note');
  expect(callsOf(spy, 'question.save').every((p) => p.workspace === 'ws-s')).toBe(true);
  hook.unmount();
});

it('streams via short polling, enforces reasoning cap without sending it back, and validates limits', async () => {
  const longReasoningA = '思'.repeat(7990);
  const longReasoningB = '考'.repeat(50);
  const pollQueue = [
    {
      events: [
        { kind: 'window', text: '128000' },
        { kind: 'usage', text: '4200' },
        { kind: 'activity', text: '正在查阅正文' },
        { kind: 'summary', text: longReasoningA },
        { kind: 'summary', text: longReasoningB },
        { kind: 'tool', text: '查阅第一讲' },
        { kind: 'reference', text: 'n2#贝叶斯定理' },
        { kind: 'reference', text: 'n2#贝叶斯定理' },
        { kind: 'reference', text: 'missing#x' },
        { kind: 'title', text: '条件概率速解' },
        { kind: 'partial', text: '正在生成…' },
        { kind: 'unknown', text: 'ignored' },
      ],
      done: false,
    },
    {
      events: [{ kind: 'answer', text: '最终回答内容' }],
      done: true,
    },
  ];
  let startParams: Record<string, unknown> | undefined;
  const spy = vi.spyOn(rpc, 'call').mockImplementation(async (method, params) => {
    if (method === 'question.load') return { workspace: 'ws-p', threads: [] };
    if (method === 'question.models') return { models: [modelA] };
    if (method === 'question.start') {
      startParams = params;
      return {};
    }
    if (method === 'question.poll') return pollQueue.shift() ?? { events: [], done: true };
    return {};
  });

  const hook = mountSession({ enabled: true });
  await act(async () => {
    await flushMicrotasks();
  });

  // Rejects >4000 code points
  act(() => {
    hook.current.patch({ draft: 'x'.repeat(4001) });
  });
  act(() => {
    hook.current.send(modelA, 'high');
  });
  expect(hook.current.notice).toContain('4000');
  expect(startParams).toBeUndefined();

  // Send valid question
  act(() => {
    hook.current.patch({ draft: '解释条件概率', contextID: 'n2' });
  });
  act(() => {
    hook.current.send(modelA, 'high');
  });
  await act(async () => {
    await flushMicrotasks();
  });
  expect(hook.current.busy).toBe(true);
  expect(startParams).toMatchObject({
    workspace: 'ws-p',
    modelId: 'm1',
    effort: 'high',
  });
  const reqThread = startParams!.thread as Thread & { suggestTitle?: boolean };
  expect(reqThread.suggestTitle).toBe(true);
  expect(reqThread.noteID).toBe('n2');
  expect(reqThread.draft).toBe('');
  expect(reqThread.sources).toEqual([]);

  // First poll
  await tick(100);
  const mid = hook.current.current.turns[0];
  expect(hook.current.lastWindow).toBe(128000);
  expect(hook.current.usage).toBe(4200);
  expect(mid.answer).toBe('正在生成…');
  expect(mid.activity).toBeUndefined();
  expect(mid.tools).toEqual(['查阅第一讲']);
  expect(mid.reasoning).toHaveLength(8000);
  expect(mid.reasoning?.endsWith('\n\n' + '考'.repeat(8))).toBe(true);
  expect(mid.references).toHaveLength(1);
  expect(mid.references[0]).toMatchObject({ noteID: 'n2', title: '概率论 · 第二讲', heading: '贝叶斯定理' });

  // Second poll finishes and applies suggested title
  await tick(100);
  expect(hook.current.busy).toBe(false);
  expect(hook.current.current.title).toBe('条件概率速解');
  expect(hook.current.current.turns[0].answer).toBe('最终回答内容');

  // Follow-up turn must NOT send back reasoning or activity, and trims history to 65 turns
  act(() => {
    hook.current.patch({ draft: '继续展开' });
  });
  act(() => {
    hook.current.send(modelA, 'low');
  });
  await act(async () => {
    await flushMicrotasks();
  });
  const req2 = callsOf(spy, 'question.start')[1].thread as Thread & { suggestTitle?: boolean };
  expect(req2.suggestTitle).toBe(false);
  expect(req2.turns[0].reasoning).toBeUndefined();
  expect(req2.turns[0].activity).toBeUndefined();
  // Local turn still retains capped reasoning
  expect(hook.current.current.turns[0].reasoning).toHaveLength(8000);
  hook.unmount();
});

it('handles stop race during in-flight start and blocks late events from corrupting a new turn', async () => {
  const startOld = deferred<Record<string, never>>();
  const pollNew = [
    { events: [{ kind: 'activity', text: '正在查阅资料' }], done: false },
    { events: [{ kind: 'answer', text: '新回答' }], done: true },
  ];
  const oldTurn = makeTurn({ id: 'orig', question: '第一课', answer: '原回答' });
  const stoppedIds: string[] = [];

  const spy = vi.spyOn(rpc, 'call').mockImplementation(async (method, params) => {
    if (method === 'question.load') return { workspace: 'ws-r', threads: [makeThread({ id: 'th-old', turns: [oldTurn] })] };
    if (method === 'question.models') return { models: [modelA, modelB] };
    if (method === 'question.start') {
      if (callsOf(spy, 'question.start').length === 1) return startOld.promise;
      return {};
    }
    if (method === 'question.stop') {
      stoppedIds.push(String(params!.requestId));
      return {};
    }
    if (method === 'question.poll') {
      return pollNew.shift() ?? { events: [], done: true };
    }
    return {};
  });

  const hook = mountSession({ enabled: true });
  await act(async () => {
    await flushMicrotasks();
  });

  // Start retry, stop while question.start is still in flight
  act(() => {
    hook.current.send(modelA, '', true);
  });
  const oldReqId = String(callsOf(spy, 'question.start')[0].requestId);
  act(() => {
    hook.current.stop();
  });
  expect(hook.current.busy).toBe(false);
  expect(hook.current.current.turns).toEqual([oldTurn]);
  expect(hook.current.notice).toBe('已停止生成，已保留原回答。');
  expect(stoppedIds).toEqual([oldReqId]);

  // Late startOld resolves -> must stop oldReqId again and never poll it
  await act(async () => {
    startOld.resolve({});
    await flushMicrotasks();
  });
  expect(stoppedIds).toEqual([oldReqId, oldReqId]);
  expect(callsOf(spy, 'question.poll')).toHaveLength(0);

  // New question on a different thread must remain isolated
  act(() => {
    hook.current.create('n2');
    hook.current.patch({ draft: '第二课' });
  });
  act(() => {
    hook.current.send(modelB, '');
  });
  await tick(100);
  expect(hook.current.current.turns[0].activity).toBe('正在查阅资料');
  await tick(100);
  expect(hook.current.busy).toBe(false);
  expect(hook.current.current.turns.map((t) => t.answer)).toEqual(['新回答']);
  hook.unmount();
});

it('retains original favorite answer on failed retry autosave and preserves favorite on successful retry', async () => {
  const original = makeTurn({ id: 'fav', favorite: true, answer: '原回答', model: 'Model A' });
  const savedSnapshots: Thread[][] = [];
  let pollStep = 0;
  vi.spyOn(rpc, 'call').mockImplementation(async (method, params) => {
    if (method === 'question.load') return { workspace: 'ws-f', threads: [makeThread({ id: 'th-f', turns: [original] })] };
    if (method === 'question.models') return { models: [modelA, modelB] };
    if (method === 'question.save') {
      savedSnapshots.push(params!.threads as Thread[]);
      return {};
    }
    if (method === 'question.start') return {};
    if (method === 'question.poll') {
      pollStep++;
      if (pollStep === 1) return { events: [{ kind: 'partial', text: '残缺重试' }], done: false };
      if (pollStep === 2) return { events: [{ kind: 'error', text: '离线' }], done: true };
      return { events: [{ kind: 'answer', text: '新版回答' }], done: true };
    }
    return {};
  });

  const hook = mountSession({ enabled: true });
  await act(async () => {
    await flushMicrotasks();
  });

  // Failed retry with mid-stream draft edit & autosave
  act(() => {
    hook.current.send(modelB, '', true);
  });
  await tick(100);
  expect(hook.current.current.turns[0].answer).toBe('残缺重试');

  act(() => {
    hook.current.patch({ draft: '下一问' });
  });
  await tick(250);
  const lastSaved = savedSnapshots[savedSnapshots.length - 1][0];
  expect(lastSaved.draft).toBe('下一问');
  expect(lastSaved.turns).toEqual([original]);

  await tick(100);
  expect(hook.current.busy).toBe(false);
  expect(hook.current.current.turns).toEqual([original]);
  expect(hook.current.current.draft).toBe('下一问');
  expect(hook.current.notice).toBe('离线，已保留原回答。');

  // Successful retry preserves original favorite before new answer
  act(() => {
    hook.current.send(modelB, '', true);
  });
  await tick(100);
  expect(hook.current.busy).toBe(false);
  expect(hook.current.current.turns).toHaveLength(2);
  expect(hook.current.current.turns[0]).toEqual(original);
  expect(hook.current.current.turns[1].answer).toBe('新版回答');
  expect(hook.current.current.turns[1].model).toBe('Model B');
  hook.unmount();
});

it('preserves manual rename over suggested title and ignores stale refreshModels responses', async () => {
  const modelsOld = deferred<{ models: Model[] }>();
  const modelsNew = deferred<{ models: Model[] }>();
  let modelCalls = 0;

  vi.spyOn(rpc, 'call').mockImplementation(async (method) => {
    if (method === 'question.load') return { workspace: 'ws-m', threads: [] };
    if (method === 'question.models') {
      modelCalls++;
      if (modelCalls === 1) return { models: [modelA] };
      if (modelCalls === 2) return modelsOld.promise;
      return modelsNew.promise;
    }
    if (method === 'question.start') return {};
    if (method === 'question.poll') {
      return {
        events: [
          { kind: 'title', text: '建议标题' },
          { kind: 'answer', text: 'ok' },
        ],
        done: true,
      };
    }
    return {};
  });

  const hook = mountSession({ enabled: true });
  await act(async () => {
    await flushMicrotasks();
  });

  // Manual rename overrides suggested title
  act(() => {
    hook.current.patch({ draft: 'Explain this' });
  });
  act(() => {
    hook.current.send(modelA, '');
  });
  act(() => {
    hook.current.rename(hook.current.current.id, 'My title');
  });
  await tick(100);
  expect(hook.current.current.title).toBe('My title');

  // Out-of-order refreshModels responses keep only latest
  act(() => {
    hook.current.refreshModels();
    hook.current.refreshModels();
  });
  await act(async () => {
    modelsNew.resolve({ models: [modelB] });
    await flushMicrotasks();
    modelsOld.resolve({ models: [modelA] });
    await flushMicrotasks();
  });
  expect(hook.current.models).toEqual([modelB]);
  hook.unmount();
});

it('blocks late in-flight poll events after stop and preserves mid-stream favorite toggle', async () => {
  const pollOld = deferred<{ events: Array<{ kind: string; text: string }>; done: boolean }>();
  let pollNewStep = 0;
  let oldReqId = '';
  const spy = vi.spyOn(rpc, 'call').mockImplementation(async (method, params) => {
    if (method === 'question.load') return { workspace: 'ws-lp', threads: [] };
    if (method === 'question.models') return { models: [modelA, modelB] };
    if (method === 'question.start') return {};
    if (method === 'question.stop') return {};
    if (method === 'question.poll') {
      if (params!.requestId === oldReqId) return pollOld.promise;
      pollNewStep++;
      if (pollNewStep === 1) return { events: [{ kind: 'partial', text: '进行中' }], done: false };
      return { events: [{ kind: 'answer', text: '新回答' }], done: true };
    }
    return {};
  });

  const hook = mountSession({ enabled: true });
  await act(async () => {
    await flushMicrotasks();
  });

  // Start old request and leave its poll in flight
  act(() => {
    hook.current.patch({ draft: '旧问题' });
  });
  act(() => {
    hook.current.send(modelA, '');
  });
  oldReqId = String(callsOf(spy, 'question.start')[0].requestId);
  await tick(100);
  expect(callsOf(spy, 'question.poll')).toHaveLength(1);

  // Stop while pollOld is still unresolved, then start a fresh request
  act(() => {
    hook.current.stop();
    hook.current.create('n2');
    hook.current.patch({ draft: '新问题' });
  });
  act(() => {
    hook.current.send(modelB, '');
  });
  await tick(100);
  const newTurnId = hook.current.current.turns[0].id;
  act(() => {
    hook.current.favorite(newTurnId);
  });

  // Late pollOld resolves with an answer — must be completely ignored
  await act(async () => {
    pollOld.resolve({ events: [{ kind: 'answer', text: '迟到的回答' }], done: true });
    await flushMicrotasks();
  });
  expect(hook.current.busy).toBe(true);
  expect(hook.current.current.turns[0].answer).toBe('进行中');
  expect(hook.current.current.turns[0].favorite).toBe(true);

  await tick(100);
  expect(hook.current.busy).toBe(false);
  expect(hook.current.current.turns[0].answer).toBe('新回答');
  expect(hook.current.current.turns[0].favorite).toBe(true);
  hook.unmount();
});

it('trims request history to 65 turns and handles empty answer or incomplete stream', async () => {
  const manyTurns = Array.from({ length: 70 }, (_, i) =>
    makeTurn({ id: `t-${i}`, question: `q-${i}`, answer: `a-${i}`, reasoning: 'r', activity: 'x' })
  );
  let pollMode: 'empty' | 'done' | 'reject' = 'empty';
  const spy = vi.spyOn(rpc, 'call').mockImplementation(async (method) => {
    if (method === 'question.load') {
      return { workspace: 'ws-h', threads: [makeThread({ id: 'th-h', turns: manyTurns })] };
    }
    if (method === 'question.models') return { models: [modelA] };
    if (method === 'question.start') return {};
    if (method === 'question.poll') {
      if (pollMode === 'empty') return { events: [{ kind: 'answer', text: '   ' }], done: true };
      if (pollMode === 'done') return { events: [{ kind: 'partial', text: 'cut' }], done: true };
      throw new Error('network down');
    }
    return {};
  });

  const hook = mountSession({ enabled: true });
  await act(async () => {
    await flushMicrotasks();
  });

  act(() => {
    hook.current.patch({ draft: 'latest' });
  });
  act(() => {
    hook.current.send(modelA, '');
  });
  const reqThread = callsOf(spy, 'question.start')[0].thread as Thread;
  expect(reqThread.turns).toHaveLength(65);
  expect(reqThread.turns[0].id).toBe('t-6');
  expect(reqThread.turns[0].reasoning).toBeUndefined();
  expect(reqThread.turns[0].activity).toBeUndefined();
  await tick(100);
  expect(hook.current.busy).toBe(false);
  expect(hook.current.current.turns.at(-1)?.error).toBe('服务未返回回答');

  pollMode = 'done';
  act(() => {
    hook.current.patch({ draft: 'second' });
  });
  act(() => {
    hook.current.send(modelA, '');
  });
  await tick(100);
  expect(hook.current.current.turns.at(-1)?.error).toBe('生成中断，请检查本机服务后重试');

  pollMode = 'reject';
  act(() => {
    hook.current.patch({ draft: 'third' });
  });
  act(() => {
    hook.current.send(modelA, '');
  });
  await tick(100);
  expect(hook.current.current.turns.at(-1)?.error).toBe('生成中断，请检查本机服务后重试');
  hook.unmount();
});

it('stops active generation and flushes interrupted snapshot on unmount', async () => {
  const spy = vi.spyOn(rpc, 'call').mockImplementation(async (method) => {
    if (method === 'question.load') return { workspace: 'ws-u', threads: [] };
    if (method === 'question.models') return { models: [modelA] };
    if (method === 'question.start') return {};
    if (method === 'question.poll') return { events: [{ kind: 'partial', text: 'half' }], done: false };
    return {};
  });

  const hook = mountSession({ enabled: true });
  await act(async () => {
    await flushMicrotasks();
  });

  act(() => {
    hook.current.patch({ draft: '问题' });
  });
  act(() => {
    hook.current.send(modelA, '');
  });
  await tick(100);

  const reqId = String(callsOf(spy, 'question.start')[0].requestId);
  hook.unmount();
  await act(async () => {
    await flushMicrotasks();
  });

  expect(callsOf(spy, 'question.stop')).toEqual([{ workspace: 'ws-u', requestId: reqId }]);
  const saves = callsOf(spy, 'question.save');
  const lastThreads = saves[saves.length - 1].threads as Thread[];
  expect(lastThreads[0].turns[0].error).toBe('生成中断');
});

it('preserves active conversation when switching notes while open, allows context switch, and restores on reopen', async () => {
  const t1 = makeThread({ id: 'th-n1', noteID: 'n1', draft: '第一讲问题', updated: 2000 });
  const t2 = makeThread({ id: 'th-n2', noteID: 'n2', draft: '第二讲问题', updated: 1000 });
  const spy = vi.spyOn(rpc, 'call').mockImplementation(async (method) => {
    if (method === 'question.load') return { workspace: 'ws-nav', threads: [t1, t2] };
    if (method === 'question.models') return { models: [modelA] };
    if (method === 'question.start') return {};
    if (method === 'question.poll') return { events: [{ kind: 'answer', text: 'ok' }], done: true };
    return {};
  });

  const hook = mountSession({ noteID: 'n1', enabled: true });
  await act(async () => {
    await flushMicrotasks();
  });
  expect(hook.current.current.id).toBe('th-n1');

  // Switching note while panel is open MUST preserve the active conversation
  hook.rerender({ noteID: 'n2', notes, enabled: true });
  await act(async () => {
    await flushMicrotasks();
  });
  expect(hook.current.current.id).toBe('th-n1');
  expect(hook.current.current.contextID).toBeUndefined();

  // Explicit context switch updates contextID and sends with the new note context
  act(() => {
    hook.current.patch({ contextID: 'n2' });
  });
  act(() => {
    hook.current.send(modelA, '');
  });
  await tick(100);
  const reqThread = callsOf(spy, 'question.start')[0].thread as Thread;
  expect(reqThread.noteID).toBe('n2');
  expect(hook.current.current.turns[0].origin).toBe('n2');

  // Debounced draft flushes when closing the panel
  act(() => {
    hook.current.patch({ draft: '待保存草稿' });
  });
  const savesBeforeClose = callsOf(spy, 'question.save').length;
  hook.rerender({ noteID: 'n2', notes, enabled: false });
  await act(async () => {
    await flushMicrotasks();
  });
  expect(callsOf(spy, 'question.save').length).toBe(savesBeforeClose + 1);
  expect((callsOf(spy, 'question.save').at(-1)!.threads as Thread[])[0].draft).toBe('待保存草稿');

  // Reopening on n2 restores n2's thread; closing and reopening on a new note creates a fresh thread
  hook.rerender({ noteID: 'n2', notes, enabled: true });
  await act(async () => {
    await flushMicrotasks();
  });
  expect(hook.current.current.id).toBe('th-n2');

  // Quote received while closed attaches to the newly restored note when reopened
  hook.rerender({ noteID: 'n2', notes, enabled: false });
  hook.rerender({ noteID: 'n1', notes, enabled: false });
  act(() => {
    hook.current.attach(makeSource({ id: 'q-reopen', noteID: 'n1', quote: '来自第一讲的新引用' }));
  });
  hook.rerender({ noteID: 'n1', notes, enabled: true });
  await act(async () => {
    await flushMicrotasks();
  });
  expect(hook.current.current.id).toBe('th-n1');
  expect(hook.current.current.sources.map((s) => s.id)).toEqual(['q-reopen']);
  hook.unmount();
});

it('attaches sources queued before async load completes to the latest noteID', async () => {
  const load = deferred<{ workspace: string; threads: Thread[] }>();
  vi.spyOn(rpc, 'call').mockImplementation(async (method) => {
    if (method === 'question.load') return load.promise;
    if (method === 'question.models') return { models: [] };
    return {};
  });

  const hook = mountSession({ noteID: 'n1', enabled: true });
  act(() => {
    hook.current.attach(makeSource({ id: 'early', noteID: 'n2', quote: '早到的引用' }));
  });
  hook.rerender({ noteID: 'n2', notes, enabled: true });

  await act(async () => {
    load.resolve({
      workspace: 'ws-q',
      threads: [
        makeThread({ id: 'th-1', noteID: 'n1', draft: 'a' }),
        makeThread({ id: 'th-2', noteID: 'n2', draft: 'b' }),
      ],
    });
    await flushMicrotasks();
  });

  expect(hook.current.current.id).toBe('th-2');
  expect(hook.current.current.sources.map((s) => s.id)).toEqual(['early']);
  hook.unmount();
});

it('holds sources queued before load finishes when noteID is initially empty until a note arrives', async () => {
  const load = deferred<{ workspace: string; threads: Thread[] }>();
  vi.spyOn(rpc, 'call').mockImplementation(async (method) => {
    if (method === 'question.load') return load.promise;
    if (method === 'question.models') return { models: [] };
    return {};
  });

  const hook = mountSession({ noteID: '', enabled: true });
  act(() => {
    hook.current.attach(makeSource({ id: 'held', noteID: 'n1', quote: '延迟引用' }));
  });
  await act(async () => {
    load.resolve({ workspace: 'ws-empty', threads: [makeThread({ id: 'th-1', noteID: 'n1', draft: 'saved' })] });
    await flushMicrotasks();
  });
  expect(hook.current.current.noteID).toBe('');

  hook.rerender({ noteID: 'n1', notes, enabled: true });
  await act(async () => {
    await flushMicrotasks();
  });
  expect(hook.current.current.id).toBe('th-1');
  expect(hook.current.current.sources.map((s) => s.id)).toEqual(['held']);
  hook.unmount();
});

it('sends web toggle independently for all models', async () => {
  const spy = vi.spyOn(rpc, 'call').mockImplementation(async (method) => {
    if (method === 'question.load') return { workspace: 'ws-w', threads: [] };
    if (method === 'question.models') return { models: [modelA, modelB] };
    if (method === 'question.start') return {};
    if (method === 'question.poll') return { events: [{ kind: 'answer', text: 'ok' }], done: true };
    return {};
  });

  const hook = mountSession({ enabled: true });
  await act(async () => {
    await flushMicrotasks();
  });

  // Independent from scope=selection
  act(() => {
    hook.current.patch({ scope: 'selection', web: true, draft: 'codex web on' });
  });
  act(() => {
    hook.current.send(modelA, 'low');
  });
  await tick(100);
  expect((callsOf(spy, 'question.start')[0].thread as Thread).web).toBe(true);

  // Non-Codex model also transmits web: true when enabled
  act(() => {
    hook.current.patch({ draft: 'claude turn' });
  });
  act(() => {
    hook.current.send(modelB, '');
  });
  await tick(100);
  expect((callsOf(spy, 'question.start')[1].thread as Thread).web).toBe(true);
  expect(hook.current.current.web).toBe(true);

  // Web disabled sends web: false
  act(() => {
    hook.current.patch({ web: false, draft: 'codex web off' });
  });
  act(() => {
    hook.current.send(modelA, 'low');
  });
  await tick(100);
  expect((callsOf(spy, 'question.start')[2].thread as Thread).web).toBe(false);

  // Empty model id is refused
  const startsBefore = callsOf(spy, 'question.start').length;
  act(() => {
    hook.current.patch({ draft: 'no model' });
  });
  act(() => {
    hook.current.send({ ...modelA, id: '' }, '');
  });
  expect(callsOf(spy, 'question.start')).toHaveLength(startsBefore);
  hook.unmount();
});

it('blocks saves before load and preserves local state when backend reports a save conflict', async () => {
  const conflictMsg = '对话文件已被更改，未覆盖磁盘记录。';
  let saveAttempt = 0;
  const spy = vi.spyOn(rpc, 'call').mockImplementation(async (method) => {
    if (method === 'question.load') return { workspace: 'ws-c', threads: [] };
    if (method === 'question.models') return { models: [] };
    if (method === 'question.save') {
      saveAttempt++;
      if (saveAttempt === 1) throw new Error(conflictMsg);
      return {};
    }
    return {};
  });

  const hook = mountSession({ enabled: false });
  act(() => {
    hook.current.patch({ draft: '离线草稿' });
  });
  expect(callsOf(spy, 'question.save')).toHaveLength(0);

  hook.rerender({ noteID: 'n1', notes, enabled: true });
  await act(async () => {
    await flushMicrotasks();
  });

  act(() => {
    hook.current.patch({ scope: 'note', draft: '未保存的新内容' });
  });
  await act(async () => {
    await flushMicrotasks();
  });
  expect(hook.current.notice).toBe(conflictMsg);
  expect(hook.current.current.draft).toBe('未保存的新内容');
  expect(hook.current.current.scope).toBe('note');

  // Queue stays usable after conflict error
  act(() => {
    hook.current.patch({ scope: 'course' });
  });
  await act(async () => {
    await flushMicrotasks();
  });
  expect(saveAttempt).toBe(2);
  hook.unmount();
});

it('handles nativeSession checkpoints, retry flag, stream metadata, and strips output metadata on input', async () => {
  let pollStep = 0;
  const savedSnapshots: Thread[][] = [];
  const spy = vi.spyOn(rpc, 'call').mockImplementation(async (method, params) => {
    if (method === 'question.load') {
      return {
        workspace: 'ws-ns',
        threads: [
          makeThread({
            id: 'th-ns',
            nativeSession: 'ckpt-0',
            turns: [
              makeTurn({
                id: 'old-t',
                elapsedMS: 500,
                contextNotes: ['旧笔记'],
                reused: true,
                cachedTokens: 42,
                webSources: ['https://example.com/old'],
              }),
            ],
          }),
        ],
      };
    }
    if (method === 'question.models') return { models: [modelA] };
    if (method === 'question.save') {
      savedSnapshots.push(params!.threads as Thread[]);
      return {};
    }
    if (method === 'question.start') return {};
    if (method === 'question.poll') {
      pollStep++;
      if (pollStep === 1) {
        return {
          events: [
            { kind: 'reused', text: '1' },
            { kind: 'cache', text: '100' },
            { kind: 'cache', text: '50' },
            { kind: 'cache', text: '-1' },
            { kind: 'cache', text: '100000001' },
            { kind: 'cache', text: 'bad' },
            { kind: 'context', text: '第一讲' },
            { kind: 'context', text: '第二讲' },
            { kind: 'webSource', text: 'https://example.com/a' },
            { kind: 'webSource', text: 'http://example.com/insecure' },
            { kind: 'webSource', text: 'https://user@example.com/auth' },
            { kind: 'webSource', text: 'not-a-url' },
            { kind: 'checkpoint', text: 'ckpt-1' },
          ],
          done: false,
        };
      }
      if (pollStep === 2) return { events: [{ kind: 'answer', text: '新回答' }], done: true };
      if (pollStep === 3) {
        return { events: [{ kind: 'checkpoint', text: 'ckpt-ignored' }, { kind: 'error', text: '失败' }], done: true };
      }
      return { events: [{ kind: 'answer', text: '重试回答' }], done: true };
    }
    return {};
  });

  const hook = mountSession({ enabled: true });
  await act(async () => {
    await flushMicrotasks();
  });
  expect(hook.current.current.nativeSession).toBe('ckpt-0');

  // Normal follow-up sends previous checkpoint, clears current checkpoint before save, strips metadata
  act(() => {
    hook.current.patch({ draft: '追问' });
  });
  act(() => {
    hook.current.send(modelA, 'low');
  });
  await act(async () => {
    await flushMicrotasks();
  });
  const start0 = callsOf(spy, 'question.start')[0];
  expect(start0.retry).toBe(false);
  const req0 = start0.thread as Thread;
  expect(req0.nativeSession).toBe('ckpt-0');
  expect(savedSnapshots.at(-1)![0].nativeSession).toBeUndefined();
  expect(req0.turns[0].elapsedMS).toBeUndefined();
  expect(req0.turns[0].contextNotes).toBeUndefined();
  expect(req0.turns[0].reused).toBeUndefined();
  expect(req0.turns[0].cachedTokens).toBeUndefined();
  expect(req0.turns[0].webSources).toBeUndefined();

  await tick(100);
  const mid = hook.current.current.turns[1];
  expect(mid.reused).toBe(true);
  expect(mid.cachedTokens).toBe(150);
  expect(mid.contextNotes).toEqual(['第一讲', '第二讲']);
  expect(mid.webSources).toEqual(['https://example.com/a']);
  expect(hook.current.current.nativeSession).toBeUndefined();

  await tick(100);
  expect(hook.current.current.nativeSession).toBe('ckpt-1');
  expect(hook.current.current.turns[1].elapsedMS).toBeGreaterThanOrEqual(200);

  // Failed retry clears checkpoint before persistence, passes retry: true, omits nativeSession, discards new checkpoint
  act(() => {
    hook.current.send(modelA, 'low', true);
  });
  await act(async () => {
    await flushMicrotasks();
  });
  const start1 = callsOf(spy, 'question.start')[1];
  expect(start1.retry).toBe(true);
  expect((start1.thread as Thread).nativeSession).toBeUndefined();
  expect(savedSnapshots.at(-1)![0].nativeSession).toBeUndefined();
  expect(hook.current.current.nativeSession).toBeUndefined();

  await tick(100);
  expect(hook.current.current.nativeSession).toBeUndefined();
  expect(hook.current.current.turns[1].answer).toBe('新回答');
  hook.unmount();
});

it('dedups reply sources by replyID and replyBlock and releases inactive threads on archive/remove', async () => {
  const th1 = makeThread({ id: 'th-1', noteID: 'n1', draft: 'one', updated: 2000 });
  const th2 = makeThread({ id: 'th-2', noteID: 'n2', draft: 'two', updated: 1000 });
  const spy = vi.spyOn(rpc, 'call').mockImplementation(async (method) => {
    if (method === 'question.load') return { workspace: 'ws-rel', threads: [th1, th2] };
    if (method === 'question.models') return { models: [] };
    return {};
  });

  const hook = mountSession({ noteID: 'n1', enabled: true });
  await act(async () => {
    await flushMicrotasks();
  });

  act(() => {
    hook.current.attach(makeSource({ id: 'r1', noteID: '', title: 'AI 回答', heading: '', quote: '同句', replyID: 't1', replyBlock: 0 }));
    hook.current.attach(makeSource({ id: 'r2', noteID: '', title: 'AI 回答', heading: '', quote: '同句', replyID: 't1', replyBlock: 0 }));
    hook.current.attach(makeSource({ id: 'r3', noteID: '', title: 'AI 回答', heading: '', quote: '同句', replyID: 't1', replyBlock: 1 }));
    hook.current.attach(makeSource({ id: 'r4', noteID: '', title: 'AI 回答', heading: '', quote: '同句', replyID: 't2', replyBlock: 0 }));
  });
  expect(hook.current.current.sources.map((s) => s.id)).toEqual(['r1', 'r3', 'r4']);

  // Non-existent thread does not emit release
  act(() => {
    hook.current.archive('missing', true);
    hook.current.remove('missing');
  });
  expect(callsOf(spy, 'question.release')).toEqual([]);

  // Archive other emits release; unarchive does not; remove other emits release
  act(() => {
    hook.current.archive('th-2', true);
    hook.current.archive('th-2', false);
    hook.current.remove('th-2');
  });
  expect(callsOf(spy, 'question.release')).toEqual([
    { workspace: 'ws-rel', threadId: 'th-2' },
    { workspace: 'ws-rel', threadId: 'th-2' },
  ]);
  hook.unmount();
});

it('sanitizes invalid persisted nativeSession and turn metadata arrays on load', async () => {
  vi.spyOn(rpc, 'call').mockImplementation(async (method) => {
    if (method === 'question.load') {
      return {
        workspace: 'ws-norm',
        threads: [
          {
            ...makeThread({ id: 'th-bad', draft: 'ok' }),
            nativeSession: '',
            turns: [
              {
                ...makeTurn(),
                contextNotes: 'bad' as unknown as string[],
                webSources: 123 as unknown as string[],
              },
            ],
          },
        ],
      };
    }
    if (method === 'question.models') return { models: [] };
    return {};
  });

  const hook = mountSession({ enabled: true });
  await act(async () => {
    await flushMicrotasks();
  });
  expect(hook.current.current.nativeSession).toBeUndefined();
  expect(hook.current.current.turns[0].contextNotes).toBeUndefined();
  expect(hook.current.current.turns[0].webSources).toBeUndefined();
  hook.unmount();
});
