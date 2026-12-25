import { useEffect, useState } from 'react';
import { Check, CheckCircle2, Download, FileText, GitCompare, X } from 'lucide-react';
import {
  buildServicePayload,
  DEEPSEEK_BASE_URL,
  defaultBaseForKind,
  DEFAULT_MAX_TOKENS,
  EFFORT_OPTIONS_BY_KIND,
  isLocalAiKind,
  MAX_MAX_TOKENS,
  MIN_MAX_TOKENS,
  nextBaseForKindSwitch,
  normalizeEffortForKind,
  parseMaxTokens,
  requiresNewApiKey,
  SERVICE_KIND_OPTIONS,
} from '../lib/aiContract';
import { rpc } from '../lib/ipc';
import type { AIServiceKind, AIServiceProfile, CourseItem, LocalTitleItem, ModelCatalogItem, NoteMeta, RemoteComparison } from '../lib/types';

export function ModalShell({
  title,
  wide,
  onClose,
  footer,
  children,
}: {
  title: string;
  wide?: boolean;
  onClose: () => void;
  footer?: React.ReactNode;
  children: React.ReactNode;
}) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  return (
    <div className="modal-backdrop" onMouseDown={onClose}>
      <div className={`modal-card ${wide ? 'wide' : ''}`} onMouseDown={(e) => e.stopPropagation()} role="dialog" aria-modal="true" aria-label={title}>
        <div className="modal-header">
          <h3 className="modal-title">{title}</h3>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="关闭弹窗">
            <X size={16} />
          </button>
        </div>
        <div className="modal-body">{children}</div>
        {footer && <div className="modal-footer">{footer}</div>}
      </div>
    </div>
  );
}

export function ApprovalModal({
  note,
  onClose,
  onConfirm,
}: {
  note: NoteMeta;
  onClose: () => void;
  onConfirm: () => void;
}) {
  return (
    <ModalShell
      title="审核通过"
      onClose={onClose}
      footer={
        <>
          <button type="button" className="btn" onClick={onClose}>取消</button>
          <button type="button" className="btn btn-primary" onClick={onConfirm}>
            <CheckCircle2 size={14} /> 确认审核通过
          </button>
        </>
      }
    >
      <div className="card-subtle">
        <div style={{ fontWeight: 600 }}>{note.course_title} · {note.title}</div>
        <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 4 }}>
          {note.lecture_date} · 版本 <span className="mono">{note.version || 'local'}</span>
        </div>
      </div>
      <div style={{ fontSize: 13, color: 'var(--text-secondary)', lineHeight: 1.6 }}>
        审核通过后，该课次将在「工作台 → 同步」中标记为可推送状态。
        {note.handout_edition && (
          <div style={{ marginTop: 8, color: 'var(--status-warn)' }}>
            提示：当前查看的是讲义补充版。推送到云端时仍会使用原始识别与摘要版本，补充内容仅保留在本机阅读与导出。
          </div>
        )}
      </div>
    </ModalShell>
  );
}

