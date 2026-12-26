import { useEffect, useRef, useState } from 'react';
import { CheckCircle2, Copy, Cpu, Download, FolderOpen, RefreshCw, RotateCcw, Wrench, X } from 'lucide-react';
import { errorMessage, native, rpc } from '../lib/ipc';
import type { EnvInstallProgress, EnvTaskKey, SettingsSnapshot } from '../lib/types';

export type MirrorMode = 'cn' | 'official';

interface LocalEnvViewProps {
  settings: SettingsSnapshot;
  onRefreshDoctor: () => Promise<void>;
  onInstallCuda: (opts: { mirror: MirrorMode; repair: boolean }) => Promise<void>;
  onInstallFfmpeg: (mirror: MirrorMode) => Promise<void>;
  onPrepareModel: (mirror: MirrorMode) => Promise<void>;
  onSavePath: (key: 'model' | 'vad_model', path: string) => Promise<void>;
  onCopyReport: () => void;
  pollProgress?: () => Promise<EnvInstallProgress>;
  activeTasks?: Partial<Record<EnvTaskKey, boolean>>;
  progressByTask?: Partial<Record<EnvTaskKey, EnvInstallProgress>>;
  taskErrors?: Partial<Record<EnvTaskKey, string>>;
  elapsedByTask?: Partial<Record<EnvTaskKey, number>>;
  onClearTaskError?: (task: EnvTaskKey) => void;
}

const OTHER_CHECKS = [
  { key: 'vad_model', label: 'Silero VAD' },
  { key: 'git', label: 'Git' },
  { key: 'gh', label: 'GitHub CLI' },
];

function formatBytes(bytes: number | null | undefined): string {
  if (!bytes || !Number.isFinite(bytes) || bytes <= 0) return '';
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(2)} GB`;
  if (bytes >= 1024 ** 2) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  if (bytes >= 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${Math.round(bytes)} B`;
}

function formatElapsed(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds || 0));
  const mins = Math.floor(s / 60);
  const rem = s % 60;
  return `${String(mins).padStart(2, '0')}:${String(rem).padStart(2, '0')}`;
}

function EnvProgressStrip({
  progress,
  fallbackLabel,
  localElapsed,
}: {
  progress: EnvInstallProgress | null;
  fallbackLabel: string;
  localElapsed: number;
}) {
  const pct = progress?.percent;
  const determinate = typeof pct === 'number' && Number.isFinite(pct) && pct >= 0 && pct <= 100;
  const downloaded = formatBytes(progress?.downloaded_bytes);
  const total = formatBytes(progress?.total_bytes);
  const byteText = downloaded ? (total ? `${downloaded} / ${total}` : `已下载 ${downloaded}`) : '';
  const elapsed = Math.max(localElapsed, progress?.elapsed_s || 0);
  return (
    <div
      className="card-subtle stack"
      role="status"
      aria-live="polite"
      style={{ gap: 7, padding: '10px 12px' }}
    >
      <div className="row-between" style={{ gap: 10 }}>
        <span style={{ fontSize: 12.5, fontWeight: 600, color: 'var(--text-primary)' }}>
          {progress?.stage_label || fallbackLabel}
        </span>
        <span className="mono tabular" style={{ fontSize: 11.5, color: 'var(--text-muted)', whiteSpace: 'nowrap' }}>
          {determinate ? `${Math.round(pct)}% · ` : ''}
          {formatElapsed(elapsed)}
        </span>
      </div>
      <div className="progress-track">
        <div
          className={`progress-fill${determinate ? '' : ' indeterminate'}`}
          style={determinate ? { width: `${Math.max(2, Math.min(100, pct))}%` } : undefined}
        />
      </div>
      {(byteText || progress?.detail) && (
        <div className="row-between" style={{ gap: 10, fontSize: 11.5, color: 'var(--text-muted)' }}>
          <span
            className="mono"
            style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}
            title={progress?.detail || ''}
          >
            {progress?.detail || ''}
          </span>
          {byteText && <span className="mono tabular" style={{ whiteSpace: 'nowrap' }}>{byteText}</span>}
        </div>
      )}
    </div>
  );
}

function TaskErrorBanner({ message, onDismiss }: { message: string; onDismiss?: () => void }) {
  return (
    <div
      role="alert"
      className="row-between"
      style={{
        padding: '9px 11px',
        borderRadius: 8,
        background: 'var(--status-danger-soft)',
        color: 'var(--status-danger)',
        fontSize: 12,
        gap: 10,
      }}
    >
      <span style={{ whiteSpace: 'pre-wrap', lineHeight: 1.5 }}>{message}</span>
      {onDismiss && (
        <button type="button" className="icon-btn" onClick={onDismiss} aria-label="关闭错误提示">
          <X size={13} />
        </button>
      )}
    </div>
  );
}

