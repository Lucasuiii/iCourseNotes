import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { NoteMeta } from '../lib/types';
import type { Heading, Model, PanelProps, Session, Source, Thread, Turn } from './types';

let transcriptProps: { turns: Turn[]; busy: boolean; dark: boolean; reveal?: Source | null; onAction: (a: string, id: string, v: string) => void } | null = null;
let historyProps: { session: Session; notes: NoteMeta[]; onClose: () => void; onJump: (s: Source) => void } | null = null;
const openExternalUrl = vi.fn().mockResolvedValue(undefined);

vi.mock('../lib/ipc', () => ({ native: { openExternalUrl: (...args: unknown[]) => openExternalUrl(...args) } }));
vi.mock('./Transcript', () => ({
  Transcript: (props: NonNullable<typeof transcriptProps>) => {
    transcriptProps = props;
    return <div data-testid="mock-transcript" data-dark={String(props.dark)} data-busy={String(props.busy)} />;
  },
}));
vi.mock('./History', () => ({
  History: (props: NonNullable<typeof historyProps>) => {
    historyProps = props;
    return <div data-testid="mock-history"><button type="button" onClick={props.onClose}>返回对话</button></div>;
  },
}));

import { Panel, validateExternalHttpsUrl } from './Panel';

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const NOTES: NoteMeta[] = [
  { id: 'n1', source: 'local', course_id: 'c1', course_title: '线性代数', term: '2026 秋', title: '矩阵分解', lecture_date: '2026-10-01' },
  { id: 'n2', source: 'local', course_id: 'c1', course_title: '线性代数', term: '2026 秋', title: '特征值', lecture_date: '2026-10-08' },
  { id: 'data:12', source: 'remote', course_id: 'c2', course_title: '概率论', term: '2026 秋', title: '大数定律', lecture_date: '2026-10-12' },
];

const MODELS: Model[] = [
  { id: 'm-claude', label: 'Claude Sonnet', kind: 'claude', model: 'default', efforts: ['low', 'medium', 'high'] },
  { id: 'm-codex', label: 'Codex Mini', kind: 'codex', model: 'codex-mini', efforts: ['medium'] },
];

const makeTurn = (over: Partial<Turn> = {}): Turn => ({
  id: 't1',
  question: '什么是特征值？',
  sources: [{ id: 's1', noteID: 'n1', title: '线性代数 · 矩阵分解', quote: 'Av = λv', heading: '定义' }],
  model: 'Claude Sonnet',
  answer: '满足 Av = λv 的标量 λ。',
  tools: [],
  references: [{ id: 'r1', noteID: 'n2', title: '线性代数 · 特征值', quote: '', heading: '谱定理' }],
  favorite: false,
  ...over,
});

const makeThread = (over: Partial<Thread> = {}): Thread => ({
  id: 'th1', noteID: 'n1', title: '新对话', updated: 1700000000000, archived: false, draft: '',
  sources: [], turns: [], scope: 'library', extras: [],
  transcript: false, annotations: false, figures: false, web: false, ...over,
});

const makeSession = (over: Partial<Session> = {}, threadOver: Partial<Thread> = {}): Session => ({
  ready: true, busy: false, notice: '', current: makeThread(threadOver), threads: [], models: MODELS, usage: 0,
  patch: vi.fn(), attach: vi.fn(), create: vi.fn(), select: vi.fn(), rename: vi.fn(), archive: vi.fn(),
  remove: vi.fn(), favorite: vi.fn(), send: vi.fn(), stop: vi.fn(), refreshModels: vi.fn(), ...over,
});

const HEADINGS: Heading[] = [
  { id: 'h1', title: '引言', level: 1, preview: '回顾向量空间与线性变换。' },
  { id: 'h2', title: '特征值定义', level: 2, preview: '满足 Av = λv 的标量。' },
];

function dispatchKey(el: Element, init: KeyboardEventInit & { keyCode?: number }) {
  const ev = new KeyboardEvent('keydown', { bubbles: true, cancelable: true, ...init });
  if (typeof init.keyCode === 'number') Object.defineProperty(ev, 'keyCode', { value: init.keyCode });
  el.dispatchEvent(ev);
  return ev;
}

