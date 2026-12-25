import { useEffect, useRef, useState } from 'react';
import { Check, CheckCircle2, CloudDownload, Edit3, GitCompare, Upload } from 'lucide-react';
import { McpAccessCard } from '../components/McpAccessCard';
import { isReviewableNote } from '../lib/notesUtils';
import type { McpStatusInfo, NoteMeta, QueueStatus, SyncState } from '../lib/types';

function formatSha(sha: string | null | undefined): string {
  if (!sha) return '—';
  return sha.length > 8 ? sha.slice(0, 8) : sha;
}

interface SyncViewProps {
  workspaceMode?: 'personal' | 'project';
  repository: string;
  queue: Pick<QueueStatus, 'sync_state' | 'sync_local_sha' | 'sync_remote_sha' | 'sync_synced_at'>;
  notes: NoteMeta[];
  syncing: boolean;
  mcpStatus?: McpStatusInfo | null;
  mcpBusy?: boolean;
  onRefreshMcp?: () => void;
  onInstallMcp?: (agentId?: string, label?: string) => void;
  onUninstallMcp?: (agentId?: string, label?: string) => void;
  onSyncNotes: (opts?: { shareTitles?: boolean; updateSharedTitles?: boolean }) => void;
  onOpenBatchReview: () => void;
  onOpenCompare: (noteId: string) => void;
  onBatchPublish: (noteIds: string[]) => void;
  onOpenLocalTitles: () => void;
  onGoToNote: (noteId: string) => void;
}

