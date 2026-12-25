import { useEffect, useRef, useState } from 'react';
import { CheckCircle2, Copy, Cpu, Download, FolderOpen, RefreshCw, RotateCcw, Wrench } from 'lucide-react';
import { errorMessage, native, rpc } from '../lib/ipc';
import type { EnvInstallProgress, SettingsSnapshot } from '../lib/types';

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

export function LocalEnvView({
  settings,
  onRefreshDoctor,
  onInstallCuda,
  onInstallFfmpeg,
  onPrepareModel,
  onSavePath,
  onCopyReport,
  pollProgress,
}: LocalEnvViewProps) {
  const [mirror, setMirror] = useState<MirrorMode>('cn');
  const [busyTask, setBusyTask] = useState<'' | 'doctor' | 'cuda' | 'ffmpeg' | 'model'>('');
  const [actionError, setActionError] = useState('');
  const [progress, setProgress] = useState<EnvInstallProgress | null>(null);
  const [localElapsed, setLocalElapsed] = useState(0);
  const startedAtRef = useRef<number | null>(null);
  const pollInFlightRef = useRef(false);
  const fetchProgressRef = useRef<() => Promise<EnvInstallProgress>>(
    pollProgress || (() => rpc.call<EnvInstallProgress>('env.progress'))
  );
  fetchProgressRef.current = pollProgress || (() => rpc.call<EnvInstallProgress>('env.progress'));

  const missing = new Set(settings.missing);
  const cuda = settings.cuda_env;
  const cudaReady = cuda?.state === 'ready';
  const cudaNeedsRepair = cuda?.state === 'cpu_torch_mismatch' || cuda?.state === 'incomplete';
  const ffmpegOk = Boolean(settings.ffmpeg_path) || !missing.has('ffmpeg');
  const weightsOk = !missing.has('qwen_weights');

  const activeProgressTask: '' | 'cuda' | 'ffmpeg' | 'model' =
    busyTask === 'cuda' || busyTask === 'ffmpeg' || busyTask === 'model'
      ? busyTask
      : progress?.active && (progress.task === 'cuda' || progress.task === 'ffmpeg' || progress.task === 'model')
      ? progress.task
      : '';

  // One-shot check on mount to pick up an install that may already be active.
  useEffect(() => {
    let cancelled = false;
    void fetchProgressRef
      .current()
      .then((snap) => {
        if (!cancelled && snap && snap.active && snap.task) {
          setProgress(snap);
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  // Controlled non-reentrant polling while CUDA/FFmpeg/Qwen3-ASR task is active.
  useEffect(() => {
    if (!activeProgressTask) return;
    let cancelled = false;
    let timer: number | null = null;
    if (startedAtRef.current === null) startedAtRef.current = Date.now();

    const tick = async () => {
      if (cancelled || pollInFlightRef.current) return;
      pollInFlightRef.current = true;
      try {
        const snap = await fetchProgressRef.current();
        if (!cancelled && snap) {
          setProgress(snap);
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
      if (!cancelled && startedAtRef.current !== null) {
        setLocalElapsed(Math.max(0, (Date.now() - startedAtRef.current) / 1000));
      }
    }, 1000);

    void tick();
    return () => {
      cancelled = true;
      if (timer !== null) window.clearTimeout(timer);
      window.clearInterval(clock);
    };
  }, [activeProgressTask]);

  const run = async (task: 'doctor' | 'cuda' | 'ffmpeg' | 'model', fn: () => Promise<void>) => {
    setBusyTask(task);
    setActionError('');
    if (task === 'cuda' || task === 'ffmpeg' || task === 'model') {
      startedAtRef.current = Date.now();
      setLocalElapsed(0);
      setProgress({
        task,
        active: true,
        stage: 'preparing',
        stage_label:
          task === 'cuda'
            ? '正在准备 CUDA 依赖安装…'
            : task === 'ffmpeg'
            ? '正在准备 FFmpeg 组件…'
            : '正在连接模型仓库…',
        percent: 0,
        downloaded_bytes: null,
        total_bytes: null,
        detail: '',
        elapsed_s: 0,
        started_at: Date.now() / 1000,
        updated_at: Date.now() / 1000,
        error: null,
      });
    }
    try {
      await fn();
    } catch (err) {
      setActionError(errorMessage(err));
    } finally {
      setBusyTask('');
      if (task === 'cuda' || task === 'ffmpeg' || task === 'model') {
        startedAtRef.current = null;
        setProgress(null);
        setLocalElapsed(0);
      }
    }
  };

  return (
    <>
      <div className="page-header">
        <div>
          <h1 className="page-title">本地识别与环境</h1>
          <p className="page-subtitle">在客户端内一站式检查与准备 CUDA 加速、FFmpeg 和 Qwen3-ASR 语音模型</p>
        </div>
        <div className="row">
          <button type="button" className="btn btn-sm" onClick={onCopyReport}>
            <Copy size={13} /> 复制脱敏报告
          </button>
          <button
            type="button"
            className="btn btn-sm btn-primary"
            disabled={busyTask !== ''}
            onClick={() => void run('doctor', onRefreshDoctor)}
          >
            <RefreshCw size={13} /> {busyTask === 'doctor' ? '检查中…' : '重新检查'}
          </button>
        </div>
      </div>

      {!cuda?.gpu_available && (
        <div className="card-subtle row-between" style={{ gap: 12 }}>
          <div style={{ fontSize: 12.5, color: 'var(--text-secondary)', lineHeight: 1.55 }}>
            当前未检测到可用 NVIDIA GPU。<strong>无需安装 CUDA 也可完整使用笔记阅读、云端同步、批注、PDF 导出与 AI 润色。</strong>
            若本机配备 NVIDIA 显卡，可在下方一键准备加速依赖。
          </div>
        </div>
      )}

      {actionError && (
        <div
          role="alert"
          style={{
            padding: '10px 12px',
            borderRadius: 8,
            background: 'var(--status-danger-soft)',
            color: 'var(--status-danger)',
            fontSize: 12.5,
          }}
        >
          {actionError}
        </div>
      )}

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
              disabled={busyTask !== ''}
              onClick={() => setMirror('cn')}
            >
              国内镜像
            </button>
            <button
              type="button"
              className={`segmented-item ${mirror === 'official' ? 'active' : ''}`}
              disabled={busyTask !== ''}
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
                {cuda?.message || '独立安装于用户目录，升级客户端不会丢失'}
              </div>
            </div>
          </div>
          {cudaReady && <CheckCircle2 size={18} style={{ color: 'var(--status-ok)' }} />}
        </div>

        <div className="row" style={{ flexWrap: 'wrap', gap: 8 }}>
          <span className={`pill ${cuda?.deps_installed ? 'pill-ok' : 'pill-muted'}`}>
            {cuda?.deps_installed ? '✓' : '○'} 依赖已安装{cuda?.torch_version ? `（torch ${cuda.torch_version}）` : ''}
          </span>
          <span className={`pill ${cuda?.cuda_build ? 'pill-ok' : cudaNeedsRepair ? 'pill-warn' : 'pill-muted'}`}>
            {cuda?.cuda_build ? '✓' : '!'} CUDA 构建{cuda?.cuda_version ? `（${cuda.cuda_version}）` : ''}
          </span>
          <span className={`pill ${cuda?.gpu_available ? 'pill-ok' : 'pill-muted'}`}>
            {cuda?.gpu_available ? '✓' : '○'} GPU 可用{cuda?.gpu_name ? `（${cuda.gpu_name}）` : ''}
          </span>
        </div>

        {activeProgressTask === 'cuda' && (
          <EnvProgressStrip
            progress={progress?.task === 'cuda' ? progress : null}
            fallbackLabel="正在准备 CUDA 依赖安装…"
            localElapsed={localElapsed}
          />
        )}

        <div className="row-between" style={{ gap: 10, flexWrap: 'wrap' }}>
          <span className="mono" style={{ fontSize: 11.5, color: 'var(--text-faint)' }}>
            安装目录：{cuda?.site_dir || '%LOCALAPPDATA%\\iCourseNotes\\cuda-site'}
          </span>
          <div className="row" style={{ gap: 8 }}>
            {(cuda?.deps_installed || cudaNeedsRepair) && (
              <button
                type="button"
                className="btn btn-sm"
                disabled={busyTask !== ''}
                onClick={() => void run('cuda', () => onInstallCuda({ mirror, repair: true }))}
              >
                <Wrench size={13} /> {busyTask === 'cuda' ? '处理中…' : '修复重装'}
              </button>
            )}
            <button
              type="button"
              className={`btn btn-sm ${cudaReady ? '' : 'btn-primary'}`}
              disabled={busyTask !== ''}
              onClick={() => void run('cuda', () => onInstallCuda({ mirror, repair: false }))}
            >
              <Download size={13} /> {busyTask === 'cuda' ? '安装中（可能需要数分钟）…' : cudaReady ? '检查更新' : '一键安装 CUDA 依赖'}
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
                disabled={busyTask !== ''}
                onClick={() => void run('ffmpeg', () => onInstallFfmpeg(mirror))}
              >
                <Download size={13} /> {busyTask === 'ffmpeg' ? '准备中…' : '一键准备 FFmpeg'}
              </button>
            )}
          </div>
        </div>
        {activeProgressTask === 'ffmpeg' && (
          <EnvProgressStrip
            progress={progress?.task === 'ffmpeg' ? progress : null}
            fallbackLabel="正在准备 FFmpeg 组件…"
            localElapsed={localElapsed}
          />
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
              disabled={busyTask !== ''}
              onClick={async () => {
                const dir = await native.pickDirectory('选择 Qwen3-ASR 权重目录');
                if (dir) await run('doctor', () => onSavePath('model', dir));
              }}
            >
              <FolderOpen size={13} /> 浏览
            </button>
            {settings.model_path && (
              <button
                type="button"
                className="btn btn-sm"
                title="恢复自动缓存路径"
                disabled={busyTask !== ''}
                onClick={() => void run('doctor', () => onSavePath('model', ''))}
              >
                <RotateCcw size={13} />
              </button>
            )}
            <button
              type="button"
              className="btn btn-sm btn-primary"
              disabled={busyTask !== ''}
              onClick={() => void run('model', () => onPrepareModel(mirror))}
            >
              <Download size={13} /> {busyTask === 'model' ? '下载中…' : weightsOk ? '重新校验' : '一键下载'}
            </button>
          </div>
        </div>

        {activeProgressTask === 'model' && (
          <EnvProgressStrip
            progress={progress?.task === 'model' ? progress : null}
            fallbackLabel="正在连接模型仓库…"
            localElapsed={localElapsed}
          />
        )}

        <div className="field">
          <span className="field-label">Silero VAD 模型文件</span>
          <div className="row" style={{ gap: 8 }}>
            <input className="input mono" readOnly value={settings.vad_path} />
            <button
              type="button"
              className="btn btn-sm"
              disabled={busyTask !== ''}
              onClick={async () => {
                const files = await native.pickFiles({ title: '选择 Silero VAD ONNX 文件', extensions: ['onnx'] });
                if (files[0]) await run('doctor', () => onSavePath('vad_model', files[0]));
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
          {OTHER_CHECKS.map((item) => {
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
