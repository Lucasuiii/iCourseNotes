import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react';
import {
  ArrowUp, ChevronDown, ChevronRight, FileText, History as HistoryIcon,
  MessageSquarePlus, MessageSquareQuote, Plus, RefreshCw, Square, X,
} from 'lucide-react';
import { native } from '../lib/ipc';
import type { NoteMeta } from '../lib/types';
import { History } from './History';
import { Transcript } from './Transcript';
import type { Heading, Model, PanelProps, Source } from './types';
import './panel.css';

const MAX_Q = 4000, WARN_Q = 3600, MAX_SAVE = 8000, MAX_URL = 2048, MAX_HEAD = 500;
const MODEL_KEY = 'icoursenotes.question.modelId';
const EFFORT_KEY = 'icoursenotes.question.effort';
const CTRL_CHARS = /[\u0000-\u001f\u007f]/;

const SCOPES = [
  ['selection', '仅引用与对话'], ['note', '本篇与参考笔记'],
  ['course', '同课程'], ['library', '全库索引'],
] as const;
const EFFORTS: Record<string, string> = { minimal: '极简', low: '低', medium: '中', high: '高', xhigh: '极高', max: '最高' };
const PROVIDERS: Record<string, string> = {
  agy: 'AGY', codex: 'Codex', claude: 'Claude', openai: 'OpenAI',
  anthropic: 'Anthropic', deepseek: 'DeepSeek', configured: '我的模型',
};

const readStored = (k: string) => {
  try { return typeof window !== 'undefined' ? window.localStorage.getItem(k) ?? '' : ''; } catch { return ''; }
};
const writeStored = (k: string, v: string) => {
  try {
    if (typeof window === 'undefined') return;
    if (v) window.localStorage.setItem(k, v); else window.localStorage.removeItem(k);
  } catch { /* ignore */ }
};
const noteLabel = (n: NoteMeta) => (n.course_title ? `${n.course_title} · ${n.title}` : n.title);
const cpLen = (s: string) => Array.from(s).length;
const newId = (prefix: string) =>
  typeof globalThis.crypto?.randomUUID === 'function'
    ? globalThis.crypto.randomUUID()
    : `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;

function resolveNoteReference(raw: string, map: Map<string, NoteMeta>): Source | null {
  const target = raw.startsWith('note:') ? raw.slice(5) : raw;
  const hash = target.indexOf('#');
  const noteID = (hash === -1 ? target : target.slice(0, hash)).trim();
  const note = noteID ? map.get(noteID) : undefined;
  if (!note) return null;
  const heading = hash === -1 ? '' : target.slice(hash + 1).trim().slice(0, MAX_HEAD);
  return { id: heading ? `ref:${noteID}#${heading}` : `ref:${noteID}`, noteID, title: noteLabel(note), quote: '', heading };
}

export function validateExternalHttpsUrl(raw: string): string | null {
  if (typeof raw !== 'string') return null;
  const s = raw.trim();
  if (!s || s.length > MAX_URL || CTRL_CHARS.test(s)) return null;
  try {
    const u = new URL(s);
    return u.protocol === 'https:' && u.hostname && !u.username && !u.password ? u.href : null;
  } catch { return null; }
}

const fmtUsage = (n: number) =>
  n >= 10000 ? `${(n / 10000).toFixed(1).replace(/\.0$/, '')} 万字`
    : n >= 1000 ? `${(n / 1000).toFixed(1).replace(/\.0$/, '')}k 字` : `${n} 字`;

async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard?.writeText) { await navigator.clipboard.writeText(text); return true; }
  } catch { /* fallback */ }
  try {
    const el = document.createElement('textarea');
    el.value = text;
    el.readOnly = true;
    el.style.cssText = 'position:fixed;opacity:0';
    document.body.appendChild(el);
    el.select();
    const ok = document.execCommand('copy');
    el.remove();
    return ok;
  } catch { return false; }
}

