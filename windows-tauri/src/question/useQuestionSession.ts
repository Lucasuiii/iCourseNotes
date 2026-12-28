import { useEffect, useMemo, useRef, useState } from 'react';
import { errorMessage, isTauriRuntime, rpc } from '../lib/ipc';
import type { NoteMeta } from '../lib/types';
import type { Model, Session, Source, Thread, Turn } from './types';

const DEFAULT_TITLE = '新对话';
const SAVE_DEBOUNCE_MS = 250;
const POLL_INTERVAL_MS = 100;
const MAX_QUESTION_LEN = 4000;
const MAX_REASONING_LEN = 8000;
const MAX_TITLE_LEN = 24;
const MAX_HISTORY_TURNS = 65;
const MAX_CACHED_TOKENS = 100_000_000;

type StreamEvent = { kind: string; text: string };
interface LoadResult { workspace: string; threads: Thread[] }
interface PollResult { events: StreamEvent[]; done: boolean }
interface SessionState {
  ready: boolean;
  busy: boolean;
  notice: string;
  current: Thread;
  others: Thread[];
  models: Model[];
  usage: number;
  lastWindow: number | undefined;
}

const newId = (): string =>
  typeof globalThis.crypto?.randomUUID === 'function'
    ? globalThis.crypto.randomUUID()
    : 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (c) => {
        const r = (Math.random() * 16) | 0;
        return (c === 'x' ? r : (r & 0x3) | 0x8).toString(16);
      });

const makeThread = (noteID: string): Thread => ({
  id: newId(), noteID, title: DEFAULT_TITLE, updated: Date.now(), archived: false,
  draft: '', sources: [], turns: [], scope: 'library', extras: [],
  transcript: false, annotations: false, figures: false, web: false,
});

const arr = <T,>(v: unknown): T[] => (Array.isArray(v) ? (v as T[]) : []);
const normalizeThread = (t: Thread): Thread => ({
  ...t,
  title: typeof t.title === 'string' && t.title ? t.title : DEFAULT_TITLE,
  updated: typeof t.updated === 'number' && Number.isFinite(t.updated) ? t.updated : Date.now(),
  archived: Boolean(t.archived),
  draft: typeof t.draft === 'string' ? t.draft : '',
  sources: arr<Source>(t.sources),
  turns: arr<Turn>(t.turns).map((turn) => {
    const copy: Turn = {
      ...turn, sources: arr<Source>(turn.sources), tools: arr<string>(turn.tools),
      references: arr<Source>(turn.references), favorite: Boolean(turn.favorite),
    };
    if (copy.contextNotes !== undefined && !Array.isArray(copy.contextNotes)) delete copy.contextNotes;
    if (copy.webSources !== undefined && !Array.isArray(copy.webSources)) delete copy.webSources;
    return copy;
  }),
  contextID: t.contextID ?? undefined,
  nativeSession: typeof t.nativeSession === 'string' && t.nativeSession ? t.nativeSession : undefined,
  scope: typeof t.scope === 'string' && t.scope ? t.scope : 'library',
  extras: arr<string>(t.extras),
  transcript: Boolean(t.transcript),
  annotations: Boolean(t.annotations),
  figures: Boolean(t.figures),
  web: Boolean(t.web),
});

const contextNote = (t: Thread): string => t.contextID ?? t.noteID;
const hasContent = (t: Thread): boolean =>
  t.turns.length > 0 || t.sources.length > 0 || t.draft.trim().length > 0 ||
  t.title !== DEFAULT_TITLE || t.extras.length > 0 || contextNote(t) !== t.noteID ||
  t.scope !== 'library' || t.transcript || t.annotations || t.figures || t.web;
const recordsOf = (current: Thread, others: Thread[]): Thread[] => (hasContent(current) ? [current, ...others] : others);
const sameSource = (a: Source, b: Source): boolean =>
  a.replyID === b.replyID && a.replyBlock === b.replyBlock &&
  a.noteID === b.noteID && a.heading === b.heading && a.quote === b.quote && a.anchor === b.anchor;