export function ExportModal({
  currentNote,
  notes,
  defaultIncludeAnnotations,
  onClose,
  onExport,
}: {
  currentNote: NoteMeta | null;
  notes: NoteMeta[];
  defaultIncludeAnnotations: boolean;
  onClose: () => void;
  onExport: (opts: {
    scope: 'current' | 'course' | 'all';
    format: 'markdown' | 'pdf' | 'merged-pdf';
    includeAnnotations: boolean;
    includeHandout: boolean;
    includeFigures: boolean;
    includeTranscript: boolean;
  }) => void;
}) {
  const [scope, setScope] = useState<'current' | 'course' | 'all'>(currentNote ? 'current' : 'all');
  const [format, setFormat] = useState<'markdown' | 'pdf' | 'merged-pdf'>('markdown');
  const [includeAnnotations, setIncludeAnnotations] = useState(defaultIncludeAnnotations);
  const [includeHandout, setIncludeHandout] = useState(true);
  const [includeFigures, setIncludeFigures] = useState(true);
  const [includeTranscript, setIncludeTranscript] = useState(false);

  const count =
    scope === 'current'
      ? currentNote ? 1 : 0
      : scope === 'course' && currentNote
      ? notes.filter((n) => n.course_id === currentNote.course_id).length
      : notes.length;

  return (
    <ModalShell
      title="导出笔记"
      onClose={onClose}
      footer={
        <>
          <button type="button" className="btn" onClick={onClose}>取消</button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={count === 0}
            onClick={() =>
              onExport({ scope, format, includeAnnotations, includeHandout, includeFigures, includeTranscript })
            }
          >
            <Download size={14} /> 导出 ({count} 讲)
          </button>
        </>
      }
    >
      <div className="field">
        <span className="field-label">导出范围</span>
        <div className="segmented-control" style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)' }}>
          <button type="button" className={`segmented-item ${scope === 'current' ? 'active' : ''}`} disabled={!currentNote} onClick={() => setScope('current')}>
            当前笔记
          </button>
          <button type="button" className={`segmented-item ${scope === 'course' ? 'active' : ''}`} disabled={!currentNote} onClick={() => setScope('course')}>
            当前课程
          </button>
          <button type="button" className={`segmented-item ${scope === 'all' ? 'active' : ''}`} onClick={() => setScope('all')}>
            全部笔记
          </button>
        </div>
      </div>

      <div className="field">
        <span className="field-label">输出格式</span>
        <div className="segmented-control" style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)' }}>
          <button type="button" className={`segmented-item ${format === 'markdown' ? 'active' : ''}`} onClick={() => setFormat('markdown')}>
            Markdown
          </button>
          <button type="button" className={`segmented-item ${format === 'pdf' ? 'active' : ''}`} onClick={() => setFormat('pdf')}>
            独立 PDF
          </button>
          <button type="button" className={`segmented-item ${format === 'merged-pdf' ? 'active' : ''}`} disabled={scope === 'current'} onClick={() => setFormat('merged-pdf')}>
            合并 PDF
          </button>
        </div>
        {format !== 'markdown' && (
          <span className="field-hint">
            使用共享阅读器与 WebView2 原生 PrintToPdf 渲染（保留 KaTeX 字体、分页与批注；合并 PDF 自动生成讲次书签）。
          </span>
        )}
      </div>

      <div className="card-subtle stack" style={{ gap: 10 }}>
        <label className="row-between" style={{ fontSize: 12.5, cursor: 'pointer' }}>
          <span>包含个人批注</span>
          <input type="checkbox" className="switch" checked={includeAnnotations} onChange={(e) => setIncludeAnnotations(e.target.checked)} />
        </label>
        <label className="row-between" style={{ fontSize: 12.5, cursor: 'pointer' }}>
          <span>包含讲义补充内容</span>
          <input type="checkbox" className="switch" checked={includeHandout} onChange={(e) => setIncludeHandout(e.target.checked)} />
        </label>
        <label className="row-between" style={{ fontSize: 12.5, cursor: 'pointer' }}>
          <span>导出课堂原图（figures/）</span>
          <input type="checkbox" className="switch" checked={includeFigures} onChange={(e) => setIncludeFigures(e.target.checked)} />
        </label>
        <label className="row-between" style={{ fontSize: 12.5, cursor: 'pointer' }}>
          <span>附加课堂整理转录</span>
          <input type="checkbox" className="switch" checked={includeTranscript} onChange={(e) => setIncludeTranscript(e.target.checked)} />
        </label>
      </div>
    </ModalShell>
  );
}

