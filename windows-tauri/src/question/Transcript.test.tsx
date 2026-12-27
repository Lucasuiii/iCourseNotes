import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Transcript } from './Transcript';
import type { Source, Turn } from './types';

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(__dirname, '../../..');
const readerDir = path.join(repoRoot, 'frontend/reader');

function makeTurn(overrides: Partial<Turn> = {}): Turn {
  return {
    id: 'turn-1',
    question: '什么是条件概率？',
    sources: [],
    model: 'fixture-model',
    answer: '给定事件 B 发生时事件 A 发生的概率。',
    tools: [],
    references: [],
    favorite: false,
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

function createMockWin(): MockChatWindow {
  return {
    update: vi.fn(),
    setTheme: vi.fn(),
    revealReply: vi.fn(),
    document: { documentElement: { dataset: {} } },
  };
}

function loadSharedChatInto(iframe: HTMLIFrameElement): { win: Window & { update: (t: string | Turn[] | Turn, b: boolean) => void; setTheme: (m: string) => void; webkit?: { messageHandlers?: { chat?: { postMessage: (m: Record<string, unknown>) => void } } } }; doc: Document } {
  const html = fs.readFileSync(path.join(readerDir, 'chat.html'), 'utf-8');
  const win = iframe.contentWindow as Window & {
    eval: (code: string) => unknown;
    update: (t: string | Turn[] | Turn, b: boolean) => void;
    setTheme: (m: string) => void;
    webkit?: { messageHandlers?: { chat?: { postMessage: (m: Record<string, unknown>) => void } } };
    requestAnimationFrame?: (cb: FrameRequestCallback) => number;
  };
  const doc = iframe.contentDocument!;
  doc.open();
  // Write body and head styles without external script tags (jsdom won't execute file scripts).
  doc.write(html.replace(/<script[^>]*><\/script>/g, ''));
  doc.close();
  win.requestAnimationFrame = (cb) => {
    cb(0);
    return 0;
  };
  for (const rel of ['vendor/marked.min.js', 'vendor/purify.min.js', 'render.js', 'chat.js']) {
    const code = fs.readFileSync(path.join(readerDir, rel), 'utf-8');
    win.eval(code);
  }
  return { win, doc };
}

describe('shared chat assets', () => {
  it('lives in frontend/reader and preserves the macOS CSP and theme overrides', () => {
    expect(fs.existsSync(path.join(repoRoot, 'macos-app/web/chat.html'))).toBe(false);
    expect(fs.existsSync(path.join(repoRoot, 'macos-app/web/chat.js'))).toBe(false);

    const html = fs.readFileSync(path.join(readerDir, 'chat.html'), 'utf-8');
    expect(html).toContain(
      "content=\"default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self' data:; img-src 'none'; connect-src 'none'; frame-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none';\""
    );
    expect(html).toContain(':root:not([data-theme="light"])');
    expect(html).toContain(':root[data-theme="dark"]');
    expect(html).toContain(':root[data-theme="light"]');
  });
});

describe('Transcript', () => {
  let container: HTMLDivElement | null = null;
  let root: Root | null = null;

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root?.unmount();
      });
      root = null;
    }
    container?.remove();
    container = null;
  });

  function mount(props: { turns: Turn[]; busy: boolean; dark: boolean; reveal?: Source | null; onAction: (a: string, id: string, v: string) => void }) {
    container = document.createElement('div');
    document.body.appendChild(container);
    root = createRoot(container);
    act(() => {
      root!.render(<Transcript {...props} />);
    });
    return container.querySelector('iframe')!;
  }

  it('renders a safe sandboxed iframe with flex layout', () => {
    const iframe = mount({ turns: [], busy: false, dark: false, onAction: vi.fn() });
    expect(iframe.getAttribute('src')).toBe('/reader/chat.html');
    expect(iframe.getAttribute('sandbox')).toBe('allow-scripts allow-same-origin');
    expect(iframe.getAttribute('referrerpolicy')).toBe('no-referrer');
    expect(iframe.style.flex).toBe('1 1 0%');
    expect(iframe.style.minHeight).toBe('0');
    expect(iframe.style.border).toBe('0px');
  });

  it('sends incremental tail updates, skips no-ops, and resets on full changes or reload', () => {
    const onAction = vi.fn();
    const t0 = makeTurn({ id: 't0', answer: 'A'.repeat(2000) });
    const t1 = makeTurn({ id: 't1', answer: 'B'.repeat(2000) });
    const t2 = makeTurn({ id: 't2', answer: 'chunk 1' });
    const iframe = mount({ turns: [t0, t1, t2], busy: true, dark: true, onAction });

    const win1 = createMockWin();
    Object.defineProperty(iframe, 'contentWindow', { value: win1, configurable: true });

    act(() => {
      iframe.dispatchEvent(new Event('load'));
    });

    expect(win1.setTheme).toHaveBeenCalledWith('dark');
    expect(win1.update).toHaveBeenCalledTimes(1);
    const firstPayload = win1.update.mock.calls[0][0] as string;
    expect(JSON.parse(firstPayload)).toHaveLength(3);
    expect(win1.update.mock.calls[0][1]).toBe(true);

    // Identical re-render is skipped.
    act(() => {
      root!.render(<Transcript turns={[t0, t1, t2]} busy={true} dark={true} onAction={onAction} />);
    });
    expect(win1.update).toHaveBeenCalledTimes(1);

    // Tail-only streaming chunk sends a single turn object, not the full array.
    const t2b = { ...t2, answer: 'chunk 2' };
    act(() => {
      root!.render(<Transcript turns={[t0, t1, t2b]} busy={true} dark={true} onAction={onAction} />);
    });
    expect(win1.update).toHaveBeenCalledTimes(2);
    const tailPayload = win1.update.mock.calls[1][0] as string;
    expect(Array.isArray(JSON.parse(tailPayload))).toBe(false);
    expect(JSON.parse(tailPayload).answer).toBe('chunk 2');
    expect(tailPayload.length).toBeLessThan(firstPayload.length / 5);

    // Theme toggle calls setTheme without re-sending turns.
    act(() => {
      root!.render(<Transcript turns={[t0, t1, t2b]} busy={true} dark={false} onAction={onAction} />);
    });
    expect(win1.setTheme).toHaveBeenLastCalledWith('light');
    expect(win1.update).toHaveBeenCalledTimes(2);

    // Changing busy on tail sends only tail turn.
    act(() => {
      root!.render(<Transcript turns={[t0, t1, t2b]} busy={false} dark={false} onAction={onAction} />);
    });
    expect(win1.update).toHaveBeenCalledTimes(3);
    expect(Array.isArray(JSON.parse(win1.update.mock.calls[2][0] as string))).toBe(false);
    expect(win1.update.mock.calls[2][1]).toBe(false);

    // Updating an earlier turn sends full array.
    act(() => {
      root!.render(<Transcript turns={[{ ...t0, favorite: true }, t1, t2b]} busy={false} dark={false} onAction={onAction} />);
    });
    expect(win1.update).toHaveBeenCalledTimes(4);
    expect(JSON.parse(win1.update.mock.calls[3][0] as string)).toHaveLength(3);

    // Clearing turns sends empty array.
    act(() => {
      root!.render(<Transcript turns={[]} busy={false} dark={false} onAction={onAction} />);
    });
    expect(win1.update).toHaveBeenCalledTimes(5);
    expect(win1.update.mock.calls[4][0]).toBe('[]');

    // Reloading iframe with a fresh contentWindow re-attaches and re-applies theme + full turns.
    const win2 = createMockWin();
    Object.defineProperty(iframe, 'contentWindow', { value: win2, configurable: true });
    act(() => {
      root!.render(<Transcript turns={[t0, t1]} busy={false} dark={true} onAction={onAction} />);
      iframe.dispatchEvent(new Event('load'));
    });
    expect(win2.setTheme).toHaveBeenCalledWith('dark');
    expect(win2.update).toHaveBeenCalledTimes(1);
    expect(JSON.parse(win2.update.mock.calls[0][0] as string)).toHaveLength(2);
  });

  it('validates bridged actions and always calls the latest callback', () => {
    const firstCb = vi.fn();
    const secondCb = vi.fn();
    const iframe = mount({ turns: [makeTurn()], busy: false, dark: false, onAction: firstCb });
    const win = createMockWin();
    Object.defineProperty(iframe, 'contentWindow', { value: win, configurable: true });

    act(() => {
      iframe.dispatchEvent(new Event('load'));
    });
    const post = win.webkit!.messageHandlers!.chat!.postMessage;

    post({ action: 'unknown', id: 'turn-1', value: '' });
    post({ action: 'copy', id: '', value: '' });
    post({ action: 'copy', id: 123, value: '' });
    post({ action: 'link', id: 'turn-1', value: 42 });
    expect(firstCb).toHaveBeenCalledTimes(1);
    expect(firstCb).toHaveBeenCalledWith('link', 'turn-1', '');

    act(() => {
      root!.render(<Transcript turns={[makeTurn()]} busy={false} dark={false} onAction={secondCb} />);
    });
    post({ action: 'favorite', id: 'turn-1', value: '' });
    expect(secondCb).toHaveBeenCalledWith('favorite', 'turn-1', '');
    expect(firstCb).toHaveBeenCalledTimes(1);

    const payload = JSON.stringify({ quote: '条件概率', block: 0 });
    post({ action: 'followUp', id: 'turn-1', value: payload });
    expect(secondCb).toHaveBeenCalledWith('followUp', 'turn-1', payload);

    // Ignored after unmount.
    act(() => {
      root!.unmount();
    });
    root = null;
    post({ action: 'copy', id: 'turn-1', value: '' });
    expect(secondCb).toHaveBeenCalledTimes(2);
  });

  it('integrates end-to-end with shared chat.js, DOMPurify sanitization, theme, and incremental updates', () => {
    const onAction = vi.fn();
    const t0 = makeTurn({
      id: 't0',
      tools: ['读取目录'],
      answer: '安全回答 [讲义](note:data:123) [站点](https://example.org) <img src="x" onerror="window.XSS=1"><script>window.XSS=2</script>',
    });
    const t1 = makeTurn({ id: 't1', answer: 'chunk 1', sources: [{ id: 's1', noteID: 'd1', title: '课堂', quote: '引用' , heading: '节' }] });
    const iframe = mount({ turns: [t0, t1], busy: true, dark: true, onAction });
    const { win, doc } = loadSharedChatInto(iframe);

    act(() => {
      iframe.dispatchEvent(new Event('load'));
    });

    expect(doc.documentElement.dataset.theme).toBe('dark');
    expect(doc.querySelectorAll('.turn')).toHaveLength(2);
    expect(doc.querySelector('.answer img, .answer script')).toBeNull();
    expect((win as unknown as { XSS?: number }).XSS).toBeUndefined();
    expect(doc.querySelector('[data-link="note:data:123"]')).not.toBeNull();
    expect(doc.querySelector('[data-link="https://example.org/"]')).not.toBeNull();

    // Open details on first turn, stream tail update, ensure details stays open and turn 0 DOM node is reused.
    const firstTurnEl = doc.querySelector('.turn')!;
    const details = firstTurnEl.querySelector('details')!;
    details.open = true;

    act(() => {
      root!.render(<Transcript turns={[t0, { ...t1, answer: 'chunk 2' }]} busy={false} dark={false} onAction={onAction} />);
    });

    expect(doc.documentElement.dataset.theme).toBe('light');
    expect(doc.querySelector('.turn')).toBe(firstTurnEl);
    expect(details.open).toBe(true);
    expect(doc.querySelector('.turn:last-child .answer')?.textContent).toContain('chunk 2');
    expect((doc.querySelector('.turn:last-child [data-action="retry"]') as HTMLButtonElement).disabled).toBe(false);

    // Late single-turn update with wrong ID is ignored by chat.js.
    win.update({ ...t1, id: 'stale', answer: 'WRONG' }, false);
    expect(doc.querySelector('.turn:last-child .answer')?.textContent).not.toContain('WRONG');

    // Clicking actions inside chat.js calls Transcript onAction.
    (doc.querySelector('.turn:first-child [data-action="copy"]') as HTMLButtonElement).click();
    (doc.querySelector('.turn:first-child [data-link="note:data:123"]') as HTMLElement).click();
    (doc.querySelector('.turn:last-child [data-source="s1"]') as HTMLButtonElement).click();

    expect(onAction).toHaveBeenNthCalledWith(1, 'copy', 't0', '');
    expect(onAction).toHaveBeenNthCalledWith(2, 'link', 't0', 'note:data:123#讲义');
    expect(onAction).toHaveBeenNthCalledWith(3, 'source', 't1', 's1');
  });

  it('attaches to an iframe that finished loading before mount', () => {
    const win = createMockWin();
    const origCreate = document.createElement.bind(document);
    const spy = vi.spyOn(document, 'createElement').mockImplementation((tagName: string, options?: ElementCreationOptions) => {
      const el = origCreate(tagName, options);
      if (tagName.toLowerCase() === 'iframe') {
        Object.defineProperty(el, 'contentWindow', { value: win, configurable: true });
      }
      return el;
    });
    try {
      const turns = [makeTurn({ id: 'pre-1', answer: 'ready' })];
      mount({ turns, busy: false, dark: true, onAction: vi.fn() });
      expect(win.setTheme).toHaveBeenCalledWith('dark');
      expect(win.update).toHaveBeenCalledTimes(1);
      expect(JSON.parse(win.update.mock.calls[0][0] as string)[0].id).toBe('pre-1');
    } finally {
      spy.mockRestore();
    }
  });

  it('invokes revealReply once per reveal target id and defaults missing block to -1', () => {
    const turns = [makeTurn({ id: 't1', answer: 'ready' })];
    const r1: Source = { id: 'rev-1', noteID: '', title: 'AI 回答', quote: 'ready', heading: '', replyID: 't1', replyBlock: 2 };
    const r2: Source = { id: 'rev-2', noteID: '', title: 'AI 回答', quote: 'ready', heading: '', replyID: 't1' };
    const iframe = mount({ turns, busy: false, dark: false, reveal: r1, onAction: vi.fn() });
    const win = createMockWin();
    Object.defineProperty(iframe, 'contentWindow', { value: win, configurable: true });

    act(() => { iframe.dispatchEvent(new Event('load')); });
    expect(win.revealReply).toHaveBeenCalledTimes(1);
    expect(win.revealReply).toHaveBeenCalledWith('t1', 2);

    // Same reveal id does not re-trigger.
    act(() => { root!.render(<Transcript turns={turns} busy={false} dark={false} reveal={r1} onAction={vi.fn()} />); });
    expect(win.revealReply).toHaveBeenCalledTimes(1);

    // New reveal id without replyBlock defaults to -1.
    act(() => { root!.render(<Transcript turns={turns} busy={false} dark={false} reveal={r2} onAction={vi.fn()} />); });
    expect(win.revealReply).toHaveBeenCalledTimes(2);
    expect(win.revealReply).toHaveBeenLastCalledWith('t1', -1);
  });

  it('renders turn metadata, follow-up chips, safe webSources, and revealReply end-to-end with chat.js', () => {
    const turns = [
      makeTurn({
        id: 't1',
        answer: '第一段\n\n第二段',
        sources: [{ id: 'fs1', noteID: '', title: 'AI 回答', quote: '原句', heading: '', replyID: 't0', replyBlock: 0 }],
        elapsedMS: 2400,
        contextNotes: ['线性代数 · 特征值'],
        reused: true,
        cachedTokens: 1500,
        webSources: ['https://example.org/doc', 'http://insecure.example.com', 'https://user:pass@example.com'],
      }),
    ];
    const r: Source = { id: 'rev-e2e', noteID: '', title: 'AI 回答', quote: '第二段', heading: '', replyID: 't1', replyBlock: 1 };
    const iframe = mount({ turns, busy: false, dark: false, reveal: r, onAction: vi.fn() });
    const { doc } = loadSharedChatInto(iframe);

    const scrollSpy = vi.fn();
    const animSpy = vi.fn();
    const proto = (iframe.contentWindow as unknown as { Element: { prototype: { scrollIntoView?: () => void; animate?: () => void } } }).Element.prototype;
    proto.scrollIntoView = scrollSpy;
    proto.animate = animSpy;

    act(() => { iframe.dispatchEvent(new Event('load')); });

    expect(doc.querySelector('.chips.user .chip-t')?.textContent).toBe('追问 · 原句');
    expect(doc.querySelector('details.tools summary')?.textContent).toContain('用时 2 秒');
    expect(doc.querySelector('details.tools summary')?.textContent).toContain('已复用上下文');
    expect(doc.querySelector('.tool-list')?.textContent).toContain('沿用笔记 · 线性代数 · 特征值');
    expect(doc.querySelector('.tool-list')?.textContent).toContain('服务端缓存命中 1,500 tokens');
    const webChips = Array.from(doc.querySelectorAll('.refs [data-link]')).map((el) => el.textContent);
    expect(webChips).toEqual(['example.org']);
    expect(scrollSpy).toHaveBeenCalledTimes(1);
    expect(animSpy).toHaveBeenCalledTimes(1);
  });
});