const cloneTurn = (t: Turn): Turn => ({
  ...t,
  sources: t.sources.map((s) => ({ ...s })),
  tools: [...t.tools],
  references: t.references.map((r) => ({ ...r })),
  ...(t.contextNotes ? { contextNotes: [...t.contextNotes] } : {}),
  ...(t.webSources ? { webSources: [...t.webSources] } : {}),
});
const cloneThread = (t: Thread): Thread => ({
  ...t, sources: t.sources.map((s) => ({ ...s })), extras: [...t.extras], turns: t.turns.map(cloneTurn),
});
const isHttpsUrl = (value: string): boolean => {
  try {
    const url = new URL(value);
    return url.protocol === 'https:' && Boolean(url.hostname) && !url.username && !url.password;
  } catch {
    return false;
  }
};
const truncate = (s: string, max: number): string => {
  const chars = Array.from(s);
  return chars.length <= max ? s : chars.slice(0, max).join('');
};
const parseIntStrict = (text: string): number | undefined => {
  const trimmed = text.trim();
  const n = /^-?\d+$/.test(trimmed) ? Number(trimmed) : NaN;
  return Number.isSafeInteger(n) ? n : undefined;
};
const parseRef = (target: string, titles: Map<string, string>): Source | null => {
  const idx = target.indexOf('#');
  const noteID = idx >= 0 ? target.slice(0, idx) : target;
  const title = titles.get(noteID);
  if (!title) return null;
  return { id: newId(), noteID, title, quote: '', heading: idx >= 0 ? truncate(target.slice(idx + 1), 500).trim() : '' };
};

const PATCH_RULES: Array<[keyof Thread, (v: unknown) => boolean, boolean]> = [
  ['draft', (v) => typeof v === 'string', true],
  ['title', (v) => typeof v === 'string', true],
  ['sources', Array.isArray, false],
  ['contextID', () => true, false],
  ['scope', (v) => typeof v === 'string', false],
  ['extras', Array.isArray, false],
  ['transcript', (v) => typeof v === 'boolean', false],
  ['annotations', (v) => typeof v === 'boolean', false],
  ['figures', (v) => typeof v === 'boolean', false],
  ['web', (v) => typeof v === 'boolean', false],
];

class QuestionController {
  state: SessionState = {
    ready: false, busy: false, notice: '', current: makeThread(''),
    others: [], models: [], usage: 0, lastWindow: undefined,
  };
  private mounted = false;
  private activated = false;
  private enabled = false;
  private noteID = '';
  private titles = new Map<string, string>();
  private workspace: string | null = null;
  private loading = false;
  private loadSeq = 0;
  private pending: Source[] = [];
  private prevAnswer: Turn | null = null;
  private startedAt: number | null = null;
  private genSeq = 0;
  private activeReq: string | null = null;
  private pollTimer: ReturnType<typeof setTimeout> | null = null;
  private modelsSeq = 0;
  private saveTimer: ReturnType<typeof setTimeout> | null = null;
  private saving?: Promise<void>;
  private queuedSave: { ws: string; snapshot: Thread[] } | null = null;

  constructor(private notify: (next: SessionState) => void) {}

  private set(partial: Partial<SessionState>): void {
    this.state = { ...this.state, ...partial };
    if (this.mounted) this.notify(this.state);
  }

  private updateCurrent(patch: Partial<Thread>, debounce = false): void {
    this.set({ current: { ...this.state.current, ...patch, updated: Date.now() } });
    this.persist(debounce);
  }

  private mutateOther(id: string, fn: (t: Thread) => Thread): void {
    const idx = this.state.others.findIndex((t) => t.id === id);
    if (idx < 0) return;
    const others = [...this.state.others];
    others[idx] = fn(others[idx]);
    this.set({ others });
    this.persist(false);
  }

  private clearTimer(key: 'pollTimer' | 'saveTimer'): void {
    if (this[key] !== null) {
      clearTimeout(this[key]!);
      this[key] = null;
    }
  }

  mount(): void {
    this.mounted = true;
  }

