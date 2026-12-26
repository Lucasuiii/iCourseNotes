import { useState } from 'react';
import { version } from '../../package.json';
import { Download, ExternalLink, RefreshCw, RotateCcw, ShieldAlert } from 'lucide-react';
import { ModalShell } from '../components/modals/ModalShell';
import {
  OFFICIAL_RELEASES_URL,
  type DesktopUpdatesController,
} from '../hooks/useDesktopUpdates';
import { native } from '../lib/ipc';
import type { UiPreferences, WindowMaterial } from '../lib/types';

interface AboutFeaturesViewProps {
  prefs: UiPreferences;
  repository: string;
  onUpdatePrefs: (patch: Partial<UiPreferences>) => void;
  updates?: DesktopUpdatesController;
}

function formatUpdateSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '';
  if (bytes >= 1024 ** 2) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  if (bytes >= 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${Math.round(bytes)} B`;
}

export function AboutFeaturesView({
  prefs,
  repository: _repository,
  onUpdatePrefs,
  updates,
}: AboutFeaturesViewProps) {
  const [confirmInstallOpen, setConfirmInstallOpen] = useState(false);

  const openOfficialReleases = () => {
    void native.openExternalUrl(OFFICIAL_RELEASES_URL);
  };

  const info = updates?.updateInfo ?? null;
  const isBusy =
    updates?.status === 'checking' ||
    updates?.status === 'downloading' ||
    updates?.status === 'installing';
  const sizeText = info ? formatUpdateSize(info.size) : '';

  return (
    <>
      <div className="page-header">
        <div>
          <h1 className="page-title">版本与功能</h1>
          <p className="page-subtitle">iCourseNotes Windows · v{version}</p>
        </div>
        {updates?.isSupported ? (
          <button
            type="button"
            className="btn"
            disabled={isBusy}
            onClick={() => void updates.checkForUpdates()}
          >
            <RefreshCw size={14} /> {updates.status === 'checking' ? '正在检查…' : '检查更新'}
          </button>
        ) : (
          <button type="button" className="btn" onClick={openOfficialReleases}>
            <ExternalLink size={14} /> 检查更新
          </button>
        )}
      </div>

      {updates && (
        <section className="card stack" style={{ gap: 12 }}>
          <h3 className="section-heading">软件更新</h3>

          {!updates.isSupported ? (
            <div className="row-between" style={{ fontSize: 13, gap: 12 }}>
              <div style={{ color: 'var(--text-muted)' }}>
                演示或浏览器环境不支持应用内更新，请前往官方发布页下载桌面版安装包。
              </div>
              <button type="button" className="btn" onClick={openOfficialReleases}>
                <ExternalLink size={14} /> 官方发布页
              </button>
            </div>
          ) : (
            <>
              <div className="row-between" style={{ fontSize: 13, gap: 12, flexWrap: 'wrap' }}>
                <div className="stack" style={{ gap: 4 }}>
                  {updates.status === 'idle' && (
                    <span style={{ color: 'var(--text-muted)' }}>
                      当前版本 v{version}，点击“检查更新”查看是否有新版本。
                    </span>
                  )}
                  {updates.status === 'checking' && (
                    <span style={{ fontWeight: 500 }}>正在检查更新…</span>
                  )}
                  {updates.status === 'up-to-date' && (
                    <span style={{ fontWeight: 500 }}>当前已是最新版本（v{version}）</span>
                  )}
                  {updates.status === 'available' && info && !info.verified && (
                    <>
                      <div style={{ fontWeight: 500, display: 'flex', alignItems: 'center', gap: 6 }}>
                        <ShieldAlert size={15} />
                        发现新版本 v{info.version}（未签名）
                      </div>
                      <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                        该版本未通过签名验证，不支持应用内自动下载或安装，请仅从官方发布页获取。
                      </div>
                    </>
                  )}
                  {updates.status === 'available' && info && info.verified && (
                    <>
                      <div style={{ fontWeight: 500 }}>
                        发现新版本 v{info.version}
                        {sizeText ? ` · ${sizeText}` : ''}
                      </div>
                      <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                        已通过签名验证，下载完成后需手动确认才会退出并安装。
                      </div>
                    </>
                  )}
                  {updates.status === 'downloading' && info && (
                    <span style={{ fontWeight: 500 }}>
                      正在下载新版本 v{info.version}
                      {sizeText ? `（${sizeText}）` : ''}…
                    </span>
                  )}
                  {updates.status === 'ready' && info && info.verified && info.downloaded && (
                    <>
                      <div style={{ fontWeight: 500 }}>
                        新版本 v{info.version} 已下载就绪
                      </div>
                      <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                        安装前请保存未保存的设置，并停止正在进行的识别或同步任务。
                      </div>
                    </>
                  )}
                  {updates.status === 'installing' && info && (
                    <span style={{ fontWeight: 500 }}>
                      正在启动 v{info.version} 安装程序并退出应用…
                    </span>
                  )}
                  {updates.status === 'error' && (
                    <div
                      role="alert"
                      style={{ color: 'var(--status-danger)', fontSize: 12.5, lineHeight: 1.5 }}
                    >
                      {updates.failedAction === 'download'
                        ? '下载更新失败'
                        : updates.failedAction === 'install'
                          ? '安装更新失败'
                          : '检查更新失败'}
                      ：{updates.error || '未知错误'}
                    </div>
                  )}
                </div>

                <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  {info && !info.verified && (
                    <button type="button" className="btn" onClick={openOfficialReleases}>
                      <ExternalLink size={14} /> 前往官方发布页
                    </button>
                  )}
                  {updates.status === 'available' && info && info.verified && !info.downloaded && (
                    <button
                      type="button"
                      className="btn btn-primary"
                      onClick={() => void updates.downloadUpdate(info)}
                    >
                      <Download size={14} /> 下载更新
                    </button>
                  )}
                  {updates.status === 'ready' && info && info.verified && info.downloaded && (
                    <button
                      type="button"
                      className="btn btn-primary"
                      onClick={() => setConfirmInstallOpen(true)}
                    >
                      退出并安装
                    </button>
                  )}
                  {updates.status === 'error' && (
                    <button
                      type="button"
                      className="btn"
                      onClick={() => void updates.retry()}
                    >
                      <RotateCcw size={14} /> 重试
                    </button>
                  )}
                </div>
              </div>

              <label className="row-between" style={{ fontSize: 13, cursor: 'pointer' }}>
                <div>
                  <div style={{ fontWeight: 500 }}>启动时自动检查更新</div>
                  <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                    默认关闭；启用后仅在发现新版本时安静提示，不会自动安装
                  </div>
                </div>
                <input
                  type="checkbox"
                  className="switch"
                  checked={updates.autoCheck}
                  onChange={(e) => updates.setAutoCheck(e.target.checked)}
                />
              </label>

              <label
                className="row-between"
                style={{
                  fontSize: 13,
                  cursor: updates.autoCheck ? 'pointer' : 'not-allowed',
                  opacity: updates.autoCheck ? 1 : 0.6,
                }}
              >
                <div>
                  <div style={{ fontWeight: 500 }}>自动下载已验证更新</div>
                  <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                    默认关闭；需先启用启动检查且新版本通过签名验证，仍需手动确认安装
                  </div>
                </div>
                <input
                  type="checkbox"
                  className="switch"
                  checked={updates.autoDownload}
                  disabled={!updates.autoCheck}
                  onChange={(e) => updates.setAutoDownload(e.target.checked)}
                />
              </label>
            </>
          )}
        </section>
      )}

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

      {confirmInstallOpen && updates && info && info.verified && info.downloaded && (
        <ModalShell
          title="确认退出并安装更新"
          onClose={() => setConfirmInstallOpen(false)}
          footer={
            <>
              <button
                type="button"
                className="btn"
                onClick={() => setConfirmInstallOpen(false)}
              >
                取消
              </button>
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => {
                  setConfirmInstallOpen(false);
                  void updates.installUpdate();
                }}
              >
                确认退出并安装
              </button>
            </>
          }
        >
          <p style={{ margin: 0, fontSize: 13, lineHeight: 1.6 }}>
            即将退出 iCourseNotes 并启动新版本 <strong>v{info.version}</strong> 的安装程序。
            请确认已保存所有未保存的设置，并已停止正在进行的识别或同步任务。
          </p>
        </ModalShell>
      )}
    </>
  );
}
