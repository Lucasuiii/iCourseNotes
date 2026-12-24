import { useEffect, useRef, useState } from 'react';
import { AlertCircle, ArrowUpRight, Check, CheckCircle2, Cloud, Eye, Inbox } from 'lucide-react';
import type { AttentionItem } from '../lib/types';

interface AttentionPopoverProps {
  items: AttentionItem[];
  onNavigate: (item: AttentionItem) => void;
  onAcknowledge: (ids: string[]) => void;
}

export function AttentionPopover({ items, onNavigate, onAcknowledge }: AttentionPopoverProps) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDocClick = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false);
    };
    window.addEventListener('mousedown', onDocClick);
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('mousedown', onDocClick);
      window.removeEventListener('keydown', onKey);
    };
  }, [open]);

  const hasProblem = items.some((i) => i.kind === 'failed' || i.kind === 'cloud');

  const iconFor = (kind: AttentionItem['kind']) => {
    if (kind === 'failed') return <AlertCircle size={14} style={{ color: 'var(--status-danger)' }} />;
    if (kind === 'push') return <ArrowUpRight size={14} style={{ color: 'var(--status-warn)' }} />;
    if (kind === 'cloud') return <Cloud size={14} style={{ color: 'var(--status-warn)' }} />;
    return <Eye size={14} style={{ color: 'var(--status-warn)' }} />;
  };

  return (
    <div className="popover-anchor" ref={rootRef}>
      <button
        type="button"
        className={`icon-btn attention-quiet ${items.length > 0 ? 'has-items' : ''} ${hasProblem ? 'has-problem' : ''}`}
        onClick={() => setOpen((v) => !v)}
        title={items.length === 0 ? '没有待处理事项' : `${items.length} 项待处理`}
        aria-label={items.length === 0 ? '没有待处理事项' : `${items.length} 项待处理`}
        aria-expanded={open}
      >
        {items.length === 0 ? (
          <CheckCircle2 size={15} />
        ) : (
          <>
            {hasProblem ? <AlertCircle size={14} /> : <Inbox size={14} />}
            <span className="tabular" style={{ fontSize: 12, fontWeight: 500 }}>
              {items.length}
            </span>
          </>
        )}
      </button>

      {open && (
        <div className="popover-panel left">
          <div className="popover-title">
            <span>待处理事项</span>
            {items.length > 0 && (
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                style={{ height: 22, padding: '0 6px', fontSize: 11.5 }}
                onClick={() => onAcknowledge(items.map((i) => i.id))}
              >
                <Check size={12} /> 全部已知晓
              </button>
            )}
          </div>
          {items.length === 0 ? (
            <div style={{ padding: '18px 8px', textAlign: 'center', color: 'var(--text-muted)', fontSize: 12.5 }}>
              当前没有待审核或待处理的提醒
            </div>
          ) : (
            <div className="stack" style={{ gap: 6 }}>
              {items.map((item) => (
                <div
                  key={item.id}
                  className="card-subtle"
                  style={{ padding: '9px 11px', display: 'flex', gap: 9, alignItems: 'flex-start' }}
                >
                  <span style={{ marginTop: 2 }}>{iconFor(item.kind)}</span>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <button
                      type="button"
                      style={{
                        border: 'none',
                        background: 'none',
                        padding: 0,
                        textAlign: 'left',
                        width: '100%',
                        fontWeight: 600,
                        fontSize: 12.5,
                        color: 'var(--text)',
                      }}
                      onClick={() => {
                        setOpen(false);
                        onNavigate(item);
                      }}
                    >
                      {item.title}
                    </button>
                    <div style={{ fontSize: 11.5, color: 'var(--text-muted)', marginTop: 2 }}>{item.subtitle}</div>
                    <div className="row-between" style={{ marginTop: 5 }}>
                      <span style={{ fontSize: 10.5, color: 'var(--text-faint)' }}>{item.created_at}</span>
                      <button
                        type="button"
                        className="btn btn-ghost btn-sm"
                        style={{ height: 20, padding: '0 5px', fontSize: 11 }}
                        onClick={() => onAcknowledge([item.id])}
                      >
                        已知晓
                      </button>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