  unmount(): void {
    this.mounted = false;
    const hadPendingSave = this.saveTimer !== null;
    this.clearTimer('saveTimer');
    this.clearTimer('pollTimer');
    const ws = this.workspace;
    if (!ws && this.loading) {
      this.loadSeq++;
      this.loading = false;
    }
    if (this.state.busy) {
      this.genSeq++;
      const requestId = this.activeReq;
      this.activeReq = null;
      if (ws && requestId) void rpc.call('question.stop', { workspace: ws, requestId }).catch(() => {});
      if (ws && this.state.ready) this.enqueueSave(ws, this.snapshot());
      this.state = { ...this.state, busy: false };
      this.prevAnswer = null;
      this.startedAt = null;
    } else if (hadPendingSave && ws && this.state.ready) {
      this.enqueueSave(ws, this.snapshot());
    }
  }

  sync(noteID: string, titles: Map<string, string>, enabled: boolean): void {
    const wasEnabled = this.enabled;
    this.noteID = noteID;
    this.titles = titles;
    this.enabled = enabled;
    if (enabled) this.activated = true;

    // Match macOS SQPanel.onDisappear: flush unsaved debounced draft when closing panel.
    if (wasEnabled && !enabled) {
      if (this.saveTimer !== null) this.persist(false);
      return;
    }
    if (this.activated && !this.workspace && !this.loading) {
      this.load();
      return;
    }
    // Restore by noteID only when opening (false -> true) or before an active note is set.
    // While the panel remains open, switching notes preserves the current conversation.
    if (!this.state.ready || !enabled) return;
    if ((!wasEnabled || !this.state.current.noteID) && noteID && !this.state.busy && this.state.current.noteID !== noteID) {
      this.restore(noteID, true);
    } else if (this.state.current.noteID) {
      const { sources, added } = this.takePending(this.state.current.sources);
      if (added) this.updateCurrent({ sources });
    }
  }

  private load(): void {
    this.loading = true;
    const seq = ++this.loadSeq;
    rpc.call<LoadResult>('question.load', {})
      .then((res) => {
        if (!this.mounted || this.loadSeq !== seq) return;
        this.loading = false;
        if (!res || typeof res.workspace !== 'string' || !res.workspace) {
          this.set({ notice: '无法加载对话，原文件已保留。' });
          return;
        }
        this.workspace = res.workspace;
        const saved = arr<Thread>(res.threads).map(normalizeThread).filter(hasContent);
        this.state = { ...this.state, ready: true, others: saved };
        if (this.enabled && this.noteID) this.restore(this.noteID, true);
        else this.notify(this.state);
        this.refreshModels();
      })
      .catch(() => {
        if (!this.mounted || this.loadSeq !== seq) return;
        this.loading = false;
        this.workspace = null;
        this.set({ ready: false, notice: '无法加载对话，原文件已保留。' });
      });
  }

  private snapshot(): Thread[] {
    const { current, others, busy } = this.state;
    const list = recordsOf(current, others).map(cloneThread);
    // Never commit a provisional retry or in-flight turn during autosave.
    if (list.length > 0 && hasContent(current) && list[0].turns.length > 0) {
      const last = list[0].turns.length - 1;
      if (this.prevAnswer) list[0].turns[last] = cloneTurn(this.prevAnswer);
      else if (busy) {
        delete list[0].turns[last].activity;
        list[0].turns[last].error = '生成中断';
      }
    }
    return list;
  }

  private enqueueSave(ws: string, snapshot: Thread[]): void {
    this.queuedSave = { ws, snapshot };
    if (!this.saving) this.saving = this.drainSaves();
  }

  private async drainSaves(): Promise<void> {
    while (this.queuedSave) {
      const { ws, snapshot } = this.queuedSave;
      this.queuedSave = null;
      try {
        await rpc.call('question.save', { workspace: ws, threads: snapshot });
      } catch (err) {
        if (this.mounted && this.workspace === ws) {
          this.set({ notice: errorMessage(err) || '对话未能保存，请检查磁盘。' });
        }
      }
    }
    this.saving = undefined;
  }