export function PublishModal({
  comparison,
  onClose,
  onKeepRemote,
  onDryRun,
  onPublish,
}: {
  comparison: RemoteComparison;
  onClose: () => void;
  onKeepRemote: () => void;
  onDryRun: (opts: { overwrite: boolean }) => void;
  onPublish: (opts: { overwrite: boolean }) => void;
}) {
  const [overwrite, setOverwrite] = useState(false);

  return (
    <ModalShell
      title="推送前对比"
      wide
      onClose={onClose}
      footer={
        <>
          <button type="button" className="btn" onClick={onKeepRemote}>保留云端版本</button>
          <button
            type="button"
            className="btn"
            disabled={comparison.conflict && (!overwrite || Boolean(comparison.remote_deleted))}
            onClick={() => onDryRun({ overwrite })}
          >
            仅检查
          </button>
          <button type="button" className="btn btn-ghost" onClick={onClose}>取消</button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={comparison.conflict && (!overwrite || Boolean(comparison.remote_deleted))}
            onClick={() => onPublish({ overwrite })}
          >
            <GitCompare size={14} /> {comparison.conflict ? '用本机覆盖云端' : '推送到云端'}
          </button>
        </>
      }
    >
      <div className="row-between">
        <div>
          <div style={{ fontWeight: 600, fontSize: 14 }}>{comparison.title}</div>
          <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>
            {comparison.conflict ? '检测到远端已有版本，请核对差异后再决定是否覆盖。' : '远端尚无该课次记录，可直接安全推送。'}
          </div>
        </div>
        {comparison.conflict && <span className="pill pill-warn">存在版本冲突</span>}
      </div>

      <div className="diff-grid">
        <div className="diff-column remote">
          <div className="row-between">
            <span style={{ fontWeight: 600, color: '#2f6cb0' }}>云端版本</span>
            <span className="mono" style={{ fontSize: 11, color: 'var(--text-faint)' }}>{comparison.remote_sha}</span>
          </div>
          <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>
            {comparison.remote_chars} 字 · {comparison.remote_figures} 张配图 · {comparison.remote_model}
          </div>
          <pre className="diff-pre">{comparison.remote_excerpt}</pre>
        </div>

        <div className="diff-column local">
          <div className="row-between">
            <span style={{ fontWeight: 600, color: 'var(--accent)' }}>本机版本</span>
            <span className="mono" style={{ fontSize: 11, color: 'var(--text-faint)' }}>{comparison.local_sha}</span>
          </div>
          <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>
            {comparison.local_chars} 字 · {comparison.local_figures} 张配图 · {comparison.local_model}
          </div>
          <pre className="diff-pre">{comparison.local_excerpt}</pre>
        </div>
      </div>

      {comparison.conflict && !comparison.remote_deleted && (
        <div className="card-subtle">
          <label className="row" style={{ gap: 8, cursor: 'pointer', fontSize: 12.5 }}>
            <input type="checkbox" checked={overwrite} onChange={(e) => setOverwrite(e.target.checked)} />
            <span>我已核对差异，确认用本机版本覆盖远端 <span className="mono">{comparison.remote_sha}</span></span>
          </label>
        </div>
      )}
    </ModalShell>
  );
}

export function BatchReviewModal({
  notes,
  onClose,
  onApprove,
}: {
  notes: NoteMeta[];
  onClose: () => void;
  onApprove: (ids: string[]) => void;
}) {
  const [selected, setSelected] = useState<Set<string>>(() => new Set(notes.map((n) => n.id)));

  const toggle = (id: string) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  return (
    <ModalShell
      title="批量审核"
      onClose={onClose}
      footer={
        <>
          <button type="button" className="btn" onClick={onClose}>取消</button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={selected.size === 0}
            onClick={() => onApprove(Array.from(selected))}
          >
            <Check size={14} /> 批量通过 ({selected.size})
          </button>
        </>
      }
    >
      <div className="stack" style={{ gap: 8 }}>
        {notes.map((note) => (
          <label key={note.id} className="card-subtle row-between" style={{ cursor: 'pointer' }}>
            <div className="row" style={{ gap: 10 }}>
              <input type="checkbox" checked={selected.has(note.id)} onChange={() => toggle(note.id)} />
              <div>
                <div style={{ fontWeight: 600, fontSize: 13 }}>{note.course_title} · {note.title}</div>
                <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>{note.lecture_date} · {note.summary_model || '本机结果'}</div>
              </div>
            </div>
            <span className="pill pill-warn">待审核</span>
          </label>
        ))}
      </div>
    </ModalShell>
  );
}

