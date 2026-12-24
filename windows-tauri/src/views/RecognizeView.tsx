import { useState } from 'react';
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

function formatDuration(sec: number): string {
  const m = Math.floor(sec / 60);
  const s = Math.floor(sec % 60);
  return `${m} 分 ${String(s).padStart(2, '0')} 秒`;
}

function dayParts(iso: string): { day: string; wk: string } {
  const d = new Date(`${iso}T12:00:00`);
  const wk = Number.isNaN(d.getTime()) ? '' : ['周日', '周一', '周二', '周三', '周四', '周五', '周六'][d.getDay()];
  return { day: iso.slice(8, 10) || '--', wk };
}

interface RecognizeViewProps {
  queue: QueueStatus;
  hardwareHistory: HardwareSample[];
  primaryModelName: string;
  scanning: boolean;
  onScan: () => void;
  onOpenCoursePicker: () => void;
  onImportAudio: () => void;
  onEnqueue: (lectureIds: string[]) => void;
  onPause: () => void;
  onResume: () => void;
  onOpenMaterials: (courseId: string) => void;
}

export function RecognizeView({
  queue,
  hardwareHistory,
  primaryModelName,
  scanning,
  onScan,
  onOpenCoursePicker,
  onImportAudio,
  onEnqueue,
  onPause,
  onResume,
  onOpenMaterials,
}: RecognizeViewProps) {
  const [selectedIds, setSelectedIds] = useState<Set<string>>(() => new Set(queue.ready.map((r) => r.id)));

  const activeJobs = queue.jobs.filter((j) => j.status === 'running' || j.status === 'paused' || j.status === 'pending' || j.status === 'failed');
  const settledJobs = queue.jobs.filter((j) => j.status === 'completed');
  const runningOrPaused = activeJobs.some((j) => j.status === 'running');

  const toggleReady = (id: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const renderQueueBlock = () => {
    if (activeJobs.length === 0 && settledJobs.length === 0) return null;
    return (
      <div className="stack" style={{ gap: 14 }}>
        {activeJobs.map((job: JobStatus) => {
          const pct = job.total_blocks > 0 ? Math.round((job.done_blocks / job.total_blocks) * 100) : 0;
          return (
            <section key={job.id} className="card">
              <div className="row-between">
                <div>
                  <div className="row" style={{ gap: 8 }}>
                    <h3 className="section-heading">{job.course_title}</h3>
                    <span className="pill pill-muted">{job.title}</span>
                  </div>
                  <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 3 }}>
                    {job.lecture_date} · {job.model}
                  </div>
                </div>
                <div className="row" style={{ gap: 8 }}>
                  <span
                    className={`pill ${
                      job.status === 'failed'
                        ? 'pill-danger'
                        : job.status === 'paused'
                        ? 'pill-warn'
                        : 'pill-accent'
                    }`}
                  >
                    {job.status === 'running' && <span className="pulse-dot" />}
                    {job.status === 'running'
                      ? `正在${job.stage}`
                      : job.status === 'paused'
                      ? '已暂停'
                      : job.status === 'failed'
                      ? '需处理'
                      : '排队中'}
                  </span>
                  {job.status === 'running' ? (
                    <button type="button" className="btn btn-sm" onClick={onPause}>
                      <Pause size={12} /> 暂停
                    </button>
                  ) : job.status === 'paused' || job.status === 'failed' ? (
                    <button type="button" className="btn btn-sm btn-primary" onClick={onResume}>
                      <Play size={12} /> 继续
                    </button>
                  ) : null}
                </div>
              </div>

              <StageStepper
                kind={job.kind}
                activeIndex={job.stage_index}
                failed={job.status === 'failed'}
                completed={job.status === 'completed'}
              />

              <div className="row-between" style={{ fontSize: 12.5, fontWeight: 600, marginBottom: 6 }}>
                <span>{job.model}</span>
                <span className="tabular">
                  {job.done_blocks} / {job.total_blocks} 块 · {pct}%
                </span>
              </div>
              <div className="progress-track">
                <div className="progress-fill" style={{ width: `${pct}%` }} />
              </div>
              <div className="row-between" style={{ marginTop: 8, fontSize: 11.5, color: 'var(--text-muted)' }}>
                <span>
                  已用时 {formatDuration(job.elapsed_s)}
                  {job.eta_s > 0 ? ` · 预计还需 ${formatDuration(job.eta_s)}` : ''}
                </span>
                <span>支持块边界安全暂停与断点续跑</span>
              </div>
              {job.error && (
                <div style={{ marginTop: 10, padding: '8px 10px', borderRadius: 8, background: 'var(--status-danger-soft)', color: 'var(--status-danger)', fontSize: 12 }}>
                  {job.error}
                </div>
              )}
            </section>
          );
        })}

        {runningOrPaused && <HardwarePanel history={hardwareHistory} />}

        {settledJobs.length > 0 && (
          <section className="card-subtle">
            <div className="eyebrow" style={{ marginBottom: 8 }}>已完成任务</div>
            <div className="stack" style={{ gap: 6 }}>
              {settledJobs.map((job) => (
                <div key={job.id} className="row-between" style={{ fontSize: 12.5 }}>
                  <span>
                    <strong>{job.course_title}</strong> · {job.title}
                  </span>
                  <span className="pill pill-ok">完成 · {formatDuration(job.elapsed_s)}</span>
                </div>
              ))}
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
            const { day, wk } = dayParts(item.lecture_date);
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
                      {item.lecture_date}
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
          <p className="page-subtitle">复用共享 Python Core 与 CUDA 推理后端，本机完成音视频转录与结构化笔记生成</p>
        </div>
      </div>

      {runningOrPaused ? (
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