  async flush(): Promise<void> {
    if (this.saveTimer !== null) this.persist(false);
    await this.saving;
  }

  private persist(debounce: boolean): void {
    if (!this.state.ready || !this.workspace) return;
    const ws = this.workspace;
    this.clearTimer('saveTimer');
    if (debounce) {
      this.saveTimer = setTimeout(() => {
        this.saveTimer = null;
        if (this.state.ready && this.workspace === ws) this.enqueueSave(ws, this.snapshot());
      }, SAVE_DEBOUNCE_MS);
    } else {
      this.enqueueSave(ws, this.snapshot());
    }
  }

  private takePending(base: Source[]): { sources: Source[]; added: boolean } {
    if (!this.pending.length) return { sources: base, added: false };
    const queued = this.pending;
    this.pending = [];
    const next = [...base];
    let added = false;
    for (const src of queued) {
      if (!next.some((s) => sameSource(s, src))) {
        next.push(src.id ? { ...src } : { ...src, id: newId() });
        added = true;
      }
    }
    return { sources: added ? next : base, added };
  }

  private activate(thread: Thread, skipSave = false, keepCurrent = true): void {
    if (this.state.busy) return;
    const cur = this.state.current;
    const kept = keepCurrent && cur.id !== thread.id && cur.noteID && hasContent(cur) ? [...this.state.others, cur] : this.state.others;
    const others = kept.filter((t) => t.id !== thread.id);
    const { sources, added } = this.takePending(thread.sources);
    const shouldSave = !skipSave || added;
    this.set({ current: { ...thread, sources, updated: shouldSave ? Date.now() : thread.updated }, others, lastWindow: undefined, usage: 0 });
    if (shouldSave) this.persist(false);
  }

  private restore(note: string, skipSave = false, keepCurrent = true): void {
    if (!note) return;
    const recent = this.state.others
      .filter((t) => !t.archived && t.noteID === note)
      .reduce<Thread | undefined>((best, t) => (!best || t.updated > best.updated ? t : best), undefined);
    this.activate(recent ?? makeThread(note), skipSave, keepCurrent);
  }

  refreshModels = (): void => {
    const ws = this.workspace;
    if (!ws) return;
    const seq = ++this.modelsSeq;
    rpc.call<{ models: Model[] }>('question.models', { workspace: ws })
      .then((res) => {
        if (this.mounted && this.workspace === ws && this.modelsSeq === seq) this.set({ models: arr<Model>(res?.models) });
      })
      .catch((err) => {
        if (this.mounted && this.workspace === ws && this.modelsSeq === seq && !this.state.notice) {
          this.set({ notice: errorMessage(err) || '未能加载模型列表。' });
        }
      });
  };

  patch = (changes: Partial<Thread>): void => {
    const next: Record<string, unknown> = { ...this.state.current };
    let changed = false;
    let nonDraft = false;
    for (const [key, valid, whileBusy] of PATCH_RULES) {
      if (!(key in changes) || (!whileBusy && this.state.busy) || !valid(changes[key])) continue;
      const value = key === 'contextID' ? (changes[key] ?? undefined) : changes[key];
      if (next[key] !== value) {
        next[key] = value;
        changed = true;
        if (key !== 'draft') nonDraft = true;
      }
    }
    if (changed) this.updateCurrent(next as Partial<Thread>, !nonDraft);
  };

  attach = (source: Source): void => {
    if (!source.quote) return;
    const item: Source = source.id ? { ...source } : { ...source, id: newId() };
    // Queue while closed, loading, or before a note is bound so quotes attach to the right note.
    if (!this.enabled || !this.state.ready || (!this.state.current.noteID && this.noteID)) {
      this.pending.push(item);
      return;
    }
    if (!this.state.current.sources.some((s) => sameSource(s, item))) {
      this.updateCurrent({ sources: [...this.state.current.sources, item] });
    }
  };

  create = (noteID: string): void => this.activate(makeThread(noteID));
  select = (id: string): void => {
    const target = this.state.others.find((t) => t.id === id && !t.archived);
    if (target) this.activate(target);
  };