describe('Panel', () => {
  const roots: Array<{ root: Root; container: HTMLDivElement }> = [];

  beforeEach(() => {
    transcriptProps = null;
    historyProps = null;
    openExternalUrl.mockReset().mockResolvedValue(undefined);
    window.localStorage.clear();
  });

  afterEach(() => {
    while (roots.length) {
      const entry = roots.pop()!;
      act(() => entry.root.unmount());
      entry.container.remove();
    }
    vi.restoreAllMocks();
  });

  function renderPanel(over: Partial<PanelProps> = {}) {
    const props: PanelProps = {
      session: makeSession(), notes: NOTES, noteID: 'n1', headings: [], section: '', focus: 0,
      dark: false, copy: true, setCopy: vi.fn(), onClose: vi.fn(), onJump: vi.fn(), onHeading: vi.fn(), onSave: vi.fn(), ...over,
    };
    const container = document.createElement('div');
    document.body.appendChild(container);
    const root = createRoot(container);
    roots.push({ root, container });
    act(() => root.render(<Panel {...props} />));
    return { container, root, props };
  }

  it('does not silently send to a different provider after a service disappears', () => {
    localStorage.setItem('icoursenotes.question.modelId', 'removed-service');
    const session = makeSession({}, { draft: '测试' });
    const { container } = renderPanel({ session });
    act(() => container.querySelector<HTMLButtonElement>('button[aria-label="发送"]')!.click());
    expect(session.send).not.toHaveBeenCalled();
    expect(container.querySelector('[role="dialog"][aria-label="模型与设置"]')).not.toBeNull();
  });

  it('validates external HTTPS links strictly', () => {
    expect(validateExternalHttpsUrl('https://example.com/docs?a=1#b')).toBe('https://example.com/docs?a=1#b');
    expect(validateExternalHttpsUrl('http://example.com')).toBeNull();
    expect(validateExternalHttpsUrl('javascript:alert(1)')).toBeNull();
    expect(validateExternalHttpsUrl('data:text/html,hi')).toBeNull();
    expect(validateExternalHttpsUrl('file:///etc/passwd')).toBeNull();
    expect(validateExternalHttpsUrl('https://user:pass@example.com')).toBeNull();
    expect(validateExternalHttpsUrl('https://example.com/\u0007x')).toBeNull();
    expect(validateExternalHttpsUrl(`https://example.com/${'a'.repeat(2050)}`)).toBeNull();
  });

  it('handles IME composition, keyboard submit, and Escape popover close', () => {
    const session = makeSession({}, { draft: '你好世界' });
    const { container } = renderPanel({ session });
    const textarea = container.querySelector('textarea')!;

    act(() => {
      textarea.dispatchEvent(new CompositionEvent('compositionstart', { bubbles: true }));
      dispatchKey(textarea, { key: 'Enter' });
      textarea.dispatchEvent(new CompositionEvent('compositionend', { bubbles: true }));
      dispatchKey(textarea, { key: 'Enter', isComposing: true });
      dispatchKey(textarea, { key: 'Enter', keyCode: 229 });
      dispatchKey(textarea, { key: 'Enter', shiftKey: true });
    });
    expect(session.send).not.toHaveBeenCalled();

    act(() => dispatchKey(textarea, { key: 'Enter' }));
    act(() => dispatchKey(textarea, { key: 'Enter', ctrlKey: true }));
    expect(session.send).toHaveBeenCalledTimes(2);
    expect(session.send).toHaveBeenCalledWith(expect.objectContaining({ id: 'm-claude' }), '', false);

    // Escape closes open popover and restores focus to textarea.
    act(() => container.querySelector<HTMLButtonElement>('button[aria-label="模型与设置"]')!.click());
    expect(container.querySelector('[role="dialog"][aria-label="模型与设置"]')).not.toBeNull();
    act(() => dispatchKey(document.body, { key: 'Escape' }));
    expect(container.querySelector('[role="dialog"][aria-label="模型与设置"]')).toBeNull();
    expect(document.activeElement).toBe(textarea);
  });

  it('disables send over 4000 chars and shows stop button when busy', () => {
    const { container, root, props } = renderPanel({ session: makeSession({}, { draft: '字'.repeat(4001) }) });
    expect(container.querySelector<HTMLButtonElement>('button[aria-label="发送"]')!.disabled).toBe(true);
    expect(container.textContent).toContain('4001/4000');

    const busySession = makeSession({ busy: true });
    act(() => root.render(<Panel {...props} session={busySession} />));
    act(() => container.querySelector<HTMLButtonElement>('button[aria-label="停止生成"]')!.click());
    expect(busySession.stop).toHaveBeenCalledTimes(1);
  });

  it('manages model, effort persistence, copy toggle, and empty model fallback', () => {
    const emptySession = makeSession({ models: [] }, { draft: '测试' });
    const { container, root, props } = renderPanel({ session: emptySession });

    act(() => container.querySelector<HTMLButtonElement>('button[aria-label="发送"]')!.click());
    expect(emptySession.send).not.toHaveBeenCalled();
    expect(container.querySelector('[role="dialog"][aria-label="模型与设置"]')).not.toBeNull();

    act(() => container.querySelector<HTMLButtonElement>('button[aria-label="刷新模型列表"]')!.click());
    expect(emptySession.refreshModels).toHaveBeenCalledTimes(1);

    const setCopy = vi.fn();
    act(() => root.render(<Panel {...props} session={makeSession({}, { draft: '提问' })} setCopy={setCopy} copy />));

    act(() => Array.from(container.querySelectorAll('button')).find((b) => b.textContent === '高')!.click());
    act(() => (Array.from(container.querySelectorAll('[role="option"]')).find((b) => b.textContent?.includes('Codex Mini')) as HTMLButtonElement).click());
    expect(window.localStorage.getItem('icoursenotes.question.modelId')).toBe('m-codex');
    expect(window.localStorage.getItem('icoursenotes.question.effort')).toBeNull();

    act(() => container.querySelector<HTMLInputElement>('[aria-label="模型与设置"] input[type="checkbox"]')!.click());
    expect(setCopy).toHaveBeenCalledWith(false);
  });

  it('configures context scope, permissions, extra notes, and disables controls when busy', () => {
    const session = makeSession({}, { contextID: 'n2', extras: ['data:12'] });
    const { container, root, props } = renderPanel({ session, noteID: 'n1' });

    act(() => container.querySelector<HTMLButtonElement>('button[aria-label="上下文与工具权限"]')!.click());
    const dialog = container.querySelector('[role="dialog"][aria-label="上下文与工具权限"]')!;

    act(() => Array.from(dialog.querySelectorAll('button')).find((b) => b.textContent?.includes('切换到当前阅读的笔记'))!.click());
    expect(session.patch).toHaveBeenCalledWith({ contextID: 'n1', extras: ['data:12'] });

    const webLabel = Array.from(dialog.querySelectorAll('label')).find((l) => l.textContent?.includes('允许联网搜索'))!;
    expect(webLabel.textContent).not.toContain('Codex');
    expect(webLabel.querySelector('input')!.disabled).toBe(false);
    expect(dialog.textContent).not.toContain('Tavily');
    act(() => webLabel.querySelector('input')!.click());
    expect(session.patch).toHaveBeenCalledWith({ web: true });

    act(() => root.render(<Panel {...props} session={{ ...session, current: { ...session.current, web: true } }} noteID="n1" />));
    expect(container.textContent).toContain('仅搜索本轮问题中的关键词。优先用已配置的 Tavily，否则使用本机 Codex，会消耗相应额度。');

    const transcriptLabel = Array.from(dialog.querySelectorAll('label')).find((l) => l.textContent?.includes('允许查阅转写'))!;
    act(() => transcriptLabel.querySelector('input')!.click());
    expect(session.patch).toHaveBeenCalledWith({ transcript: true });

    act(() => (Array.from(dialog.querySelectorAll('button[role="radio"]')).find((b) => b.textContent?.includes('同课程')) as HTMLButtonElement).click());
    expect(session.patch).toHaveBeenCalledWith({ scope: 'course' });

    act(() => Array.from(dialog.querySelectorAll('button')).find((b) => b.textContent?.includes('参考其他笔记'))!.click());
    expect(dialog.querySelector<HTMLInputElement>('input[type="search"]')).not.toBeNull();
    expect(dialog.querySelectorAll<HTMLInputElement>('.sq-extra-item input[type="checkbox"]').length).toBeGreaterThan(0);

    act(() => root.render(<Panel {...props} session={{ ...session, busy: true }} noteID="n1" />));
    expect(container.querySelector<HTMLFieldSetElement>('.sq-popover-fieldset')!.disabled).toBe(true);
  });

  it('handles transcript actions including note:data:12#heading links, HTTPS safety, errors, copy, and save', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } });

    const t1 = makeTurn({ id: 't1', answer: '旧回答' });
    const t2 = makeTurn({ id: 't2', answer: '最新回答' });
    const session = makeSession({}, { turns: [t1, t2] });
    const onJump = vi.fn();
    const onSave = vi.fn();
    const { container } = renderPanel({ session, onJump, onSave, dark: true });

    expect(container.querySelector('.sq-panel')?.getAttribute('data-theme')).toBe('dark');
    expect(transcriptProps?.dark).toBe(true);
    const onAction = transcriptProps!.onAction;

    act(() => onAction('favorite', 't2', ''));
    expect(session.favorite).toHaveBeenCalledWith('t2');

    act(() => onAction('retry', 't1', ''));
    expect(session.send).not.toHaveBeenCalled();
    act(() => onAction('retry', 't2', ''));
    expect(session.send).toHaveBeenCalledWith(expect.objectContaining({ id: 'm-claude' }), '', true);

    act(() => onAction('source', 't2', 'r1'));
    expect(onJump).toHaveBeenCalledWith(t2.references[0]);

    // Colon note IDs with and without heading fragments.
    act(() => onAction('link', 't2', 'note:data:12#heading'));
    expect(onJump).toHaveBeenLastCalledWith(expect.objectContaining({ noteID: 'data:12', title: '概率论 · 大数定律', heading: 'heading' }));
    act(() => onAction('link', 't2', 'note:data:12#第1节#定义'));
    expect(onJump).toHaveBeenLastCalledWith(expect.objectContaining({ noteID: 'data:12', heading: '第1节#定义' }));
    act(() => onAction('link', 't2', 'note:data:12'));
    expect(onJump).toHaveBeenLastCalledWith(expect.objectContaining({ noteID: 'data:12', heading: '' }));

    onJump.mockClear();
    act(() => onAction('link', 't2', 'note:does-not-exist'));
    expect(onJump).not.toHaveBeenCalled();

    // External HTTPS safety + error notice.
    act(() => onAction('link', 't2', 'javascript:alert(1)'));
    act(() => onAction('link', 't2', 'http://insecure.example.com'));
    expect(openExternalUrl).not.toHaveBeenCalled();
    act(() => onAction('link', 't2', 'https://example.org/paper'));
    expect(openExternalUrl).toHaveBeenCalledWith('https://example.org/paper');

    openExternalUrl.mockRejectedValueOnce(new Error('blocked'));
    await act(async () => { onAction('link', 't2', 'https://example.org/fail'); await Promise.resolve(); });
    expect(container.querySelector('[role="alert"]')?.textContent).toContain('无法打开外部链接');

    await act(async () => { onAction('copy', 't2', ''); await Promise.resolve(); });
    expect(writeText).toHaveBeenCalledWith('最新回答');

    act(() => onAction('save', 't2', ''));
    expect(onSave).toHaveBeenCalledWith(t2);

    const onSave2 = vi.fn();
    renderPanel({ session: makeSession({}, { turns: [makeTurn({ id: 't3', answer: '长'.repeat(8001) })] }), onSave: onSave2 });
    act(() => transcriptProps!.onAction('save', 't3', ''));
    expect(onSave2).not.toHaveBeenCalled();
  });

  it('translates off and none effort labels in model settings', () => {
    const models: Model[] = [{ id: 'm-off', label: 'Off/None Model', kind: 'codex', model: 'codex-test', efforts: ['off', 'none', 'minimal', 'low'] }];
    const { container } = renderPanel({ session: makeSession({ models }) });
    act(() => container.querySelector<HTMLButtonElement>('button[aria-label="模型与设置"]')!.click());
    const labels = Array.from(container.querySelectorAll('[aria-label="推理强度"] button[role="radio"]')).map((b) => b.textContent);
    expect(labels).toEqual(['默认', '关闭', '无', '极简', '低']);
  });

  it('supports attached source jump/remove, outline rail hover/focus, and history toggle', () => {
    const src: Source = { id: 'src-1', noteID: 'n1', title: '线性代数 · 矩阵分解', quote: 'A = LU', heading: 'LU 分解' };
    const onJump = vi.fn();
    const onHeading = vi.fn();
    const session = makeSession({}, { sources: [src] });
    const { container } = renderPanel({ session, onJump, onHeading, headings: HEADINGS, section: 'h2' });

    act(() => container.querySelector<HTMLButtonElement>('.sq-source-jump')!.click());
    expect(onJump).toHaveBeenCalledWith(src);
    act(() => container.querySelector<HTMLButtonElement>('button[aria-label="移除引用"]')!.click());
    expect(session.patch).toHaveBeenCalledWith({ sources: [] });

    const activeTick = container.querySelector<HTMLButtonElement>('button[aria-label="特征值定义"]')!;
    expect(activeTick.getAttribute('aria-current')).toBe('true');
    act(() => activeTick.focus());
    expect(container.querySelector('.sq-outline-preview-title')?.textContent).toBe('特征值定义');
    onJump.mockClear();
    act(() => activeTick.click());
    expect(onHeading).toHaveBeenCalledWith(HEADINGS[1], 1);
    expect(onJump).not.toHaveBeenCalled();

    act(() => container.querySelector<HTMLButtonElement>('button[aria-label="对话历史"]')!.click());
    expect(container.querySelector('[data-testid="mock-history"]')).not.toBeNull();
    expect(historyProps?.onJump).toBe(onJump);
    act(() => historyProps!.onClose());
    expect(container.querySelector('[data-testid="mock-transcript"]')).not.toBeNull();
  });

  it('passes the clicked duplicate outline heading with its index', () => {
    const dupHeadings: Heading[] = [
      { id: 'h-a', title: '例题', level: 2, preview: '第一道例题' },
      { id: 'h-b', title: '例题', level: 2, preview: '第二道例题' },
    ];
    const onHeading = vi.fn();
    const onJump = vi.fn();
    const { container } = renderPanel({ headings: dupHeadings, onHeading, onJump });
    const ticks = container.querySelectorAll<HTMLButtonElement>('button.sq-outline-tick');
    act(() => ticks[1].click());
    expect(onHeading).toHaveBeenCalledWith(dupHeadings[1], 1);
    expect(onJump).not.toHaveBeenCalled();
  });

  it('handles follow-up attachment, guards, composer focus, and reveal-in-transcript', () => {
    const t1 = makeTurn({ id: 't1', answer: '第一段\n\n第二段' });
    const t2 = makeTurn({ id: 't2', answer: '生成中…' });
    const replySrc: Source = { id: 'fs-1', noteID: '', title: 'AI 回答', quote: '第二段', heading: '', replyID: 't1', replyBlock: 1 };
    const staleSrc: Source = { id: 'fs-2', noteID: '', title: 'AI 回答', quote: '已删除段落', heading: '', replyID: 'gone', replyBlock: 0 };
    const onJump = vi.fn();
    const session = makeSession({ busy: true }, { turns: [t1, t2], sources: [replySrc, staleSrc] });
    const { container } = renderPanel({ session, onJump });
    const textarea = container.querySelector('textarea')!;
    textarea.blur();

    // Rejects malformed payload, blank quote, non-integer block, and busy tail turn.
    act(() => {
      transcriptProps!.onAction('followUp', 't1', 'not-json');
      transcriptProps!.onAction('followUp', 't1', JSON.stringify({ quote: '   ', block: 0 }));
      transcriptProps!.onAction('followUp', 't1', JSON.stringify({ quote: 'ok', block: 1.5 }));
      transcriptProps!.onAction('followUp', 't2', JSON.stringify({ quote: '生成中', block: 0 }));
    });
    expect(session.attach).not.toHaveBeenCalled();

    // Valid follow-up on completed earlier turn attaches with empty noteID & title 'AI 回答' and focuses composer.
    act(() => transcriptProps!.onAction('followUp', 't1', JSON.stringify({ quote: ' 第二段 ', block: 1 })));
    expect(session.attach).toHaveBeenCalledWith(expect.objectContaining({
      noteID: '',
      title: 'AI 回答',
      quote: '第二段',
      heading: '',
      replyID: 't1',
      replyBlock: 1,
    }));
    expect(document.activeElement).toBe(textarea);

    // Follow-up chip renders quote icon and triggers reveal (fresh id on repeat click) without jumping.
    const chips = container.querySelectorAll<HTMLButtonElement>('.sq-source-jump');
    expect(chips[0].querySelector('.sq-source-icon')).not.toBeNull();
    act(() => chips[0].click());
    const firstReveal = transcriptProps!.reveal;
    expect(firstReveal).toMatchObject({ replyID: 't1', replyBlock: 1 });
    expect(onJump).not.toHaveBeenCalled();
    act(() => chips[0].click());
    expect(transcriptProps!.reveal?.id).not.toBe(firstReveal?.id);

    // Clicking a follow-up chip whose reply turn was replaced shows notice without jumping.
    act(() => chips[1].click());
    expect(container.querySelector('[role="alert"]')?.textContent).toContain('原回答已重新生成，引用文本仍保留。');
    expect(onJump).not.toHaveBeenCalled();

    // Source action inside a sent turn bubble also routes follow-up sources through reveal.
    const withTurnSrc = makeSession({}, { turns: [t1, { ...t2, sources: [replySrc] }] });
    const res = renderPanel({ session: withTurnSrc, onJump });
    act(() => transcriptProps!.onAction('source', 't2', 'fs-1'));
    expect(transcriptProps!.reveal).toMatchObject({ replyID: 't1', replyBlock: 1 });
    expect(onJump).not.toHaveBeenCalled();

    // Opening History clears reveal so returning does not re-flash the old reply block.
    act(() => res.container.querySelector<HTMLButtonElement>('button[aria-label="对话历史"]')!.click());
    expect(res.container.querySelector('[data-testid="mock-history"]')).not.toBeNull();
    act(() => historyProps!.onClose());
    expect(transcriptProps!.reveal).toBeNull();
  });
});
