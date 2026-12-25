import { useState } from 'react';
import { CheckCircle2, Copy, Cpu, Download, FolderOpen, RefreshCw, RotateCcw, Wrench } from 'lucide-react';
import { errorMessage, native } from '../lib/ipc';
import type { SettingsSnapshot } from '../lib/types';

export type MirrorMode = 'cn' | 'official';

interface LocalEnvViewProps {
  settings: SettingsSnapshot;
  onRefreshDoctor: () => Promise<void>;
  onInstallCuda: (opts: { mirror: MirrorMode; repair: boolean }) => Promise<void>;
  onInstallFfmpeg: (mirror: MirrorMode) => Promise<void>;
  onPrepareModel: (mirror: MirrorMode) => Promise<void>;
  onSavePath: (key: 'model' | 'vad_model', path: string) => Promise<void>;
  onCopyReport: () => void;
}

const OTHER_CHECKS = [
  { key: 'vad_model', label: 'Silero VAD' },
  { key: 'git', label: 'Git' },
  { key: 'gh', label: 'GitHub CLI' },
];

export function LocalEnvView({
  settings,
  onRefreshDoctor,
  onInstallCuda,
  onInstallFfmpeg,
  onPrepareModel,
  onSavePath,
  onCopyReport,
}: LocalEnvViewProps) {
  const [mirror, setMirror] = useState<MirrorMode>('cn');
  const [busyTask, setBusyTask] = useState<'' | 'doctor' | 'cuda' | 'ffmpeg' | 'model'>('');
  const [actionError, setActionError] = useState('');

  const missing = new Set(settings.missing);
  const cuda = settings.cuda_env;
  const cudaReady = cuda?.state === 'ready';
  const cudaNeedsRepair = cuda?.state === 'cpu_torch_mismatch' || cuda?.state === 'incomplete';
  const ffmpegOk = Boolean(settings.ffmpeg_path) || !missing.has('ffmpeg');
  const weightsOk = !missing.has('qwen_weights');

  const run = async (task: 'doctor' | 'cuda' | 'ffmpeg' | 'model', fn: () => Promise<void>) => {
    setBusyTask(task);
    setActionError('');
    try {
      await fn();
    } catch (err) {
      setActionError(errorMessage(err));
    } finally {
      setBusyTask('');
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
