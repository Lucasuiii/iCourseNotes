import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { NoteMeta } from '../lib/types';
import { History } from './History';
import type { Session, Source, Thread, Turn } from './types';

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const NOW = Date.now();

function makeNote(overrides: Partial<NoteMeta> = {}): NoteMeta {
  return {
    id: 'local:n1',
    source: 'local',
    course_id: 'c1',
    course_title: '数据结构',
    term: '2026 秋',
    title: '第 01 讲 图遍历',
    lecture_date: '2026-12-01',
    ...overrides,
  };
}

function makeTurn(overrides: Partial<Turn> = {}): Turn {
  return {
    id: 'turn-1',
    question: 'BFS 与 DFS 有什么区别？',
    sources: [],
    model: '示例模型',
    answer: 'BFS 使用队列按层遍历，DFS 使用栈深入遍历。',
    tools: [],
    references: [],
    favorite: false,
    ...overrides,
  };
}

function makeSource(overrides: Partial<Source> = {}): Source {
  return {
    id: 'src-1',
    noteID: 'local:n1',
    title: '第 01 讲 图遍历',
    quote: '广度优先搜索使用队列维护待访问节点。',
    heading: '广度优先搜索',
    ...overrides,
  };
}

function makeThread(overrides: Partial<Thread> = {}): Thread {
  return {
    id: 't1',
    noteID: 'local:n1',
    title: '新对话',
    updated: NOW - 120_000,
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

function makeSession(overrides: Partial<Session> = {}): Session {
  const current = overrides.current ?? makeThread({ id: 'cur' });
  return {
    ready: true,
    busy: false,
    notice: '',
    current,
    threads: [],
    models: [],
    usage: 0,
    patch: vi.fn(),
    attach: vi.fn(),
    create: vi.fn(),
    select: vi.fn(),
    rename: vi.fn(),
    archive: vi.fn(),
    remove: vi.fn(),
    favorite: vi.fn(),
    send: vi.fn(),
    stop: vi.fn(),
    refreshModels: vi.fn(),
    ...overrides,
  };
}

function setInputValue(input: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set;
  setter?.call(input, value);
  input.dispatchEvent(new Event('input', { bubbles: true }));
}

let container: HTMLDivElement | null = null;
let root: Root | null = null;

function mount(
  session: Session,
  notes: NoteMeta[] = [makeNote(), makeNote({ id: 'local:n2', course_title: '操作系统', title: '第 03 讲 虚拟内存' })],
) {
  const onClose = vi.fn();
  const onJump = vi.fn();
  container = document.createElement('div');
  container.style.width = '360px';
  container.style.height = '600px';
  document.body.appendChild(container);
  root = createRoot(container);
  act(() => {
    root!.render(<History session={session} notes={notes} onClose={onClose} onJump={onJump} />);
  });
  return { container, onClose, onJump };
}

afterEach(() => {
  if (root) {
    act(() => root!.unmount());
    root = null;
  }
  if (container) {
    container.remove();
    container = null;
  }
});

describe('History panel', () => {
  it('renders current, other active threads sorted by updated desc, and drafts without duplicating current', () => {
    const cur = makeThread({
      id: 't-cur',
      title: '当前图论对话',
      updated: NOW - 10_000,
      turns: [makeTurn({ id: 'c1', question: '什么是拓扑排序', answer: '对 DAG 的线性排序。' })],
    });
    const older = makeThread({
      id: 't-old',
      title: '较早对话',
      updated: NOW - 3_600_000,
      turns: [makeTurn({ id: 'o1', question: '堆排序复杂度', answer: 'O(n log n)。' })],
    });
    const newer = makeThread({
      id: 't-new',
      noteID: 'local:n2',
      title: '较新对话',
      updated: NOW - 60_000,
      turns: [makeTurn({ id: 'n1', question: '什么是缺页中断', answer: '访问未装入物理内存的页面。' })],
    });
    const draft = makeThread({
      id: 't-draft',
      title: '新对话',
      updated: NOW - 5_000,
      draft: '还没发送的草稿问题',
    });
    const emptyBlank = makeThread({ id: 't-blank', title: '新对话', draft: '', turns: [] });
    const archived = makeThread({
      id: 't-arch',
      title: '已归档对话',
      archived: true,
      turns: [makeTurn({ id: 'a1' })],
    });

    const session = makeSession({
      current: cur,
      threads: [cur, older, newer, draft, emptyBlank, archived],
    });
    const { container: el } = mount(session);

    expect(el.querySelector('[aria-label="当前对话"]')?.textContent).toContain('当前图论对话');
    expect(el.querySelector('[aria-label="其他对话"]')?.textContent).toContain('较新对话');
    const otherTitles = Array.from(el.querySelectorAll('[aria-label="其他对话"] .sq-hist-row-title')).map(
      (n) => n.textContent,
    );
    expect(otherTitles).toEqual(['较新对话', '较早对话']);
    expect(el.textContent).not.toContain('已归档对话');

    const draftSection = el.querySelector('[aria-label="草稿"]');
    expect(draftSection?.textContent).toContain('未发送');
    expect(draftSection?.textContent).toContain('还没发送的草稿问题');
  });

  it('switches across active, archived, and favorites tabs with empty states and jump support', () => {
    const favSource = makeSource({ id: 'fav-src', noteID: 'local:n2', title: '第 03 讲 虚拟内存', quote: '页表映射' });
    const favThread = makeThread({
      id: 't-fav',
      noteID: 'local:n1',
      title: '含收藏的对话',
      turns: [
        makeTurn({ id: 'f1', question: '页表是什么', answer: '维护虚拟页到物理帧的映射。', favorite: true, sources: [favSource] }),
        makeTurn({ id: 'f2', question: '后来的追问', answer: '普通的后续回答。', favorite: false }),
      ],
    });
    const archThread = makeThread({
      id: 't-arch',
      title: '归档条目',
      archived: true,
      turns: [makeTurn({ id: 'a1', answer: '归档内容' })],
    });
    const session = makeSession({
      current: makeThread({ id: 'empty-cur' }),
      threads: [favThread, archThread],
    });
    const { container: el, onJump, onClose } = mount(session);

    const tabs = Array.from(el.querySelectorAll<HTMLButtonElement>('[role="tab"]'));
    expect(tabs.map((t) => t.textContent?.replace(/\d+$/, ''))).toEqual(['进行中', '已归档', '收藏']);

    // Switch to archived tab: row click must be disabled, restore button works.
    act(() => tabs[1].click());
    const archMain = el.querySelector<HTMLButtonElement>('.sq-hist-row-main');
    expect(archMain?.disabled).toBe(true);
    act(() => archMain?.click());
    expect(session.select).not.toHaveBeenCalled();
    expect(onClose).not.toHaveBeenCalled();

    const restoreBtn = el.querySelector<HTMLButtonElement>('button[aria-label="恢复「归档条目」"]');
    act(() => restoreBtn?.click());
    expect(session.archive).toHaveBeenCalledWith('t-arch', false);

    // Switch to favorites tab: preview highlights favorited turn, jump uses favorited turn source.
    act(() => tabs[2].click());
    expect(el.textContent).toContain('维护虚拟页到物理帧的映射。');
    expect(el.querySelector('.sq-hist-fav-count')?.textContent).toBe('1');
    const jumpBtn = el.querySelector<HTMLButtonElement>('button[aria-label^="跳转到笔记"]');
    act(() => jumpBtn?.click());
    expect(onJump).toHaveBeenCalledWith(favSource);
  });

  it('filters by title, note title, extras, draft, sources, and turn content', () => {
    const t1 = makeThread({
      id: 't1',
      noteID: 'local:n1',
      title: '图算法复习',
      extras: ['local:n2'],
      sources: [makeSource({ quote: '红黑树自平衡性质' })],
      turns: [makeTurn({ question: 'Dijkstra 适用范围', answer: '非负权图最短路径' })],
    });
    const t2 = makeThread({
      id: 't2',
      noteID: 'local:n1',
      title: '未完成草稿',
      draft: '请解释 KMP 前缀函数',
    });
    const session = makeSession({
      current: makeThread({ id: 'empty-cur' }),
      threads: [t1, t2],
    });
    const { container: el } = mount(session);
    const input = el.querySelector<HTMLInputElement>('.sq-hist-search-input')!;

    // Match answer content & highlight
    act(() => setInputValue(input, '最短路径'));
    expect(el.textContent).toContain('图算法复习');
    expect(el.textContent).not.toContain('未完成草稿');
    expect(el.querySelector('mark.sq-hist-mark')?.textContent).toBe('最短路径');
    expect(el.querySelector('[aria-label="搜索结果（1）"]')).not.toBeNull();

    // Match extras note title
    act(() => setInputValue(input, '虚拟内存'));
    expect(el.textContent).toContain('图算法复习');
    expect(el.textContent).not.toContain('未完成草稿');

    // Match draft text
    act(() => setInputValue(input, 'KMP'));
    expect(el.textContent).toContain('未完成草稿');
    expect(el.textContent).not.toContain('图算法复习');

    // No match + clear button
    act(() => setInputValue(input, '不存在的关键词'));
    expect(el.textContent).toContain('没有找到匹配结果');
    const clearBtn = el.querySelector<HTMLButtonElement>('.sq-hist-empty button')!;
    act(() => clearBtn.click());
    expect(input.value).toBe('');
    expect(el.textContent).toContain('图算法复习');
    expect(el.textContent).toContain('未完成草稿');
  });

  it('supports inline rename, archive, delete confirmation, and Escape precedence inside panel', () => {
    const t1 = makeThread({
      id: 't1',
      title: '原标题',
      turns: [makeTurn()],
    });
    const session = makeSession({
      current: makeThread({ id: 'empty-cur' }),
      threads: [t1],
    });
    const { container: el, onClose } = mount(session);

    // Rename dialog: Escape closes dialog, not panel.
    act(() => el.querySelector<HTMLButtonElement>('button[aria-label="重命名「原标题」"]')?.click());
    expect(el.querySelector('[role="dialog"]')).not.toBeNull();
    act(() => {
      el.querySelector('.sq-hist')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    });
    expect(el.querySelector('[role="dialog"]')).toBeNull();
    expect(onClose).not.toHaveBeenCalled();

    // Rename submit trims title and ignores whitespace-only.
    act(() => el.querySelector<HTMLButtonElement>('button[aria-label="重命名「原标题」"]')?.click());
    const renameInput = el.querySelector<HTMLInputElement>('[role="dialog"] input')!;
    const saveBtn = el.querySelector<HTMLButtonElement>('[role="dialog"] .btn-primary')!;
    act(() => setInputValue(renameInput, '   '));
    expect(saveBtn.disabled).toBe(true);
    act(() => setInputValue(renameInput, '  新标题  '));
    expect(saveBtn.disabled).toBe(false);
    act(() => el.querySelector('form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })));
    expect(session.rename).toHaveBeenCalledWith('t1', '新标题');
    expect(el.querySelector('[role="dialog"]')).toBeNull();

    // Archive button
    act(() => el.querySelector<HTMLButtonElement>('button[aria-label="归档「原标题」"]')?.click());
    expect(session.archive).toHaveBeenCalledWith('t1', true);

    // Delete confirmation
    act(() => el.querySelector<HTMLButtonElement>('button[aria-label="删除「原标题」"]')?.click());
    const alertDialog = el.querySelector('[role="alertdialog"]');
    expect(alertDialog?.textContent).toContain('将永久删除「原标题」，此操作无法撤销。');
    act(() => el.querySelector<HTMLButtonElement>('[role="alertdialog"] .btn-danger')?.click());
    expect(session.remove).toHaveBeenCalledWith('t1');

    // Escape closes panel when no dialog is open.
    act(() => {
      el.querySelector('.sq-hist')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('selects thread and closes panel, and guards mutations while session is busy', () => {
    const t1 = makeThread({
      id: 't1',
      title: '可选对话',
      turns: [makeTurn()],
    });
    const activeSession = makeSession({
      current: makeThread({ id: 'empty-cur' }),
      threads: [t1],
    });
    const { container: el, onClose } = mount(activeSession);
    act(() => el.querySelector<HTMLButtonElement>('.sq-hist-row-main')?.click());
    expect(activeSession.select).toHaveBeenCalledWith('t1');
    expect(onClose).toHaveBeenCalledTimes(1);

    // Cleanup and remount with busy: true
    act(() => root!.unmount());
    el.remove();
    const busySession = makeSession({
      busy: true,
      current: makeThread({ id: 'empty-cur' }),
      threads: [t1],
    });
    const mountedBusy = mount(busySession);
    expect(mountedBusy.container.querySelector<HTMLButtonElement>('.sq-hist-row-main')?.disabled).toBe(true);
    expect(mountedBusy.container.querySelector<HTMLButtonElement>('button[aria-label="归档「可选对话」"]')?.disabled).toBe(true);
    expect(mountedBusy.container.querySelector<HTMLButtonElement>('button[aria-label="删除「可选对话」"]')?.disabled).toBe(true);
    // Rename stays available while busy (matches SQSession).
    expect(mountedBusy.container.querySelector<HTMLButtonElement>('button[aria-label="重命名「可选对话」"]')?.disabled).toBe(false);
  });

  it('supports context menu actions, tab keyboard navigation, empty states, note fallbacks, and notice display', () => {
    const emptySession = makeSession({
      notice: '对话未能保存',
      current: makeThread({ id: 'cur-empty' }),
      threads: [],
    });
    const { container: emptyEl } = mount(emptySession, []);
    expect(emptyEl.textContent).toContain('暂无对话');
    expect(emptyEl.querySelector('[role="status"]')?.textContent).toBe('对话未能保存');

    const tabs = Array.from(emptyEl.querySelectorAll<HTMLButtonElement>('[role="tab"]'));
    act(() => {
      tabs[0].dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
    });
    expect(emptyEl.textContent).toContain('暂无归档对话');
    act(() => {
      tabs[1].dispatchEvent(new KeyboardEvent('keydown', { key: 'End', bubbles: true }));
    });
    expect(emptyEl.textContent).toContain('暂无收藏');
    act(() => {
      tabs[2].dispatchEvent(new KeyboardEvent('keydown', { key: 'Home', bubbles: true }));
    });
    expect(emptyEl.textContent).toContain('暂无对话');

    act(() => root!.unmount());
    emptyEl.remove();

    const tAll = makeThread({
      id: 't-all',
      noteID: '',
      title: '全库对话',
      turns: [makeTurn()],
    });
    const tMissing = makeThread({
      id: 't-missing',
      noteID: 'local:gone',
      title: '旧笔记对话',
      draft: '草稿内容',
    });
    const session = makeSession({
      current: makeThread({ id: 'cur-2' }),
      threads: [tAll, tMissing],
    });
    const { container: el, onClose } = mount(session, []);
    expect(el.textContent).toContain('全部笔记');
    expect(el.textContent).toContain('未关联笔记');

    // Open context menu on first row, Escape closes menu first (not panel).
    const row = el.querySelector<HTMLDivElement>('.sq-hist-row')!;
    act(() => {
      row.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: 80, clientY: 120 }));
    });
    expect(el.querySelector('[role="menu"]')).not.toBeNull();
    act(() => {
      el.querySelector('.sq-hist')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    });
    expect(el.querySelector('[role="menu"]')).toBeNull();
    expect(onClose).not.toHaveBeenCalled();

    // Context menu Rename opens dialog.
    act(() => {
      row.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: 80, clientY: 120 }));
    });
    const renameMenuItem = el.querySelectorAll<HTMLButtonElement>('[role="menuitem"]')[0];
    act(() => renameMenuItem.click());
    expect(el.querySelector('[role="dialog"]')).not.toBeNull();
  });

  it('opens context menu via keyboard and navigates menu items with arrow keys', () => {
    const t = makeThread({ id: 't-kb', title: '键盘测试', turns: [makeTurn()] });
    const session = makeSession({ current: makeThread({ id: 'cur-kb' }), threads: [t] });
    const { container: el, onClose } = mount(session);
    const row = el.querySelector<HTMLDivElement>('.sq-hist-row')!;

    act(() => {
      row.dispatchEvent(new KeyboardEvent('keydown', { key: 'F10', shiftKey: true, bubbles: true }));
    });
    const items = Array.from(el.querySelectorAll<HTMLButtonElement>('[role="menuitem"]'));
    expect(items).toHaveLength(3);
    expect(document.activeElement).toBe(items[0]);

    act(() => {
      el.querySelector('[role="menu"]')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }));
    });
    expect(document.activeElement).toBe(items[1]);

    act(() => {
      el.querySelector('[role="menu"]')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    });
    expect(el.querySelector('[role="menu"]')).toBeNull();
    expect(onClose).not.toHaveBeenCalled();
  });

  it('prefers the thread note over a different attached source when jumping in active tab', () => {
    const otherSource = makeSource({ id: 'src-n2', noteID: 'local:n2', title: '第 03 讲 虚拟内存', quote: '其他笔记引用' });
    const t = makeThread({
      id: 't-note',
      noteID: 'local:n1',
      title: '跨笔记对话',
      sources: [otherSource],
      turns: [makeTurn()],
    });
    const session = makeSession({
      current: makeThread({ id: 'cur-3' }),
      threads: [t],
    });
    const { container: el, onJump } = mount(session);
    const jumpBtn = el.querySelector<HTMLButtonElement>('button[aria-label^="跳转到笔记"]')!;
    act(() => jumpBtn.click());
    expect(onJump).toHaveBeenCalledWith(expect.objectContaining({ noteID: 'local:n1' }));
  });

  it('skips follow-up sources with empty noteID when jumping from active or favorites tab', () => {
    const followUp = makeSource({ id: 'fu-1', noteID: '', title: 'AI 回答', quote: '追问片段', heading: '', replyID: 'prev', replyBlock: 0 });
    const ref = makeSource({ id: 'ref-1', noteID: 'local:n2', title: '第 03 讲 虚拟内存', quote: '', heading: '页表' });
    const t = makeThread({
      id: 't-fu',
      noteID: 'local:n1',
      title: '追问对话',
      sources: [followUp],
      turns: [makeTurn({ favorite: true, sources: [followUp], references: [ref] })],
    });
    const session = makeSession({ current: makeThread({ id: 'cur-fu' }), threads: [t] });
    const { container: el, onJump } = mount(session);

    // Active tab falls back to thread noteID instead of empty follow-up noteID.
    act(() => el.querySelector<HTMLButtonElement>('button[aria-label^="跳转到笔记"]')!.click());
    expect(onJump).toHaveBeenLastCalledWith(expect.objectContaining({ noteID: 'local:n1' }));

    // Favorites tab falls back to reference instead of follow-up source.
    act(() => el.querySelectorAll<HTMLButtonElement>('[role="tab"]')[2].click());
    act(() => el.querySelector<HTMLButtonElement>('button[aria-label^="跳转到笔记"]')!.click());
    expect(onJump).toHaveBeenLastCalledWith(ref);
  });
});
