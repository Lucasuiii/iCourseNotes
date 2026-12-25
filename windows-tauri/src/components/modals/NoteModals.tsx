import { useEffect, useRef, useState } from 'react';
import { Check, CheckCircle2, Download } from 'lucide-react';
import type { NoteExportOptions } from '../../lib/exportActions';
import type { NoteMeta } from '../../lib/types';
import { ModalShell } from './ModalShell';

export function ApprovalModal({
  note,
  onClose,
  onConfirm,
}: {
  note: NoteMeta;
  onClose: () => void;
  onConfirm: () => Promise<void> | void;
}) {
  const [busy, setBusy] = useState(false);

  const handleConfirm = async () => {
    if (busy) return;
    setBusy(true);
    try {
      await onConfirm();
    } finally {
      setBusy(false);
    }
  };

  return (
    <ModalShell
      title="审核通过"
      onClose={() => {
        if (!busy) onClose();
      }}
      footer={
        <>
          <button type="button" className="btn" disabled={busy} onClick={onClose}>
            取消
          </button>
          <button type="button" className="btn btn-primary" disabled={busy} onClick={() => void handleConfirm()}>
            <CheckCircle2 size={14} /> {busy ? '处理中…' : '确认审核通过'}
          </button>
        </>
      }
    >
      <div className="card-subtle">
        <div style={{ fontWeight: 600 }}>
          {note.course_title} · {note.title}
        </div>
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
  onExport: (opts: NoteExportOptions) => Promise<void> | void;
}) {
  const [scope, setScope] = useState<'current' | 'course' | 'all'>(currentNote ? 'current' : 'all');
  const [format, setFormat] = useState<'markdown' | 'pdf' | 'merged-pdf'>('markdown');
  const [includeAnnotations, setIncludeAnnotations] = useState(defaultIncludeAnnotations);
  const [includeHandout, setIncludeHandout] = useState(true);
  const [includeFigures, setIncludeFigures] = useState(true);
  const [includeTranscript, setIncludeTranscript] = useState(false);
  const [busy, setBusy] = useState(false);

  const handleScopeChange = (nextScope: 'current' | 'course' | 'all') => {
    setScope(nextScope);
    if (nextScope === 'current' && format === 'merged-pdf') {
      setFormat('pdf');
    }
  };

  const count =
    scope === 'current'
      ? currentNote
        ? 1
        : 0
      : scope === 'course'
      ? currentNote
        ? notes.filter((n) => n.course_id === currentNote.course_id).length
        : 0
      : notes.length;

  const handleExport = async () => {
    if (busy || count === 0) return;
    setBusy(true);
    try {
      await onExport({ scope, format, includeAnnotations, includeHandout, includeFigures, includeTranscript });
    } finally {
      setBusy(false);
    }
  };

  return (
    <ModalShell
      title="导出笔记"
      onClose={() => {
        if (!busy) onClose();
      }}
      footer={
        <>
          <button type="button" className="btn" disabled={busy} onClick={onClose}>
            取消
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy || count === 0}
            onClick={() => void handleExport()}
          >
            <Download size={14} /> {busy ? '导出中…' : `导出 (${count} 讲)`}
          </button>
        </>
      }
    >
      <div className="field">
        <span className="field-label">导出范围</span>
        <div className="segmented-control" style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)' }}>
          <button
            type="button"
            className={`segmented-item ${scope === 'current' ? 'active' : ''}`}
            disabled={!currentNote || busy}
            onClick={() => handleScopeChange('current')}
          >
            当前笔记
          </button>
          <button
            type="button"
            className={`segmented-item ${scope === 'course' ? 'active' : ''}`}
            disabled={!currentNote || busy}
            onClick={() => handleScopeChange('course')}
          >
            当前课程
          </button>
          <button
            type="button"
            className={`segmented-item ${scope === 'all' ? 'active' : ''}`}
            disabled={busy}
            onClick={() => handleScopeChange('all')}
          >
            全部笔记
          </button>
        </div>
      </div>

      <div className="field">
        <span className="field-label">输出格式</span>
        <div className="segmented-control" style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)' }}>
          <button
            type="button"
            className={`segmented-item ${format === 'markdown' ? 'active' : ''}`}
            disabled={busy}
            onClick={() => setFormat('markdown')}
          >
            Markdown
          </button>
          <button
            type="button"
            className={`segmented-item ${format === 'pdf' ? 'active' : ''}`}
            disabled={busy}
            onClick={() => setFormat('pdf')}
          >
            独立 PDF
          </button>
          <button
            type="button"
            className={`segmented-item ${format === 'merged-pdf' ? 'active' : ''}`}
            disabled={scope === 'current' || busy}
            onClick={() => setFormat('merged-pdf')}
          >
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
          <input
            type="checkbox"
            className="switch"
            checked={includeAnnotations}
            disabled={busy}
            onChange={(e) => setIncludeAnnotations(e.target.checked)}
          />
        </label>
        <label className="row-between" style={{ fontSize: 12.5, cursor: 'pointer' }}>
          <span>包含讲义补充内容</span>
          <input
            type="checkbox"
            className="switch"
            checked={includeHandout}
            disabled={busy}
            onChange={(e) => setIncludeHandout(e.target.checked)}
          />
        </label>
        <label className="row-between" style={{ fontSize: 12.5, cursor: 'pointer' }}>
          <span>导出课堂原图（figures/）</span>
          <input
            type="checkbox"
            className="switch"
            checked={includeFigures}
            disabled={busy}
            onChange={(e) => setIncludeFigures(e.target.checked)}
          />
        </label>
        <label className="row-between" style={{ fontSize: 12.5, cursor: 'pointer' }}>
          <span>附加课堂整理转录</span>
          <input
            type="checkbox"
            className="switch"
            checked={includeTranscript}
            disabled={busy}
            onChange={(e) => setIncludeTranscript(e.target.checked)}
          />
        </label>
      </div>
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
  onApprove: (ids: string[]) => Promise<void> | void;
}) {
  const [selected, setSelected] = useState<Set<string>>(() => new Set(notes.map((n) => n.id)));
  const knownNoteIdsRef = useRef<Set<string>>(new Set(notes.map((n) => n.id)));
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const validIds = new Set(notes.map((n) => n.id));
    const prevKnown = knownNoteIdsRef.current;
    setSelected((prev) => {
      const next = new Set<string>();
      for (const id of prev) {
        if (validIds.has(id)) next.add(id);
      }
      for (const id of validIds) {
        if (!prevKnown.has(id)) next.add(id);
      }
      return next;
    });
    knownNoteIdsRef.current = validIds;
  }, [notes]);

  const toggle = (id: string) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const handleApprove = async () => {
    if (busy || selected.size === 0) return;
    setBusy(true);
    try {
      await onApprove(Array.from(selected));
    } finally {
      setBusy(false);
    }
  };

  return (
    <ModalShell
      title="批量审核"
      onClose={() => {
        if (!busy) onClose();
      }}
      footer={
        <>
          <button type="button" className="btn" disabled={busy} onClick={onClose}>
            取消
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy || selected.size === 0}
            onClick={() => void handleApprove()}
          >
            <Check size={14} /> {busy ? '处理中…' : `批量通过 (${selected.size})`}
          </button>
        </>
      }
    >
      <div className="stack" style={{ gap: 8 }}>
        {notes.map((note) => (
          <label key={note.id} className="card-subtle row-between" style={{ cursor: 'pointer' }}>
            <div className="row" style={{ gap: 10 }}>
              <input
                type="checkbox"
                checked={selected.has(note.id)}
                disabled={busy}
                onChange={() => toggle(note.id)}
              />
              <div>
                <div style={{ fontWeight: 600, fontSize: 13 }}>
                  {note.course_title} · {note.title}
                </div>
                <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                  {note.lecture_date} · {note.summary_model || '本机结果'}
                </div>
              </div>
            </div>
            <span className="pill pill-warn">待审核</span>
          </label>
        ))}
      </div>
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
  onConfirm: () => Promise<void> | void;
}) {
  const [busy, setBusy] = useState(false);

  const handleConfirm = async () => {
    if (busy) return;
    setBusy(true);
    try {
      await onConfirm();
    } finally {
      setBusy(false);
    }
  };

  return (
    <ModalShell
      title="确认重新运行摘要审查"
      onClose={() => {
        if (!busy) onClose();
      }}
      footer={
        <>
          <button type="button" className="btn" disabled={busy} onClick={onClose}>
            取消
          </button>
          <button type="button" className="btn btn-primary" disabled={busy} onClick={() => void handleConfirm()}>
            {busy ? '处理中…' : `我已知晓，继续重试 (${jobIds.length})`}
          </button>
        </>
      }
    >
      <div style={{ fontSize: 13, lineHeight: 1.65, color: 'var(--text-secondary)' }}>
        以下课次上次在摘要审查或修订阶段状态未明确（<span className="mono">SummaryReviewBlocked</span>
        ），为防止重复调用外部模型产生非预期费用，请确认后再继续重试：
      </div>
      <div className="card-subtle mono" style={{ fontSize: 12 }}>
        {jobIds.join(', ')}
      </div>
    </ModalShell>
  );
}