export function LocalTitlesModal({
  items,
  onClose,
  onSave,
}: {
  items: LocalTitleItem[];
  onClose: () => void;
  onSave: (subId: string, topic: string) => Promise<void> | void;
}) {
  const [drafts, setDrafts] = useState<Record<string, string>>(() =>
    Object.fromEntries(items.map((i) => [i.sub_id, i.local_topic || i.shared_topic || '']))
  );
  const [savingSubId, setSavingSubId] = useState<string | null>(null);
  const [rowError, setRowError] = useState<Record<string, string>>({});

  useEffect(() => {
    setDrafts(Object.fromEntries(items.map((i) => [i.sub_id, i.local_topic || i.shared_topic || ''])));
  }, [items]);

  const handleSave = async (item: LocalTitleItem) => {
    const subId = item.sub_id;
    const topic = drafts[subId] ?? '';
    setSavingSubId(subId);
    setRowError((prev) => ({ ...prev, [subId]: '' }));
    try {
      await onSave(subId, topic);
    } catch (err) {
      setRowError((prev) => ({ ...prev, [subId]: String(err) }));
    } finally {
      setSavingSubId(null);
    }
  };

  return (
    <ModalShell
      title="编辑本机课次标题"
      onClose={onClose}
      footer={<button type="button" className="btn" onClick={onClose}>完成</button>}
    >
      <div className="stack" style={{ gap: 10 }}>
        {items.length === 0 ? (
          <div style={{ color: 'var(--text-muted)', fontSize: 13, textAlign: 'center', padding: 16 }}>
            暂无可编辑的本机课次标题
          </div>
        ) : (
          items.map((item) => {
            const busy = savingSubId === item.sub_id;
            const errText = rowError[item.sub_id];
            return (
              <div key={item.sub_id} className="card-subtle stack" style={{ gap: 6 }}>
                <div className="row-between" style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                  <span>{item.course_title} · {item.title || '未命名课次'}</span>
                  <span>{item.lecture_date || item.date || '—'}</span>
                </div>
                {item.shared_topic && (
                  <div style={{ fontSize: 11.5, color: 'var(--text-faint)' }}>
                    当前共享标题：{item.shared_topic}
                  </div>
                )}
                <div className="row">
                  <input
                    className="input"
                    placeholder={item.title || '输入 2–20 字课次主题（留空恢复默认）'}
                    value={drafts[item.sub_id] ?? ''}
                    disabled={busy}
                    onChange={(e) => setDrafts((d) => ({ ...d, [item.sub_id]: e.target.value }))}
                  />
                  <button
                    type="button"
                    className="btn btn-sm btn-primary"
                    disabled={busy}
                    onClick={() => void handleSave(item)}
                  >
                    {busy ? '保存中…' : '保存'}
                  </button>
                </div>
                {errText && (
                  <div style={{ fontSize: 11.5, color: 'var(--status-danger)' }}>{errText}</div>
                )}
              </div>
            );
          })
        )}
      </div>
    </ModalShell>
  );
}

