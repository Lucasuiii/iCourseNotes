import { type ReactNode, useEffect, useRef, useState } from 'react';
import {
  FileAudio,
  ListFilter,
  Pause,
  Play,
  RefreshCw,
  Sparkles,
} from 'lucide-react';
import { HardwarePanel } from '../components/HardwarePanel';
import { StageStepper } from '../components/StageStepper';
import type { HardwareSample, JobStatus, QueueStatus } from '../lib/types';

function formatDuration(sec: number | null | undefined): string | null {
  if (typeof sec !== 'number' || !Number.isFinite(sec) || sec < 0) return null;
  const total = Math.floor(sec);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h > 0) return `${h} 小时 ${String(m).padStart(2, '0')} 分`;
  if (m > 0) return `${m} 分 ${String(s).padStart(2, '0')} 秒`;
  return `${s} 秒`;
}

function dayParts(iso: string | undefined): { day: string; wk: string } {
  if (!iso || typeof iso !== 'string') return { day: '--', wk: '' };
  const d = new Date(`${iso}T12:00:00`);
  const wk = Number.isNaN(d.getTime()) ? '' : ['周日', '周一', '周二', '周三', '周四', '周五', '周六'][d.getDay()];
  return { day: iso.length >= 10 ? iso.slice(8, 10) : '--', wk };
}

function statusPillClass(status: JobStatus['status']): string {
  if (status === 'failed') return 'pill-danger';
  if (status === 'paused' || status === 'blocked') return 'pill-warn';
  if (status === 'queued') return 'pill-muted';
  if (status === 'completed') return 'pill-ok';
  return 'pill-accent';
}

function fallbackStatusLabel(job: JobStatus): string {
  if (job.status_label) return job.status_label;
  switch (job.status) {
    case 'running':
      return job.stage ? `正在${job.stage}` : '识别中';
    case 'queued':
      return '排队中';
    case 'paused':
      return '已暂停';
    case 'blocked':
      return '等待云端任务';
    case 'failed':
      return '需处理';
    case 'awaiting_review':
      return '待审核';
    case 'awaiting_publication':
      return '待推送';
    case 'completed':
      return '已完成';
  }
}

interface RecognizeViewProps {
  queue: QueueStatus;
  hardwareHistory?: HardwareSample[];
  hardwareSlot?: ReactNode;
  primaryModelName: string;
  workspaceMode?: 'personal' | 'project';
  scanning: boolean;
  onScan: () => void;
  onOpenCoursePicker: () => void;
  onImportAudio: () => void;
  onEnqueue: (lectureIds: string[]) => void;
  onPause: () => void;
  onResume: () => void;
  onOpenMaterials: (courseId: string) => void;
  onGoToNote?: (noteId: string) => void;
}