export function LocalEnvView({
  settings,
  onRefreshDoctor,
  onInstallCuda,
  onInstallFfmpeg,
  onPrepareModel,
  onSavePath,
  onCopyReport,
  pollProgress,
  activeTasks: extActiveTasks,
  progressByTask: extProgressByTask,
  taskErrors: extTaskErrors,
  elapsedByTask: extElapsedByTask,
  onClearTaskError,
}: LocalEnvViewProps) {
  const controlled = extActiveTasks !== undefined;
  const [mirror, setMirror] = useState<MirrorMode>('cn');
  const [doctorBusy, setDoctorBusy] = useState(false);
  const [actionError, setActionError] = useState('');
  const [localActive, setLocalActive] = useState<Partial<Record<EnvTaskKey, boolean>>>({});
  const [localProgress, setLocalProgress] = useState<Partial<Record<EnvTaskKey, EnvInstallProgress>>>({});
  const [localErrors, setLocalErrors] = useState<Partial<Record<EnvTaskKey, string>>>({});
  const [localElapsed, setLocalElapsed] = useState<Partial<Record<EnvTaskKey, number>>>({});
  const startedAtRef = useRef<Partial<Record<EnvTaskKey, number>>>({});
  const pollInFlightRef = useRef(false);
  const fetchProgressRef = useRef<() => Promise<EnvInstallProgress>>(
    pollProgress || (() => rpc.call<EnvInstallProgress>('env.progress'))
  );
  fetchProgressRef.current = pollProgress || (() => rpc.call<EnvInstallProgress>('env.progress'));

  const activeMap = controlled ? extActiveTasks! : localActive;
  const progressMap = controlled ? extProgressByTask || {} : localProgress;
  const errorMap = controlled ? extTaskErrors || {} : localErrors;
  const elapsedMap = controlled ? extElapsedByTask || {} : localElapsed;

  const isTaskBusy = (task: EnvTaskKey) => Boolean(activeMap[task]) || Boolean(progressMap[task]?.active);
  const cudaBusy = isTaskBusy('cuda');
  const ffmpegBusy = isTaskBusy('ffmpeg');
  const modelBusy = isTaskBusy('model');
  const anyLocalActive = !controlled && (cudaBusy || ffmpegBusy || modelBusy);

  const isPersonal = settings.workspace_mode === 'personal';
  const missing = new Set(settings.missing);
  const cuda = settings.cuda_env;
  const probeFailed = cuda?.state === 'probe_failed';
  const cudaPending = cuda?.state === 'pending' || probeFailed;
  const cudaReady = cuda?.state === 'ready';
  const cudaNeedsRepair = cuda?.state === 'cpu_torch_mismatch' || cuda?.state === 'incomplete';
  const ffmpegOk = Boolean(settings.ffmpeg_path) || !missing.has('ffmpeg');
  const weightsOk = !missing.has('qwen_weights');
  const visibleOtherChecks = isPersonal
    ? OTHER_CHECKS.filter((item) => item.key !== 'git' && item.key !== 'gh')
    : OTHER_CHECKS;

  // Fallback polling only when used standalone (e.g. unit tests without lifted useEnvInstaller).
  useEffect(() => {
    if (controlled) return;
    let cancelled = false;
    void fetchProgressRef
      .current()
      .then((snap) => {
        if (cancelled || !snap) return;
        const map = snap.tasks || (snap.task ? { [snap.task]: snap } : {});
        setLocalProgress((prev) => ({ ...prev, ...map }));
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [controlled]);

  useEffect(() => {
    if (controlled || !anyLocalActive) return;
    let cancelled = false;
    let timer: number | null = null;

    const tick = async () => {
      if (cancelled || pollInFlightRef.current) return;
      pollInFlightRef.current = true;
      try {
        const snap = await fetchProgressRef.current();
        if (!cancelled && snap) {
          const map = snap.tasks || (snap.task ? { [snap.task]: snap } : {});
          setLocalProgress((prev) => ({ ...prev, ...map }));
        }
      } catch {
        // Ignore transient polling failures while main install RPC is running.
      } finally {
        pollInFlightRef.current = false;
        if (!cancelled) {
          timer = window.setTimeout(() => void tick(), 800);
        }
      }
    };

    const clock = window.setInterval(() => {
      if (cancelled) return;
      const now = Date.now();
      const next: Partial<Record<EnvTaskKey, number>> = {};
      for (const key of ['cuda', 'ffmpeg', 'model'] as EnvTaskKey[]) {
        if (startedAtRef.current[key] != null) {
          next[key] = Math.max(0, (now - startedAtRef.current[key]!) / 1000);
        }
      }
      setLocalElapsed(next);
    }, 1000);

    void tick();
    return () => {
      cancelled = true;
      if (timer !== null) window.clearTimeout(timer);
      window.clearInterval(clock);
    };
  }, [controlled, anyLocalActive]);

  const runDoctor = async (fn: () => Promise<void>) => {
    setDoctorBusy(true);
    setActionError('');
    try {
      await fn();
    } catch (err) {
      setActionError(errorMessage(err));
    } finally {
      setDoctorBusy(false);
    }
  };

  const runTask = (task: EnvTaskKey, fn: () => Promise<void>) => {
    if (controlled) {
      void fn();
      return;
    }
    if (localActive[task]) return;
    startedAtRef.current[task] = Date.now();
    setLocalActive((prev) => ({ ...prev, [task]: true }));
    setLocalErrors((prev) => {
      const next = { ...prev };
      delete next[task];
      return next;
    });
    setLocalElapsed((prev) => ({ ...prev, [task]: 0 }));
    void fn()
      .catch((err) => {
        setLocalErrors((prev) => ({ ...prev, [task]: errorMessage(err) }));
      })
      .finally(() => {
        delete startedAtRef.current[task];
        setLocalActive((prev) => ({ ...prev, [task]: false }));
        setLocalProgress((prev) => {
          const next = { ...prev };
          delete next[task];
          return next;
        });
      });
  };

  const dismissError = (task: EnvTaskKey) => {
    if (onClearTaskError) {
      onClearTaskError(task);
    } else {
      setLocalErrors((prev) => {
        const next = { ...prev };
        delete next[task];
        return next;
      });
    }
  };

  return (
    <>
      <div className="page-header">
        <div>
          <h1 className="page-title">本地识别与环境</h1>
          <p className="page-subtitle">在客户端内一站式检查与准备 CUDA 加速、FFmpeg 和 Qwen3-ASR 语音模型（支持并行下载，切换页面不中断）</p>
        </div>
        <div className="row">
          <button type="button" className="btn btn-sm" onClick={onCopyReport}>
            <Copy size={13} /> 复制脱敏报告
          </button>
          <button
            type="button"
            className="btn btn-sm btn-primary"
            disabled={doctorBusy}
            onClick={() => void runDoctor(onRefreshDoctor)}
          >
            <RefreshCw size={13} /> {doctorBusy ? '检查中…' : '重新检查'}
          </button>
        </div>
      </div>

      {cudaPending ? (
        <div className="card-subtle row-between" role="status" aria-live="polite" style={{ gap: 12 }}>
          <div style={{ fontSize: 12.5, color: 'var(--text-secondary)', lineHeight: 1.55 }}>
            {probeFailed ? cuda?.message : '正在检测本机 CUDA 与 NVIDIA GPU 环境，检测完成后将自动更新状态…'}
          </div>
        </div>
      ) : (
        !cuda?.gpu_available && (
          <div className="card-subtle row-between" style={{ gap: 12 }}>
            <div style={{ fontSize: 12.5, color: 'var(--text-secondary)', lineHeight: 1.55 }}>
              当前未检测到可用 NVIDIA GPU。<strong>无需安装 CUDA 也可完整使用笔记阅读、云端同步、批注、PDF 导出与 AI 润色。</strong>
              若本机配备 NVIDIA 显卡，可在下方一键准备加速依赖。
            </div>
          </div>
        )
      )}

      {actionError && <TaskErrorBanner message={actionError} onDismiss={() => setActionError('')} />}

      <section className="card stack" style={{ gap: 12 }}>
        <div className="row-between">
          <div>
            <h3 className="section-heading">下载源偏好</h3>
            <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 2 }}>
              国内网络推荐「国内镜像」（清华 PyPI + hf-mirror 权重镜像）；失败后可重复点击断点续装
            </div>
          </div>
          <div className="segmented-control" style={{ minWidth: 210 }}>
            <button
              type="button"
              className={`segmented-item ${mirror === 'cn' ? 'active' : ''}`}
              onClick={() => setMirror('cn')}
            >
              国内镜像
            </button>
            <button
              type="button"
              className={`segmented-item ${mirror === 'official' ? 'active' : ''}`}
              onClick={() => setMirror('official')}
            >
              官方源
            </button>
          </div>
        </div>
      </section>

      <section className="card stack" style={{ gap: 12 }}>
        <div className="row-between">
          <div className="row" style={{ gap: 8 }}>
            <Cpu size={16} style={{ color: cudaReady ? 'var(--status-ok)' : 'var(--text-muted)' }} />
            <div>
              <h3 className="section-heading">CUDA 推理引擎（PyTorch + Qwen3-ASR）</h3>
              <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 2 }}>
                {cudaPending
                  ? cuda?.message || '正在检测 CUDA 推理引擎与 GPU 状态…'
                  : cuda?.message || '独立安装于用户目录，升级客户端不会丢失'}
              </div>
            </div>
          </div>
          {cudaReady && <CheckCircle2 size={18} style={{ color: 'var(--status-ok)' }} />}
        </div>

        <div className="row" style={{ flexWrap: 'wrap', gap: 8 }}>
          <span className={`pill ${cudaPending ? 'pill-muted' : cuda?.deps_installed ? 'pill-ok' : 'pill-muted'}`}>
            {cudaPending ? '…' : cuda?.deps_installed ? '✓' : '○'} {cudaPending ? (probeFailed ? '依赖未知' : '依赖检测中') : '依赖已安装'}
            {!cudaPending && cuda?.torch_version ? `（torch ${cuda.torch_version}）` : ''}
          </span>
          <span
            className={`pill ${
              cudaPending ? 'pill-muted' : cuda?.cuda_build ? 'pill-ok' : cudaNeedsRepair ? 'pill-warn' : 'pill-muted'
            }`}
          >
            {cudaPending ? '…' : cuda?.cuda_build ? '✓' : '!'} {cudaPending ? (probeFailed ? 'CUDA 未知' : 'CUDA 检测中') : 'CUDA 构建'}
            {!cudaPending && cuda?.cuda_version ? `（${cuda.cuda_version}）` : ''}
          </span>
          <span className={`pill ${cudaPending ? 'pill-muted' : cuda?.gpu_available ? 'pill-ok' : 'pill-muted'}`}>
            {cudaPending ? '…' : cuda?.gpu_available ? '✓' : '○'} {cudaPending ? (probeFailed ? 'GPU 未知' : 'GPU 检测中') : 'GPU 可用'}
            {!cudaPending && cuda?.gpu_name ? `（${cuda.gpu_name}）` : ''}
          </span>
        </div>

        {cudaBusy && (
          <EnvProgressStrip
            progress={progressMap.cuda || null}
            fallbackLabel="正在准备 CUDA 依赖安装…"
            localElapsed={elapsedMap.cuda || 0}
          />
        )}
        {errorMap.cuda && !cudaBusy && (
          <TaskErrorBanner message={errorMap.cuda} onDismiss={() => dismissError('cuda')} />
        )}

        <div className="row-between" style={{ gap: 10, flexWrap: 'wrap' }}>
          <span className="mono" style={{ fontSize: 11.5, color: 'var(--text-faint)' }}>
            安装目录：{cuda?.site_dir || '%LOCALAPPDATA%\\iCourseNotes\\cuda-site'}
          </span>
          <div className="row" style={{ gap: 8 }}>
            {!cudaPending && (cuda?.deps_installed || cudaNeedsRepair) && (
              <button
                type="button"
                className="btn btn-sm"
                disabled={cudaBusy || cudaPending}
                onClick={() => runTask('cuda', () => onInstallCuda({ mirror, repair: true }))}
              >
                <Wrench size={13} /> {cudaBusy ? '处理中…' : '修复重装'}
              </button>
            )}
            <button
              type="button"
              className={`btn btn-sm ${cudaReady || cudaPending ? '' : 'btn-primary'}`}
              disabled={cudaBusy || cudaPending}
              onClick={() => runTask('cuda', () => onInstallCuda({ mirror, repair: false }))}
            >
              <Download size={13} />{' '}
              {cudaPending
                ? (probeFailed ? '等待重新检查' : '检测中…')
                : cudaBusy
                  ? '安装中（可能需要数分钟）…'
                  : cudaReady
                    ? '检查更新'
                    : '一键安装 CUDA 依赖'}
            </button>
          </div>
        </div>
      </section>

      <section className="card stack" style={{ gap: 12 }}>
        <div className="row-between">
          <div>
            <h3 className="section-heading">FFmpeg 音视频组件</h3>
            <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 2 }}>
              {ffmpegOk ? `已就绪：${settings.ffmpeg_path || '系统 PATH'}` : '用于音频解码、重采样与断点续转'}
            </div>
          </div>
          <div className="row" style={{ gap: 8 }}>
            <span className={`pill ${ffmpegOk ? 'pill-ok' : 'pill-warn'}`}>
              {ffmpegOk ? '✓ 已就绪' : '! 未安装'}
            </span>
            {!ffmpegOk && (
              <button
                type="button"
                className="btn btn-sm btn-primary"
                disabled={ffmpegBusy}
                onClick={() => runTask('ffmpeg', () => onInstallFfmpeg(mirror))}
              >
                <Download size={13} /> {ffmpegBusy ? '准备中…' : '一键准备 FFmpeg'}
              </button>
            )}
          </div>
        </div>
        {ffmpegBusy && (
          <EnvProgressStrip
            progress={progressMap.ffmpeg || null}
            fallbackLabel="正在准备 FFmpeg 组件…"
            localElapsed={elapsedMap.ffmpeg || 0}
          />
        )}
        {errorMap.ffmpeg && !ffmpegBusy && (
          <TaskErrorBanner message={errorMap.ffmpeg} onDismiss={() => dismissError('ffmpeg')} />
        )}
      </section>

      <section className="card stack" style={{ gap: 14 }}>
        <div className="row-between">
          <div>
            <h3 className="section-heading">Qwen3-ASR-1.7B 语音模型</h3>
            <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 2 }}>
              支持断点续传；也可直接指向已下载的本机权重目录
            </div>
          </div>
          <span className={`pill ${weightsOk ? 'pill-ok' : 'pill-warn'}`}>
            {weightsOk ? '✓ 已就绪' : '! 未下载'}
          </span>
        </div>

        <div className="field">
          <span className="field-label">Qwen3-ASR-1.7B 权重目录</span>
          <div className="row" style={{ gap: 8 }}>
            <input className="input mono" readOnly value={settings.model_path || '使用自动缓存（点击下载）'} />
            <button
              type="button"
              className="btn btn-sm"
              disabled={doctorBusy || modelBusy}
              onClick={async () => {
                const dir = await native.pickDirectory('选择 Qwen3-ASR 权重目录');
                if (dir) await runDoctor(() => onSavePath('model', dir));
              }}
            >
              <FolderOpen size={13} /> 浏览
            </button>
            {settings.model_path && (
              <button
                type="button"
                className="btn btn-sm"
                title="恢复自动缓存路径"
                disabled={doctorBusy || modelBusy}
                onClick={() => void runDoctor(() => onSavePath('model', ''))}
              >
                <RotateCcw size={13} />
              </button>
            )}
            <button
              type="button"
              className="btn btn-sm btn-primary"
              disabled={modelBusy}
              onClick={() => runTask('model', () => onPrepareModel(mirror))}
            >
              <Download size={13} /> {modelBusy ? '下载中…' : weightsOk ? '重新校验' : '一键下载'}
            </button>
          </div>
        </div>

        {modelBusy && (
          <EnvProgressStrip
            progress={progressMap.model || null}
            fallbackLabel="正在连接模型仓库…"
            localElapsed={elapsedMap.model || 0}
          />
        )}
        {errorMap.model && !modelBusy && (
          <TaskErrorBanner message={errorMap.model} onDismiss={() => dismissError('model')} />
        )}

        <div className="field">
          <span className="field-label">Silero VAD 模型文件</span>
          <div className="row" style={{ gap: 8 }}>
            <input className="input mono" readOnly value={settings.vad_path} />
            <button
              type="button"
              className="btn btn-sm"
              disabled={doctorBusy}
              onClick={async () => {
                const files = await native.pickFiles({ title: '选择 Silero VAD ONNX 文件', extensions: ['onnx'] });
                if (files[0]) await runDoctor(() => onSavePath('vad_model', files[0]));
              }}
            >
              <FolderOpen size={13} /> 浏览
            </button>
          </div>
        </div>
      </section>

      <section className="card stack" style={{ gap: 10 }}>
        <h3 className="section-heading">其他基础工具</h3>
        <div className="row" style={{ flexWrap: 'wrap', gap: 8 }}>
          {visibleOtherChecks.map((item) => {
            const ok = !missing.has(item.key);
            return (
              <span key={item.key} className={`pill ${ok ? 'pill-ok' : 'pill-warn'}`}>
                {ok ? '✓' : '!'} {item.label}
              </span>
            );
          })}
        </div>
      </section>
    </>
  );
}
