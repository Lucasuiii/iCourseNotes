import { act, createRef } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { QuestionBridge, ReaderFrameHandle } from '../components/ReaderFrame';
import { rpc } from '../lib/ipc';
import type { NoteMeta } from '../lib/types';
import type { Model, Thread, Turn } from './types';
import { useReaderQuestions } from './useReaderQuestions';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const WORKSPACE_TOKEN = 'ws-opaque-test-token';

const NOTES: NoteMeta[] = [
  {
    id: 'data:123',
    source: 'remote',
    course_id: 'c1',
    course_title: '线性代数',
    term: '2026 秋',
    title: '特征值',
    lecture_date: '2026-10-08',
    sub_id: '123',
  },
  {
    id: 'data:456',
    source: 'remote',
    course_id: 'c1',
    course_title: '线性代数',
    term: '2026 秋',
    title: '矩阵分解',
    lecture_date: '2026-10-15',
    sub_id: '456',
  },
];

const MODELS: Model[] = [
  {
    id: 'model-codex',
    label: 'Codex Test',
    kind: 'codex',
    model: 'codex-test',
    efforts: ['low', 'high'],
  },
];

function makeTurn(overrides: Partial<Turn> = {}): Turn {
  return {
    id: 'turn-1',
    question: '特征值的几何意义是什么？',
    sources: [],
    model: 'Codex Test',
    answer: '线性变换下只发生伸缩而不改变方向的向量对应的伸缩倍数。',
    tools: [],
    references: [],
    favorite: false,
    origin: 'data:123',
    ...overrides,
  };
}

