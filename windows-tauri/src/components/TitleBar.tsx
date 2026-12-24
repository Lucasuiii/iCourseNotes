import {
  ArrowUpRight,
  Download,
  Highlighter,
  ListTree,
  Minus,
  PanelLeft,
  Square,
  Undo2,
  X,
} from 'lucide-react';
import { native } from '../lib/ipc';
import { SCALE_PRESETS } from '../lib/theme';
import type { AppSection, AttentionItem, JobStatus, UiPreferences } from '../lib/types';
import { AppearancePopover } from './AppearancePopover';
import { AttentionPopover } from './AttentionPopover';

interface TitleBarProps {
  section: AppSection;
  onSelectSection: (section: AppSection) => void;
  sidebarOpen: boolean;
  onToggleSidebar: () => void;
  reviewCount: number;
  runningJob?: JobStatus;
  gpuUtil?: number;
  onJumpToRecognize: () => void;
  attention: AttentionItem[];
  onAttentionNavigate: (item: AttentionItem) => void;
  onAttentionAck: (ids: string[]) => void;
  canReturnPosition: boolean;
  onReturnPosition: () => void;
  onToggleToc: () => void;
  annotationSummaryOpen: boolean;
  onToggleAnnotationSummary: () => void;
  annotationsHidden: boolean;
  onToggleAnnotationsVisible: () => void;
  onOpenExport: () => void;
  prefs: UiPreferences;
  resolvedTheme: 'light' | 'dark';
  onUpdatePrefs: (patch: Partial<UiPreferences>) => void;
  showDemoBadge?: boolean;
}

export function TitleBar(props: TitleBarProps) {
  const {
    section,
    onSelectSection,
    sidebarOpen,
    onToggleSidebar,
    reviewCount,
    runningJob,
    gpuUtil,
    onJumpToRecognize,
    attention,
    onAttentionNavigate,
    onAttentionAck,
    canReturnPosition,
    onReturnPosition,
    onToggleToc,
    annotationSummaryOpen,
    onToggleAnnotationSummary,
    annotationsHidden,
    onToggleAnnotationsVisible,
    onOpenExport,
    prefs,
    resolvedTheme,
    onUpdatePrefs,
    showDemoBadge,
  } = props;

  const progressPct =
    runningJob && runningJob.total_blocks > 0
      ? Math.round((runningJob.done_blocks / runningJob.total_blocks) * 100)
      : 0;

  return (
    <header className="titlebar" data-tauri-drag-region>
      <div className="titlebar-left" data-tauri-drag-region>
        <div className="titlebar-brand" data-tauri-drag-region>
          <span className="titlebar-brand-mark">∑</span>
          <span>iCourseNotes</span>
          {showDemoBadge && (
            <span className="pill pill-muted" style={{ fontSize: 10, padding: '1px 6px', fontWeight: 500 }}>
              演示数据
            </span>
          )}
        </div>

        <AttentionPopover
          items={attention}
          onNavigate={onAttentionNavigate}
          onAcknowledge={onAttentionAck}
        />

        {section === 'notes' && (
          <button
            type="button"
            className={`icon-btn ${sidebarOpen ? 'active' : ''}`}
            onClick={onToggleSidebar}
            title="收起 / 展开笔记列表 (Ctrl+\)"
            aria-label="收起或展开笔记列表"
          >
            <PanelLeft size={15} />
          </button>
        )}
      </div>

      <div className="titlebar-center">
        <div className="segmented-control" role="tablist" aria-label="主导航">
          <button
            type="button"
            role="tab"
            aria-selected={section === 'notes'}
            className={`segmented-item ${section === 'notes' ? 'active' : ''}`}
            onClick={() => onSelectSection('notes')}
          >
            <span>笔记</span>
            {reviewCount > 0 && <span className="segmented-badge">{reviewCount}</span>}
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={section === 'workbench'}
            className={`segmented-item ${section === 'workbench' ? 'active' : ''}`}
            onClick={() => onSelectSection('workbench')}
          >
            <span>工作台</span>
          </button>
        </div>
      </div>

      <div className="titlebar-right" data-tauri-drag-region>
        <div className="titlebar-actions">
          {runningJob && (
            <button
              type="button"
              className="running-chip"
              onClick={onJumpToRecognize}
              title={`正在识别：${runningJob.course_title} · ${progressPct}%${typeof gpuUtil === 'number' ? ` · GPU ${gpuUtil}%` : ''}`}
            >
              <span className="pulse-dot" />
              <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>
                {section === 'notes' ? `${progressPct}%` : `${runningJob.course_title} ${progressPct}%`}
              </span>
              {typeof gpuUtil === 'number' && <span>GPU {gpuUtil}%</span>}
            </button>
          )}

          {section === 'notes' && (
            <>
              {canReturnPosition && (
                <button
                  type="button"
                  className="icon-btn"
                  onClick={onReturnPosition}
                  title="返回上次阅读位置"
                >
                  <Undo2 size={14} />
                </button>
              )}
              <button
                type="button"
                className="icon-btn"
                onClick={onToggleToc}
                title="目录"
                aria-label="目录"
              >
                <ListTree size={15} />
              </button>
              <button
                type="button"
                className={`icon-btn ${annotationSummaryOpen ? 'active' : ''}`}
                onClick={onToggleAnnotationSummary}
                title="标记汇总"
                aria-label="标记汇总"
              >
                <Highlighter size={14} />
              </button>
              <button
                type="button"
                className="icon-btn"
                onClick={onOpenExport}
                title="导出笔记 (Ctrl+Shift+E)"
                aria-label="导出笔记"
              >
                <Download size={14} />
                <ArrowUpRight size={11} style={{ marginLeft: -4, opacity: 0.65 }} />
              </button>
              <select
                className="term-select"
                aria-label="字号"
                title="调整正文字号"
                value={String(prefs.scale)}
                onChange={(e) => onUpdatePrefs({ scale: Number(e.target.value) })}
                style={{ fontSize: 12, padding: '2px 2px', margin: '0 2px', whiteSpace: 'nowrap', flexShrink: 0, width: '64px' }}
              >
                {SCALE_PRESETS.map((p) => (
                  <option key={p.value} value={String(p.value)}>
                    {p.label}
                  </option>
                ))}
              </select>
            </>
          )}

          <AppearancePopover
            prefs={prefs}
            resolvedTheme={resolvedTheme}
            inNotes={section === 'notes'}
            annotationsHidden={annotationsHidden}
            onUpdatePrefs={onUpdatePrefs}
            onToggleAnnotationsVisible={onToggleAnnotationsVisible}
          />
        </div>

        <div className="titlebar-divider" />

        <div className="caption-controls" aria-label="窗口控制">
          <button
            type="button"
            className="caption-btn"
            title="最小化"
            aria-label="最小化"
            onClick={() => void native.minimize()}
          >
            <Minus size={14} />
          </button>
          <button
            type="button"
            className="caption-btn"
            title="最大化 / 还原"
            aria-label="最大化或还原"
            onClick={() => void native.toggleMaximize()}
          >
            <Square size={11} />
          </button>
          <button
            type="button"
            className="caption-btn close"
            title="关闭"
            aria-label="关闭"
            onClick={() => void native.close()}
          >
            <X size={15} />
          </button>
        </div>
      </div>
    </header>
  );
}
