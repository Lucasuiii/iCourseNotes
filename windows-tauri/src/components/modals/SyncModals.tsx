import { useEffect, useState } from 'react';
import { GitCompare } from 'lucide-react';
import { errorMessage } from '../../lib/ipc';
import type { CourseItem, LocalTitleItem, RemoteComparison } from '../../lib/types';
import { ModalShell } from './ModalShell';

export function PublishModal({
  comparison,
  onClose,
  onKeepRemote,
  onDryRun,
  onPublish,
}: {
  comparison: RemoteComparison;
  onClose: () => void;
  onKeepRemote: () => Promise<void> | void;
  onDryRun: (opts: { overwrite: boolean }) => Promise<void> | void;
  onPublish: (opts: { overwrite: boolean }) => Promise<void> | void;
}) {
  const [overwrite, setOverwrite] = useState(false);
  const [busy, setBusy] = useState<'keep' | 'dry' | 'publish' | null>(null);

  const runAction = async (kind: 'keep' | 'dry' | 'publish', fn: () => Promise<void> | void) => {
    if (busy) return;
    setBusy(kind);
    try {
      await fn();
    } finally {
      setBusy(null);
    }
  };

  const blocked = comparison.conflict && (!overwrite || Boolean(comparison.remote_deleted));

  return (
    <ModalShell
      title="推送前对比"
      wide
      onClose={() => {
        if (!busy) onClose();
      }}
      footer={
        <>
          <button
            type="button"
            className="btn"
            disabled={Boolean(busy)}
            onClick={() => void runAction('keep', onKeepRemote)}
          >
            {busy === 'keep' ? '处理中…' : '保留云端版本'}
          </button>
          <button
            type="button"
            className="btn"
            disabled={Boolean(busy) || blocked}
            onClick={() => void runAction('dry', () => onDryRun({ overwrite }))}
          >
            {busy === 'dry' ? '检查中…' : '仅检查'}
          </button>
          <button type="button" className="btn btn-ghost" disabled={Boolean(busy)} onClick={onClose}>
            取消
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={Boolean(busy) || blocked}
            onClick={() => void runAction('publish', () => onPublish({ overwrite }))}
          >
            <GitCompare size={14} />{' '}
            {busy === 'publish' ? '推送中…' : comparison.conflict ? '用本机覆盖云端' : '推送到云端'}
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
            <span className="mono" style={{ fontSize: 11, color: 'var(--text-faint)' }}>
              {comparison.remote_sha}
            </span>
          </div>
          <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>
            {comparison.remote_chars} 字 · {comparison.remote_figures} 张配图 · {comparison.remote_model}
          </div>
          <pre className="diff-pre">{comparison.remote_excerpt}</pre>
        </div>

        <div className="diff-column local">
          <div className="row-between">
            <span style={{ fontWeight: 600, color: 'var(--accent)' }}>本机版本</span>
            <span className="mono" style={{ fontSize: 11, color: 'var(--text-faint)' }}>
              {comparison.local_sha}
            </span>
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
            <input type="checkbox" checked={overwrite} disabled={Boolean(busy)} onChange={(e) => setOverwrite(e.target.checked)} />
            <span>
              我已核对差异，确认用本机版本覆盖远端 <span className="mono">{comparison.remote_sha}</span>
            </span>
          </label>
        </div>
      )}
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
      setRowError((prev) => ({ ...prev, [subId]: errorMessage(err) }));
    } finally {
      setSavingSubId(null);
    }
  };

  return (
    <ModalShell
      title="编辑本机课次标题"
      onClose={onClose}
      footer={
        <button type="button" className="btn" onClick={onClose}>
          完成
        </button>
      }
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
                  <span>
                    {item.course_title} · {item.title || '未命名课次'}
                  </span>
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
                {errText && <div style={{ fontSize: 11.5, color: 'var(--status-danger)' }}>{errText}</div>}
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
  onConfirm: (ids: string[]) => Promise<void> | void;
}) {
  const [query, setQuery] = useState('');
  const [picked, setPicked] = useState<Set<string>>(() => new Set(selectedIds));
  const [busy, setBusy] = useState(false);

  const visible = courses.filter((c) => `${c.title} ${c.id} ${c.teacher || ''}`.toLowerCase().includes(query.toLowerCase()));

  const toggle = (id: string) => {
    setPicked((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const handleConfirm = async () => {
    if (busy) return;
    setBusy(true);
    try {
      await onConfirm(Array.from(picked));
    } finally {
      setBusy(false);
    }
  };

  return (
    <ModalShell
      title={title}
      onClose={() => {
        if (!busy) onClose();
      }}
      footer={
        <>
          <button type="button" className="btn" disabled={busy} onClick={onClose}>
            取消
          </button>
          <button type="button" className="btn btn-primary" disabled={busy} onClick={() => void handleConfirm()}>
            {busy ? '处理中…' : `确定 (${picked.size})`}
          </button>
        </>
      }
    >
      <input
        className="input"
        placeholder="筛选课程名称、ID 或教师…"
        value={query}
        disabled={busy}
        onChange={(e) => setQuery(e.target.value)}
      />
      <div className="stack" style={{ gap: 6, maxHeight: 320, overflowY: 'auto' }}>
        {visible.map((c) => (
          <label key={c.id} className="card-subtle row-between" style={{ cursor: 'pointer', padding: '9px 12px' }}>
            <div className="row" style={{ gap: 10 }}>
              <input type="checkbox" checked={picked.has(c.id)} disabled={busy} onChange={() => toggle(c.id)} />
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