export function CoursePickerModal({
  title,
  courses,
  selectedIds,
  onClose,
  onConfirm,
}: {
  title: string;
  courses: CourseItem[];
  selectedIds: string[];
  onClose: () => void;
  onConfirm: (ids: string[]) => void;
}) {
  const [query, setQuery] = useState('');
  const [picked, setPicked] = useState<Set<string>>(() => new Set(selectedIds));

  const visible = courses.filter((c) => `${c.title} ${c.id} ${c.teacher || ''}`.toLowerCase().includes(query.toLowerCase()));

  const toggle = (id: string) => {
    setPicked((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  return (
    <ModalShell
      title={title}
      onClose={onClose}
      footer={
        <>
          <button type="button" className="btn" onClick={onClose}>取消</button>
          <button type="button" className="btn btn-primary" onClick={() => onConfirm(Array.from(picked))}>
            确定 ({picked.size})
          </button>
        </>
      }
    >
      <input className="input" placeholder="筛选课程名称、ID 或教师…" value={query} onChange={(e) => setQuery(e.target.value)} />
      <div className="stack" style={{ gap: 6, maxHeight: 320, overflowY: 'auto' }}>
        {visible.map((c) => (
          <label key={c.id} className="card-subtle row-between" style={{ cursor: 'pointer', padding: '9px 12px' }}>
            <div className="row" style={{ gap: 10 }}>
              <input type="checkbox" checked={picked.has(c.id)} onChange={() => toggle(c.id)} />
              <div>
                <div style={{ fontWeight: 600, fontSize: 13 }}>{c.title}</div>
                <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                  ID {c.id}
                  {c.teacher ? ` · ${c.teacher}` : ''}
                  {c.term ? ` · ${c.term}` : ''}
                  {typeof c.count === 'number' ? ` · ${c.count} 讲` : ''}
                </div>
              </div>
            </div>
          </label>
        ))}
      </div>
    </ModalShell>
  );
}

export function ServiceEditorModal({
  initial,
  onClose,
  onSave,
}: {
  initial?: AIServiceProfile;
  onClose: () => void;
  onSave: (service: AIServiceProfile) => Promise<void>;
}) {
  const initialKind: AIServiceKind = initial?.kind || 'openai';
  const [name, setName] = useState(initial?.name || '');
  const [kind, setKind] = useState<AIServiceKind>(initialKind);
  const [base, setBase] = useState(() =>
    isLocalAiKind(initialKind)
      ? ''
      : initialKind === 'deepseek'
      ? DEEPSEEK_BASE_URL
      : initial?.base || defaultBaseForKind(initialKind)
  );
  const [model, setModel] = useState(initial?.model || '');
  const [effort, setEffort] = useState<string>(() => normalizeEffortForKind(initialKind, initial?.effort) || '');
  const [maxTokens, setMaxTokens] = useState(String(initial?.maxTokens ?? DEFAULT_MAX_TOKENS));
  const [key, setKey] = useState('');
  const [models, setModels] = useState<ModelCatalogItem[]>([]);
  const [loadingModels, setLoadingModels] = useState(false);
  const [modelError, setModelError] = useState('');
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState('');

  const isLocal = isLocalAiKind(kind);
  const isDeepSeek = kind === 'deepseek';
  const effortOptions = EFFORT_OPTIONS_BY_KIND[kind];
  const parsedTokens = parseMaxTokens(maxTokens);
  const baseRequired = !isLocal;
  const needsNewKey = requiresNewApiKey({ kind, base }, initial);

  const handleKindChange = (nextKind: AIServiceKind) => {
    setKind(nextKind);
    setKey('');
    setModels([]);
    setModelError('');
    setSaveError('');
    setEffort(normalizeEffortForKind(nextKind, effort) || '');
    setBase(nextBaseForKindSwitch(base, nextKind));
  };

  const fetchModels = async () => {
    setLoadingModels(true);
    setModelError('');
    if (needsNewKey && !key.trim()) {
      setModelError('切换协议或修改接口地址后，请先填写对应的 API 密钥再获取模型。');
      setLoadingModels(false);
      return;
    }
    const effectiveTokens = parsedTokens ?? DEFAULT_MAX_TOKENS;
    const draft = buildServicePayload(
      {
        id: initial?.id || 'draft',
        name: name.trim() || 'draft',
        kind,
        base,
        model: model.trim() || 'default',
        effort: effort || null,
        maxTokens: effectiveTokens,
        key,
      },
      initial
    );
    try {
      const list = await rpc.call<ModelCatalogItem[]>('ai.list_models', { service: draft });
      const normalized = Array.isArray(list) ? list : [];
      setModels(normalized);
      if (!model.trim() && normalized.length > 0) {
        setModel(normalized[0].id);
      }
      if (normalized.length === 0) {
        setModelError('未返回可用模型，请手动输入模型 ID。');
      }
    } catch (err) {
      setModelError(String(err));
    } finally {
      setLoadingModels(false);
    }
  };

  const handleSave = async () => {
    setSaveError('');
    if (!name.trim() || !model.trim() || (baseRequired && !base.trim())) {
      setSaveError('请填写名称、基础地址和模型 ID。');
      return;
    }
    if (parsedTokens === null) {
      setSaveError(`最大输出 Token 必须为 ${MIN_MAX_TOKENS}–${MAX_MAX_TOKENS} 之间的整数。`);
      return;
    }
    const payload = buildServicePayload(
      {
        id: initial?.id || `srv-${Date.now()}`,
        name,
        kind,
        base,
        model,
        effort: effort || null,
        maxTokens: parsedTokens,
        key,
      },
      initial
    );
    setSaving(true);
    try {
      await onSave(payload);
    } catch (err) {
      setSaveError(String(err));
    } finally {
      setSaving(false);
    }
  };

  return (
    <ModalShell
      title={initial ? '编辑 AI 服务' : '添加 AI 服务'}
      onClose={() => {
        if (!saving) onClose();
      }}
      footer={
        <>
          <button type="button" className="btn" disabled={saving} onClick={onClose}>取消</button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={saving || !name.trim() || !model.trim() || (baseRequired && !base.trim())}
            onClick={() => void handleSave()}
          >
            {saving ? '保存中…' : '保存服务'}
          </button>
        </>
      }
    >
      {saveError && (
        <div
          role="alert"
          style={{
            padding: '8px 10px',
            borderRadius: 8,
            background: 'var(--status-danger-soft)',
            color: 'var(--status-danger)',
            fontSize: 12.5,
          }}
        >
          {saveError}
        </div>
      )}

      <div className="form-grid">
        <div className="field">
          <span className="field-label">显示名称</span>
          <input className="input" value={name} onChange={(e) => setName(e.target.value)} placeholder="例如：DeepSeek 备用" />
        </div>
        <div className="field">
          <span className="field-label">协议 / 类型</span>
          <select className="select" value={kind} onChange={(e) => handleKindChange(e.target.value as AIServiceKind)}>
            {SERVICE_KIND_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        </div>
      </div>

      {!isLocal && (
        <div className="field">
          <span className="field-label">接口地址 (Base URL)</span>
          <input
            className="input mono"
            value={base}
            readOnly={isDeepSeek}
            onChange={(e) => setBase(e.target.value)}
            placeholder="https://api.example.com/v1"
          />
          {isDeepSeek && <span className="field-hint">DeepSeek 官方端点固定为 {DEEPSEEK_BASE_URL}</span>}
        </div>
      )}

      <div className="form-grid">
        <div className="field">
          <span className="field-label">模型名称</span>
          <div className="row" style={{ gap: 6 }}>
            <input
              className="input mono"
              list="ics-fetched-models"
              value={model}
              onChange={(e) => setModel(e.target.value)}
              placeholder="输入模型 ID 或获取列表"
            />
            <button type="button" className="btn btn-sm" disabled={loadingModels || saving} onClick={() => void fetchModels()}>
              {loadingModels ? '获取中…' : '获取模型'}
            </button>
          </div>
          {models.length > 0 && (
            <datalist id="ics-fetched-models">
              {models.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.label !== m.id ? m.label : ''}
                </option>
              ))}
            </datalist>
          )}
          {modelError && <span style={{ fontSize: 11.5, color: 'var(--status-danger)' }}>{modelError}</span>}
        </div>

        {effortOptions.length > 0 && (
          <div className="field">
            <span className="field-label">推理强度</span>
            <select className="select" value={effort} onChange={(e) => setEffort(e.target.value)}>
              <option value="">沿用任务默认</option>
              {effortOptions.map((level) => (
                <option key={level} value={level}>
                  {level}
                </option>
              ))}
            </select>
          </div>
        )}
      </div>

      {!isLocal && (
        <div className="form-grid">
          <div className="field">
            <span className="field-label">API 密钥</span>
            <input
              className="input"
              type="password"
              value={key}
              onChange={(e) => setKey(e.target.value)}
              placeholder={
                needsNewKey
                  ? initial?.has_key
                    ? '已更换协议或地址，请重新填写该服务的 API 密钥'
                    : 'sk-...'
                  : '留空沿用原密钥，更换地址或协议需重填'
              }
            />
          </div>
          <div className="field">
            <span className="field-label">最大输出 Token</span>
            <input
              className="input tabular"
              type="number"
              min={MIN_MAX_TOKENS}
              max={MAX_MAX_TOKENS}
              value={maxTokens}
              onChange={(e) => setMaxTokens(e.target.value)}
            />
          </div>
        </div>
      )}
    </ModalShell>
  );
}

export function EnrollmentModal({
  stuid,
  onClose,
  onComplete,
}: {
  stuid: string;
  onClose: () => void;
  onComplete: () => void;
}) {
  const [stage, setStage] = useState<'login' | 'captcha' | 'puzzle' | 'mobile' | 'sms' | 'done'>('login');
  const [student, setStudent] = useState(stuid);
  const [password, setPassword] = useState('');
  const [captchaImage, setCaptchaImage] = useState('');
  const [captchaCode, setCaptchaCode] = useState('');
  const [puzzleImage, setPuzzleImage] = useState('');
  const [puzzlePiece, setPuzzlePiece] = useState('');
  const [puzzleX, setPuzzleX] = useState(120);
  const [phoneTail, setPhoneTail] = useState('');
  const [smsCode, setSmsCode] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const handleClose = () => {
    void rpc.call('enrollment.cancel');
    onClose();
  };

  const applyStepResult = (res: Record<string, unknown>) => {
    const next = String(res.stage || '');
    if (next === 'captcha') {
      setCaptchaImage(String(res.image || ''));
      setStage('captcha');
    } else if (next === 'puzzle') {
      setPuzzleImage(String(res.image || ''));
      setPuzzlePiece(String(res.piece || ''));
      if (res.message) setError(String(res.message));
      setStage('puzzle');
    } else if (next === 'mobile') {
      setPhoneTail(String(res.phone || ''));
      setStage('mobile');
    } else if (next === 'sms') {
      setStage('sms');
    } else if (next === 'done' || res.bound) {
      setStage('done');
      onComplete();
    } else {
      setError('绑定状态异常，请重新开始。');
    }
  };

  const submitLogin = async () => {
    setBusy(true);
    setError('');
    try {
      const res = await rpc.call<Record<string, unknown>>('enrollment.start', {
        stuid: student.trim(),
        password,
      });
      setPassword('');
      applyStepResult(res);
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
    }
  };

  const submitStep = async (action: string, value: unknown = '') => {
    setBusy(true);
    setError('');
    try {
      const res = await rpc.call<Record<string, unknown>>('enrollment.step', { action, value });
      applyStepResult(res);
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <ModalShell
      title="校园动态口令绑定"
      onClose={handleClose}
      footer={
        <>
          <button type="button" className="btn" onClick={handleClose}>关闭</button>
          {stage === 'login' && (
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy || !student.trim() || !password}
              onClick={() => void submitLogin()}
            >
              {busy ? '登录中…' : '登录并检查'}
            </button>
          )}
          {stage === 'captcha' && (
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy || !captchaCode.trim()}
              onClick={() => void submitStep('captcha', captchaCode.trim())}
            >
              提交验证码
            </button>
          )}
          {stage === 'puzzle' && (
            <>
              <button type="button" className="btn" disabled={busy} onClick={() => void submitStep('refresh')}>
                换一张
              </button>
              <button type="button" className="btn btn-primary" disabled={busy} onClick={() => void submitStep('solve', puzzleX)}>
                确认拼图位置 ({puzzleX}px)
              </button>
            </>
          )}
          {stage === 'mobile' && (
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy}
              onClick={() => void submitStep('send')}
            >
              发送短信验证码
            </button>
          )}
          {stage === 'sms' && (
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy || smsCode.trim().length < 4}
              onClick={() => void submitStep('bind', smsCode.trim())}
            >
              完成绑定
            </button>
          )}
        </>
      }
    >
      {error && (
        <div style={{ padding: '8px 10px', borderRadius: 8, background: 'var(--status-danger-soft)', color: 'var(--status-danger)', fontSize: 12.5 }}>
          {error}
        </div>
      )}

      {stage === 'login' && (
        <div className="stack" style={{ gap: 10 }}>
          <div className="field">
            <span className="field-label">学号</span>
            <input className="input mono" value={student} onChange={(e) => setStudent(e.target.value)} placeholder="请输入学号" />
          </div>
          <div className="field">
            <span className="field-label">统一身份认证密码</span>
            <input className="input" type="password" value={password} onChange={(e) => setPassword(e.target.value)} placeholder="仅在本机绑定流程中使用" />
          </div>
          <span className="field-hint">密钥绑定后直接由 Python 后端加密写入 DPAPI，不会明文返回给界面。</span>
        </div>
      )}

      {stage === 'captcha' && (
        <div className="stack" style={{ gap: 10 }}>
          {captchaImage && (
            <img src={`data:image/png;base64,${captchaImage}`} alt="图形验证码" style={{ maxHeight: 56, borderRadius: 6, width: 'fit-content' }} />
          )}
          <div className="field">
            <span className="field-label">图形验证码</span>
            <input className="input mono" value={captchaCode} onChange={(e) => setCaptchaCode(e.target.value)} placeholder="输入图中字符" />
          </div>
        </div>
      )}

      {stage === 'puzzle' && (
        <div className="stack" style={{ gap: 10 }}>
          <div style={{ position: 'relative', width: 310, height: 155, borderRadius: 8, overflow: 'hidden', border: '1px solid var(--border)' }}>
            {puzzleImage && <img src={`data:image/png;base64,${puzzleImage}`} alt="滑块背景" style={{ width: '100%', height: '100%', display: 'block' }} />}
            {puzzlePiece && (
              <img
                src={`data:image/png;base64,${puzzlePiece}`}
                alt="滑块拼图"
                style={{ position: 'absolute', top: 0, left: `${puzzleX}px`, height: '100%', pointerEvents: 'none' }}
              />
            )}
          </div>
          <input
            type="range"
            min={0}
            max={260}
            value={puzzleX}
            onChange={(e) => setPuzzleX(Number(e.target.value))}
            aria-label="拖动对齐滑块拼图"
          />
          <span className="field-hint">拖动滑块使拼图与缺口对齐，然后点击「确认拼图位置」。</span>
        </div>
      )}

      {stage === 'mobile' && (
        <div style={{ fontSize: 13, color: 'var(--text-secondary)' }}>
          将向尾号 <span className="mono">{phoneTail || '****'}</span> 的绑定手机发送一次性动态口令绑定短信。
        </div>
      )}

      {stage === 'sms' && (
        <div className="field">
          <span className="field-label">短信验证码</span>
          <input className="input mono" placeholder="请输入 6 位短信验证码" value={smsCode} onChange={(e) => setSmsCode(e.target.value)} />
        </div>
      )}

      {stage === 'done' && (
        <div className="card-subtle row" style={{ gap: 8, color: 'var(--status-ok)' }}>
          <CheckCircle2 size={16} />
          <span>动态口令已绑定并加密保存至本机。</span>
        </div>
      )}
    </ModalShell>
  );
}