function OutlineRail({ items, active, onSelect }: { items: Heading[]; active: string; onSelect(h: Heading): void }) {
  const railRef = useRef<HTMLElement>(null);
  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null);
  const [previewY, setPreviewY] = useState(64);
  const hovered = hoveredIdx !== null ? items[hoveredIdx] ?? null : null;

  useEffect(() => { setHoveredIdx(null); }, [items]);

  const showAt = (idx: number, el: HTMLElement) => {
    setHoveredIdx(idx);
    const rail = railRef.current?.getBoundingClientRect();
    if (!rail) return;
    const btn = el.getBoundingClientRect();
    const mid = btn.top - rail.top + btn.height / 2;
    setPreviewY(Math.min(Math.max(48, mid), Math.max(48, rail.height - 48)));
  };

  return (
    <nav ref={railRef} className="sq-outline" aria-label="笔记大纲" onMouseLeave={() => setHoveredIdx(null)}>
      <div className="sq-outline-scroll">
        {items.map((item, idx) => {
          const isCur = item.id === active;
          const dist = hoveredIdx !== null ? Math.abs(hoveredIdx - idx) : 4;
          const w = Math.max(Math.max(5, 11 - item.level), dist < 4 ? [20, 15, 11, 7][dist] : 0);
          return (
            <button key={item.id} type="button" aria-label={item.title} aria-current={isCur ? 'true' : undefined}
              className={`sq-outline-tick${isCur ? ' is-active' : ''}${hoveredIdx === idx ? ' is-hovered' : ''}`}
              onMouseEnter={(e) => showAt(idx, e.currentTarget)} onFocus={(e) => showAt(idx, e.currentTarget)}
              onBlur={() => setHoveredIdx((v) => (v === idx ? null : v))}
              onClick={() => { setHoveredIdx(null); onSelect(item); }}>
              <span className="sq-outline-bar" style={{ width: `${w}px` }} />
            </button>
          );
        })}
      </div>
      {hovered && (
        <div className="sq-outline-preview" style={{ top: `${previewY}px` }} aria-hidden="true">
          <div className="sq-outline-preview-title">{hovered.title}</div>
          {hovered.preview && <div className="sq-outline-preview-text">{hovered.preview}</div>}
        </div>
      )}
    </nav>
  );
}