  rename = (id: string, title: string): void => {
    const trimmed = title.trim();
    if (!trimmed) return;
    if (id === this.state.current.id) this.updateCurrent({ title: trimmed });
    else this.mutateOther(id, (t) => ({ ...t, title: trimmed }));
  };

  private release(threadId: string): void {
    const ws = this.workspace;
    if (ws && threadId) {
      void rpc.call('question.release', { workspace: ws, threadId }).catch(() => {});
    }
  }

  archive = (id: string, archived: boolean): void => {
    if (this.state.busy) return;
    if (id === this.state.current.id) {
      if (!archived) return;
      this.release(id);
      const item: Thread = { ...this.state.current, archived: true };
      this.state = { ...this.state, others: [...this.state.others, item] };
      this.restore(item.noteID, false, false);
    } else {
      if (!this.state.others.some((t) => t.id === id)) return;
      if (archived) this.release(id);
      this.mutateOther(id, (t) => ({ ...t, archived }));
    }
  };

  remove = (id: string): void => {
    if (this.state.busy) return;
    if (id === this.state.current.id) {
      this.release(id);
      this.restore(this.state.current.noteID, false, false);
      return;
    }
    const others = this.state.others.filter((t) => t.id !== id);
    if (others.length === this.state.others.length) return;
    this.release(id);
    this.set({ others });
    this.persist(false);
  };

  favorite = (turnId: string): void => {
    const cur = this.state.current;
    const idx = cur.turns.findIndex((t) => t.id === turnId);
    if (idx < 0) return;
    const turns = [...cur.turns];
    turns[idx] = { ...turns[idx], favorite: !turns[idx].favorite };
    this.updateCurrent({ turns });
  };

  private finish(error?: string, overrideTitle?: string, checkpoint?: string): void {
    const cur = this.state.current;
    const turns = [...cur.turns];
    const last = turns.length - 1;
    const elapsed = this.startedAt === null ? undefined : Math.max(0, Math.round(performance.now() - this.startedAt));
    this.startedAt = null;
    let notice = this.state.notice;
    let nativeSession = cur.nativeSession;
    if (last >= 0) {
      const tail: Turn = { ...turns[last] };
      delete tail.activity;
      if (this.prevAnswer && error) {
        turns[last] = cloneTurn(this.prevAnswer);
        notice = `${error}，已保留原回答。`;
      } else {
        if (elapsed !== undefined) tail.elapsedMS = elapsed;
        if (error) {
          turns[last] = { ...tail, error };
        } else {
          nativeSession = checkpoint;
          turns[last] = tail;
          if (this.prevAnswer?.favorite) turns.splice(last, 0, cloneTurn(this.prevAnswer));
        }
      }
    }
    this.prevAnswer = null;
    this.activeReq = null;
    this.clearTimer('pollTimer');
    const nextCur: Thread = { ...cur, title: overrideTitle ?? cur.title, turns, updated: Date.now() };
    if (nativeSession) nextCur.nativeSession = nativeSession;
    else delete nextCur.nativeSession;
    this.set({ busy: false, notice, current: nextCur });
    this.persist(false);
  }

  stop = (): void => {
    if (!this.state.busy) return;
    const ws = this.workspace;
    const requestId = this.activeReq;
    this.genSeq++;
    this.clearTimer('pollTimer');
    this.activeReq = null;
    this.finish('已停止生成');
    if (ws && requestId) void rpc.call('question.stop', { workspace: ws, requestId }).catch(() => {});
  };