export function RecognizeView({
  queue,
  hardwareHistory = [],
  hardwareSlot,
  primaryModelName,
  workspaceMode,
  scanning,
  onScan,
  onOpenCoursePicker,
  onImportAudio,
  onEnqueue,
  onPause,
  onResume,
  onOpenMaterials,
  onGoToNote,
}: RecognizeViewProps) {
  const [selectedIds, setSelectedIds] = useState<Set<string>>(() => new Set(queue.ready.map((r) => r.id)));
  const prevReadyIdsRef = useRef<Set<string>>(new Set(queue.ready.map((r) => r.id)));

  useEffect(() => {
    const currentIds = new Set(queue.ready.map((r) => r.id));
    const prevIds = prevReadyIdsRef.current;
    prevReadyIdsRef.current = currentIds;
    setSelectedIds((prev) => {
      const next = new Set<string>();
      for (const id of prev) {
        if (currentIds.has(id)) next.add(id);
      }
      for (const id of currentIds) {
        if (!prevIds.has(id)) next.add(id);
      }
      if (next.size === prev.size && Array.from(next).every((id) => prev.has(id))) {
        return prev;
      }
      return next;
    });
  }, [queue.ready]);

  const activeJobs = queue.jobs.filter(
    (j) =>
      j.status === 'running' ||
      j.status === 'queued' ||
      j.status === 'paused' ||
      j.status === 'blocked' ||
      j.status === 'failed'
  );
  const reviewJobs = queue.jobs.filter(
    (j) => j.status === 'awaiting_review' || j.status === 'awaiting_publication'
  );
  const settledJobs = queue.jobs.filter((j) => j.status === 'completed');
  const queueRunning = Boolean(queue.running || activeJobs.some((j) => j.status === 'running'));
  const queuePausing = Boolean(queue.pausing || (queueRunning && queue.paused));

  const toggleReady = (id: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const renderQueueBlock = () => {
    if (activeJobs.length === 0 && reviewJobs.length === 0 && settledJobs.length === 0) return null;
    return (
      <div className="stack" style={{ gap: 14 }}>
        {activeJobs.map((job: JobStatus) => {
          const hasBlocks = job.total_blocks > 0;
          const pct = hasBlocks ? Math.min(100, Math.round((job.done_blocks / job.total_blocks) * 100)) : 0;
          const elapsedText = formatDuration(job.elapsed_s);
          const etaText = formatDuration(job.eta_s);
          const checkpointText = formatDuration(job.checkpoint_age_s);
          const canResume =
            !queueRunning &&
            (job.status === 'queued' ||
              job.status === 'paused' ||
              job.status === 'blocked' ||
              job.status === 'failed');
          return (
            <section key={job.id} className="card">
              <div className="row-between">
                <div>
                  <div className="row" style={{ gap: 8 }}>
                    <h3 className="section-heading">{job.course_title}</h3>
                    <span className="pill pill-muted">{job.title}</span>
                  </div>
                  <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 3 }}>
                    {job.lecture_date || '—'} · {job.model}
                  </div>
                </div>
                <div className="row" style={{ gap: 8 }}>
                  <span className={`pill ${statusPillClass(job.status)}`}>
                    {job.status === 'running' && <span className="pulse-dot" />}
                    {fallbackStatusLabel(job)}
                  </span>
                  {job.status === 'running' ? (
                    <button type="button" className="btn btn-sm" disabled={queuePausing} onClick={onPause}>
                      <Pause size={12} /> {queuePausing ? '正在暂停…' : '暂停'}
                    </button>
                  ) : canResume ? (
                    <button type="button" className="btn btn-sm btn-primary" onClick={onResume}>
                      <Play size={12} /> {job.status === 'failed' ? '重试' : '继续'}
                    </button>
                  ) : null}
                </div>
              </div>

              <StageStepper
                kind={job.kind}
                activeIndex={job.stage_index}
                failed={job.status === 'failed'}
                completed={false}
              />

              <div className="row-between" style={{ fontSize: 12.5, fontWeight: 600, marginBottom: 6 }}>
                <span>{job.stage || job.model}</span>
                {hasBlocks && (
                  <span className="tabular">
                    {job.done_blocks} / {job.total_blocks} 块 · {pct}%
                  </span>
                )}
              </div>
              {hasBlocks && (
                <div className="progress-track">
                  <div className="progress-fill" style={{ width: `${pct}%` }} />
                </div>
              )}
              <div className="row-between" style={{ marginTop: 8, fontSize: 11.5, color: 'var(--text-muted)' }}>
                <span>
                  {elapsedText ? `已用时 ${elapsedText}` : '等待开始计时'}
                  {job.status === 'running' && etaText ? ` · 预计还需 ${etaText}` : ''}
                  {hasBlocks && checkpointText ? ` · 检查点 ${checkpointText}前` : ''}
                </span>
                <span>支持块边界安全暂停与断点续跑</span>
              </div>
              {job.error && (
                <div
                  style={{
                    marginTop: 10,
                    padding: '8px 10px',
                    borderRadius: 8,
                    background: 'var(--status-danger-soft)',
                    color: 'var(--status-danger)',
                    fontSize: 12,
                  }}
                >
                  {job.error}
                </div>
              )}
            </section>
          );
        })}

        {queueRunning && (hardwareSlot ?? <HardwarePanel history={hardwareHistory} />)}

        {reviewJobs.length > 0 && (
          <section className="card-subtle">
            <div className="eyebrow" style={{ marginBottom: 8 }}>待处理笔记</div>
            <div className="stack" style={{ gap: 6 }}>
              {reviewJobs.map((job) => (
                <div key={job.id} className="row-between" style={{ fontSize: 12.5 }}>
                  <span>
                    <strong>{job.course_title}</strong> · {job.title}
                  </span>
                  <div className="row" style={{ gap: 8 }}>
                    <span className="pill pill-warn">{fallbackStatusLabel(job)}</span>
                    {job.note_id && onGoToNote && (
                      <button
                        type="button"
                        className="btn btn-sm"
                        onClick={() => onGoToNote(job.note_id as string)}
                      >
                        前往核对
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </section>
        )}

        {settledJobs.length > 0 && (
          <section className="card-subtle">
            <div className="eyebrow" style={{ marginBottom: 8 }}>已完成任务</div>
            <div className="stack" style={{ gap: 6 }}>
              {settledJobs.map((job) => {
                const elapsedText = formatDuration(job.elapsed_s);
                return (
                  <div key={job.id} className="row-between" style={{ fontSize: 12.5 }}>
                    <span>
                      <strong>{job.course_title}</strong> · {job.title}
                    </span>
                    <span className="pill pill-ok">
                      {fallbackStatusLabel(job)}
                      {elapsedText ? ` · ${elapsedText}` : ''}
                    </span>
                  </div>
                );
              })}
            </div>
          </section>
        )}
      </div>
    );
  };

  const renderScanBlock = () => (
    <section className="card">
      <div className="row-between" style={{ marginBottom: 14 }}>
        <div>
          <h3 className="section-heading">新回放</h3>
          <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 2 }}>
            上次检查 {queue.last_scan || '尚未扫描'} · 选择可识别回放或导入本地音视频
          </div>
        </div>
        <div className="row">
          <button type="button" className="btn btn-sm" onClick={onImportAudio}>
            <FileAudio size={13} /> 导入音频…
          </button>
          <button type="button" className="btn btn-sm" onClick={onOpenCoursePicker}>
            <ListFilter size={13} /> 本学期选课
          </button>
          <button type="button" className="btn btn-sm btn-primary" disabled={scanning} onClick={onScan}>
            <RefreshCw size={13} /> {scanning ? '正在检查…' : '检查新回放'}
          </button>
        </div>
      </div>

      {queue.ready.length === 0 ? (
        <div style={{ padding: '22px 12px', textAlign: 'center', color: 'var(--text-muted)', fontSize: 13 }}>
          暂无新发现的课程回放，可点击「检查新回放」重新扫描。
        </div>
      ) : (
        <div className="stack" style={{ gap: 8 }}>
          {queue.ready.map((item) => {
            const { day, wk } = dayParts(item.lecture_date || item.date);
            const checked = selectedIds.has(item.id);
            return (
              <div
                key={item.id}
                className="card-subtle row-between"
                style={{
                  borderColor: checked ? 'var(--accent-border)' : 'var(--border)',
                  cursor: 'pointer',
                }}
                onClick={() => toggleReady(item.id)}
              >
                <div className="row" style={{ gap: 12, minWidth: 0 }}>
                  <input
                    type="checkbox"
                    checked={checked}
                    onChange={() => toggleReady(item.id)}
                    onClick={(e) => e.stopPropagation()}
                  />
                  <div className="date-badge">
                    <span className="date-badge-day">{day}</span>
                    <span className="date-badge-wk">{wk}</span>
                  </div>
                  <div style={{ minWidth: 0 }}>
                    <div style={{ fontWeight: 600, fontSize: 13.5 }}>
                      {item.course_title} · {item.title}
                    </div>
                    <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>
                      {item.lecture_date || item.date || '—'}
                      {item.duration_min ? ` · ${item.duration_min} 分钟` : ''}
                    </div>
                  </div>
                </div>
                <button
                  type="button"
                  className="btn btn-sm btn-ghost"
                  onClick={(e) => {
                    e.stopPropagation();
                    onOpenMaterials(item.course_id);
                  }}
                >
                  <Sparkles size={12} /> 识别后润色…
                </button>
              </div>
            );
          })}

          <div
            className="row-between"
            style={{
              marginTop: 8,
              padding: '10px 14px',
              borderRadius: 'var(--radius-lg)',
              background: 'var(--bg-elevated)',
              border: '1px solid var(--border)',
            }}
          >
            <div style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>
              <strong>Qwen3-ASR-1.7B · CUDA</strong> → <span className="mono">{primaryModelName}</span>
            </div>
            <button
              type="button"
              className="btn btn-primary"
              disabled={selectedIds.size === 0}
              onClick={() => {
                onEnqueue(Array.from(selectedIds));
                setSelectedIds(new Set());
              }}
            >
              开始识别 ({selectedIds.size})
            </button>
          </div>
        </div>
      )}
    </section>
  );

  return (
    <>
      <div className="page-header">
        <div>
          <h1 className="page-title">识别</h1>
          <p className="page-subtitle">
            {workspaceMode === 'personal'
              ? '识别完成后可在个人笔记中阅读，课程和笔记不会同步到 GitHub。'
              : '复用共享 Python Core 与 CUDA 推理后端，本机完成音视频转录与结构化笔记生成'}
          </p>
        </div>
      </div>

      {queueRunning ? (
        <>
          {renderQueueBlock()}
          {renderScanBlock()}
        </>
      ) : (
        <>
          {renderScanBlock()}
          {renderQueueBlock()}
        </>
      )}
    </>
  );
}
