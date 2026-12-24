import { ExternalLink } from 'lucide-react';
import { native } from '../lib/ipc';
import type { UiPreferences, WindowMaterial } from '../lib/types';

interface AboutFeaturesViewProps {
  prefs: UiPreferences;
  repository: string;
  onUpdatePrefs: (patch: Partial<UiPreferences>) => void;
}

export function AboutFeaturesView({ prefs, repository, onUpdatePrefs }: AboutFeaturesViewProps) {
  return (
    <>
      <div className="page-header">
        <div>
          <h1 className="page-title">版本与功能</h1>
          <p className="page-subtitle">iCourseNotes Windows (Tauri 2) · v2.2.0</p>
        </div>
        <button
          type="button"
          className="btn"
          onClick={() => void native.openExternalUrl(`https://github.com/${repository}/releases`)}
        >
          <ExternalLink size={14} /> 检查更新
        </button>
      </div>

      <section className="card stack" style={{ gap: 14 }}>
        <h3 className="section-heading">Windows 11 桌面特性</h3>

        <div className="field">
          <span className="field-label">窗口材质（需在 Windows 11 真机生效）</span>
          <div className="segmented-control" style={{ width: 'fit-content' }}>
            {([
              { key: 'mica', label: 'Mica 云母' },
              { key: 'acrylic', label: 'Acrylic 亚克力' },
              { key: 'none', label: '纯色暖纸' },
            ] as Array<{ key: WindowMaterial; label: string }>).map((m) => (
              <button
                key={m.key}
                type="button"
                className={`segmented-item ${prefs.material === m.key ? 'active' : ''}`}
                onClick={() => onUpdatePrefs({ material: m.key })}
              >
                {m.label}
              </button>
            ))}
          </div>
        </div>

        <label className="row-between" style={{ fontSize: 13, cursor: 'pointer' }}>
          <div>
            <div style={{ fontWeight: 500 }}>本机语音识别 · 省显存模式（B1）</div>
            <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>显存紧张时降低并发批大小以减少 OOM 回退</div>
          </div>
          <input
            type="checkbox"
            className="switch"
            checked={prefs.low_memory_asr}
            onChange={(e) => onUpdatePrefs({ low_memory_asr: e.target.checked })}
          />
        </label>

        <label className="row-between" style={{ fontSize: 13, cursor: 'pointer' }}>
          <div>
            <div style={{ fontWeight: 500 }}>导出时默认包含个人批注</div>
            <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>同步应用于单讲与批量 Markdown / PDF 导出</div>
          </div>
          <input
            type="checkbox"
            className="switch"
            checked={prefs.export_annotations}
            onChange={(e) => onUpdatePrefs({ export_annotations: e.target.checked })}
          />
        </label>
      </section>

      <section className="card stack" style={{ gap: 8, fontSize: 12.5, color: 'var(--text-secondary)' }}>
        <h3 className="section-heading" style={{ color: 'var(--text)', marginBottom: 2 }}>迁移说明</h3>
        <div>• 架构：Tauri 2 + React 19 + TypeScript，通过 JSON-RPC 2.0 over stdio 复用 <code className="mono">windows_app.controller</code> 与共享 Python Core。</div>
        <div>• 回退保障：旧版 PySide6 客户端 <code className="mono">windows_app/</code> 完整保留，可随时作为迁移期回退方案。</div>
        <div>• 未验证项：Windows 11 真机 Mica/Acrylic、WebView2 原生 PrintToPdf、NVIDIA CUDA 实机推理与安装器打包。</div>
      </section>
    </>
  );
}