function makeThread(overrides: Partial<Thread> = {}): Thread {
  return {
    id: 'thread-1',
    noteID: 'data:123',
    title: '新对话',
    updated: 1700000000000,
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

interface MockChatWindow {
  update: ReturnType<typeof vi.fn>;
  setTheme: ReturnType<typeof vi.fn>;
  revealReply: ReturnType<typeof vi.fn>;
  document: { documentElement: { dataset: Record<string, string> } };
  webkit?: {
    messageHandlers?: {
      chat?: {
        postMessage: (msg: Record<string, unknown>) => void;
      };
    };
  };
}

interface HarnessOptions {
  active?: NoteMeta | null;
  dark?: boolean;
  notes?: NoteMeta[];
}

interface PollPayload {
  events: Array<{ kind: string; text: string }>;
  done: boolean;
}

interface StartCall {
  workspace: string;
  requestId: string;
  thread: Thread & { suggestTitle?: boolean };
  modelId: string;
  effort: string;
}

function createMockChatWindow(): MockChatWindow {
  return {
    update: vi.fn(),
    setTheme: vi.fn(),
    revealReply: vi.fn(),
    document: { documentElement: { dataset: {} } },
  };
}

function lastTurnFromIframe(win: MockChatWindow): Turn | null {
  const calls = win.update.mock.calls;
  if (!calls.length) return null;
  const raw = JSON.parse(String(calls[calls.length - 1][0])) as Turn | Turn[];
  if (Array.isArray(raw)) return raw[raw.length - 1] ?? null;
  return raw;
}

function lastBusyFromIframe(win: MockChatWindow): boolean | null {
  const calls = win.update.mock.calls;
  if (!calls.length) return null;
  return Boolean(calls[calls.length - 1][1]);
}

function setTextareaValue(el: HTMLTextAreaElement, value: string): void {
  const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')?.set;
  setter?.call(el, value);
  el.dispatchEvent(new Event('input', { bubbles: true }));
}

function click(el: Element): void {
  el.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
}

async function flush(rounds = 6): Promise<void> {
  for (let i = 0; i < rounds; i += 1) {
    await Promise.resolve();
  }
}

async function tick(ms: number): Promise<void> {
  await act(async () => {
    vi.advanceTimersByTime(ms);
    await flush();
  });
}

describe('useReaderQuestions integration', () => {
  let container: HTMLDivElement;
  let root: Root;
  let jump: ReturnType<typeof vi.fn>;
  let notify: ReturnType<typeof vi.fn>;
  let draftAnswer: ReturnType<typeof vi.fn>;
  let openLocation: ReturnType<typeof vi.fn>;
  let latestBridge!: QuestionBridge;
  let latestToggle!: () => void;
  let rpcSpy: { mockRestore(): void };

  let loadedThreads: Thread[];
  let savedSnapshots: Array<{ workspace: string; threads: Thread[] }>;
  let startedCalls: StartCall[];
  let stoppedCalls: Array<{ workspace: string; requestId: string }>;
  let pollQueue: PollPayload[];
  let loadCount: number;

  function mount(initial: HarnessOptions = {}) {
    const readerRef = createRef<ReaderFrameHandle | null>();
    (readerRef as { current: ReaderFrameHandle | null }).current = {
      toggleToc: vi.fn(),
      toggleAnnotationsSummary: vi.fn(),
      closeAnnotationsSummary: vi.fn(),
      toggleAnnotationsVisible: vi.fn(() => false),
      openLocation,
      receiveRelatedResults: vi.fn(),
      respondRelatedLookup: vi.fn(),
      resetRetrievalIndex: vi.fn(),
      currentPosition: vi.fn(() => null),
      draftAnswer,
    };

    function Harness({ active, dark, notes }: Required<HarnessOptions>) {
      const { bridge, dock, toggle } = useReaderQuestions({
        notes,
        active,
        reader: readerRef,
        dark,
        jump,
        notify,
      });
      latestBridge = bridge;
      latestToggle = toggle;
      return <div data-testid="harness">{dock}</div>;
    }

    const render = (opts: HarnessOptions = {}) => {
      act(() => {
        root.render(
          <Harness
            active={opts.active === undefined ? NOTES[0] : opts.active}
            dark={opts.dark ?? false}
            notes={opts.notes ?? NOTES}
          />
        );
      });
    };

    render(initial);

    const attachIframe = (): MockChatWindow => {
      const iframe = container.querySelector('iframe.question-transcript') as HTMLIFrameElement | null;
      if (!iframe) throw new Error('Expected transcript iframe to be rendered');
      const win = createMockChatWindow();
      Object.defineProperty(iframe, 'contentWindow', { value: win, configurable: true });
      act(() => {
        iframe.dispatchEvent(new Event('load'));
      });
      return win;
    };

    const postFromIframe = (win: MockChatWindow, msg: Record<string, unknown>) => {
      act(() => {
        win.webkit?.messageHandlers?.chat?.postMessage(msg);
      });
    };

    return { render, attachIframe, postFromIframe };
  }

  beforeEach(() => {
    vi.useFakeTimers();
    localStorage.clear();
    container = document.createElement('div');
    document.body.appendChild(container);
    root = createRoot(container);

    jump = vi.fn();
    notify = vi.fn();
    draftAnswer = vi.fn(() => true);
    openLocation = vi.fn();

    loadedThreads = [];
    savedSnapshots = [];
    startedCalls = [];
    stoppedCalls = [];
    pollQueue = [];
    loadCount = 0;

    rpcSpy = vi.spyOn(rpc, 'call').mockImplementation(async (method, params = {}) => {
      switch (method) {
        case 'question.load':
          loadCount += 1;
          return { workspace: WORKSPACE_TOKEN, threads: loadedThreads };
        case 'question.models':
          expect(params.workspace).toBe(WORKSPACE_TOKEN);
          return { models: MODELS };
        case 'question.save':
          expect(params.workspace).toBe(WORKSPACE_TOKEN);
          savedSnapshots.push(params as { workspace: string; threads: Thread[] });
          return {};
        case 'question.start':
          expect(params.workspace).toBe(WORKSPACE_TOKEN);
          startedCalls.push(params as unknown as StartCall);
          return {};
        case 'question.poll':
          expect(params.workspace).toBe(WORKSPACE_TOKEN);
          return pollQueue.shift() ?? { events: [], done: false };
        case 'question.stop':
          expect(params.workspace).toBe(WORKSPACE_TOKEN);
          stoppedCalls.push(params as { workspace: string; requestId: string });
          return {};
        default:
          throw new Error(`Unexpected RPC method: ${method}`);
      }
    });
  });

  afterEach(() => {
    act(() => {
      root.unmount();
    });
    container.remove();
    rpcSpy.mockRestore();
    vi.useRealTimers();
    localStorage.clear();
  });

  it('opens a closed panel on explicit selection quote, attaches it after load, focuses composer, and ignores copied quotes while closed', async () => {
    const { attachIframe } = mount();

    expect(latestBridge.open).toBe(false);
    expect(latestBridge.copy).toBe(true);
    expect(container.querySelector('.question-dock')).toBeNull();
    expect(loadCount).toBe(0);

    // Copied quote while closed must not open or trigger load.
    act(() => {
      latestBridge.receive({
        type: 'questionQuote',
        readerID: 'data:123',
        copied: true,
        quote: '忽略的复制内容',
        heading: '定义',
      });
    });
    expect(latestBridge.open).toBe(false);
    expect(loadCount).toBe(0);

    // Wrong readerID or blank quote must be ignored.
    act(() => {
      latestBridge.receive({
        type: 'questionQuote',
        readerID: 'data:456',
        copied: false,
        quote: '错笔记引用',
        heading: '定义',
      });
      latestBridge.receive({
        type: 'questionQuote',
        readerID: 'data:123',
        copied: false,
        quote: '   ',
        heading: '定义',
      });
    });
    expect(latestBridge.open).toBe(false);
    expect(loadCount).toBe(0);

    // Explicit ask-selection quote opens the dock and attaches after async load.
    const anchor = JSON.stringify({ block: 2, quote: '$Av = \\lambda v$' });
    act(() => {
      latestBridge.receive({
        type: 'questionQuote',
        readerID: 'data:123',
        copied: false,
        quote: '$Av = \\lambda v$',
        heading: '特征值定义',
        anchor,
      });
    });
    await act(async () => {
      await flush();
    });

    expect(latestBridge.open).toBe(true);
    expect(loadCount).toBe(1);
    expect(container.querySelector('.question-dock')).not.toBeNull();

    attachIframe();

    const chip = container.querySelector('.sq-source-jump');
    expect(chip?.textContent).toBe('$Av = \\lambda v$');

    const textarea = container.querySelector('textarea.sq-input') as HTMLTextAreaElement;
    expect(document.activeElement).toBe(textarea);

    expect(savedSnapshots.length).toBeGreaterThanOrEqual(1);
    const saved = savedSnapshots[savedSnapshots.length - 1].threads[0];
    expect(saved.noteID).toBe('data:123');
    expect(saved.sources).toHaveLength(1);
    expect(saved.sources[0]).toMatchObject({
      noteID: 'data:123',
      title: '特征值',
      quote: '$Av = \\lambda v$',
      heading: '特征值定义',
      anchor,
    });

    // Closing via header button hides the dock.
    const closeBtn = container.querySelector('button[aria-label="关闭随读提问"]') as HTMLButtonElement;
    act(() => {
      click(closeBtn);
    });
    expect(latestBridge.open).toBe(false);
    expect(container.querySelector('.question-dock')).toBeNull();
  });

  it('toggles copy auto-attach via settings popover and persists to localStorage', async () => {
    const { attachIframe } = mount();

    act(() => {
      latestToggle();
    });
    await act(async () => {
      await flush();
    });
    attachIframe();

    expect(latestBridge.copy).toBe(true);

    // Copied quote attaches when panel is open and copy switch is on.
    act(() => {
      latestBridge.receive({
        type: 'questionQuote',
        readerID: 'data:123',
        copied: true,
        quote: '自动复制引用一',
        heading: '定义',
      });
    });
    expect(container.querySelectorAll('.sq-source-chip')).toHaveLength(1);

    // Toggle copy off inside Model & Settings popover.
    const settingsBtn = container.querySelector('button[aria-label="模型与设置"]') as HTMLButtonElement;
    act(() => {
      click(settingsBtn);
    });
    const copyCheckbox = container.querySelector('.sq-switch-row input[type="checkbox"]') as HTMLInputElement;
    expect(copyCheckbox.checked).toBe(true);
    act(() => {
      click(copyCheckbox);
    });

    expect(latestBridge.copy).toBe(false);
    expect(localStorage.getItem('questionCopy')).toBe('off');

    // Copied quote is now ignored while explicit quote still attaches.
    act(() => {
      latestBridge.receive({
        type: 'questionQuote',
        readerID: 'data:123',
        copied: true,
        quote: '应被忽略的引用',
        heading: '定义',
      });
    });
    expect(container.querySelectorAll('.sq-source-chip')).toHaveLength(1);

    act(() => {
      latestBridge.receive({
        type: 'questionQuote',
        readerID: 'data:123',
        copied: false,
        quote: '手动引用二',
        heading: '性质',
      });
    });
    expect(container.querySelectorAll('.sq-source-chip')).toHaveLength(2);

    // Toggle copy back on.
    act(() => {
      click(copyCheckbox);
    });
    expect(latestBridge.copy).toBe(true);
    expect(localStorage.getItem('questionCopy')).toBe('on');

    // Remount honors persisted "off" setting.
    act(() => {
      root.unmount();
    });
    localStorage.setItem('questionCopy', 'off');
    root = createRoot(container);
    mount();
    expect(latestBridge.copy).toBe(false);
  });

  it('tracks active outline section, jumps to headings and attached quotes, and clears outline when switching notes', async () => {
    const { render, attachIframe } = mount();

    act(() => {
      latestToggle();
    });
    await act(async () => {
      await flush();
    });
    attachIframe();

    // Wrong readerID outline & section are ignored.
    act(() => {
      latestBridge.receive({
        type: 'questionOutline',
        readerID: 'data:456',
        items: [{ id: 'sec-x', title: '错误章节', level: 2, preview: '' }],
      });
      latestBridge.receive({
        type: 'questionSection',
        readerID: 'data:456',
        id: 'sec-x',
      });
    });
    expect(container.querySelector('.sq-outline')).toBeNull();

    // Valid outline & active section update rail state.
    act(() => {
      latestBridge.receive({
        type: 'questionOutline',
        readerID: 'data:123',
        items: [
          { id: 'sec-0', title: '特征向量定义', level: 2, preview: '基本定义' },
          { id: 'sec-1', title: '特征多项式', level: 2, preview: '计算方法' },
          { id: 'sec-2', title: '特征多项式', level: 2, preview: '第二处重复标题' },
        ],
      });
      latestBridge.receive({
        type: 'questionSection',
        readerID: 'data:123',
        id: 'sec-1',
      });
    });

    const ticks = container.querySelectorAll('button.sq-outline-tick') as NodeListOf<HTMLButtonElement>;
    const tick0 = ticks[0];
    const tick1 = ticks[1];
    const tick2 = ticks[2];
    expect(tick0.getAttribute('aria-current')).toBeNull();
    expect(tick1.getAttribute('aria-current')).toBe('true');

    act(() => {
      click(tick0);
    });
    expect(openLocation).toHaveBeenCalledWith({
      position: { heading: '特征向量定义', index: 0, offset: 0, fraction: 0 },
    });
    expect(jump).not.toHaveBeenCalled();

    // Clicking duplicate heading title targets the second index directly, bypassing jump/return history.
    act(() => {
      click(tick2);
    });
    expect(openLocation).toHaveBeenLastCalledWith({
      position: { heading: '特征多项式', index: 2, offset: 0, fraction: 0 },
    });
    expect(jump).not.toHaveBeenCalled();

    // Source chip jump strips $ and uses only the first non-empty line.
    const anchor = JSON.stringify({ block: 5 });
    act(() => {
      latestBridge.receive({
        type: 'questionQuote',
        readerID: 'data:123',
        copied: false,
        quote: '$\\det(A - \\lambda I) = 0$\n补充说明行',
        heading: '特征多项式',
        anchor,
      });
    });
    const sourceJumpBtn = container.querySelector('.sq-source-jump') as HTMLButtonElement;
    act(() => {
      click(sourceJumpBtn);
    });
    expect(jump).toHaveBeenLastCalledWith('data:123', {
      query: '\\det(A - \\lambda I) = 0',
      heading: '特征多项式',
      questionAnchor: anchor,
    });

    // Switching active note clears previous note outline.
    render({ active: NOTES[1] });
    expect(container.querySelector('.sq-outline')).toBeNull();
  });

  it('saves valid answers as annotations on the current note and handles missing anchor, cross-note origin, and invalid length', async () => {
    const anchor = JSON.stringify({ block: 3 });
    const turnSameNote = makeTurn({
      id: 't-same',
      answer: '这是一个有效回答。',
      sources: [
        {
          id: 's1',
          noteID: 'data:123',
          title: '特征值',
          quote: '特征向量',
          heading: '定义',
          anchor,
        },
      ],
    });
    const turnOtherNote = makeTurn({
      id: 't-other',
      answer: '来自另一篇笔记的回答。',
      sources: [
        {
          id: 's2',
          noteID: 'data:456',
          title: '矩阵分解',
          quote: 'LU 分解',
          heading: '定义',
        },
      ],
      origin: 'data:456',
    });
    const turnEmpty = makeTurn({ id: 't-empty', answer: '   ' });
    const turnTooLong = makeTurn({ id: 't-long', answer: '字'.repeat(8001) });

    loadedThreads = [
      makeThread({
        turns: [turnSameNote, turnOtherNote, turnEmpty, turnTooLong],
      }),
    ];

    const { attachIframe, postFromIframe } = mount();
    act(() => {
      latestToggle();
    });
    await act(async () => {
      await flush();
    });
    const win = attachIframe();

    // Same note save succeeds.
    postFromIframe(win, { action: 'save', id: 't-same', value: '' });
    expect(draftAnswer).toHaveBeenCalledWith('data:123', '这是一个有效回答。', anchor);

    // Same note save when draftAnswer returns false notifies user.
    draftAnswer.mockReturnValueOnce(false);
    postFromIframe(win, { action: 'save', id: 't-same', value: '' });
    expect(notify).toHaveBeenCalledWith('请先打开原文中要关联的段落。');

    // Cross-note save jumps to source note and notifies.
    postFromIframe(win, { action: 'save', id: 't-other', value: '' });
    expect(jump).toHaveBeenCalledWith('data:456', {
      query: 'LU 分解',
      heading: '定义',
      questionAnchor: undefined,
    });
    expect(notify).toHaveBeenCalledWith('请在原文加载后再次点击保存批注。');
    expect(draftAnswer).toHaveBeenCalledTimes(2);

    // Empty and >8000-char answers are rejected without calling draftAnswer.
    postFromIframe(win, { action: 'save', id: 't-empty', value: '' });
    expect(container.querySelector('.sq-notice')?.textContent).toContain('批注需要 1 至 8000 字的回答。');
    expect(draftAnswer).toHaveBeenCalledTimes(2);

    postFromIframe(win, { action: 'save', id: 't-long', value: '' });
    expect(container.querySelector('.sq-notice')?.textContent).toContain('批注需要 1 至 8000 字的回答。');
    expect(draftAnswer).toHaveBeenCalledTimes(2);
  });

  it('stops a streaming request, retries cleanly, preserves previous answer on failed retry, and applies successful retry', async () => {
    const { attachIframe, postFromIframe } = mount();
    act(() => {
      latestToggle();
    });
    await act(async () => {
      await flush();
    });
    const win = attachIframe();

    // Send initial question with an attached source on data:123.
    act(() => {
      latestBridge.receive({
        type: 'questionQuote',
        readerID: 'data:123',
        copied: false,
        quote: '相似矩阵有相同的特征值',
        heading: '性质',
      });
    });
    const textarea = container.querySelector('textarea.sq-input') as HTMLTextAreaElement;
    act(() => {
      setTextareaValue(textarea, '为什么相似矩阵特征值相同？');
    });
    const sendBtn = container.querySelector('button[aria-label="发送"]') as HTMLButtonElement;
    act(() => {
      click(sendBtn);
    });
    await act(async () => {
      await flush();
    });

    expect(startedCalls).toHaveLength(1);
    expect(startedCalls[0].modelId).toBe('model-codex');
    const firstReqId = startedCalls[0].requestId;

    // First poll returns partial text and keeps busy.
    pollQueue.push({
      events: [
        { kind: 'activity', text: '正在查阅本篇笔记' },
        { kind: 'partial', text: '因为特征多项式…' },
      ],
      done: false,
    });
    await tick(100);
    expect(lastBusyFromIframe(win)).toBe(true);
    expect(lastTurnFromIframe(win)?.answer).toBe('因为特征多项式…');

    // Stop streaming via Stop button.
    const stopBtn = container.querySelector('button[aria-label="停止生成"]') as HTMLButtonElement;
    act(() => {
      click(stopBtn);
    });
    await act(async () => {
      await flush();
    });

    expect(stoppedCalls).toEqual([{ workspace: WORKSPACE_TOKEN, requestId: firstReqId }]);
    expect(lastBusyFromIframe(win)).toBe(false);
    const stoppedTurn = lastTurnFromIframe(win)!;
    expect(stoppedTurn.error).toBe('已停止生成');
    expect(stoppedTurn.activity).toBeUndefined();

    // Retry from iframe and simulate a failed retry -> preserves previous turn.
    postFromIframe(win, { action: 'retry', id: stoppedTurn.id, value: '' });
    await act(async () => {
      await flush();
    });
    expect(startedCalls).toHaveLength(2);
    expect(startedCalls[1].thread.turns[0].question).toBe('为什么相似矩阵特征值相同？');
    expect(startedCalls[1].thread.turns[0].sources[0].noteID).toBe('data:123');

    pollQueue.push({
      events: [{ kind: 'error', text: '模型超时' }],
      done: true,
    });
    await tick(100);
    expect(lastBusyFromIframe(win)).toBe(false);
    expect(lastTurnFromIframe(win)?.id).toBe(stoppedTurn.id);
    expect(container.querySelector('.sq-notice')?.textContent).toContain('模型超时，已保留原回答。');

    // Second retry succeeds with a final answer.
    postFromIframe(win, { action: 'retry', id: stoppedTurn.id, value: '' });
    await act(async () => {
      await flush();
    });
    expect(startedCalls).toHaveLength(3);

    pollQueue.push({
      events: [{ kind: 'answer', text: '因为 $\\det(P^{-1}AP-\\lambda I)=\\det(A-\\lambda I)$。' }],
      done: true,
    });
    await tick(100);
    expect(lastBusyFromIframe(win)).toBe(false);
    expect(lastTurnFromIframe(win)?.answer).toBe('因为 $\\det(P^{-1}AP-\\lambda I)=\\det(A-\\lambda I)$。');
    expect(lastTurnFromIframe(win)?.error).toBeUndefined();
  });

  it('streams tool, reasoning, window/usage, and data:123 / data:456 references and jumps on source and note: link clicks', async () => {
    const { attachIframe, postFromIframe } = mount();
    act(() => {
      latestToggle();
    });
    await act(async () => {
      await flush();
    });
    const win = attachIframe();

    const textarea = container.querySelector('textarea.sq-input') as HTMLTextAreaElement;
    act(() => {
      setTextareaValue(textarea, '请对比特征值和矩阵分解');
    });
    act(() => {
      click(container.querySelector('button[aria-label="发送"]') as HTMLButtonElement);
    });
    await act(async () => {
      await flush();
    });

    pollQueue.push({
      events: [
        { kind: 'window', text: '128000' },
        { kind: 'usage', text: '1200' },
        { kind: 'activity', text: '正在查阅笔记' },
        { kind: 'summary', text: '先核对特征值定义。' },
        { kind: 'summary', text: '再关联矩阵分解讲义。' },
        { kind: 'tool', text: '已读取相关笔记' },
        { kind: 'reference', text: 'data:123#核心定义' },
        { kind: 'reference', text: 'data:456#LU 分解' },
        { kind: 'partial', text: '正在整理答案…' },
      ],
      done: false,
    });
    await tick(100);

    const midTurn = lastTurnFromIframe(win)!;
    expect(midTurn.tools).toEqual(['已读取相关笔记']);
    expect(midTurn.activity).toBeUndefined();
    expect(midTurn.reasoning).toBe('先核对特征值定义。\n\n再关联矩阵分解讲义。');
    expect(midTurn.references).toEqual([
      expect.objectContaining({
        noteID: 'data:123',
        title: '线性代数 · 特征值',
        heading: '核心定义',
        quote: '',
      }),
      expect.objectContaining({
        noteID: 'data:456',
        title: '线性代数 · 矩阵分解',
        heading: 'LU 分解',
        quote: '',
      }),
    ]);

    // Panel shows usage badge and context window metadata.
    expect(container.querySelector('.sq-meta')?.textContent).toBe('1.2k 字');
    act(() => {
      click(container.querySelector('button[aria-label="上下文与工具权限"]') as HTMLButtonElement);
    });
    expect(container.textContent).toContain('上次模型窗口 · 128,000 tokens');

    // Finalize answer with inline note:data:123 link.
    pollQueue.push({
      events: [{ kind: 'answer', text: '详见 [核心定义](note:data:123) 与 [LU 分解](note:data:456)。' }],
      done: true,
    });
    await tick(100);

    const finalTurn = lastTurnFromIframe(win)!;
    expect(lastBusyFromIframe(win)).toBe(false);
    expect(finalTurn.answer).toContain('note:data:123');
    const ref456 = finalTurn.references.find((r) => r.noteID === 'data:456')!;
    expect(ref456).toBeDefined();

    // Clicking reference chip routes through source action to jump(data:456).
    postFromIframe(win, { action: 'source', id: finalTurn.id, value: ref456.id });
    expect(jump).toHaveBeenLastCalledWith('data:456', {
      query: '',
      heading: 'LU 分解',
      questionAnchor: undefined,
    });

    // Clicking inline note:data:123 link routes through Panel.resolveNoteReference to jump(data:123).
    postFromIframe(win, { action: 'link', id: finalTurn.id, value: 'note:data:123#核心定义' });
    expect(jump).toHaveBeenLastCalledWith('data:123', {
      query: '',
      heading: '核心定义',
      questionAnchor: undefined,
    });
  });

  it('supports follow-up attachment, composer focus, reveal-in-transcript, and forwards turn metadata', async () => {
    loadedThreads = [
      makeThread({
        turns: [
          makeTurn({
            id: 'turn-meta',
            answer: '第一段\n\n伸缩倍数就是特征值。',
            elapsedMS: 1800,
            contextNotes: ['线性代数 · 特征值'],
            reused: true,
            webSources: ['https://example.org/eig'],
            cachedTokens: 2048,
          }),
        ],
      }),
    ];

    const { attachIframe, postFromIframe } = mount();
    act(() => { latestToggle(); });
    await act(async () => { await flush(); });
    const win = attachIframe();

    const loadedTurn = lastTurnFromIframe(win)!;
    expect(loadedTurn).toMatchObject({
      id: 'turn-meta',
      elapsedMS: 1800,
      contextNotes: ['线性代数 · 特征值'],
      reused: true,
      webSources: ['https://example.org/eig'],
      cachedTokens: 2048,
    });

    // Follow-up from transcript attaches source and focuses composer.
    postFromIframe(win, { action: 'followUp', id: 'turn-meta', value: JSON.stringify({ quote: '伸缩倍数', block: 1 }) });
    const textarea = container.querySelector('textarea.sq-input') as HTMLTextAreaElement;
    expect(document.activeElement).toBe(textarea);
    expect(container.querySelector('.sq-source-jump')?.textContent).toBe('伸缩倍数');

    // Clicking follow-up chip reveals the reply block in transcript without jumping.
    act(() => { click(container.querySelector('.sq-source-jump')!); });
    expect(win.revealReply).toHaveBeenCalledWith('turn-meta', 1);
    expect(jump).not.toHaveBeenCalled();

    // Context popover exposes web search toggle + disclosure.
    act(() => { click(container.querySelector('button[aria-label="上下文与工具权限"]')!); });
    const webInput = Array.from(container.querySelectorAll('label'))
      .find((l) => l.textContent?.includes('允许联网搜索'))?.querySelector('input') as HTMLInputElement;
    expect(webInput.disabled).toBe(false);
    act(() => { click(webInput); });
    expect(container.textContent).toContain('优先用已配置的 Tavily，否则使用本机 Codex');
  });
});