  send = (model: Model, effort: string, retry = false): void => {
    if (!this.state.ready || this.state.busy || !this.workspace || !model?.id) return;
    const ws = this.workspace;
    const cur = this.state.current;
    const lastTurn = cur.turns[cur.turns.length - 1];
    const question = (retry ? lastTurn?.question : cur.draft.trim()) ?? '';
    const sources = retry ? lastTurn?.sources ?? [] : cur.sources;
    if (!question) return;
    if (Array.from(question).length > MAX_QUESTION_LEN) {
      this.set({ notice: `请将问题缩短到 ${MAX_QUESTION_LEN} 字以内。` });
      return;
    }

    const baseTurns = [...cur.turns];
    if (retry) this.prevAnswer = baseTurns.pop() ?? null;
    const suggest = !retry && baseTurns.length === 0 && cur.title === DEFAULT_TITLE;
    const nextTitle = suggest ? truncate(question.split(/\s+/).join(' '), MAX_TITLE_LEN) : cur.title;
    const working: Turn = {
      id: newId(), question, sources: sources.map((s) => ({ ...s })), model: model.label,
      answer: '', tools: [], references: [], favorite: false, origin: contextNote(cur),
    };
    const index = baseTurns.length;
    const prevNativeSession = retry ? undefined : cur.nativeSession;
    const nextCur: Thread = {
      ...cur, title: nextTitle, draft: retry ? cur.draft : '', sources: retry ? cur.sources : [],
      turns: [...baseTurns, working], updated: Date.now(),
    };
    delete nextCur.nativeSession;
    this.startedAt = performance.now();
    this.set({ busy: true, notice: '', current: nextCur, lastWindow: undefined, usage: 0 });
    this.persist(false);

    const request = {
      ...cloneThread(nextCur), noteID: contextNote(nextCur), draft: '', sources: [],
      ...(prevNativeSession ? { nativeSession: prevNativeSession } : {}),
      web: nextCur.web === true, suggestTitle: suggest,
      turns: nextCur.turns.slice(-MAX_HISTORY_TURNS).map((t) => {
        const copy = cloneTurn(t);
        delete copy.reasoning;
        delete copy.activity;
        delete copy.elapsedMS;
        delete copy.contextNotes;
        delete copy.reused;
        delete copy.cachedTokens;
        delete copy.webSources;
        return copy;
      }),
    };

    const requestTitle = nextCur.title;
    const requestId = newId();
    const seq = ++this.genSeq;
    this.activeReq = requestId;
    let suggestion: string | undefined;
    let checkpoint: string | undefined;
    const stale = () => !this.mounted || this.genSeq !== seq || this.workspace !== ws || this.activeReq !== requestId;
    const syncWorking = (lastWindow: number | undefined, usage: number, answer?: string) => {
      const live = this.state.current;
      const turns = [...live.turns];
      if (index < turns.length) {
        turns[index] = { ...cloneTurn(working), ...(answer !== undefined ? { answer } : {}), favorite: turns[index].favorite };
        this.state = { ...this.state, lastWindow, usage, current: { ...live, turns } };
      }
    };

    const schedulePoll = () => {
      this.clearTimer('pollTimer');
      this.pollTimer = setTimeout(() => {
        this.pollTimer = null;
        if (stale()) return;
        rpc.call<PollResult>('question.poll', { workspace: ws, requestId })
          .then((res) => {
            if (stale()) return;
            let dirty = false;
            let { lastWindow, usage } = this.state;
            for (const ev of arr<StreamEvent>(res?.events)) {
              if (ev.kind === 'checkpoint') checkpoint = ev.text;
              else if (ev.kind === 'title' && suggest && ev.text && Array.from(ev.text).length <= MAX_TITLE_LEN) suggestion = ev.text;
              else if (ev.kind === 'window') lastWindow = parseIntStrict(ev.text) ?? lastWindow;
              else if (ev.kind === 'usage') usage = parseIntStrict(ev.text) ?? 0;
              else if (ev.kind === 'partial') { working.answer = ev.text; dirty = true; }
              else if (ev.kind === 'activity') { working.activity = ev.text; dirty = true; }
              else if (ev.kind === 'summary') {
                working.reasoning = truncate((working.reasoning !== undefined ? `${working.reasoning}\n\n` : '') + ev.text, MAX_REASONING_LEN);
                dirty = true;
              } else if (ev.kind === 'tool') { delete working.activity; working.tools.push(ev.text); dirty = true; }
              else if (ev.kind === 'reused') { working.reused = true; dirty = true; }
              else if (ev.kind === 'cache') {
                const hits = parseIntStrict(ev.text);
                if (hits !== undefined && hits >= 0 && hits <= MAX_CACHED_TOKENS) {
                  working.cachedTokens = (working.cachedTokens ?? 0) + hits;
                  dirty = true;
                }
              } else if (ev.kind === 'context') {
                working.contextNotes = [...(working.contextNotes ?? []), ev.text];
                dirty = true;
              } else if (ev.kind === 'webSource') {
                if (isHttpsUrl(ev.text)) {
                  working.webSources = [...(working.webSources ?? []), ev.text];
                  dirty = true;
                }
              } else if (ev.kind === 'reference') {
                const ref = parseRef(ev.text, this.titles);
                if (ref && !working.references.some((r) => r.noteID === ref.noteID && r.heading === ref.heading)) {
                  working.references.push(ref);
                  dirty = true;
                }
              } else if (ev.kind === 'error') { this.finish(ev.text); return; }
              else if (ev.kind === 'answer') {
                if (!ev.text.trim()) { this.finish('服务未返回回答'); return; }
                syncWorking(lastWindow, usage, ev.text);
                this.finish(undefined, suggestion && this.state.current.title === requestTitle ? suggestion : undefined, checkpoint);
                return;
              }
            }
            if (dirty) { syncWorking(lastWindow, usage); if (this.mounted) this.notify(this.state); }
            else if (lastWindow !== this.state.lastWindow || usage !== this.state.usage) this.set({ lastWindow, usage });
            if (res?.done) this.finish('生成中断，请检查本机服务后重试');
            else schedulePoll();
          })
          .catch(() => {
            if (stale()) return;
            this.finish('生成中断，请检查本机服务后重试');
            void rpc.call('question.stop', { workspace: ws, requestId }).catch(() => {});
          });
      }, POLL_INTERVAL_MS);
    };

    rpc.call('question.start', { workspace: ws, requestId, thread: request, modelId: model.id, effort, retry }).then(
      () => {
        if (stale()) void rpc.call('question.stop', { workspace: ws, requestId }).catch(() => {});
        else schedulePoll();
      },
      (err) => { if (!stale()) this.finish(errorMessage(err) || '生成中断，请检查本机服务后重试'); }
    );
  };
}