export function Panel({ session, notes, noteID, headings, section, focus, dark, copy, setCopy, onClose, onJump, onSave }: PanelProps) {
  const cur = session.current;
  const ctxNote = cur.contextID ?? cur.noteID;
  const [showHistory, setShowHistory] = useState(false);
  const [popover, setPopover] = useState<'none' | 'context' | 'settings'>('none');
  const [extrasOpen, setExtrasOpen] = useState(false);
  const [extraFilter, setExtraFilter] = useState('');
  const [modelId, setModelId] = useState(() => readStored(MODEL_KEY));
  const [effort, setEffort] = useState(() => readStored(EFFORT_KEY));
  const [notice, setNotice] = useState<{ text: string; kind: 'warn' | 'info' } | null>(null);
  const [reveal, setReveal] = useState<Source | null>(null);

  const inputRef = useRef<HTMLTextAreaElement>(null);
  const composerRef = useRef<HTMLDivElement>(null);
  const composingRef = useRef(false);
  const timerRef = useRef<number | null>(null);

  const noteMap = useMemo(() => {
    const m = new Map<string, NoteMeta>();
    for (const n of notes) if (!m.has(n.id)) m.set(n.id, n);
    return m;
  }, [notes]);

  const model = useMemo(
    // Never reroute a conversation if the explicitly selected service disappears.
    () => modelId ? session.models.find((m) => m.id === modelId) : session.models[0],
    [session.models, modelId]
  );
  const eff = model && effort && model.efforts.includes(effort) ? effort : '';

  const showNotice = useCallback((text: string, kind: 'warn' | 'info' = 'info') => {
    if (timerRef.current !== null) { window.clearTimeout(timerRef.current); timerRef.current = null; }
    setNotice({ text, kind });
    if (kind === 'info') timerRef.current = window.setTimeout(() => { setNotice(null); timerRef.current = null; }, 2200);
  }, []);

  useEffect(() => () => { if (timerRef.current !== null) window.clearTimeout(timerRef.current); }, []);
  useEffect(() => { setReveal(null); }, [cur.id]);
  useEffect(() => { if (!showHistory && session.ready) inputRef.current?.focus(); }, [focus, showHistory, session.ready]);
  useEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(Math.max(el.scrollHeight, 44), 168)}px`;
  }, [cur.draft, showHistory]);
  useEffect(() => {
    if (popover === 'none') return;
    const onPtr = (e: PointerEvent) => { if (composerRef.current && !composerRef.current.contains(e.target as Node)) setPopover('none'); };
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key === 'Escape') { e.stopPropagation(); setPopover('none'); inputRef.current?.focus(); }
    };
    document.addEventListener('pointerdown', onPtr);
    document.addEventListener('keydown', onKey);
    return () => { document.removeEventListener('pointerdown', onPtr); document.removeEventListener('keydown', onKey); };
  }, [popover]);

  const pickModel = (m: Model) => {
    setModelId(m.id);
    writeStored(MODEL_KEY, m.id);
    if (effort && !m.efforts.includes(effort)) { setEffort(''); writeStored(EFFORT_KEY, ''); }
  };
  const pickEffort = (v: string) => { setEffort(v); writeStored(EFFORT_KEY, v); };

  const trimmed = cur.draft.trim();
  const draftLen = useMemo(() => cpLen(trimmed), [trimmed]);
  const overLimit = draftLen > MAX_Q;

  const send = useCallback((retry = false) => {
    if (!session.ready || session.busy || (!retry && (!trimmed || overLimit))) return;
    if (!model) { setPopover('settings'); showNotice('请先选择或刷新可用模型。', 'warn'); return; }
    setNotice(null);
    setPopover('none');
    session.send(model, eff, retry);
  }, [session, trimmed, overLimit, model, eff, showNotice]);

  const onComposerKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    const ne = e.nativeEvent as unknown as { isComposing?: boolean; keyCode?: number };
    if (e.key !== 'Enter' || composingRef.current || ne.isComposing || ne.keyCode === 229) return;
    if (e.metaKey || e.ctrlKey || !e.shiftKey) { e.preventDefault(); send(false); }
  };

  const showSource = useCallback((source: Source) => {
    if (!source.replyID) { onJump(source); return; }
    if (!cur.turns.some((t) => t.id === source.replyID)) {
      showNotice('原回答已重新生成，引用文本仍保留。', 'warn');
      return;
    }
    setReveal({ ...source, id: newId('reveal') });
  }, [cur.turns, onJump, showNotice]);

  const handleAction = useCallback((action: string, id: string, value: string) => {
    const idx = cur.turns.findIndex((t) => t.id === id);
    if (idx === -1) return;
    const turn = cur.turns[idx];
    if (action === 'followUp') {
      if (!session.ready || !turn.answer || (session.busy && idx === cur.turns.length - 1)) return;
      let parsed: { quote?: unknown; block?: unknown };
      try { parsed = JSON.parse(value); } catch { return; }
      const quote = typeof parsed?.quote === 'string' ? parsed.quote.trim() : '';
      if (!quote || typeof parsed.block !== 'number' || !Number.isInteger(parsed.block)) return;
      session.attach({ id: newId('followup'), noteID: '', title: 'AI 回答', quote, heading: '', replyID: id, replyBlock: parsed.block });
      inputRef.current?.focus();
    } else if (action === 'copy') {
      void copyText(turn.answer).then((ok) => showNotice(ok ? '已复制回答。' : '复制失败，请手动选中复制。', ok ? 'info' : 'warn'));
    } else if (action === 'favorite') {
      session.favorite(id);
    } else if (action === 'retry') {
      if (idx === cur.turns.length - 1 && !session.busy) send(true);
    } else if (action === 'source') {
      const hit = [...turn.sources, ...turn.references].find((s) => s.id === value);
      if (hit) showSource(hit);
    } else if (action === 'link') {
      if (value.startsWith('note:')) {
        const ref = resolveNoteReference(value, noteMap);
        if (ref) onJump(ref);
      } else {
        const url = validateExternalHttpsUrl(value);
        if (url) void Promise.resolve(native.openExternalUrl(url)).catch(() => showNotice('无法打开外部链接。', 'warn'));
      }
    } else if (action === 'save') {
      if (!cpLen(turn.answer.trim()) || cpLen(turn.answer) > MAX_SAVE) showNotice('批注需要 1 至 8000 字的回答。', 'warn');
      else onSave(turn);
    }
  }, [cur.turns, session, send, showSource, onJump, noteMap, onSave, showNotice]);

  const ctxLabel = useMemo(() => {
    if (cur.scope === 'selection') return '仅引用与对话';
    const base = noteMap.get(ctxNote);
    const name = base ? noteLabel(base) : ctxNote ? '笔记不可用' : '未选择笔记';
    return cur.extras.length ? `${name} + ${cur.extras.length} 篇` : name;
  }, [cur.scope, cur.extras.length, ctxNote, noteMap]);

  const extraNotes = useMemo(() => {
    const q = extraFilter.trim().toLowerCase();
    const sel = new Set(cur.extras);
    const list = notes.filter((n) => n.id !== ctxNote && (!q || `${n.course_title} ${n.title}`.toLowerCase().includes(q)));
    return [...list.filter((n) => sel.has(n.id)), ...list.filter((n) => !sel.has(n.id))];
  }, [notes, ctxNote, extraFilter, cur.extras]);

  const toggleExtra = (id: string, checked: boolean) => {
    const extras = checked ? (cur.extras.includes(id) ? cur.extras : [...cur.extras, id]) : cur.extras.filter((x) => x !== id);
    session.patch({ extras });
  };

  const showPill = cur.scope === 'selection' || (noteID && noteID !== ctxNote) || cur.extras.length > 0;
  const hasPerms = cur.transcript || cur.figures || cur.annotations || cur.web || cur.extras.length > 0;
  const noticeText = session.notice || notice?.text || '';
  const noticeKind = session.notice ? 'warn' : notice?.kind ?? 'info';
  const title = cur.title && cur.title !== '新对话' ? cur.title : '随读提问';
  const togglePop = (p: 'context' | 'settings') => setPopover((v) => (v === p ? 'none' : p));

  return (
    <aside className="sq-panel" data-theme={dark ? 'dark' : 'light'} aria-label="随读提问">
      {showHistory ? (
        <div className="sq-fill">
          <History session={session} notes={notes} onClose={() => setShowHistory(false)} onJump={onJump} />
        </div>
      ) : (
        <>
          <header className="sq-header">
            <div className="sq-title-wrap">
              <FileText size={14} className="sq-accent-icon" aria-hidden="true" />
              <h2 className="sq-title" title={title}>{title}</h2>
            </div>
            <div className="sq-actions">
              <button type="button" className="icon-btn" aria-label="新建对话" title="新建对话"
                disabled={!session.ready || session.busy} onClick={() => { setPopover('none'); session.create(noteID); }}>
                <MessageSquarePlus size={15} />
              </button>
              <button type="button" className="icon-btn" aria-label="对话历史" aria-pressed={showHistory} title="对话历史"
                onClick={() => { setPopover('none'); setShowHistory(true); }}>
                <HistoryIcon size={15} />
              </button>
              <button type="button" className="icon-btn" aria-label="关闭随读提问" title="关闭" onClick={onClose}>
                <X size={15} />
              </button>
            </div>
          </header>

          <div className="sq-body">
            <div className="sq-fill"><Transcript turns={cur.turns} busy={session.busy} dark={dark} reveal={reveal} onAction={handleAction} /></div>
            {headings.length > 0 && (
              <OutlineRail items={headings} active={section} onSelect={(h) => {
                const n = noteMap.get(noteID);
                onJump({ id: h.id, noteID, title: n ? noteLabel(n) : '', quote: '', heading: h.title });
              }} />
            )}
          </div>

          {noticeText && (
            <div className={`sq-notice${noticeKind === 'info' ? ' info' : ''}`} role={noticeKind === 'warn' ? 'alert' : 'status'}>
              <span className="sq-notice-text">{noticeText}</span>
              {!session.notice && notice && (
                <button type="button" className="sq-notice-close" aria-label="关闭提示" onClick={() => setNotice(null)}><X size={13} /></button>
              )}
            </div>
          )}

          <div ref={composerRef} className="sq-composer-wrap">
            {popover === 'context' && (
              <div className="sq-popover" role="dialog" aria-label="上下文与工具权限">
                <div className="sq-popover-head">
                  <h3 className="sq-popover-title" title={ctxLabel}>{ctxLabel}</h3>
                  <button type="button" className="icon-btn" aria-label="关闭上下文设置" onClick={() => setPopover('none')}><X size={14} /></button>
                </div>
                <fieldset className="sq-popover-fieldset" disabled={session.busy}>
                  {noteID && noteID !== ctxNote && (
                    <button type="button" className="sq-link-pill"
                      onClick={() => session.patch({ contextID: noteID, extras: cur.extras.filter((id) => id !== noteID) })}>
                      切换到当前阅读的笔记
                    </button>
                  )}
                  <span className="field-label">上下文范围</span>
                  <div className="sq-scope-grid" role="radiogroup" aria-label="上下文范围">
                    {SCOPES.map(([v, label]) => (
                      <button key={v} type="button" role="radio" aria-checked={cur.scope === v}
                        className={`sq-seg-btn${cur.scope === v ? ' active' : ''}`}
                        onClick={() => session.patch({ scope: v })}>{label}</button>
                    ))}
                  </div>
                  {typeof session.lastWindow === 'number' && session.lastWindow > 0 && (
                    <p className="field-hint sq-m0">上次模型窗口 · {session.lastWindow.toLocaleString()} tokens</p>
                  )}
                  {cur.scope !== 'selection' && (
                    <>
                      <p className="field-hint sq-m0">优先发送本篇正文，长文会节选。其他讲次按范围提供目录或标题。</p>
                      {([['transcript', '允许查阅转写'], ['figures', '允许查阅板书图片'], ['annotations', '允许查阅个人批注']] as const).map(([k, l]) => (
                        <label key={k} className="sq-switch-row">
                          <span>{l}</span>
                          <input type="checkbox" className="switch" checked={cur[k]} onChange={(e) => session.patch({ [k]: e.target.checked })} />
                        </label>
                      ))}
                      <div className="sq-sep" />
                      <button type="button" className="sq-disclosure" aria-expanded={extrasOpen} onClick={() => setExtrasOpen((v) => !v)}>
                        <span className="sq-inline">{extrasOpen ? <ChevronDown size={14} /> : <ChevronRight size={14} />}参考其他笔记</span>
                        {cur.extras.length > 0 && <span className="sq-meta">{cur.extras.length} 篇</span>}
                      </button>
                      {extrasOpen && (
                        <div className="sq-extras-box">
                          <p className="field-hint sq-m0">勾选后，每次提问都会附上这些笔记的正文或节选。</p>
                          <input type="search" className="input sq-search" placeholder="搜索课程或笔记标题" aria-label="搜索课程或笔记标题"
                            value={extraFilter} onChange={(e) => setExtraFilter(e.target.value)} />
                          <div className="sq-extras-list">
                            {extraNotes.map((n) => (
                              <label key={n.id} className="sq-extra-item" title={noteLabel(n)}>
                                <input type="checkbox" checked={cur.extras.includes(n.id)} onChange={(e) => toggleExtra(n.id, e.target.checked)} />
                                <span className="sq-ellipsis">{noteLabel(n)}</span>
                              </label>
                            ))}
                            {!extraNotes.length && <p className="sq-empty-hint">没有匹配的笔记</p>}
                          </div>
                        </div>
                      )}
                    </>
                  )}
                  <label className="sq-switch-row">
                    <span>允许联网搜索</span>
                    <input type="checkbox" className="switch" checked={cur.web} onChange={(e) => session.patch({ web: e.target.checked })} />
                  </label>
                  {cur.web && (
                    <p className="field-hint sq-m0">仅搜索本轮问题中的关键词。优先用已配置的 Tavily，否则使用本机 Codex，会消耗相应额度。</p>
                  )}
                  <p className="field-hint sq-m0">历史问答会随请求发送。更改权限只影响后续查阅。</p>
                </fieldset>
              </div>
            )}

            {popover === 'settings' && (
              <div className="sq-popover" role="dialog" aria-label="模型与设置">
                <div className="sq-popover-head">
                  <h3 className="sq-popover-title">模型与设置</h3>
                  <div className="sq-actions">
                    <button type="button" className="icon-btn" aria-label="刷新模型列表" title="刷新模型列表" onClick={() => session.refreshModels()}><RefreshCw size={13} /></button>
                    <button type="button" className="icon-btn" aria-label="关闭模型设置" onClick={() => setPopover('none')}><X size={14} /></button>
                  </div>
                </div>
                <span className="field-label">服务与模型</span>
                {session.models.length ? (
                  <div className="sq-model-list" role="listbox" aria-label="选择模型">
                    {session.models.map((m) => (
                      <button key={m.id} type="button" role="option" aria-selected={model?.id === m.id}
                        className={`sq-model-opt${model?.id === m.id ? ' active' : ''}`} onClick={() => pickModel(m)}>
                        <span className="sq-ellipsis" title={m.label || m.model}>{m.label || m.model}</span>
                        <span className="sq-model-kind">{PROVIDERS[m.kind] ?? m.kind}</span>
                      </button>
                    ))}
                  </div>
                ) : (
                  <p className="field-hint sq-m0">暂无可用模型，请点击刷新或在工作台配置模型服务。</p>
                )}
                {model && model.efforts.length > 0 && (
                  <>
                    <span className="field-label">推理强度</span>
                    <div className="sq-effort-row" role="radiogroup" aria-label="推理强度">
                      {[{ v: '', l: '默认' }, ...model.efforts.map((e) => ({ v: e, l: EFFORTS[e] ?? e }))].map(({ v, l }) => (
                        <button key={v || 'default'} type="button" role="radio" aria-checked={eff === v}
                          className={`sq-seg-btn${eff === v ? ' active' : ''}`} onClick={() => pickEffort(v)}>{l}</button>
                      ))}
                    </div>
                  </>
                )}
                <div className="sq-sep" />
                <label className="sq-switch-row">
                  <span>在笔记中复制时自动附加引用</span>
                  <input type="checkbox" className="switch" checked={copy} onChange={(e) => setCopy(e.target.checked)} />
                </label>
                <p className="field-hint sq-m0">发送时会将所选上下文交给此服务。CLI 和服务商可能另存记录。</p>
              </div>
            )}

            <div className="sq-composer">
              {showPill && (
                <button type="button" className="sq-context-pill" title={ctxLabel} onClick={() => togglePop('context')}>
                  <FileText size={11} aria-hidden="true" /><span className="sq-ellipsis">{ctxLabel}</span>
                </button>
              )}
              {cur.sources.length > 0 && (
                <div className="sq-sources" aria-label="已附加引用">
                  {cur.sources.map((src) => (
                    <span key={src.id} className="sq-source-chip" title={[src.title, src.quote.slice(0, 300)].filter(Boolean).join('\n')}>
                      <button type="button" className="sq-source-jump" onClick={() => showSource(src)}>
                        {src.replyID && <MessageSquareQuote size={12} className="sq-source-icon" aria-hidden="true" />}
                        <span className="sq-ellipsis">{src.quote || src.title}</span>
                      </button>
                      <button type="button" className="sq-source-remove" aria-label="移除引用" title="移除引用"
                        onClick={() => session.patch({ sources: cur.sources.filter((s) => s.id !== src.id) })}><X size={11} /></button>
                    </span>
                  ))}
                </div>
              )}
              <textarea ref={inputRef} className="sq-input" rows={2} placeholder="针对笔记提问…" aria-label="输入问题"
                value={cur.draft} disabled={!session.ready} onChange={(e) => session.patch({ draft: e.target.value })}
                onCompositionStart={() => { composingRef.current = true; }} onCompositionEnd={() => { composingRef.current = false; }}
                onKeyDown={onComposerKey} />
              <div className="sq-toolbar">
                <button type="button" className={`icon-btn sq-tool-btn${popover === 'context' ? ' active' : ''}`}
                  aria-label="上下文与工具权限" aria-expanded={popover === 'context'} title="参考其他笔记与工具权限"
                  onClick={() => togglePop('context')}>
                  <Plus size={16} />{hasPerms && <span className="sq-dot" aria-hidden="true" />}
                </button>
                <div className="sq-spacer" />
                {draftLen > WARN_Q && <span className={`sq-meta${overLimit ? ' danger' : ' warn'}`} title="单次提问上限 4000 字">{draftLen}/{MAX_Q}</span>}
                {session.usage > 0 && draftLen <= WARN_Q && <span className="sq-meta" title={`上次发送 ${session.usage.toLocaleString()} 字`}>{fmtUsage(session.usage)}</span>}
                <button type="button" className={`sq-model-btn${popover === 'settings' ? ' active' : ''}`}
                  aria-label="模型与设置" aria-expanded={popover === 'settings'} title={model ? model.label : '选择模型'}
                  onClick={() => togglePop('settings')}>
                  <span className="sq-ellipsis">{model ? model.label : '选择模型'}</span>
                  <ChevronDown size={12} aria-hidden="true" />
                </button>
                {session.busy ? (
                  <button type="button" className="sq-send-btn is-stop" aria-label="停止生成" title="停止生成" onClick={() => session.stop()}>
                    <Square size={11} fill="currentColor" />
                  </button>
                ) : (
                  <button type="button" className="sq-send-btn" aria-label="发送" title="发送 (Enter / Ctrl+Enter)"
                    disabled={!session.ready || !trimmed || overLimit} onClick={() => send(false)}>
                    <ArrowUp size={15} strokeWidth={2.3} />
                  </button>
                )}
              </div>
            </div>
          </div>
        </>
      )}
    </aside>
  );
}