export function SyncView({
  workspaceMode = 'project',
  repository,
  queue,
  notes,
  syncing,
  mcpStatus = null,
  mcpBusy = false,
  onRefreshMcp = () => {},
  onInstallMcp = () => {},
  onUninstallMcp = () => {},
  onSyncNotes,
  onOpenBatchReview,
  onOpenCompare,
  onBatchPublish,
  onOpenLocalTitles,
  onGoToNote,
}: SyncViewProps) {
  const isPersonal = workspaceMode === 'personal';
  const unapproved = notes.filter((n) => isReviewableNote(n));
  const pushable = notes.filter((n) => n.source === 'local' && n.status === 'approved');
  const published = notes.filter((n) => n.source === 'remote' || n.status === 'published').slice(0, 6);
  const [selected, setSelected] = useState<Set<string>>(() => new Set(pushable.map((n) => n.id)));
  const knownPushableIdsRef = useRef<Set<string>>(new Set(pushable.map((n) => n.id)));
  const pushableKey = pushable.map((n) => n.id).join('\n');

  useEffect(() => {
    const validIds = new Set(pushableKey ? pushableKey.split('\n') : []);
    const prevKnown = knownPushableIdsRef.current;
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
    knownPushableIdsRef.current = validIds;
  }, [pushableKey]);

  const syncState: SyncState =
    queue.sync_state ??
    (queue.sync_local_sha && queue.sync_remote_sha
      ? queue.sync_local_sha === queue.sync_remote_sha
        ? 'up_to_date'
        : 'outdated'
      : 'unknown');
  const selectedPushable = pushable.filter((n) => selected.has(n.id)).map((n) => n.id);

  return (
    <>
      <div className="page-header">
        <div>
          <h1 className="page-title">{isPersonal ? '同步与接入' : '同步'}</h1>
          <p className="page-subtitle">
            {isPersonal
              ? '个人工作区只在本机保存笔记；可在此将本机笔记以只读 MCP 方式接入 AI Agent'
              : '与 GitHub 加密笔记库（data 分支）双向同步正文、批注与共享课次标题'}
          </p>
        </div>
      </div>

      {isPersonal ? (
        <section className="card-subtle" style={{ fontSize: 13, color: 'var(--text-muted)' }}>
          个人工作区只在本机保存笔记，不访问 GitHub。如需与 GitHub 笔记库同步，可在「账号与工作区」切换至项目工作区。
        </section>
      ) : (
        <>
          <section className="card stack" style={{ gap: 12 }}>
        <div className="row-between">
          <div>
            <div className="row" style={{ gap: 8 }}>
              <h3 className="section-heading">GitHub</h3>
              <span className="mono" style={{ fontSize: 12, color: 'var(--text-muted)' }}>{repository}</span>
              {syncState === 'up_to_date' ? (
                <span className="pill pill-ok"><CheckCircle2 size={11} /> 已是最新</span>
              ) : syncState === 'outdated' ? (
                <span className="pill pill-accent">有云端更新</span>
              ) : (
                <span className="pill pill-muted">远端状态未知</span>
              )}
            </div>
            <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 4 }}>
              本地提交 <span className="mono">{formatSha(queue.sync_local_sha)}</span> · 远端提交 <span className="mono">{formatSha(queue.sync_remote_sha)}</span>
            </div>
          </div>

          <div className="row">
            <button type="button" className="btn btn-sm" onClick={onOpenLocalTitles}>
              <Edit3 size={13} /> 编辑课次标题
            </button>
            <button type="button" className="btn btn-primary" disabled={syncing} onClick={() => onSyncNotes()}>
              <CloudDownload size={14} /> {syncing ? '正在同步…' : '同步笔记与批注'}
            </button>
          </div>
        </div>

        <div className="row" style={{ gap: 8, paddingTop: 6, borderTop: '1px solid var(--border)' }}>
          <span style={{ fontSize: 11.5, color: 'var(--text-faint)' }}>共享标题：</span>
          <button
            type="button"
            className="btn btn-sm btn-ghost"
            disabled={syncing}
            onClick={() => onSyncNotes({ shareTitles: true })}
          >
            同步并共享新标题
          </button>
          <button
            type="button"
            className="btn btn-sm btn-ghost"
            disabled={syncing}
            onClick={() => onSyncNotes({ shareTitles: true, updateSharedTitles: true })}
          >
            同步并更新已有共享标题
          </button>
        </div>
      </section>

      <section className="card">
        <div className="row-between" style={{ marginBottom: 12 }}>
          <div>
            <h3 className="section-heading">推送</h3>
            <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 2 }}>
              待审核 {unapproved.length} 讲 · 已审核待推送 {pushable.length} 讲
            </div>
          </div>
          <div className="row">
            {unapproved.length > 0 && (
              <button type="button" className="btn btn-sm" onClick={onOpenBatchReview}>
                <Check size={13} /> 批量审核 ({unapproved.length})
              </button>
            )}
            {selectedPushable.length > 1 && (
              <button
                type="button"
                className="btn btn-sm btn-primary"
                onClick={() => onBatchPublish(selectedPushable)}
              >
                <Upload size={13} /> 批量推送 ({selectedPushable.length})
              </button>
            )}
          </div>
        </div>

        {pushable.length === 0 && unapproved.length === 0 ? (
          <div style={{ padding: '18px 0', textAlign: 'center', color: 'var(--text-muted)', fontSize: 13 }}>
            所有本机笔记均已推送到云端。
          </div>
        ) : (
          <div className="stack" style={{ gap: 8 }}>
            {pushable.map((note) => (
              <div key={note.id} className="card-subtle row-between">
                <div className="row" style={{ gap: 10 }}>
                  <input
                    type="checkbox"
                    checked={selected.has(note.id)}
                    onChange={() =>
                      setSelected((prev) => {
                        const next = new Set(prev);
                        if (next.has(note.id)) next.delete(note.id);
                        else next.add(note.id);
                        return next;
                      })
                    }
                  />
                  <div>
                    <button
                      type="button"
                      style={{ border: 'none', background: 'none', padding: 0, fontWeight: 600, fontSize: 13, color: 'var(--text)' }}
                      onClick={() => onGoToNote(note.id)}
                    >
                      {note.course_title} · {note.title}
                    </button>
                    <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                      {note.lecture_date} · {note.summary_model || '本机结果'}
                    </div>
                  </div>
                </div>
                <div className="row">
                  <span className="pill pill-accent">已审核</span>
                  <button type="button" className="btn btn-sm btn-primary" onClick={() => onOpenCompare(note.id)}>
                    <GitCompare size={12} /> 检查并推送…
                  </button>
                </div>
              </div>
            ))}

            {unapproved.map((note) => (
              <div key={note.id} className="card-subtle row-between">
                <div>
                  <button
                    type="button"
                    style={{ border: 'none', background: 'none', padding: 0, fontWeight: 600, fontSize: 13, color: 'var(--text)' }}
                    onClick={() => onGoToNote(note.id)}
                  >
                    {note.course_title} · {note.title}
                  </button>
                  <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                    {note.lecture_date} · 请先在阅读器核对公式与作业提醒
                  </div>
                </div>
                <button type="button" className="btn btn-sm" onClick={() => onGoToNote(note.id)}>
                  前往核对
                </button>
              </div>
            ))}
          </div>
        )}
      </section>

      <section className="card">
        <div className="row-between" style={{ marginBottom: 10 }}>
          <h3 className="section-heading">最近同步</h3>
          <span style={{ fontSize: 12, color: 'var(--text-faint)' }}>{published.length} 讲</span>
        </div>
        <table className="data-table">
          <thead>
            <tr>
              <th>课程</th>
              <th>课次</th>
              <th>日期</th>
              <th>状态</th>
            </tr>
          </thead>
          <tbody>
            {published.map((n) => (
              <tr key={n.id}>
                <td>{n.course_title}</td>
                <td>{n.title}</td>
                <td className="tabular">{n.lecture_date}</td>
                <td><span className="pill pill-muted"><Upload size={10} /> 已在云端</span></td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
        </>
      )}

      <McpAccessCard
        status={mcpStatus}
        busy={mcpBusy}
        onRefresh={onRefreshMcp}
        onInstall={onInstallMcp}
        onUninstall={onUninstallMcp}
      />
    </>
  );
}