export function useQuestionSession(noteID: string, notes: NoteMeta[], enabled: boolean): Session {
  const ref = useRef<QuestionController | null>(null);
  const [, render] = useState<SessionState | null>(null);
  if (!ref.current) ref.current = new QuestionController(render);
  const ctrl = ref.current;
  const state = ctrl.state;
  const titles = useMemo(() => {
    const map = new Map<string, string>();
    for (const n of notes) {
      if (!map.has(n.id)) map.set(n.id, n.course_title ? `${n.course_title} · ${n.title}` : n.title);
    }
    return map;
  }, [notes]);

  useEffect(() => { ctrl.mount(); return () => ctrl.unmount(); }, [ctrl]);
  useEffect(() => { ctrl.sync(noteID, titles, enabled); }, [ctrl, noteID, titles, enabled]);

  useEffect(() => {
    if (!state.ready || !isTauriRuntime()) return;
    // WebView destruction does not run React cleanups. Drain the last draft before closing.
    const listener = import('@tauri-apps/api/window').then(({ getCurrentWindow }) =>
      getCurrentWindow().onCloseRequested(() => ctrl.flush())
    );
    return () => { void listener.then(unlisten => unlisten()); };
  }, [ctrl, state.ready]);

  const threads = useMemo(() => recordsOf(state.current, state.others), [state.current, state.others]);
  return {
    ready: state.ready, busy: state.busy, notice: state.notice, current: state.current,
    threads, models: state.models, usage: state.usage, lastWindow: state.lastWindow,
    patch: ctrl.patch, attach: ctrl.attach, create: ctrl.create, select: ctrl.select,
    rename: ctrl.rename, archive: ctrl.archive, remove: ctrl.remove, favorite: ctrl.favorite,
    send: ctrl.send, stop: ctrl.stop, refreshModels: ctrl.refreshModels,
  };
}