export function ReviewBlockedModal({
  jobIds,
  onClose,
  onConfirm,
}: {
  jobIds: string[];
  onClose: () => void;
  onConfirm: () => void;
}) {
  return (
    <ModalShell
      title="确认重新运行摘要审查"
      onClose={onClose}
      footer={
        <>
          <button type="button" className="btn" onClick={onClose}>取消</button>
          <button type="button" className="btn btn-primary" onClick={onConfirm}>
            我已知晓，继续重试 ({jobIds.length})
          </button>
        </>
      }
    >
      <div style={{ fontSize: 13, lineHeight: 1.65, color: 'var(--text-secondary)' }}>
        以下课次上次在摘要审查或修订阶段状态未明确（<span className="mono">SummaryReviewBlocked</span>），为防止重复调用外部模型产生非预期费用，请确认后再继续重试：
      </div>
      <div className="card-subtle mono" style={{ fontSize: 12 }}>
        {jobIds.join(', ')}
      </div>
    </ModalShell>
  );
}

export function OnboardingModal({
  onFinish,
  onGoSettings,
}: {
  onFinish: () => void;
  onGoSettings: () => void;
}) {
  return (
    <ModalShell
      title="欢迎使用 iCourseNotes"
      onClose={onFinish}
      footer={
        <>
          <button type="button" className="btn" onClick={onFinish}>稍后配置</button>
          <button type="button" className="btn btn-primary" onClick={onGoSettings}>
            <FileText size={14} /> 前往配置工作区
          </button>
        </>
      }
    >
      <h2 style={{ fontFamily: 'var(--font-serif)', fontSize: 22, margin: '2px 0 4px' }}>
        课程回放、离线阅读与学术笔记工作台
      </h2>
      <p style={{ margin: 0, color: 'var(--text-secondary)', fontSize: 13.5, lineHeight: 1.65 }}>
        新版 Windows 客户端基于 Tauri 2 构建，延续 macOS 端暖纸阅读美学，并完整复用现有 Python Core、加密数据协议与 CUDA 本地识别能力。
      </p>
      <div className="card-subtle stack" style={{ gap: 8, fontSize: 12.5 }}>
        <div>1. 在「工作台 → 账号与工作区」导入旧项目或填写同步仓库与 DPAPI 密钥</div>
        <div>2. 在「校园账号」与「AI 服务」完成登录和摘要模型路由</div>
        <div>3. 在「本地识别与诊断」确认 CUDA、FFmpeg 与 Qwen3-ASR 模型权重</div>
      </div>
    </ModalShell>
  );
}
