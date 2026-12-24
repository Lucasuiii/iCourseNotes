import { Copy, Download, FolderOpen, RefreshCw } from 'lucide-react';
import { native } from '../lib/ipc';
import type { SettingsSnapshot } from '../lib/types';

interface LocalEnvViewProps {
  settings: SettingsSnapshot;
  onRefreshDoctor: () => void;
  onPrepareModel: () => void;
  onSavePath: (key: 'model' | 'vad_model', path: string) => void;
  onCopyReport: () => void;
}

const CHECKS = [
  { key: 'cuda', label: 'CUDA GPU' },
  { key: 'qwen_asr', label: 'qwen_asr' },
  { key: 'qwen_weights', label: 'Qwen 权重' },
  { key: 'vad_model', label: 'Silero VAD' },
  { key: 'ffmpeg', label: 'FFmpeg' },
  { key: 'git', label: 'Git' },
  { key: 'gh', label: 'GitHub CLI' },
];

export function LocalEnvView({
  settings,
  onRefreshDoctor,
  onPrepareModel,
  onSavePath,
  onCopyReport,
}: LocalEnvViewProps) {
  const missing = new Set(settings.missing);

  return (
    <>
      <div className="page-header">
        <div>
          <h1 className="page-title">本地识别与诊断</h1>
          <p className="page-subtitle">检测本机 CUDA、FFmpeg 与 Qwen3-ASR 模型权重状态</p>
        </div>
        <div className="row">
          <button type="button" className="btn btn-sm" onClick={onCopyReport}>
            <Copy size={13} /> 复制脱敏报告
          </button>
          <button type="button" className="btn btn-sm btn-primary" onClick={onRefreshDoctor}>
            <RefreshCw size={13} /> 重新检查
          </button>
        </div>
      </div>

      <section className="card stack" style={{ gap: 14 }}>
        <div className="row-between">
          <div>
            <h3 className="section-heading">运行环境状态</h3>
            <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 2 }}>
              GPU：{settings.gpu || '当前环境未检测到可用 CUDA GPU（macOS 开发机上属于预期）'}
            </div>
          </div>
        </div>

        <div className="row" style={{ flexWrap: 'wrap', gap: 8 }}>
          {CHECKS.map((item) => {
            const ok = !missing.has(item.key);
            return (
              <span key={item.key} className={`pill ${ok ? 'pill-ok' : 'pill-warn'}`}>
                {ok ? '✓' : '!'} {item.label}
              </span>
            );
          })}
        </div>
      </section>

      <section className="card stack" style={{ gap: 14 }}>
        <h3 className="section-heading">本地模型路径</h3>

        <div className="field">
          <span className="field-label">Qwen3-ASR-1.7B 权重目录</span>
          <div className="row">
            <input className="input mono" readOnly value={settings.model_path || '尚未下载或指定'} />
            <button
              type="button"
              className="btn btn-sm"
              onClick={async () => {
                const dir = await native.pickDirectory('选择 Qwen3-ASR 权重目录');
                if (dir) onSavePath('model', dir);
              }}
            >
              <FolderOpen size={13} /> 浏览
            </button>
            <button type="button" className="btn btn-sm btn-primary" onClick={onPrepareModel}>
              <Download size={13} /> 一键下载
            </button>
          </div>
        </div>

        <div className="field">
          <span className="field-label">Silero VAD 模型文件</span>
          <div className="row">
            <input className="input mono" readOnly value={settings.vad_path} />
            <button
              type="button"
              className="btn btn-sm"
              onClick={async () => {
                const files = await native.pickFiles({ title: '选择 Silero VAD ONNX 文件', extensions: ['onnx'] });
                if (files[0]) onSavePath('vad_model', files[0]);
              }}
            >
              <FolderOpen size={13} /> 浏览
            </button>
          </div>
        </div>
      </section>
    </>
  );
}
